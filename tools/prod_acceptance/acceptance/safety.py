# -*- coding: utf-8 -*-
"""执行档位和请求边界。

安全边界不依赖被测服务配合：方法、路径、次数都在发请求前检查。
"""
from __future__ import annotations

import re
import threading
from typing import Any

from .config import Config
from .errors import SafetyViolation
from .models import CaseSpec

_READ_METHODS = frozenset({"GET", "HEAD"})
_WRITE_METHODS = frozenset({"POST", "PATCH", "PUT", "DELETE"})
_PREFLIGHT_PATHS = frozenset({"/health"})


def _pattern(endpoint: str) -> re.Pattern[str]:
    parts: list[str] = []
    i = 0
    while i < len(endpoint):
        ch = endpoint[i]
        if ch == "{":
            end = endpoint.find("}", i)
            if end == -1:
                raise ValueError(f"非法端点模板：{endpoint}")
            parts.append(r"[^/]+")
            i = end + 1
        elif ch == "*":
            parts.append(r".*")
            i += 1
        else:
            parts.append(re.escape(ch))
            i += 1
    return re.compile("^" + "".join(parts) + "$")


class SafetyGate:
    def __init__(self, config: Config, profile: str):
        if profile not in ("readonly", "perf", "preprod-write"):
            raise ValueError(f"未知执行档位：{profile}")
        self.config = config
        self.profile = profile
        self.total_requests = 0
        self.case_requests = 0
        self._spec: CaseSpec | None = None
        self._patterns: list[re.Pattern[str]] = []
        self._preflight = False
        self._lock = threading.Lock()

    def profile_block_reason(self) -> str:
        target = self.config.target
        if self.profile == "preprod-write":
            if target.kind != "preprod":
                return "写入档位只能指向 GaussDB 预生产目标"
            if not self.config.section("writes").get("enabled"):
                return "配置未启用 writes.enabled"
        if self.profile == "perf":
            perf = self.config.section("perf")
            if not perf.get("enabled"):
                return "配置未启用 perf.enabled"
            if target.kind == "production" and not perf.get("allowed_on_production"):
                return "生产性能测试未获双重确认（perf.allowed_on_production）"
        return ""

    def begin_preflight(self) -> None:
        self._spec = None
        self._patterns = []
        self._preflight = True

    def end_preflight(self) -> None:
        self._preflight = False

    def begin_case(self, spec: CaseSpec) -> None:
        self._spec = spec
        self._patterns = [_pattern(p) for p in spec.endpoints]
        self.case_requests = 0
        self._preflight = False

    def end_case(self) -> None:
        self._spec = None
        self._patterns = []
        self.case_requests = 0

    def _path_allowed(self, path: str) -> bool:
        if self._preflight:
            return path in _PREFLIGHT_PATHS
        if self._spec is None:
            return False
        return any(p.match(path) for p in self._patterns)

    def _authorize_method_path(self, method: str, path: str) -> None:
        if method in _WRITE_METHODS:
            if self.profile != "preprod-write":
                raise SafetyViolation(f"档位 {self.profile} 禁止 {method} 请求")
            if self._preflight:
                raise SafetyViolation("预检阶段只允许只读健康检查，禁止写方法")
            if not self._path_allowed(path):
                raise SafetyViolation(f"{method} {path} 未在用例允许的端点中声明")
        elif method in _READ_METHODS:
            if not self._path_allowed(path):
                raise SafetyViolation(f"{method} {path} 未在用例允许的端点中声明")
        else:
            raise SafetyViolation(f"未授权的方法：{method}")

    def authorize(self, method: str, path: str) -> None:
        """仅做权限检查（兼容旧调用）；实际发请求请使用 authorize_and_consume。"""
        method = method.upper()
        self._authorize_method_path(method, path)
        if self._preflight:
            return
        if self._spec is None:
            raise SafetyViolation("没有正在执行的用例")

    def consume(self) -> None:
        with self._lock:
            self.total_requests += 1
            if not self._preflight:
                self.case_requests += 1

    def authorize_and_consume(self, method: str, path: str) -> None:
        """在同一把锁内完成白名单/方法、请求预算检查和计数，避免并发超发。"""
        method = method.upper()
        self._authorize_method_path(method, path)
        with self._lock:
            limits = self.config.section("limits")
            max_total = int(limits.get("max_total_requests") or 500)
            if self.total_requests >= max_total:
                raise SafetyViolation(f"本轮请求数达到上限 {max_total}")
            if self._preflight:
                self.total_requests += 1
                return
            if self._spec is None:
                raise SafetyViolation("没有正在执行的用例")
            max_case = int(self._spec.max_requests or 0)
            if max_case > 0 and self.case_requests >= max_case:
                raise SafetyViolation(
                    f"用例 {self._spec.id} 超过请求上限 {max_case}，疑似循环或重试失控"
                )
            self.total_requests += 1
            self.case_requests += 1

    def snapshot(self) -> dict[str, Any]:
        return {
            "profile": self.profile,
            "totalRequests": self.total_requests,
            "caseRequests": self.case_requests,
        }

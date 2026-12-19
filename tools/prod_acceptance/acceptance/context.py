# -*- coding: utf-8 -*-
"""用例执行上下文。"""
from __future__ import annotations

from typing import Any, Callable

from .auth import TokenStore
from .config import Config
from .errors import Blocked
from .gauss import GaussDBCheck, DbUnavailable
from .http import HttpClient
from .models import CaseSpec, Check, Outcome, PASS, FAIL, NOT_DELIVERED
from .safety import SafetyGate


class CaseContext:
    def __init__(
        self,
        *,
        config: Config,
        http: HttpClient,
        gate: SafetyGate,
        tokens: TokenStore,
        db: GaussDBCheck,
        run_id: str,
        spec: CaseSpec,
        outcome: Outcome,
    ):
        self.config = config
        self.http = http
        self.gate = gate
        self.tokens = tokens
        self.db = db
        self.run_id = run_id
        self.spec = spec
        self.outcome = outcome
        self._cleanups: list[tuple[str, Callable[[], None]]] = []

    # ---- 断言 ----
    def check(
        self,
        name: str,
        condition: bool,
        *,
        expected: str = "",
        actual: str = "",
        detail: str = "",
        severity: int = 3,
        category: str = "functional",
        standard: str = "",
    ) -> bool:
        self.outcome.checks.append(
            Check(
                name=name,
                status=PASS if condition else FAIL,
                expected=expected,
                actual=actual,
                detail=detail,
                severity=severity,
                category=category,
                standard=standard,
            )
        )
        return bool(condition)

    def info(self, name: str, actual: str, *, detail: str = "", category: str = "observation",
             standard: str = "") -> None:
        self.outcome.checks.append(
            Check(name=name, status="info", actual=actual, detail=detail, category=category,
                  standard=standard)
        )

    def not_delivered(self, name: str, actual: str, *, detail: str = "",
                      standard: str = "") -> None:
        self.outcome.checks.append(
            Check(name=name, status=NOT_DELIVERED, actual=actual, detail=detail,
                  category="not_delivered", standard=standard)
        )

    # ---- Token ----
    def token(self, role: str) -> str:
        return self.tokens.token(role)

    def any_token(self, *, non_admin: bool = False) -> tuple[str, str]:
        return self.tokens.any(non_admin=non_admin)

    def write_token(self) -> tuple[str, str]:
        return self.tokens.write_role()

    # ---- 数据库 ----
    def require_db(self) -> GaussDBCheck:
        if not self.db.configured:
            raise Blocked("未配置 GaussDB 只读连接")
        try:
            info = self.db.preflight()
        except DbUnavailable as exc:
            raise Blocked(str(exc)) from None
        except Exception as exc:  # noqa: BLE001 - 数据库预检异常按阻塞处理
            raise Blocked(f"GaussDB 预检失败：{type(exc).__name__}") from None
        if not info.get("isGaussDB"):
            raise Blocked("目标数据库未识别为 GaussDB，拒绝核对")
        if not info.get("readOnlyAccount"):
            raise Blocked("数据库账户具有写权限，拒绝执行数据库核对")
        return self.db

    # ---- 清理 ----
    def add_cleanup(self, label: str, fn: Callable[[], None]) -> None:
        self._cleanups.append((label, fn))

    def cleanups(self) -> list[tuple[str, Callable[[], None]]]:
        return list(self._cleanups)

    # ---- 字段提取 ----
    @staticmethod
    def data_dict(resp: Any) -> dict[str, Any]:
        data = getattr(resp, "data", None)
        return data if isinstance(data, dict) else {}

    @staticmethod
    def items(resp: Any) -> list[dict[str, Any]]:
        data = getattr(resp, "data", None)
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        if isinstance(data, dict):
            for key in ("items", "rows", "list"):
                value = data.get(key)
                if isinstance(value, list):
                    return [x for x in value if isinstance(x, dict)]
        return []

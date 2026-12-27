# -*- coding: utf-8 -*-
"""配置加载与强校验。

配置只保存环境变量名，不保存口令或 Token。生产目标必须显式声明，
不会自动读取项目里的 .env 或 config/env/*.json。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PROFILES = ("readonly", "perf", "preprod-write")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    name: str
    kind: str
    base_url: str
    expected_app_env: str
    expected_version: str | None
    verify_tls: bool
    ca_file: str | None
    timeout_seconds: float
    allow_insecure_transport: bool


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    database: str
    user: str
    password: str
    archive_schema: str
    mes_schema: str
    server_marker: str
    statement_timeout_ms: int

    def __repr__(self) -> str:  # 防止调试输出带出口令
        return (
            f"DbSettings(host={self.host!r}, port={self.port}, "
            f"database={self.database!r}, user={self.user!r}, password='***')"
        )


class Config:
    def __init__(self, raw: dict[str, Any], source: Path):
        self.raw = raw
        self.source = source
        self._validate()

    def section(self, name: str) -> dict[str, Any]:
        value = self.raw.get(name)
        return value if isinstance(value, dict) else {}

    @property
    def target(self) -> Target:
        t = self.section("target")
        raw_url = str(t.get("base_url") or "").strip()
        parsed = urlsplit(raw_url)
        return Target(
            name=str(t.get("name") or "unnamed"),
            kind=str(t.get("kind") or "production").strip().lower(),
            base_url=raw_url.rstrip("/"),
            expected_app_env=str(t.get("expected_app_env") or "prod"),
            expected_version=(str(t["expected_version"]) if t.get("expected_version") else None),
            verify_tls=bool(t.get("verify_tls", True)),
            ca_file=(str(t["ca_file"]) if t.get("ca_file") else None),
            timeout_seconds=float(t.get("timeout_seconds") or 20),
            allow_insecure_transport=bool(t.get("allow_insecure_transport", False)),
        )

    def token_names(self) -> dict[str, str]:
        tokens = self.section("auth").get("tokens") or {}
        out: dict[str, str] = {}
        if isinstance(tokens, dict):
            for role, ref in tokens.items():
                if isinstance(ref, dict) and ref.get("env"):
                    out[str(role)] = str(ref["env"])
        return out

    def tokens(self) -> dict[str, str]:
        """只在内存中解析 Token；缺失的角色不返回。"""
        out: dict[str, str] = {}
        for role, env_name in self.token_names().items():
            value = os.environ.get(env_name, "").strip()
            if value:
                out[role] = value
        return out

    def db_configured(self) -> bool:
        g = self.section("gaussdb")
        return (
            bool(g.get("enabled"))
            and bool(self._env_ref(g, "host"))
            and bool(self._env_ref(g, "user"))
            and bool(self._env_ref(g, "password"))
            and bool(g.get("database"))
        )

    def db_settings(self) -> DbSettings | None:
        g = self.section("gaussdb")
        if not g or not g.get("enabled"):
            return None
        host = self._env_ref(g, "host")
        user = self._env_ref(g, "user")
        # 缺少口令时由连接阶段报错/阻塞，不能在构造阶段抛异常导致整轮崩溃。
        password = self._env_ref(g, "password")
        database = str(g.get("database") or "").strip()
        if not (host and user and database):
            return None
        try:
            port = int(self._env_ref(g, "port") or g.get("port") or 5432)
        except ValueError as exc:
            raise ConfigError("gaussdb.port 必须是整数") from exc
        return DbSettings(
            host=host,
            port=port,
            database=database,
            user=user,
            password=password or "",
            archive_schema=str(g.get("archive_schema") or "jac_paint_agent"),
            mes_schema=str(g.get("mes_schema") or "jac_paint_mes"),
            server_marker=str(g.get("server_marker") or "gauss").lower(),
            statement_timeout_ms=int(g.get("statement_timeout_ms") or 5000),
        )

    def _env_ref(self, section: dict[str, Any], key: str, *, required: bool = False) -> str:
        ref = section.get(f"{key}_env")
        if ref:
            value = os.environ.get(str(ref), "").strip()
            if required and not value:
                raise ConfigError(f"缺少环境变量 {ref}")
            return value
        if required:
            raise ConfigError(f"gaussdb.{key}_env 未配置")
        direct = section.get(key)
        return str(direct).strip() if direct is not None else ""

    def auth_mode(self) -> str:
        raw = self.section("auth").get("mode") or "bearer"
        return str(raw).strip().lower()

    def report_meta(self) -> dict[str, Any]:
        return dict(self.section("report"))

    def resolve_path(self, raw: Any) -> Path | None:
        text = str(raw or "").strip()
        if not text:
            return None
        path = Path(text).expanduser()
        if path.is_absolute():
            return path
        return (self.source.parent / path).resolve()

    def telemetry_path(self) -> Path | None:
        return self.resolve_path(self.section("telemetry").get("path"))

    def external_findings_path(self) -> Path | None:
        return self.resolve_path(self.section("external_findings").get("path"))

    def public_summary(self) -> dict[str, Any]:
        target = self.target
        report_meta = self.report_meta()
        return {
            "targetName": target.name,
            "targetKind": target.kind,
            "baseScheme": urlsplit(target.base_url).scheme,
            "expectedAppEnv": target.expected_app_env,
            "expectedVersion": target.expected_version,
            "dbDialect": "gaussdb",
            "dbConfigured": self.db_configured(),
            "authMode": self.auth_mode(),
            "authNote": (
                "本轮验收工具暂未实现 Cookie + 设备签名登录适配，仅支持预签发 Token 兼容 provider"
                if self.auth_mode() == "bearer" else ""
            ),
            "tokenRolesConfigured": sorted(self.token_names().keys()),
            "reportDocumentNo": report_meta.get("documentNo"),
            "profilesConfigured": {
                "perfEnabled": bool(self.section("perf").get("enabled")),
                "perfOnProduction": bool(self.section("perf").get("allowed_on_production")),
                "writesEnabled": bool(self.section("writes").get("enabled")),
            },
        }

    def _validate(self) -> None:
        if not isinstance(self.raw, dict):
            raise ConfigError("配置文件顶层必须是 JSON 对象")
        target = self.section("target")
        if not target:
            raise ConfigError("缺少 target 配置")
        if target.get("kind") not in ("production", "preprod"):
            raise ConfigError("target.kind 只能是 production 或 preprod")
        raw_url = str(target.get("base_url") or "").strip()
        parsed = urlsplit(raw_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ConfigError("target.base_url 必须是完整的 http(s) 地址")
        if parsed.username or parsed.password:
            raise ConfigError("target.base_url 不得包含用户名或口令")
        if parsed.query or parsed.fragment:
            raise ConfigError("target.base_url 不得包含查询串或片段")
        if parsed.scheme != "https":
            if target.get("kind") == "production" and not target.get("allow_insecure_transport"):
                raise ConfigError("生产目标必须使用 HTTPS；如确为受控内网，请显式 allow_insecure_transport=true")
            if not target.get("allow_insecure_transport"):
                raise ConfigError("非 HTTPS 目标需显式 allow_insecure_transport=true")
        if target.get("kind") == "production" and target.get("verify_tls") is False:
            raise ConfigError("生产目标禁止关闭 TLS 校验（target.verify_tls 不能为 false）")
        try:
            timeout = float(target.get("timeout_seconds") if target.get("timeout_seconds") is not None else 20)
        except (TypeError, ValueError) as exc:
            raise ConfigError("target.timeout_seconds 必须是数字") from exc
        if not (1 <= timeout <= 600):
            raise ConfigError("target.timeout_seconds 必须在 1–600 秒之间")

        auth = self.section("auth")
        if auth and not isinstance(auth, dict):
            raise ConfigError("auth 必须是对象")
        mode = str((auth or {}).get("mode") or "bearer").strip().lower()
        if mode != "bearer":
            raise ConfigError("当前验收工具仅支持 auth.mode=bearer（Cookie/设备签名登录适配暂缓）")
        tokens = (auth or {}).get("tokens") or {}
        if not isinstance(tokens, dict):
            raise ConfigError("auth.tokens 必须是对象")
        for role, ref in tokens.items():
            if not isinstance(ref, dict) or not ref.get("env"):
                raise ConfigError(f"auth.tokens.{role} 必须使用 {{\"env\": \"变量名\"}}，不能写明文 Token")
        default_roles = (auth or {}).get("default_roles")
        if default_roles is not None and (
            not isinstance(default_roles, list) or any(not isinstance(x, str) for x in default_roles)
        ):
            raise ConfigError("auth.default_roles 必须是字符串数组")

        g = self.section("gaussdb")
        if g and g.get("enabled"):
            if not g.get("database"):
                raise ConfigError("gaussdb.enabled=true 时必须配置 database")
            for key in ("host", "user", "password"):
                if not g.get(f"{key}_env"):
                    raise ConfigError(f"gaussdb.{key} 必须通过 {key}_env 引用环境变量")
            dialect = str(g.get("dialect") or "gaussdb").lower()
            if dialect != "gaussdb":
                raise ConfigError("本工具只支持 GaussDB，拒绝 MySQL 或其他方言")
            port_raw = self._env_ref(g, "port") or g.get("port") or 5432
            try:
                port = int(port_raw)
            except (TypeError, ValueError) as exc:
                raise ConfigError("gaussdb.port 必须是整数") from exc
            if not (1 <= port <= 65535):
                raise ConfigError("gaussdb.port 超出 1–65535")
            try:
                stmt_timeout = int(g.get("statement_timeout_ms") or 5000)
            except (TypeError, ValueError) as exc:
                raise ConfigError("gaussdb.statement_timeout_ms 必须是整数") from exc
            if not (1 <= stmt_timeout <= 600000):
                raise ConfigError("gaussdb.statement_timeout_ms 必须在 1–600000 之间")

        perf = self.section("perf")
        if perf:
            self._validate_perf(perf, target)
        if perf.get("enabled") and target.get("kind") == "production":
            if not perf.get("allowed_on_production"):
                raise ConfigError("生产性能测试需同时设置 perf.enabled 和 perf.allowed_on_production")
        writes = self.section("writes")
        if writes.get("enabled") and target.get("kind") == "production":
            raise ConfigError("禁止在生产目标启用写入用例；请使用 GaussDB 预生产目标")
        limits = self.section("limits")
        if limits:
            raw_limit = limits.get("max_total_requests")
            if raw_limit is not None:
                try:
                    max_total = int(raw_limit)
                except (TypeError, ValueError) as exc:
                    raise ConfigError("limits.max_total_requests 必须是整数") from exc
                if max_total < 1:
                    raise ConfigError("limits.max_total_requests 必须大于 0")
        for section_name in ("report", "telemetry", "external_findings"):
            value = self.raw.get(section_name)
            if value is not None and not isinstance(value, dict):
                raise ConfigError(f"{section_name} 必须是对象")

    @staticmethod
    def _validate_perf(perf: dict[str, Any], target: dict[str, Any]) -> None:
        def _num(key: str, lo: float, hi: float, *, integer: bool = False) -> None:
            raw = perf.get(key)
            if raw is None:
                return
            try:
                value = float(raw)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"perf.{key} 必须是数字") from exc
            if integer and int(value) != value:
                raise ConfigError(f"perf.{key} 必须是整数")
            if not (lo <= value <= hi):
                raise ConfigError(f"perf.{key} 超出范围 {lo:g}–{hi:g}")

        _num("max_concurrency", 1, 20, integer=True)
        _num("requests_per_level", 1, 100, integer=True)
        _num("warmup_requests", 0, 20, integer=True)
        _num("max_error_rate", 0, 1)
        if perf.get("p95_target_ms") is not None:
            _num("p95_target_ms", 1, 3600000)
        if perf.get("avg_target_ms") is not None:
            _num("avg_target_ms", 1, 3600000)
        if perf.get("tps_target") is not None:
            _num("tps_target", 0.001, 1000000)
        concurrency = perf.get("concurrency")
        if concurrency is not None:
            if not isinstance(concurrency, list):
                raise ConfigError("perf.concurrency 必须是整数数组")
            for item in concurrency:
                if isinstance(item, bool):
                    raise ConfigError("perf.concurrency 必须是整数数组")
                try:
                    level = int(item)
                except (TypeError, ValueError) as exc:
                    raise ConfigError("perf.concurrency 必须是整数数组") from exc
                if level < 1 or level > 20:
                    raise ConfigError("perf.concurrency 每档必须在 1–20 之间")
        endpoints = perf.get("endpoints")
        if endpoints is not None and not isinstance(endpoints, list):
            raise ConfigError("perf.endpoints 必须是数组")
        if endpoints:
            for item in endpoints:
                if not isinstance(item, dict) or not str(item.get("path") or "").startswith("/"):
                    raise ConfigError("perf.endpoints 每项必须是含以 / 开头 path 的对象")
        if perf.get("enabled") and target.get("kind") == "production":
            max_conc = int(perf.get("max_concurrency") or 10)
            if max_conc > 10:
                raise ConfigError("生产目标 perf.max_concurrency 不得超过 10")


def load_config(path: str | os.PathLike[str]) -> Config:
    p = Path(path).expanduser().resolve()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"配置文件不存在：{p}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件不是合法 JSON：{exc.msg}（行 {exc.lineno}）") from exc
    return Config(raw, p)

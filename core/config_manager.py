# -*- coding: utf-8 -*-
"""配置加载：内置默认 → ``config/*.json`` → 环境变量（空串视为未设置）。

三条规则：
1. 优先级固定，测试里只改环境变量就能覆盖，不必改文件；
2. **口令与密钥的解析顺序是环境变量 → 配置文件 → 口令文件**：把口令直接写在
   ``config/db_config.json`` / ``config/llm_config.json`` 里即可生效（现场部署
   最常见的要求），但生产上仍然建议用 ``MES_DB_PASSWORD`` / ``LLM_API_KEY``
   注入，那样凭据就不会落在磁盘上的配置文件里；
3. ``masked()`` 供 ``/health`` 输出，避免把密码带进日志。

数据库的**环境标记位**（profile）单独说明：``config/db_config.json`` 里的
``profiles`` 块按名字（``local`` / ``production`` / …）存了多套 ``server``/``port``，
当前生效的是 ``profile`` 字段，且可被环境变量 ``MES_DB_PROFILE`` 覆盖 —— 于是
「同一份镜像 + 改变启动命令」就能在本地库与生产库之间切换，无需重新构建。
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import paths

LOGGER = logging.getLogger(__name__)

DEFAULT_PROFILE = "local"
#: 现场常见简写，统一折算成规范名（比较前先小写）。
PROFILE_ALIASES = {"prod": "production", "prd": "production", "product": "production"}

DEFAULT_DB = {
    "server": "127.0.0.1",
    "port": 1433,
    "user": "read_user",
    "database": "HSMES_FengMei_SH_MP",
    "schema": "dbo",
    "timeout_s": 30,
    "max_rows": 200,
    "encrypt": "yes",
    "trust_server_certificate": "yes",
    "password_file": ".secrets/db_password",
}

DEFAULT_LLM = {
    "model": "deepseek-v4-flash",
    "base_url": "https://api.deepseek.com/v1",
    "temperature": 0.1,
    "max_tokens": 4096,
    "timeout_s": 120,
    "max_retries": 2,
    "stream_usage": True,
    "disable_thinking": True,
    "seed": None,
}


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _env_int(name: str) -> int | None:
    raw = _env(name)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _env_bool(name: str) -> bool | None:
    raw = _env(name)
    if raw is None:
        return None
    return raw.lower() not in {"0", "false", "no", "off"}


def normalize_profile(raw: Any) -> str:
    """规范化标记位：小写 + 别名折算。空值返回 ``""``。"""
    value = str(raw or "").strip().lower()
    if not value:
        return ""
    return PROFILE_ALIASES.get(value, value)


def apply_db_profile(cfg: dict[str, Any], raw_cfg: dict[str, Any]) -> tuple[str, str, bool]:
    """把 ``profiles[profile]`` 合并进 ``cfg``，返回 ``(profile, source, known)``。

    生效标记位的优先级：``MES_DB_PROFILE`` 环境变量 > 文件里的 ``profile`` 字段 >
    ``DEFAULT_PROFILE``。``source`` 取值 ``env`` / ``config`` / ``default``，
    供 ``/health`` 排查「到底是谁让它连到这台库的」。

    合并规则：
    * 命中标记 → 用块内字段覆盖 ``cfg``（块内以 ``_`` 开头的键是注释，跳过）；
    * **未命中标记 → 不改动 ``cfg``**（回退顶层 ``server``/``port``），并把
      ``known`` 置 False。旧版没有 ``profiles`` 块的配置文件因此仍能工作，
      但**显式写了**标记却拼错时必须告警——否则「以为连的是生产、其实是本地」
      这种事故根本看不出来。
    """
    env_profile = _env("MES_DB_PROFILE")
    if env_profile:
        profile, source = normalize_profile(env_profile), "env"
    else:
        from_file = normalize_profile(raw_cfg.get("profile"))
        if from_file:
            profile, source = from_file, "config"
        else:
            profile, source = DEFAULT_PROFILE, "default"

    profiles = raw_cfg.get("profiles")
    block: dict[str, Any] | None = None
    if isinstance(profiles, dict):
        candidate = profiles.get(profile)
        if isinstance(candidate, dict):
            block = {key: value for key, value in candidate.items() if not str(key).startswith("_")}

    if block is None:
        if source != "default":
            LOGGER.warning(
                "数据库标记位 profile=%s（来源 %s）在 config/db_config.json 的 profiles 里不存在，"
                "已回退到顶层 server/port；可选值：%s",
                profile, source, ", ".join(_profile_names(raw_cfg)) or "(无)",
            )
        return profile, source, False

    for key, value in block.items():
        # 空串视为「没写」，与 env 覆盖其它字段时的口径一致（见 _env）。
        if isinstance(value, str) and not value.strip():
            continue
        cfg[key] = value
    return profile, source, True


def _profile_names(raw_cfg: dict[str, Any]) -> list[str]:
    profiles = raw_cfg.get("profiles")
    if not isinstance(profiles, dict):
        return []
    return [name for name, block in profiles.items() if isinstance(block, dict) and not str(name).startswith("_")]


@dataclass
class DatabaseConfig:
    server: str = DEFAULT_DB["server"]
    port: int = DEFAULT_DB["port"]
    user: str = DEFAULT_DB["user"]
    database: str = DEFAULT_DB["database"]
    schema: str = DEFAULT_DB["schema"]
    timeout_s: int = DEFAULT_DB["timeout_s"]
    max_rows: int = DEFAULT_DB["max_rows"]
    encrypt: str = DEFAULT_DB["encrypt"]
    trust_server_certificate: str = DEFAULT_DB["trust_server_certificate"]
    password: str = field(default="", repr=False)
    password_source: str = ""
    #: 环境标记位（local / production / …）。供 /health 与启动日志展示。
    profile: str = DEFAULT_PROFILE
    #: 标记位来源：env / config / default。
    profile_source: str = ""
    #: 标记位在 profiles 里是否存在；False 表示已回退到顶层字段。
    profile_known: bool = True

    @property
    def configured(self) -> bool:
        return bool(self.password)

    def masked(self) -> dict[str, Any]:
        return {
            "server": self.server,
            "port": self.port,
            "user": self.user,
            "database": self.database,
            "schema": self.schema,
            "configured": self.configured,
            "password_source": self.password_source,
            "profile": self.profile,
            "profile_source": self.profile_source,
            "profile_known": self.profile_known,
        }

    def connection_string(self) -> str:
        """ODBC 连接串（pyodbc 用）。读只读账号，带 ApplicationIntent=ReadOnly。"""
        return (
            "DRIVER={ODBC Driver 18 for SQL Server};"
            f"SERVER={self.server},{self.port};DATABASE={self.database};"
            f"UID={self.user};PWD={self.password};"
            f"Encrypt={self.encrypt};TrustServerCertificate={self.trust_server_certificate};"
            "ApplicationIntent=ReadOnly;"
        )


def _load_password(cfg: dict[str, Any]) -> tuple[str, str]:
    """口令解析：环境变量 → 配置里的 ``password`` → 口令文件。返回 ``(口令, 来源)``。

    配置文件排在口令文件之前是刻意的：账号和口令必须成对。若 inline 口令输给
    留下来的 ``.secrets/mes_ro_password``（另一个账号的口令），就会变成
    「用户名 ``read_user`` + ``mes_ro`` 的口令」，报 18456 还极难看出来。
    """
    env = _env("MES_DB_PASSWORD")
    if env:
        return env, "env"
    inline = str(cfg.get("password") or "").strip()
    if inline:
        return inline, "config"
    for name in ("MES_DB_PASSWORD_FILE",):
        raw = _env(name)
        if raw:
            path = Path(raw)
            if path.is_file():
                return path.read_text(encoding="utf-8").strip(), str(path)
    # 配置文件里指定的文件名优先于历史遗留的 mes_ro_password。
    for rel in (str(cfg.get("password_file") or DEFAULT_DB["password_file"]), ".secrets/mes_ro_password"):
        path = paths.PROJECT_ROOT / rel
        if path.is_file():
            return path.read_text(encoding="utf-8").strip(), rel
    return "", ""


def get_db_config() -> DatabaseConfig:
    raw = _read_json(paths.CONFIG_DIR / "db_config.json")
    # 顶层字段先合并（``profiles`` / ``profile`` 也留在 raw 里，由 apply_db_profile 处理）。
    cfg: dict[str, Any] = {**DEFAULT_DB, **{k: v for k, v in raw.items() if not str(k).startswith("_")}}
    # 标记位在环境变量覆盖之前生效：MES_DB_PROFILE 选块，MES_DB_SERVER 等仍可压块内值。
    profile, profile_source, profile_known = apply_db_profile(cfg, raw)
    overrides = {
        "server": _env("MES_DB_SERVER"),
        "port": _env_int("MES_DB_PORT"),
        "user": _env("MES_DB_USER"),
        "database": _env("MES_DB_NAME"),
        "schema": _env("MES_DB_SCHEMA"),
        "timeout_s": _env_int("MES_SQL_TIMEOUT"),
        "max_rows": _env_int("MES_MAX_ROWS"),
    }
    for key, value in overrides.items():
        if value is not None:
            cfg[key] = value
    password, source = _load_password(cfg)
    return DatabaseConfig(
        server=str(cfg["server"]),
        port=int(cfg["port"]),
        user=str(cfg["user"]),
        database=str(cfg["database"]),
        schema=str(cfg["schema"]),
        timeout_s=int(cfg["timeout_s"]),
        max_rows=int(cfg["max_rows"]),
        encrypt=str(cfg.get("encrypt", "yes")),
        trust_server_certificate=str(cfg.get("trust_server_certificate", "yes")),
        password=password,
        password_source=source,
        profile=profile,
        profile_source=profile_source,
        profile_known=profile_known,
    )


def get_llm_config() -> dict[str, Any]:
    raw = _read_json(paths.CONFIG_DIR / "llm_config.json")
    cfg = {**DEFAULT_LLM, **{k: v for k, v in raw.items() if not k.startswith("_")}}
    overrides: dict[str, Any] = {
        "model": _env("LLM_MODEL"),
        "base_url": _env("LLM_BASE_URL"),
        "temperature": _env("LLM_TEMPERATURE"),
        "max_tokens": _env_int("LLM_MAX_TOKENS"),
        "timeout_s": _env_int("LLM_TIMEOUT_S"),
        "max_retries": _env_int("LLM_MAX_RETRIES"),
        "disable_thinking": _env_bool("LLM_DISABLE_THINKING"),
    }
    for key, value in overrides.items():
        if value is None:
            continue
        if key == "temperature":
            try:
                cfg[key] = float(value)
            except (TypeError, ValueError):
                continue
        else:
            cfg[key] = value
    cfg["api_key"] = _env("LLM_API_KEY") or _env("DEEPSEEK_API_KEY") or str(cfg.get("api_key") or "")
    return cfg


def server_settings() -> dict[str, Any]:
    return {
        "host": _env("MES_HOST") or "0.0.0.0",
        "port": _env_int("MES_PORT") or 8021,
        "log_level": (_env("MES_LOG_LEVEL") or "INFO").upper(),
        "cors_origins": _env("MES_CORS_ORIGINS") or "*",
        "reload": bool(_env_bool("MES_RELOAD") or False),
    }

"""应用配置：全部来自环境变量，启动时集中校验并快速失败。

任何缺失或非法的配置都会在进程启动阶段抛错，而不是等到第一次请求才暴露。
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_FILE = BACKEND_ROOT / ".env"

_INSECURE_SECRETS = {
    "change-me-in-production-please-use-openssl-rand-hex-32",
    "secret",
    "changeme",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "SkillHub"
    environment: str = "development"
    debug: bool = False
    log_level: str = "INFO"

    host: str = "127.0.0.1"
    port: int = 8090

    database_url: str = "sqlite:///./data/skillhub.db"
    db_echo: bool = False

    jwt_secret: str = "change-me-in-production-please-use-openssl-rand-hex-32"
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 14

    cors_origins: str = "http://127.0.0.1:8090,http://localhost:8090"

    skills_root: str = "../../skills"
    skill_scan_on_startup: bool = True

    # 技能生效目录：安装后把 SKILL.md / skill.json 物化到这里，供 Agent 运行时读取。
    # 这里的默认值可被数据库中的运行时配置覆盖（见 ActivationService）。
    activation_root: str = "../../runtime/activation"
    activation_mode: str = "copy"

    rate_limit_login_per_minute: int = 10
    rate_limit_write_per_minute: int = 120

    @field_validator("log_level")
    @classmethod
    def _valid_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        up = v.upper()
        if up not in allowed:
            raise ValueError(f"LOG_LEVEL 必须是 {sorted(allowed)} 之一，当前为 {v!r}")
        return up

    @field_validator("jwt_algorithm")
    @classmethod
    def _valid_alg(cls, v: str) -> str:
        if v not in {"HS256", "HS384", "HS512"}:
            raise ValueError(f"JWT_ALGORITHM 不支持 {v!r}，仅支持 HS256/384/512")
        return v

    @field_validator("access_token_ttl_minutes")
    @classmethod
    def _positive_access_ttl(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("ACCESS_TOKEN_TTL_MINUTES 必须为正整数")
        return v

    @field_validator("activation_mode")
    @classmethod
    def _valid_activation_mode(cls, v: str) -> str:
        allowed = {"copy", "symlink"}
        low = v.strip().lower()
        if low not in allowed:
            raise ValueError(f"ACTIVATION_MODE 必须是 {sorted(allowed)} 之一，当前为 {v!r}")
        return low

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def skills_root_path(self) -> Path:
        p = Path(self.skills_root)
        if not p.is_absolute():
            p = (BACKEND_ROOT / p).resolve()
        return p

    @property
    def activation_root_path(self) -> Path:
        p = Path(self.activation_root)
        if not p.is_absolute():
            p = (BACKEND_ROOT / p).resolve()
        return p

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def sqlalchemy_url(self) -> str:
        """把相对 SQLite 路径锚定到 backend 根目录，避免受工作目录影响。"""
        url = self.database_url
        prefix = "sqlite:///"
        if url.startswith(prefix):
            raw = url[len(prefix) :]
            if raw and raw != ":memory:":
                p = Path(raw)
                if not p.is_absolute():
                    p = (BACKEND_ROOT / raw).resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                return prefix + p.as_posix()
        return url

    def validate_runtime(self) -> list[str]:
        """返回生产环境的致命配置问题列表；开发环境仅告警不阻断。"""
        problems: list[str] = []
        if self.jwt_secret in _INSECURE_SECRETS or len(self.jwt_secret) < 32:
            problems.append(
                "JWT_SECRET 过弱或仍为默认值（要求 >=32 字符，生成：openssl rand -hex 32）"
            )
        if self.is_production and "*" in self.cors_origin_list:
            problems.append("生产环境 CORS_ORIGINS 禁止使用通配符 *")
        if self.is_production and self.debug:
            problems.append("生产环境必须关闭 DEBUG")
        if self.is_production and self.db_echo:
            problems.append("生产环境必须关闭 DB_ECHO（会泄漏 SQL 与数据）")
        if not self.skills_root_path.exists():
            problems.append(f"SKILLS_ROOT 不存在：{self.skills_root_path}")
        return problems


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    problems = settings.validate_runtime()
    if problems:
        if settings.is_production:
            raise RuntimeError(
                "配置校验失败，拒绝启动：\n  - " + "\n  - ".join(problems)
            )
        import logging

        for p in problems:
            logging.getLogger("skillhub.config").warning("配置告警：%s", p)
    return settings


settings = get_settings()

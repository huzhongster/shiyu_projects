"""应用配置：全部来自环境变量，启动时集中校验，缺失即快速失败。"""
from __future__ import annotations

import secrets
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- 应用 ----
    app_name: str = "faurecia-pms-api"
    app_env: str = Field(default="development")
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8000)
    log_level: str = Field(default="INFO")

    # ---- 数据库 ----
    database_url: str = Field(default="sqlite+pysqlite:///./data/faurecia_pms.db")

    # ---- 安全 ----
    secret_key: str = Field(default="")
    access_token_ttl_minutes: int = Field(default=30, ge=1)
    refresh_token_ttl_days: int = Field(default=7, ge=1)
    bcrypt_rounds: int = Field(default=12, ge=4, le=16)

    # ---- CORS ----
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173"
    )
    cors_allow_credentials: bool = Field(default=True)

    # ---- 导入 ----
    source_workbook: str = Field(default="")

    # ---- 告警扫描 ----
    # 内置每日扫描：应用启动后先扫一次，随后每隔 scan_interval_hours 扫一次。
    alert_scan_enabled: bool = Field(default=True)
    alert_scan_interval_hours: int = Field(default=24, ge=1, le=168)
    # 期望的每日执行时刻（0-23 整点，本地时间）；仅当 scan_interval_hours 为 24 时生效。
    alert_scan_hour: int = Field(default=2, ge=0, le=23)
    # 距关键节点日期 <= N 天 仍未完成 → 记为「即将到期」。
    alert_due_soon_days: int = Field(default=3, ge=0, le=90)
    # 超过节点日期 N 天以内仍不视为「已延期」（给到期的当天留出缓冲）。
    alert_overdue_grace_days: int = Field(default=0, ge=0, le=30)

    @field_validator("app_env")
    @classmethod
    def _check_env(cls, v: str) -> str:
        # ``test`` 由测试夹具的临时服务使用（见 tests/harness.TestServer）；它是
        # 各测试脚本「可否写库」的判据，业务上与 development 等价（非生产）。
        allowed = {"development", "staging", "production", "test"}
        if v not in allowed:
            raise ValueError(f"APP_ENV 必须是 {allowed} 之一，实际为 {v!r}")
        return v

    @field_validator("log_level")
    @classmethod
    def _check_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = v.upper()
        if upper not in allowed:
            raise ValueError(f"LOG_LEVEL 必须是 {allowed} 之一，实际为 {v!r}")
        return upper

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        if self.is_production and "*" in origins:
            raise ValueError("生产环境禁止使用通配符 CORS 来源")
        return origins

    def resolved_secret_key(self) -> str:
        """开发环境允许自动生成临时密钥；生产环境必须显式配置。"""
        if self.secret_key:
            if self.is_production and len(self.secret_key) < 32:
                raise ValueError("生产环境 SECRET_KEY 长度必须 >= 32")
            return self.secret_key
        if self.is_production:
            raise ValueError("生产环境必须通过环境变量提供 SECRET_KEY")
        return secrets.token_urlsafe(48)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

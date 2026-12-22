"""请求/响应模型（边界校验层）。

所有入参在此收敛：格式、长度、取值范围都在这里挡住，
服务层收到的永远是已校验的数据。
"""
from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,119}$")


# ── 认证 ────────────────────────────────────────────────────────────────
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    display_name: str = Field(min_length=1, max_length=80)

    @field_validator("password")
    @classmethod
    def _password_strength(cls, v: str) -> str:
        if not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
            raise ValueError("密码需同时包含字母与数字")
        if len(v.encode("utf-8")) > 72:
            raise ValueError("密码过长（bcrypt 上限 72 字节）")
        return v

    @field_validator("display_name")
    @classmethod
    def _trim_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("显示名不能为空")
        return v


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=72)


class RefreshRequest(BaseModel):
    """刷新/登出请求体。

    refresh_token 刻意设为可选：浏览器端令牌走 HttpOnly Cookie，
    前端会发一个空 body，此时不能因为缺字段就 422 掉、导致拿不到 Cookie。
    """
    refresh_token: str | None = Field(default=None, max_length=512)


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    display_name: str
    role: str
    initials: str
    created_at: datetime
    last_login_at: datetime | None = None


class TokenPair(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    refresh_token: str
    refresh_expires_in: int


class AuthResponse(BaseModel):
    user: UserPublic
    tokens: TokenPair


# ── 技能 ────────────────────────────────────────────────────────────────
class SkillPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    display_name: str
    category: str
    category_label: str
    priority: str
    scene: str
    capability: str
    value: str
    acceptance: str
    default_table: str
    metric_count: int
    root_cause_count: int
    data_sources: list[str] = Field(default_factory=list)
    installed: bool = False


class SkillListResponse(BaseModel):
    total: int
    returned: int
    offset: int
    limit: int
    items: list[SkillPublic]


class CategoryStat(BaseModel):
    key: str
    label: str
    total: int
    installed: int


class PriorityStat(BaseModel):
    priority: str
    total: int


class StatsResponse(BaseModel):
    total_skills: int
    total_categories: int
    total_metrics: int
    total_root_causes: int
    installed_by_me: int
    registered_users: int
    categories: list[CategoryStat]
    priorities: list[PriorityStat]


class InstallationPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    skill_id: int
    installed_at: datetime
    skill: SkillPublic


class InstallationListResponse(BaseModel):
    total: int
    items: list[SkillPublic]


class MutationResponse(BaseModel):
    slug: str
    installed: bool
    changed: bool
    installed_total: int
    # 生效结果：安装成功但落盘失败时，这里会带 ok=false 而不影响安装本身
    activation: dict | None = None


class InstallAllResponse(BaseModel):
    installed: int
    skipped: int
    installed_total: int
    activation: dict | None = None


class RemoveAllResponse(BaseModel):
    removed: int
    installed_total: int
    activation: dict | None = None


# ── 生效层 ──────────────────────────────────────────────────────────────
class ActivationSkillEntry(BaseModel):
    slug: str
    display_name: str = ""
    path: str = ""
    source_path: str = ""
    mode: str = ""
    activated_at: str = ""
    files: list[str] = Field(default_factory=list)


class ActivationStatusResponse(BaseModel):
    root: str
    mode: str
    root_source: str
    mode_source: str
    root_exists: bool
    user_dir: str
    active_count: int
    skills: list[ActivationSkillEntry] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ActivationUpdateRequest(BaseModel):
    """root 传空串表示清空运行时覆盖、回落到 .env 默认值。"""

    root: str | None = Field(default=None, max_length=500)
    mode: str | None = Field(default=None, max_length=16)


class ActivationSyncResponse(BaseModel):
    ok: bool = True
    synced: int
    removed: int
    active_count: int
    root: str
    mode: str
    warnings: list[str] = Field(default_factory=list)


# ── 技能详情 ────────────────────────────────────────────────────────────
class MetricSpec(BaseModel):
    col: str
    label: str = ""
    unit: str = ""
    lsl: float | None = None
    usl: float | None = None
    weight: float | None = None
    drift_window: float | None = None
    drift_tol: float | None = None


class RootCauseRule(BaseModel):
    id: str = ""
    title: str = ""
    metric: str = ""
    op: str = ""
    threshold: float | None = None
    evidence: str = ""
    action: str = ""
    confidence: float | None = None


class SkillFileEntry(BaseModel):
    path: str
    size: int = 0
    kind: str = "file"


class SkillDetailResponse(BaseModel):
    slug: str
    display_name: str
    category: str
    category_label: str
    priority: str
    sequence: int = 0
    scene: str = ""
    capability: str = ""
    value: str = ""
    acceptance: str = ""
    default_table: str = ""
    version: str = "1.0.0"
    language: str = "zh-CN"
    entrypoint: str = ""
    installed: bool = False
    data_sources: list[str] = Field(default_factory=list)
    metrics: list[MetricSpec] = Field(default_factory=list)
    root_causes: list[RootCauseRule] = Field(default_factory=list)
    actions: dict[str, list[str]] = Field(default_factory=dict)
    datasource: dict = Field(default_factory=dict)
    files: list[SkillFileEntry] = Field(default_factory=list)
    skill_md: str = ""
    source_path: str = ""


class HealthResponse(BaseModel):
    status: str
    app: str
    environment: str
    version: str


class ReadyResponse(BaseModel):
    status: str
    database: str
    skills_loaded: int

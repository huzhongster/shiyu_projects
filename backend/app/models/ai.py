"""AI 能力模型：大模型接入配置、AI 生产简报快照、待办处置台账。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    JSON,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, RemarkMixin, TimestampMixin


class AiModelConfig(Base, TimestampMixin, RemarkMixin):
    """租户级大模型接入配置。

    * 一个租户只保留**一条**记录（``tenant_id`` 唯一），保存即生效；
    * ``api_key_cipher`` 存的是 ``enc:v1:`` 前缀的密文（见 ``app/core/secrets.py``），
      任何读接口都只回掩码 ``******`` + 尾号 ``api_key_hint``；
    * ``last_test_*`` 记录最近一次连通性测试的结果，供页面展示「上次测试」状态。
    """

    __tablename__ = "ai_model_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="custom")
    base_url: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    api_key_cipher: Mapped[str | None] = mapped_column(Text)
    api_key_hint: Mapped[str | None] = mapped_column(String(16))
    enabled: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.3, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=1024, nullable=False)
    timeout_sec: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    last_test_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    last_test_ok: Mapped[int | None] = mapped_column(SmallInteger)
    last_test_stage: Mapped[str | None] = mapped_column(String(16))
    last_test_message: Mapped[str | None] = mapped_column(String(255))
    last_test_latency_ms: Mapped[int | None] = mapped_column(Integer)


class AiBriefing(Base, TimestampMixin):
    """AI 生产简报快照（一租户一天一条，同一 ``fact_hash`` 复用）。

    为什么要落库而不是只放进程缓存：

    * 管理者早上打开看板、车间大屏轮播、晨会打印，三处必须看到**同一份结论**；
    * LLM 调用很贵，``fact_hash`` 把「事实没变」这件事指纹化，变化才重新生成；
    * 事后要能复盘「当时系统是怎么判断的」，``payload`` 里带完整证据链。

    ``degraded = 1`` 表示大模型不可用或输出校验不过，``payload`` 里是规则模板文案。
    """

    __tablename__ = "ai_briefing"
    __table_args__ = (
        Index("uq_ai_briefing_tenant_date", "tenant_id", "brief_date", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    brief_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    fact_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    payload: Mapped[dict | None] = mapped_column(JSON)
    model: Mapped[str | None] = mapped_column(String(128))
    token_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    token_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    elapsed_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    degraded: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    degrade_reason: Mapped[str | None] = mapped_column(String(255))


class TodoActionLog(Base, TimestampMixin):
    """待办处置台账：谁、什么时候、对哪条待办做了什么。

    待办本身是**实时算出来的**（没有持久行），所以 ``todo_key`` 是唯一标识
    （如 ``overdueWo``），``todo_ref`` 是可选的业务单号/ID（如 ``WO-2026-0001``）。
    这条台账让「已阅 / 已派单」这类软状态不丢失，也让简报能写「今日已处置 N 条」。
    """

    __tablename__ = "todo_action_log"
    __table_args__ = (
        Index("ix_todo_action_log_lookup", "tenant_id", "todo_key", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    todo_key: Mapped[str] = mapped_column(String(64), nullable=False)
    todo_ref: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(16), nullable=False, default="ACK")
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(255))

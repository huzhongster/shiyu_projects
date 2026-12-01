"""语音报工（AI-011~022）与标签打印（WM-036~040）。

``VoiceLog`` 保存原始文本/音频键与解析结果（BR-86：原始转写与解析结果必须留痕），
``report_id`` 为空表示"只解析未落库"。

``LabelTemplate`` / ``LabelPrintJob`` 支撑 TSPL/CPCL 标签：模板存字段布局与尺寸，
打印记录保留最终指令文本，便于重打与审计。
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import JSON, BigInteger, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, SimpleModel, TimestampMixin


class VoiceLog(SimpleModel):
    """语音报工解析与确认留痕。"""

    __tablename__ = "voice_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 原始识别文本（BR-86）
    raw_text: Mapped[str | None] = mapped_column(Text)
    audio_key: Mapped[str | None] = mapped_column(String(255))
    #: 解析出的槽位与候选
    parse_result: Mapped[dict | None] = mapped_column(JSON)
    #: 归一化后的文本（中文数字 → 阿拉伯数字）
    normalized_text: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    #: 是否降级（未配置 ASR / 识别失败）
    degraded: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    #: PARSED / NEED_INFO / CONFIRMED / FAILED / CANCELLED
    status: Mapped[str] = mapped_column(String(16), default="PARSED", index=True)
    round_no: Mapped[int] = mapped_column(Integer, default=1)
    reporter_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    reporter_name: Mapped[str | None] = mapped_column(String(50))
    #: 代报（BR-87）：必须显式指定报工人
    proxy_flag: Mapped[int] = mapped_column(SmallInteger, default=0)
    matched_wo_id: Mapped[int | None] = mapped_column(BigInteger)
    matched_task_id: Mapped[int | None] = mapped_column(BigInteger)
    report_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16), default="WEB")
    #: 语音用途：REPORT（报工）/ ANOMALY（报异常）
    mode: Mapped[str] = mapped_column(String(16), default="REPORT", index=True)
    #: 语义理解层输出（大模型结构化结果 + 降级痕迹）
    intent: Mapped[dict | None] = mapped_column(JSON)
    #: 报异常确认后生成的安灯单 id
    anomaly_call_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: 实际使用的 ASR 提供方（mock / xfyun / 空）
    asr_provider: Mapped[str | None] = mapped_column(String(32))
    #: 转写耗时（毫秒），用于 ASR 通道健康度统计
    transcribe_ms: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)


class LabelTemplate(AuditModel):
    """标签模板（WM-036）：尺寸 + 字段布局 + 打印协议。"""

    __tablename__ = "label_template"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    #: PRODUCT / BATCH / WO / LOCATION / SERIAL
    scene: Mapped[str] = mapped_column(String(16), default="PRODUCT", index=True)
    width_mm: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("60"))
    height_mm: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("40"))
    gap_mm: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal("2"))
    #: TSPL / CPCL / ZPL
    protocol: Mapped[str] = mapped_column(String(8), default="TSPL", index=True)
    #: 字段布局：``[{"type":"text","x":8,"y":8,"text":"{productName}","fontSize":2},
    #:             {"type":"barcode","x":8,"y":60,"codeType":"128","text":"{code}"}]``
    items: Mapped[list | None] = mapped_column(JSON)
    #: 变量清单（供前端提示可用占位符）
    variables: Mapped[list | None] = mapped_column(JSON)
    #: 条码格式（WM-038）：CODE128 / QR / DATAMATRIX / EAN13
    barcode_type: Mapped[str] = mapped_column(String(16), default="CODE128")
    #: 条码内容：CODE 或 CODE_BATCH
    barcode_mode: Mapped[str] = mapped_column(String(16), default="CODE")
    is_default: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    note: Mapped[str | None] = mapped_column(Text)


class LabelPrintJob(Base, TimestampMixin):
    """标签打印记录（WM-037）：保留最终指令，支持重打。"""

    __tablename__ = "label_print_job"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    job_no: Mapped[str | None] = mapped_column(String(64), index=True)
    template_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    template_code: Mapped[str | None] = mapped_column(String(64))
    scene: Mapped[str | None] = mapped_column(String(16), index=True)
    protocol: Mapped[str] = mapped_column(String(8), default="TSPL")
    #: 渲染数据（变量 → 值）
    payload: Mapped[dict | None] = mapped_column(JSON)
    #: 最终指令文本（TSPL/CPCL），便于重打与排错
    content: Mapped[str | None] = mapped_column(Text)
    copies: Mapped[int] = mapped_column(Integer, default=1)
    #: 目标打印机（蓝牙名 / 网络地址 / 浏览器）
    printer_name: Mapped[str | None] = mapped_column(String(128))
    #: PENDING / SENT / FAILED / REPRINTED
    status: Mapped[str] = mapped_column(String(16), default="SENT", index=True)
    biz_type: Mapped[str | None] = mapped_column(String(32), index=True)
    biz_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_id: Mapped[int | None] = mapped_column(BigInteger)
    operator_name: Mapped[str | None] = mapped_column(String(50))
    reprint_of_id: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(String(500))


class VoiceConfig(Base, TimestampMixin):
    """语音报工配置（AI-011/020）：单租户单行，保存 ASR 通道与防误报策略。"""

    __tablename__ = "voice_config"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False, unique=True)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    #: ASR 提供方：空字符串表示未配置（自动降级为文本/扫码录入）
    asr_provider: Mapped[str | None] = mapped_column(String(32), default="")
    asr_endpoint: Mapped[str | None] = mapped_column(String(255))
    #: 是否必须人工确认后才落库（AI-022 防误报）
    confirm_required: Mapped[int] = mapped_column(SmallInteger, default=1)
    max_rounds: Mapped[int] = mapped_column(Integer, default=2)
    degrade_after_failures: Mapped[int] = mapped_column(Integer, default=2)
    #: 数量超过剩余数量的倍数上限，超过则要求确认
    over_qty_ratio: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("1.50"))
    #: 口语同义词（工序别名 → 标准工序名）
    aliases: Mapped[dict | None] = mapped_column(JSON)
    #: 每日转写配额（0 = 不限；超限后降级为文本录入）
    asr_daily_quota: Mapped[int] = mapped_column(Integer, default=0)
    #: 单次转写超时（毫秒）
    asr_timeout_ms: Mapped[int] = mapped_column(Integer, default=8000)
    #: 是否启用「报异常」语音模式
    anomaly_enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    #: 是否启用大模型语义理解层（关闭则只用本地正则抽取）
    llm_intent_enabled: Mapped[int] = mapped_column(SmallInteger, default=1)
    #: 是否留痕音频。**默认关闭**（隐私优先）
    keep_audio: Mapped[int] = mapped_column(SmallInteger, default=0)
    note: Mapped[str | None] = mapped_column(Text)


__all__ = ["VoiceLog", "LabelTemplate", "LabelPrintJob", "VoiceConfig"]

"""报表看板域模型（RS 模块）。

覆盖 PRD-09 / PRD-10 的四类实体：

- :class:`ReportDef`           自定义报表定义（数据源 + 维度 + 指标 + 筛选 + 图表）
- :class:`ReportSubscription`  报表订阅（定时推送）
- :class:`Dashboard`           看板 / 数据大屏（画布 + 主题 + 发布态）
- :class:`DashboardWidget`     看板组件（九宫格坐标 + 样式 + 交互）
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import BigInteger, DateTime, Integer, JSON, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, SimpleModel, now


class ReportDef(AuditModel):
    """自定义报表定义（``report_def``）。

    ``code`` 在租户内唯一；内置报表 ``is_builtin=1`` 不允许删除，仅可改显示属性。
    """

    __tablename__ = "report_def"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    group: Mapped[str | None] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(String(255))

    #: 数据源编码，见 ``report_def_service.DATA_SOURCES``
    data_source: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 维度列表 ``[{field,label,type}]``，1~3 个，第一项必须是时间维度
    dims: Mapped[list | None] = mapped_column(JSON)
    #: 指标列表 ``[{field,label,agg,format}]``，0~9 个
    metrics: Mapped[list | None] = mapped_column(JSON)
    #: 筛选条件 ``[{field,op,value,label}]``，0~10 个
    filters: Mapped[list | None] = mapped_column(JSON)
    #: 图表配置 ``{type,xAxis,yAxis,series,legend,stack}``
    chart: Mapped[dict | None] = mapped_column(JSON)
    #: 排序 ``[{field,direction}]``
    sort: Mapped[list | None] = mapped_column(JSON)
    #: 可见角色 ``["R1","R2"]``；空表示全部
    permissions: Mapped[list | None] = mapped_column(JSON)

    #: 定时推送（08:00 开关）
    push_enabled: Mapped[int] = mapped_column(SmallInteger, default=0)
    push_cron: Mapped[str | None] = mapped_column(String(64))

    #: 配额消耗的套餐编码（超出配额禁止保存）
    quota_plan: Mapped[str | None] = mapped_column(String(32))
    #: DRAFT / PUBLISHED / DISABLED
    status: Mapped[str] = mapped_column(String(16), default="PUBLISHED", index=True)
    is_builtin: Mapped[int] = mapped_column(SmallInteger, default=0)
    is_shared: Mapped[int] = mapped_column(SmallInteger, default=0)
    #: 最近一次预览/查询时间
    last_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    view_count: Mapped[int] = mapped_column(Integer, default=0)


class ReportSubscription(Base):
    """报表订阅（``report_subscription``）：定时把报表快照推送到渠道。"""

    __tablename__ = "report_subscription"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)

    report_code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    report_def_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 标准 5 段 cron（分 时 日 月 周）
    cron: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``["IN_APP","EMAIL","WECOM"]``
    channels: Mapped[list | None] = mapped_column(JSON)
    #: 接收人用户 ID 列表；空表示订阅人自己
    recipients: Mapped[list | None] = mapped_column(JSON)
    #: 查询参数（日期区间相对表达式 + 筛选）
    params: Mapped[dict | None] = mapped_column(JSON)
    with_chart: Mapped[int] = mapped_column(SmallInteger, default=1)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1, index=True)

    last_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(String(255))
    run_count: Mapped[int] = mapped_column(Integer, default=0)

    created_by: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False, default=now, onupdate=now)
    is_deleted: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)


class Dashboard(AuditModel):
    """看板 / 数据大屏（``dashboard``）。

    ``layout`` 保存画布级信息 ``{grid:{cols,rows,gutter,margin},background,logo}``；
    组件明细见 :class:`DashboardWidget`。
    """

    __tablename__ = "dashboard"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: SCREEN（大屏 1920×1080）/ BOARD（车间看板 1440）
    kind: Mapped[str] = mapped_column(String(16), default="SCREEN")
    #: 设计态画布尺寸
    canvas_w: Mapped[int] = mapped_column(Integer, default=1920)
    canvas_h: Mapped[int] = mapped_column(Integer, default=1080)
    #: 栅格 ``{cols:24,rows:12,size:8,margin:32,gutter:16}``
    grid: Mapped[dict | None] = mapped_column(JSON)
    #: 主题 ``{mode:"dark",primary:"#00C07E",...}``
    theme: Mapped[str] = mapped_column(String(16), default="dark")
    theme_tokens: Mapped[dict | None] = mapped_column(JSON)
    layout: Mapped[dict | None] = mapped_column(JSON)
    #: 自动刷新间隔（秒）
    refresh_interval: Mapped[int] = mapped_column(Integer, default=30)
    #: 轮播（多页）间隔（秒）
    carousel_interval: Mapped[int] = mapped_column(Integer, default=15)

    #: DRAFT / PUBLISHED / OFFLINE
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", index=True)
    is_builtin: Mapped[int] = mapped_column(SmallInteger, default=0)
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    published_by: Mapped[int | None] = mapped_column(BigInteger)
    version_no: Mapped[int] = mapped_column(Integer, default=1)


class DashboardWidget(SimpleModel):
    """看板组件（``dashboard_widget``），坐标单位为设计态像素。"""

    __tablename__ = "dashboard_widget"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dashboard_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)

    #: KPI / LINE / BAR / PIE / TABLE / RANK / GAUGE / TEXT / IMAGE
    widget_type: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str | None] = mapped_column(String(64))
    #: 数据源：报表编码 + 查询参数
    data_source: Mapped[dict | None] = mapped_column(JSON)
    #: 样式 ``{color,fontSize,showTitle,showLegend,...}``
    style: Mapped[dict | None] = mapped_column(JSON)
    #: 交互 ``{drillReport,link,sort}``
    interaction: Mapped[dict | None] = mapped_column(JSON)

    x: Mapped[int] = mapped_column(Integer, default=0)
    y: Mapped[int] = mapped_column(Integer, default=0)
    w: Mapped[int] = mapped_column(Integer, default=480)
    h: Mapped[int] = mapped_column(Integer, default=270)
    z: Mapped[int] = mapped_column(Integer, default=0)
    locked: Mapped[int] = mapped_column(SmallInteger, default=0)
    visible: Mapped[int] = mapped_column(SmallInteger, default=1)
    sort_no: Mapped[int] = mapped_column(Integer, default=0)


__all__ = [
    "Dashboard",
    "DashboardWidget",
    "ReportDef",
    "ReportSubscription",
]

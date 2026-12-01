"""租户开箱规格（纯数据，无副作用）。

这些常量原本住在 :mod:`app.cli`，只有"脚本能开户"这一条路径。
自助开户（``POST /tenants/register``）落地后，CLI 与接口必须用**同一份**规格，
否则「命令行造的租户」和「注册页造的租户」权限/功能开关会悄悄分叉。

因此把它们抽到服务层：CLI 与 :mod:`app.services.onboarding_service` 都从这里取。
本模块**不导入**任何 service / api，避免循环依赖。
"""

from __future__ import annotations

#: 默认租户档案（``--tenant-code`` 覆盖编码时，名称未指定则退化为「<编码>工厂」）
TENANT_PROFILE: dict[str, dict[str, str]] = {
    "F001": {"name": "演示工厂", "industry": "金属加工",
             "contact_name": "张厂长", "contact_phone": "13800000000"},
}

#: 内置角色：code -> (名称, 是否管理员)
ROLE_SPECS: list[tuple[str, str, bool]] = [
    ("R1", "厂长/管理员", True),
    ("R2", "生产主管", False),
    ("R3", "车间工人", False),
    ("R4", "仓库管理员", False),
    ("R5", "质检员", False),
    ("R6", "财务", False),
]

#: 非管理员角色的权限集合（模块 -> 动作）。管理员由 ``PERMISSION_CATALOG`` 全量授予。
ROLE_PERMISSIONS: dict[str, dict[str, str]] = {
    "R2": {
        "work_order": "view,create,update,start,finish,cancel,dispatch,print,export",
        "task": "view,dispatch,reassign,skip",
        "work_report": "view,create,update,approve,reverse,export",
        "wage": "view,mine,summary",
        "stock": "view,pick,expiry,aging",
        "quality": "view,create,handle,rework",
        "device": "view,report",
        "master": "view",
        "report": "view,config,subscribe,board_config",
        "cost": "view,collect",
        "mrp": "view,run,convert",
        "sales": "view,quote",
        # ECN（RD-017~023）：计划/工艺岗既是发起人，也是审批链上的工艺/生产节点
        "ecn": (
            "view,create,update,delete,submit,approve,reject,execute,verify,close,impact,export"
        ),
        # 图纸（RD-001~009）：生产主管负责受控审批与下发
        "drawing": "view,create,update,upload,approve,download,print,link,obsolete,export",
        # 排产（MF-011~016）与安灯（MF-055~059）是本岗主战场
        "schedule": "view,update,plan,calendar,ai,insert",
        "andon": "view,create,handle,close,config,export",
        "after_sales": "view,handle",
        "voice": "view,report",
        # Agent 市场：主管是风险的承接人，既要看预警也要发起派工并确认
        "agent": "view,run,patrol,dispatch",
        # AI：主管既看简报也问数
        "ai": "ask,briefing",
    },
    "R3": {
        "task": "view,claim",
        "work_report": "view,create",
        "wage": "mine",
        "master": "view",
        "report": "view",
        # 车间工人：看图（受水印约束）、看排产甘特、报安灯、语音报工
        "drawing": "view,download",
        "schedule": "view",
        "andon": "view,create",
        "voice": "view,report",
    },
    "R4": {
        "stock": "view,create,confirm,void,stocktake,transfer,adjust,pick,expiry,lock,aging",
        "purchase": "view,create,update,audit,receive,return",
        "sales": "view,ship,return",
        "master": "view",
        "report": "view",
        "mrp": "view,run,convert",
        "finance": "view",
        "drawing": "view,download",
        "after_sales": "view",
        "andon": "view",
    },
    "R5": {
        "quality": "view,create,update,handle,void,rework,inspect,trace,sop,sample,concession",
        "device": "view,maintain,report",
        "work_report": "view,approve",
        "stock": "view,expiry",
        "master": "view",
        "report": "view",
        "sales": "view,quote",
        # 质检是客诉责任判定与改进验证的主力
        "after_sales": "view,handle,close",
        "andon": "view,handle",
        "drawing": "view,download",
    },
    "R6": {
        "wage": "view,summary,recalc,lock,adjust,approve",
        "report": "view,export,config",
        "master": "view",
        "finance": "view,create,update,delete,settle,confirm,approve,bad-debt,export",
        "cost": "view,collect,allocate,snapshot,export",
        "mrp": "view",
        "sales": "view,quote,quote-convert,quote-adjust",
        "ecn": "view",
        # 财务：售后赔偿/运费审批与客诉成本可见
        "after_sales": "view,approve",
        "drawing": "view",
    },
}

#: 初始部门树（编码，名称，父编码）。按顺序插入，父先于子。
DEPT_SPECS: list[tuple[str, str, str | None]] = [
    ("D01", "工厂", None),
    ("D0101", "生产部", "D01"),
    ("D0102", "仓储部", "D01"),
    ("D0103", "质检部", "D01"),
]

#: 默认班组（编码，名称，所属部门编码）
TEAM_SPECS: list[tuple[str, str, str]] = [("T01", "一号班组", "D0101")]

#: 功能开关（编码，默认开，配额，已用量）
FEATURE_SPECS: list[tuple[str, int, int | None, int]] = [
    ("USER_ACCOUNT", 1, 50, 6),
    ("SMS", 1, 1000, 320),
    ("PRODUCTION", 1, None, 0),
    ("MASTER_DATA", 1, None, 0),
    ("STOCK", 1, None, 0),
    ("PURCHASE", 0, None, 0),
    ("SALES", 0, None, 0),
    ("QUALITY", 1, None, 0),
    ("REPORT", 1, None, 0),
    ("CFG", 1, None, 0),
    ("MOBILE", 1, None, 0),
    ("PDA", 0, None, 0),
    ("SCREEN", 0, None, 0),
    ("OPEN_API", 0, None, 0),
    # 阶段 B：细分能力默认全开，客户级再单独关闭
    ("MULTI_UNIT", 1, None, 0),
    ("BATCH", 1, None, 0),
    ("EXPIRY", 1, None, 0),
    ("SERIAL", 1, None, 0),
    ("REWORK", 1, None, 0),
    ("PARALLEL_ROUTE", 1, None, 0),
    ("PAY_DSL", 1, None, 0),
    ("FORMULA_BOM", 0, None, 0),
    ("IMPORT_TEMPLATE", 1, None, 0),
    ("CONFIG_PACK", 1, None, 0),
    ("TERM_ALIAS", 1, None, 0),
    # AI 原生能力：简报 / 图表标注 / 待办建议，默认开启（无大模型时自动降级为规则文案）
    ("AI_ASSIST", 1, None, 0),
]

#: 通知场景（事件编码 → 名称 → 开启的通道）
NOTIFY_SPECS: list[tuple[str, str, tuple[str, ...]]] = [
    ("work_order.dispatched", "工单下达", ("INBOX", "WECHAT")),
    ("work_order.delayed", "工单延期预警", ("INBOX", "WECHAT", "SMS")),
    ("task.dispatched", "任务派工", ("INBOX", "WECHAT")),
    ("work_report.rejected", "报工被驳回", ("INBOX", "WECHAT")),
    ("work_report.approved", "报工审核通过", ("INBOX",)),
    ("stock.below_safety", "库存低于安全库存", ("INBOX", "SMS")),
    ("quality.defect_created", "新增不良记录", ("INBOX", "WECHAT")),
    ("purchase.arrived", "采购到货", ("INBOX",)),
    ("wage.period_locked", "工资周期锁定", ("INBOX",)),
    # 安灯上报：班组长要第一时间知道产线停了
    ("andon.created", "安灯异常上报", ("INBOX", "WECHAT")),
]

#: 试用套餐代号。``subscription.plan_code`` 是自由字符串，不校验、不关联 ``saas_plan``，
#: 所以试点期不需要建套餐行，也不会卷入计费链路。
TRIAL_PLAN_CODE = "TRIAL"

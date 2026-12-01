"""统一错误码与异常。

错误码规范见 ``docs/00_架构与工程规范.md`` §六 与 ``docs/02_接口总览与规范.md`` §二：
6 位数字，前三位与 HTTP 状态码一致。
"""

from __future__ import annotations

from enum import IntEnum
from typing import Any


class ErrorCode(IntEnum):
    OK = 0

    # ---- 400xx 客户端参数 / 业务校验 ----
    VALIDATION = 40001            # 参数校验失败
    MISSING_PARAM = 40002         # 缺少必填参数
    SORT_FIELD_INVALID = 40003    # 排序/筛选字段不在白名单
    PAGE_INVALID = 40004          # 分页参数非法
    DATE_RANGE = 40005            # 日期区间非法
    QTY_PRECISION = 40006         # 数量精度超限
    ENUM_INVALID = 40007          # 枚举值非法
    JSON_INVALID = 40008          # JSON 解析失败
    FILE_INVALID = 40009          # 文件类型/大小不允许
    TEMPLATE_MISMATCH = 40010     # 模板列不匹配
    EXPRESSION_INVALID = 40011    # 表达式语法错误
    TOO_MANY_ROWS = 40012         # 数据量超限，请改用导出
    INVALID_STATE = 40013         # 状态流转不允许
    RULE_VIOLATION = 40014        # 业务规则校验失败
    REFERENCED = 40015            # 引用存在，不能删除
    CODE_DUPLICATED = 40016       # 编号已存在
    FIELD_NOT_EDITABLE = 40017    # 字段不可编辑（字段级权限）
    QTY_RULE = 40018              # 数量校验不通过
    DEFECT_SUM_MISMATCH = 40019   # 不良数量与不良项合计不一致
    PRICE_MISSING = 40020         # 未匹配到计价规则（告警）

    # ---- 401xx 认证 ----
    UNAUTHENTICATED = 40101
    TOKEN_EXPIRED = 40102
    TOKEN_INVALID = 40103
    LOGIN_FAILED = 40104
    ACCOUNT_LOCKED = 40105
    ACCOUNT_DISABLED = 40106
    SINGLE_SESSION = 40107
    SESSION_REVOKED = 40108
    SCREEN_TOKEN_INVALID = 40109
    NEED_VERIFY = 40110

    # ---- 402xx 账号有效期 / 在线续费（HTTP 402 Payment Required）----
    ACCOUNT_EXPIRED = 40201       # 账号已到期，需充值续费
    ORDER_NOT_PAYABLE = 40202     # 订单当前状态不可支付
    PAY_CHANNEL_UNSUPPORTED = 40203
    PAY_CALLBACK_INVALID = 40204
    PLAN_UNAVAILABLE = 40205      # 套餐不存在或已下架

    # ---- 403xx 权限 ----
    FORBIDDEN_MODULE = 40301
    FORBIDDEN_PERMISSION = 40302
    FORBIDDEN_DATA_SCOPE = 40303
    FORBIDDEN_FIELD = 40304
    IP_BLOCKED = 40305
    NOT_SUBSCRIBED = 40306
    FEATURE_DISABLED = 40307
    QUOTA_EXCEEDED = 40308

    # ---- 404xx ----
    NOT_FOUND = 40401
    ROUTE_NOT_FOUND = 40402
    JOB_NOT_FOUND = 40403

    # ---- 409xx 冲突 ----
    CONFLICT_DUPLICATED = 40901
    CONFLICT_VERSION = 40902
    IDEMPOTENT_IN_PROGRESS = 40903
    STOCK_NOT_ENOUGH = 40904
    REPORT_QTY_EXCEEDED = 40905
    REPORT_APPROVED_LOCKED = 40906
    REPORT_ALREADY_REVERSED = 40907
    PERIOD_LOCKED = 40908
    DOC_CONFIRMED = 40909
    STATE_CHANGED = 40910
    BATCH_DUPLICATED = 40911

    # ---- 429xx 限流 ----
    RATE_LIMITED = 42901
    RATE_LIMITED_TENANT = 42902
    RATE_LIMITED_LOGIN = 42903
    RATE_LIMITED_EXPORT = 42904
    RATE_LIMITED_IMPORT = 42905

    # ---- 5xx ----
    INTERNAL = 50001
    DB_ERROR = 50002
    EXTERNAL_ERROR = 50003
    STORAGE_ERROR = 50004
    MAINTENANCE = 50301


DEFAULT_MESSAGES: dict[int, str] = {
    ErrorCode.VALIDATION: "参数校验失败",
    ErrorCode.MISSING_PARAM: "缺少必填参数",
    ErrorCode.SORT_FIELD_INVALID: "排序或筛选字段不被支持",
    ErrorCode.PAGE_INVALID: "分页参数不合法",
    ErrorCode.DATE_RANGE: "日期区间不合法",
    ErrorCode.QTY_PRECISION: "数量精度超出允许范围",
    ErrorCode.ENUM_INVALID: "枚举值不合法",
    ErrorCode.JSON_INVALID: "请求内容不是合法 JSON",
    ErrorCode.FILE_INVALID: "文件类型或大小不允许",
    ErrorCode.TEMPLATE_MISMATCH: "导入模板列不匹配",
    ErrorCode.EXPRESSION_INVALID: "表达式语法错误",
    ErrorCode.TOO_MANY_ROWS: "数据量超限，请改用导出",
    ErrorCode.INVALID_STATE: "当前状态不允许该操作",
    ErrorCode.RULE_VIOLATION: "校验规则未通过",
    ErrorCode.REFERENCED: "该数据已被引用，无法删除",
    ErrorCode.CODE_DUPLICATED: "编码已存在",
    ErrorCode.FIELD_NOT_EDITABLE: "字段不可编辑",
    ErrorCode.QTY_RULE: "数量校验不通过",
    ErrorCode.DEFECT_SUM_MISMATCH: "不良数量与不良项合计不一致",
    ErrorCode.PRICE_MISSING: "未匹配到计价规则",
    ErrorCode.UNAUTHENTICATED: "未登录或登录已失效",
    ErrorCode.TOKEN_EXPIRED: "登录已过期，请重新登录",
    ErrorCode.TOKEN_INVALID: "登录凭证无效",
    ErrorCode.LOGIN_FAILED: "账号或密码错误",
    ErrorCode.ACCOUNT_LOCKED: "账号已锁定，请 15 分钟后再试",
    ErrorCode.ACCOUNT_DISABLED: "账号已停用",
    ErrorCode.SINGLE_SESSION: "账号已在其他设备登录",
    ErrorCode.SESSION_REVOKED: "会话已被吊销",
    ErrorCode.SCREEN_TOKEN_INVALID: "大屏令牌无效或已过期",
    ErrorCode.NEED_VERIFY: "需二次验证",
    ErrorCode.ACCOUNT_EXPIRED: "账号已到期，请充值续费后继续使用",
    ErrorCode.ORDER_NOT_PAYABLE: "订单当前状态不可支付",
    ErrorCode.PAY_CHANNEL_UNSUPPORTED: "支付渠道不可用",
    ErrorCode.PAY_CALLBACK_INVALID: "支付回调校验失败",
    ErrorCode.PLAN_UNAVAILABLE: "套餐不存在或已下架",
    ErrorCode.FORBIDDEN_MODULE: "无该模块权限",
    ErrorCode.FORBIDDEN_PERMISSION: "无权限执行该操作",
    ErrorCode.FORBIDDEN_DATA_SCOPE: "无权访问该数据",
    ErrorCode.FORBIDDEN_FIELD: "字段不可见或不可编辑",
    ErrorCode.IP_BLOCKED: "当前网络不允许访问",
    ErrorCode.NOT_SUBSCRIBED: "模块未订阅",
    ErrorCode.FEATURE_DISABLED: "该功能未开通",
    ErrorCode.QUOTA_EXCEEDED: "配置额度已用尽",
    ErrorCode.NOT_FOUND: "该记录不存在或已被删除",
    ErrorCode.ROUTE_NOT_FOUND: "接口不存在",
    ErrorCode.JOB_NOT_FOUND: "任务不存在",
    ErrorCode.CONFLICT_DUPLICATED: "数据冲突，请刷新后重试",
    ErrorCode.CONFLICT_VERSION: "数据已被他人修改，请刷新后重试",
    ErrorCode.IDEMPOTENT_IN_PROGRESS: "相同请求正在处理中，请稍后",
    ErrorCode.STOCK_NOT_ENOUGH: "可用库存不足",
    ErrorCode.REPORT_QTY_EXCEEDED: "报工数量超出剩余可报量",
    ErrorCode.REPORT_APPROVED_LOCKED: "报工已审批，不可修改",
    ErrorCode.REPORT_ALREADY_REVERSED: "报工已冲销，不可重复冲销",
    ErrorCode.PERIOD_LOCKED: "该工资期间已锁定",
    ErrorCode.DOC_CONFIRMED: "单据已确认，不可编辑",
    ErrorCode.STATE_CHANGED: "状态已变更，请刷新",
    ErrorCode.BATCH_DUPLICATED: "批次或序列号重复",
    ErrorCode.RATE_LIMITED: "操作过于频繁，请稍后再试",
    ErrorCode.RATE_LIMITED_TENANT: "操作过于频繁，请稍后再试",
    ErrorCode.RATE_LIMITED_LOGIN: "登录尝试过于频繁，请稍后再试",
    ErrorCode.RATE_LIMITED_EXPORT: "导出过于频繁，请稍后再试",
    ErrorCode.RATE_LIMITED_IMPORT: "导入过于频繁，请稍后再试",
    ErrorCode.INTERNAL: "服务暂时不可用，请稍后重试",
    ErrorCode.DB_ERROR: "数据操作失败",
    ErrorCode.EXTERNAL_ERROR: "外部服务调用失败",
    ErrorCode.STORAGE_ERROR: "文件存储不可用",
    ErrorCode.MAINTENANCE: "服务维护中",
}


#: 已声明但**故意**还没有触发点的错误码，值为「为什么现在不抛」。
#:
#: 这张表不是「允许不实现」的许可，而是把功能缺口显式登记在案：
#: ``tools/cov_report.py`` 生成的 error-codes.md 会为每个码判定
#: 「是否有真实 raise / 是否有测试断言过」，凡是既没有触发点、
#: 又没在这里写理由的码，视为功能缺口，构建直接失败。
#:
#: 从这张表里删掉某个码之前，请先给它补上真实校验 + 测试，不要只改注释。
RESERVED_UNIMPLEMENTED: dict[str, str] = {
    "QTY_PRECISION": "数量按 float 存储与校验，未做小数位数校验",
    "JSON_INVALID": "请求体解析失败统一由 RequestValidationError 转成 40001",
    "TEMPLATE_MISMATCH": "导入按表头中文标签映射列，未知列直接忽略而非报错",
    "PRICE_MISSING": "报价/下单不强制价格，允许先建单后定价",
    "SINGLE_SESSION": "未实现单点登录，登录只失效旧 token 而不报错",
    "NEED_VERIFY": "未实现敏感操作二次验证",
    "FORBIDDEN_MODULE": "模块级订阅校验未接入，只在功能点/套餐层面判定",
    "NOT_SUBSCRIBED": "同上：未订阅时走 FEATURE_DISABLED(40302)",
    "QUOTA_EXCEEDED": "额度（如 ASR 日配额）只做统计上报，不做拦截",
    "ROUTE_NOT_FOUND": "未知路由由 Starlette 404 兜底，经异常处理器回 40401",
    "JOB_NOT_FOUND": "后台任务查询接口尚未实现",
    "STATE_CHANGED": "并发编辑统一用 CONFLICT_VERSION(40901) 表达",
    "RATE_LIMITED_TENANT": "限流只做到用户/IP 维度，未做租户总量维度",
    "STORAGE_ERROR": "文件目前落本地磁盘，未接入对象存储，无远端写失败分支",
    "MAINTENANCE": "未实现系统维护开关（停机维护页面）",
}


class AppError(Exception):
    """业务异常：由全局异常处理器转换为统一信封。"""

    def __init__(
        self,
        code: ErrorCode | int,
        message: str | None = None,
        *,
        http_status: int | None = None,
        detail: Any | None = None,
        errors: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.code = ErrorCode(int(code))
        self.message = message or DEFAULT_MESSAGES.get(int(code), "操作失败")
        self.http_status = http_status or (0 if int(code) == 0 else int(code) // 100)
        self.detail = detail
        self.errors = errors
        #: 需要随响应下发的头（如限流的 ``Retry-After``）
        self.headers = headers or None
        super().__init__(self.message)

    def __str__(self) -> str:  # pragma: no cover - 调试用
        return f"[{int(self.code)}] {self.message}"


# --- 常用快捷构造，减少 service 层样板 ---
def not_found(message: str | None = None) -> AppError:
    return AppError(ErrorCode.NOT_FOUND, message)


def invalid_state(message: str | None = None, **detail: Any) -> AppError:
    return AppError(ErrorCode.INVALID_STATE, message, detail=detail or None)


def rule_violation(message: str, **detail: Any) -> AppError:
    return AppError(ErrorCode.RULE_VIOLATION, message, detail=detail or None)


def conflict_version(current: int | None = None, your: int | None = None) -> AppError:
    detail = {}
    if current is not None:
        detail["currentVersion"] = current
    if your is not None:
        detail["yourVersion"] = your
    return AppError(ErrorCode.CONFLICT_VERSION, detail=detail or None)

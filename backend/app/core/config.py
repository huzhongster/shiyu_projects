"""应用配置（pydantic-settings）。

约定：所有环境变量以 ``APP_`` 前缀注入，见 ``.env.example``。
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="APP_", extra="ignore", case_sensitive=False
    )

    # 应用
    app_name: str = "草莓工业AI小工单"
    env: str = "dev"
    debug: bool = True
    api_prefix: str = "/api/v1"

    # 数据库
    database_url: str = "sqlite+aiosqlite:///./dev.db"
    db_echo: bool = False
    db_pool_size: int = 10
    db_pool_recycle: int = 1800

    # Redis（缺省为空时自动降级为进程内实现，便于本地开发与测试）
    redis_url: str = ""

    # 安全
    jwt_secret: str = "dev-secret-change-me"
    #: 敏感配置（大模型 API Key 等）的加密根密钥；留空则回落 jwt_secret
    secret_key: str = ""
    jwt_algorithm: str = "HS256"
    access_token_ttl_seconds: int = 7200
    refresh_token_ttl_seconds: int = 604800
    bcrypt_rounds: int = 12
    login_fail_limit: int = 5
    login_lock_minutes: int = 15

    # 业务默认值
    default_timezone: str = "Asia/Shanghai"
    page_size_default: int = 20
    page_size_max: int = 200
    deep_paging_limit: int = 100_000
    edit_window_days: int = 7
    report_approve_required: bool = True
    over_report_policy: str = "WARN"  # BLOCK / WARN / ALLOW
    allow_negative_stock: bool = False

    # ---- 报价链（SM-005~014）----
    #: 报价默认有效期天数（NaN/0 表示不设默认，由业务手填）
    quote_valid_days: int = 30
    #: 低于最低毛利率时是否阻断提交：False 只告警（BR-39）
    quote_margin_block: bool = False
    #: 成本测算中人工工时的默认小时费率（元/小时），无 PriceConfig 时回退
    labor_rate_per_hour: float = 60.0
    #: 成本测算中制造费用分摊率（占料工费的比例）
    quote_overhead_rate: float = 0.08
    #: 打包/包装成本占料工费的比例（无明细时使用）
    quote_pack_rate: float = 0.02
    #: BOM 展开最大层数（防止环形 BOM 死循环）
    quote_bom_depth: int = 5

    # ---- 智能选批与效期（WM-019 / WM-022）----
    #: 智能选批默认策略：AUTO / FEFO / FIFO（AUTO 按产品 pick_policy 决定）
    stock_default_pick_policy: str = "AUTO"
    #: 效期分级的第二档/第一档阈值（天）：<=d7 为紧急档，<=d15 为警告档
    expiry_level_d7: int = 7
    expiry_level_d15: int = 15
    #: 是否自动锁定已过期批次的出库（WM-022）
    expiry_auto_lock: bool = True

    # ---- 呆滞与账龄（WM-031 / WM-034）----
    #: 呆滞判定：连续多少天无出库
    slow_moving_days: int = 90
    #: 呆滞判定：期末结存低于此数量视为无实质库存
    slow_moving_min_qty: float = 0.0
    #: 库存账龄分档（天），逗号分隔
    inv_aging_buckets: str = "0,30,60,90,180"

    # ---- 质检卡点（QM-003 / QM-008 / QM-010 / QM-011）----
    #: 卡点总开关：关闭时所有 require_* 标记失效（默认关闭，避免老数据被拦）
    qc_gate_enabled: bool = False
    #: 强制放行必须填写原因
    qc_gate_override_reason_required: bool = True
    #: 首检默认抽样数（工序首件检验）
    qc_first_sample_size: int = 3
    #: 让步接收是否需要客户确认（内部质量问题可跳过）
    concession_require_customer: bool = True

    # ---- 工程变更（RD-017~023）----
    #: 审批链节点顺序，逗号分隔：PROCESS,PRODUCTION,BOSS
    ecn_approval_chain: str = "PROCESS,PRODUCTION,BOSS"
    #: 执行后核对天数（RD-022）
    ecn_verify_days: int = 7
    #: 高风险变更是否强制 BOSS 节点
    ecn_high_risk_require_boss: bool = True

    # ---- 图纸管理（RD-001~009）----
    #: 单文件上限（MB），图纸/STEP 大文件放宽到 100
    drawing_max_mb: int = 100
    #: 查看时是否叠加用户水印（RD-004）
    drawing_watermark_enabled: bool = True
    #: 新建图纸默认是否允许下载（False = 只能在线查看）
    drawing_allow_download_default: bool = False
    #: 受控版本变更时是否通知受影响工单负责人/班组长（RD-007）
    drawing_notify_on_change: bool = True
    #: OCR 全文检索（RD-009，P2）：默认关闭，避免无 OCR 供应商时产生失败任务
    drawing_ocr_enabled: bool = False

    # ---- 排产（MF-011~016）----
    #: 默认每日可用工时（未配置产能日历时使用）
    schedule_day_hours: float = 8.0
    #: 超出产能时是否阻断排产（False = 只标红提示）
    schedule_capacity_block: bool = False
    #: 换型时间（分钟），用于"最小换型"排序的代价估算
    schedule_changeover_minutes: int = 30
    #: AI 排产建议是否必须人工确认后才落库
    schedule_ai_apply_requires_confirm: bool = True

    # ---- 安灯（MF-055~059）----
    #: 超时未响应是否自动升级
    andon_auto_escalate: bool = True
    #: 默认响应时限（分钟），未配置 SLA 规则时使用
    andon_sla_default_minutes: int = 120
    #: 升级通知角色
    andon_escalate_role: str = "R2"

    # ---- 售后与客诉（AS-001~023）----
    #: 同客户 + 同批次 + 同问题在 N 天内自动合并（AS-002）
    as_auto_dedupe_days: int = 7
    #: 关闭后回访截止天数（AS-011）
    as_callback_days: int = 3
    #: 关闭前必须完成改进措施（AS-019，PRD §15.7 硬约束）
    as_close_requires_improvement: bool = True
    #: 重复问题判定窗口（天，AS-018）
    as_repeat_days: int = 90
    #: 售后工单是否自动生成退货/发货/返修单（默认只做手工关联）
    as_auto_create_document: bool = False

    # ---- 语音报工（AI-011~022）----
    #: ASR 供应商（空 = 未配置，接口返回 degraded 由前端降级；可选 mock / xfyun）
    voice_asr_provider: str = ""
    #: 未确认不得落库（BR-85）
    voice_confirm_required: bool = True
    #: 歧义追问最多轮次（AI-014）
    voice_max_rounds: int = 2
    #: 连续失败多少次后提示改用扫码（AI-022）
    voice_degrade_after_failures: int = 2

    # ---- 云端 ASR 凭据（科大讯飞语音听写 WebAPI）----
    #: 讯飞应用的 app_id（只从环境变量读取，**不入库、不下发前端**）
    voice_asr_app_id: str = ""
    #: 讯飞 APIKey
    voice_asr_api_key: str = ""
    #: 讯飞 APISecret（仅用于 HMAC 签名，绝不下发）
    voice_asr_api_secret: str = ""
    #: RTASR（实时语音转写）端点覆盖；留空用 wss://rtasr.xfyun.cn/v1/ws。
    #: 仅用于私有化网关与联调假服务，生产无需配置
    voice_asr_rtasr_url: str = ""
    #: 单次转写总超时（秒），超时即降级为文本录入。
    #: 注意：RTASR 是实时推流，实际预算 = 音频时长 + 该值（见 xfyun_rtasr）
    voice_asr_timeout: float = 8.0
    #: 单段音频最长秒数（讯飞单会话上限 60s）
    voice_asr_max_seconds: int = 60
    #: 每日转写配额（0 = 不限制；超出后降级为文本录入）
    voice_asr_daily_quota: int = 0
    #: 是否留痕音频。**默认关闭**（隐私优先），开启后落盘到 var/voice/
    voice_keep_audio: bool = False
    #: 大模型语义理解层开关（关闭则只用本地正则抽取）
    voice_llm_intent_enabled: bool = True

    # ---- Agent 市场（AI 原生能力层）----
    #: Agent 市场总开关；关闭后 ``/agents/*`` 一律 FEATURE_DISABLED（40307）
    agent_enabled: bool = True
    #: 运行时实现：``deepagents``（默认）/ ``stub``（无 LLM 的规则降级，测试用）
    agent_runtime: str = "deepagents"
    #: 单次 Agent 运行的墙钟超时（秒）。deepagents 是「多轮工具调用」，比单次
    #: 问答慢得多，故与 ``voice_asr_timeout`` / ``LlmConfig.timeout_sec`` 分开配
    agent_run_timeout: float = 120.0
    #: LangGraph 递归上限（一次运行内最大的节点跳转次数），防死循环
    agent_recursion_limit: int = 50
    #: 单租户每日运行次数配额（0 = 不限制）。超限返回 42901。
    #: 这是**业务级**配额，与 ``rate_limit_agent``（按 IP 每分钟）互补：
    #: 前者防成本失控，后者防瞬时打爆进程。
    agent_daily_run_limit: int = 300
    #: 是否启用后台主动巡检（风险预警 Agent 的心跳）
    agent_patrol_enabled: bool = False
    #: 巡检间隔（秒），默认 15 分钟
    agent_patrol_interval: int = 900
    #: 单次巡检每租户最多产出多少条预警（防止误配置导致刷库）
    agent_patrol_max_findings: int = 50
    #: Agent 运行历史保留天数（供 ``app/tasks/agent_patrol.py`` 清理）
    agent_run_retain_days: int = 30
    #: 给模型读的技能文件最大字符数（SKILL.md 通常 2~6KB，超长直接截断）
    agent_skill_max_chars: int = 20_000
    #: 单次 Agent 调用的输出 token 预算。Agent 的最终产出是结构化 JSON，
    #: 普遍在 1.5k~3k token；沿用「AI 问答」的 1024 会被截断成空回答
    #: （``finish_reason=length`` + content 为空 → 运行降级 DEGRADED），
    #: 因此独立配置，默认放大到 4096。
    agent_max_tokens: int = 4096

    # ---- 开放平台（IF-09~IF-22）----
    #: 开放接口总开关（默认关闭，避免误暴露到公网）
    open_api_enabled: bool = False
    #: 单应用默认每小时调用上限
    open_api_rate_per_hour: int = 1000
    #: token 有效期（小时）
    open_api_token_hours: int = 2
    #: HMAC 时间戳容差（秒）
    open_api_clock_skew_seconds: int = 300
    #: Webhook 投递开关
    webhook_enabled: bool = True
    #: 单次投递超时（秒）
    webhook_timeout_s: int = 5
    #: 最大重试次数（IF-21）
    webhook_retry_max: int = 5
    #: 退避秒数（逗号分隔，长度可小于 retry_max，末值重复使用）
    webhook_backoff_seconds: str = "60,300,900,1800,3600"

    # ---- 告警通知外部通道 ----
    #: 外部推送总开关（关闭后只发站内信，投递记录标记 SKIPPED）
    notify_external_enabled: bool = True

    # ---- 标签打印（WM-036~040）----
    #: 默认打印协议：TSPL / CPCL / ZPL
    label_printer_protocol: str = "TSPL"
    #: 蓝牙打印可选：service/characteristic UUID（浏览器直发）
    label_bt_service_uuid: str = ""
    label_bt_char_uuid: str = ""
    #: 打印后是否保留指令文本（便于重打与排错）
    label_keep_command: bool = True

    # 限流（次/分钟；导出/导入为次/小时，且只统计写操作）
    #: 限流总开关。关掉后中间件直接放行（压测 / 内网演示 / 单机自测用）
    rate_limit_enabled: bool = True
    #: 普通接口桶。SPA 一个页面往往会并发拉 10~30 个列表/字典接口，
    #: 原来的 60/分对「刷新几次」就不够用，放到 600/分仍是有效防护
    rate_limit_user: int = 600
    rate_limit_tenant: int = 3000
    rate_limit_login: int = 10
    rate_limit_export: int = 10
    rate_limit_import: int = 20
    # 智能问数：每次提问都要花大模型 token，单独给一个小配额，
    # 否则一个页面刷几次就吃掉普通接口桶的额度。
    rate_limit_ai: int = 20
    # Agent 市场：一次运行 = 多轮工具调用 + 多次 LLM 请求，成本比问数更高，
    # 且 SSE 长连接会占住 worker，所以用更小的桶。
    rate_limit_agent: int = 10
    #: 任意桶的阈值 <= 0 即表示该桶不限流（如 ``APP_RATE_LIMIT_LOGIN=0``）

    # ---- 账号有效期与在线续费（F-PLT-4xx / docs/17）----
    #: 在线续费总开关；关闭后 ``/billing/*`` 返回 40402（路由仍注册但不放行）
    billing_enabled: bool = True
    #: 默认支付渠道：MOCK / WECHAT / ALIPAY / OFFLINE
    billing_pay_channel: str = "MOCK"
    #: MOCK 渠道回调签名密钥
    billing_mock_secret: str = "dev-pay-mock-secret"
    #: 未支付订单自动关单时长（分钟）
    billing_order_timeout_minutes: int = 30
    #: 到期预警档位（天，逗号分隔）
    billing_notice_days: str = "7,3,1"
    #: 每天几点跑预警/关单（0-23）
    billing_notice_hour: int = 8
    #: 进程内定时任务开关（单实例部署开启；多实例请改用外部调度）
    billing_scheduler_enabled: bool = True
    #: 到期账号是否允许「受限登录」（仅可访问续费白名单）
    billing_allow_expired_login: bool = True

    # ---- 自助注册与试用开户（onboarding）----
    #: 注册模式：``OPEN`` 自助开放 / ``INVITE`` 仅管理员建号 / ``CLOSED`` 关闭。
    #: 只在控制器层判断，服务函数保持可被 ``app.cli`` 等特权脚本调用。
    register_mode: str = "OPEN"
    #: 新开户试用天数：同时决定试用订阅 ``end_date`` 与管理员 ``expire_at``
    register_trial_days: int = 14
    #: 注册接口限流（次/小时/来源 IP）；<= 0 表示不限流
    rate_limit_register: int = 20

    @property
    def register_open(self) -> bool:
        return str(self.register_mode or "").strip().upper() == "OPEN"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_mysql(self) -> bool:
        return self.database_url.startswith("mysql")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

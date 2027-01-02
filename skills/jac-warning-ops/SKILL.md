---
name: jac-warning-ops
description: 江淮涂装及分域预警工单/运维闭环的只读查询。覆盖涂装、车门拧紧、供应商、整改超期四域预警工单与操作流水、责任人规则、通知发件箱、区域静默、运行期告警、生产日历手动覆盖、非生产候选/设备窗口、健康快照掩码元数据、拧紧根因分析缓存与关联，以及误报/已处置人工反馈样本。只读归档库 jac_paint_agent，不执行确认、派单、闭环、回撤、静默、保存日历或重算等写操作。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0 或 GaussDB M 兼容库的归档库 jac_paint_agent 中的 jac_warning_ticket/action、分域 warning 表、jac_warning_owner_rule、jac_area_silence、jac_notify_outbox、jac_alarm_event/jac_inspect_run、jac_production_calendar_override、jac_equipment_nonprod_window、jac_health_score_snapshot、jac_tightening_rootcause_analysis/correlation；不写库、不调用业务写接口
allowed-tools: run_skill
metadata:
  domain: jac-paint-shop
  store: archive-mysql
  version: "1.0"
  owner: jac-poc
---

# jac-warning-ops

回答“预警工单/责任人/通知/静默/运行期告警/生产日历/非生产窗口/健康掩码/拧紧根因缓存现在是什么状态”，只读 `jac_paint_agent` 归档运维库，不执行任何处置动作。

## 一、数据口径（不要踩坑）

### 1. 四业务域分表

| `--domain` | 工单表 | 动作表 | outbox `biz_type` |
|---|---|---|---|
| `paint`（默认） | `jac_warning_ticket` | `jac_warning_action` | `warning_ticket` |
| `tightening` | `jac_tightening_warning_ticket` | `jac_tightening_warning_action` | `tightening_warning_ticket` |
| `supplier` | `jac_supplier_warning_ticket` | `jac_supplier_warning_action` | `supplier_warning_ticket` |
| `rectify` | `jac_rectify_warning_ticket` | `jac_rectify_warning_action` | `rectify_warning_ticket` |

- **涂装域必须套真实告警范围**：`kind IN (spc/cpk/equipment/ts_limit/ts_anomaly)`、
  非历史回填 `is_legacy=0`、排除测试来源、且能追溯到 `jac_alarm_event` 真实巡检批次
  （`run_id` 非空、批次错误文本不含 test/cleanup）。查询 `tickets`/`dispositions`/`alarms`
  已默认应用，不能绕过该过滤。
- 其他域不套用涂装 `warning_scope`。
- 工单状态机：`待处理 → 处理中 → 已派单 → 已闭环`；`误报` 必填原因码，
  `已处置` 也有原因码。`suppressed_silence_id` 非空表示被区域静默抑制。
- 工单动作/闭环是写操作，本技能只读；不要在回答里声称已确认、派单、静默或关闭。

### 2. 关键字段

- 责任人：`assignee_uid/name/dept`、`assign_source`、`owner_rule_id`、
  `backup_assignee_uid/name`、`handle_due_at`、`return_count`。
- 闭环：`close_type`（已处置/误报）、`close_reason_code`、`close_note`、
  `closed_by_name/at`、`rw_no`（关联整改单）、`suppressed_silence_id`。
- 通知 outbox：状态 `pending/sending/sent/failed/dead/blocked/cancelled/unknown/skipped`；
  查询只返回脱敏 target，不返回正文与密钥。
- 区域静默：`jac_area_silence.domain/area_name/start_at/end_at/status/source`；
  静默只抑制展示/通知，不删除告警与工单。
- 生产日历：`jac_production_calendar_override`，优先级 `设备 > 区域 > 产线 > 全厂`；
  状态 `active/revoked`；`production_day=1` 生产日、`0` 非生产日。
- 非生产窗口：`jac_equipment_nonprod_window`（`open/confirmed/rejected/expired/revoked`）；
  已确认窗口参与掩码，候选窗口不生效。
- 健康快照掩码：位于 `jac_health_score_snapshot.breakdown.mask`，关键字段
  `productionStatus/maskReason/maskSource/calendarSource/manualOverride/activeSamples/excludedSamples/maskVersion/evaluationVersion/transitionBuffer/usedFallbackMetric`；
  旧快照可能没有 mask 字段，应说明“该快照无掩码元数据”。
- 拧紧根因缓存：`jac_tightening_rootcause_analysis`，状态 `pending/running/ready/failed`；
  `ready` 时读取 `result_json`；`GET /tightening/rootcause` 供应商 BOM 穿透仍为 501，
  但异步根因缓存 `POST /rootcause/analyze` + `GET /rootcause/analysis` 已交付。
- 报警中心运行期告警在 `jac_alarm_event`，TDengine 的 `st_alarm_event` 为空不代表平台无告警。

## 二、子命令

| 子命令 | 作用 |
|---|---|
| `tickets` | 工单列表；支持 `--domain`、`--status`、`--level`、`--kind`、`--area`、`--device`、`--assignee`、`--overdue`、`--suppressed exclude/include/only`、`--keyword`、`--start/--end/--days`、`--limit` |
| `ticket` | `--ticket-no` 或 `--id` 查询单工单详情（含 payload） |
| `timeline` | 单工单操作流水（含 suppressed/unsuppressed/voided 标记） |
| `dispositions` | 有效闭环反馈样本（`--close-type`、`--reason-code`） |
| `owner-rules` | 责任人推荐规则列表 |
| `notifications` | 通知 outbox 列表（按 `--domain`/`--ticket-no`/`--status`；target 脱敏） |
| `notifications-health` | 按域/状态汇总 outbox 积压与失败/阻断 |
| `silences` | 区域静默窗口列表（`--domain`、`--area`、`--status`） |
| `alarms` | 运行期告警（默认涂装真实告警范围；`--kinds`、`--status`、`--level`、`--keyword`、时间窗） |
| `calendar` | 生产日/非生产日手动覆盖列表（`--status active/revoked/all`、`--scope`、时间窗） |
| `nonprod` | 设备/区域非生产窗口（候选/确认/驳回；`--status`、`--scope`、`--area`、`--equipment`） |
| `health-mask` | 健康快照掩码统计与明细（`--equipment`、`--production-status`、时间窗） |
| `tightening-rca` | 拧紧根因分析缓存状态与结果（`--anomaly-id`、`--serial`、`--status`） |
| `tightening-correlations` | 拧紧异常与根因条目关联（`--anomaly-id`） |
| `types` | 业务域/状态/原因码/outbox 状态字典 |
| `check` | 只读自检：归档库可用性、依赖表可读性、涂装范围过滤说明 |

全部命令支持 `--json`、`--limit`；查询只使用 `SELECT` 语句。

## 三、典型问法

- “现在有哪些未闭环涂装预警工单，分别派给谁了？” → `tickets --domain paint --status active --json`
- “某张工单的通知记录/失败原因是什么？” → `notifications --ticket-no WT-xxxx --json`
- “现在有哪些区域静默？” → `silences --status active --json`
- “某个区域/设备被手动设为非生产日了吗？” → `calendar --status active --json` / `nonprod --status confirmed --json`
- “某天某设备健康快照为什么被掩码/哪些样本被排除？” → `health-mask --equipment <uid> --json`
- “拧紧根因分析缓存好了吗？” → `tightening-rca --anomaly-id <id> --json`
- “报警中心有哪些涂装真实运行期告警？” → `alarms --json`
- “误报样本有哪些，原因码分布？” → `dispositions --json`

## 四、禁止事项

- 不执行也不声称执行工单确认/派单/闭环/回撤、静默创建/撤销、非生产候选确认/驳回、
  生产日历保存/撤销/重算、通知发送/重试等写操作。
- 不绕过涂装真实告警范围过滤，不把历史/测试/legacy 工单混入涂装口径。
- 不把 `jac_warning_ticket` 的历史健康故障窗口与平台预警工单混为同一口径。
- 不输出未脱敏的通知目标、密钥或通知正文。
- 不把空结果解释为“系统无告警”，需说明查询条件与数据范围。

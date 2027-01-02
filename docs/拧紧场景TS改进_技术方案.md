# 拧紧场景（TS-01 / TS-03 / TS-04 / TS-05）技术方案与实现说明

对应《质量制造上下游协同平台_演示评审会_功能改进点清单》第二章。**TS-02（紧固件 BOM / 供应商穿透）不在本期范围**，未新增 BOM、批次或供应商映射数据。

## 1. 总体架构

```
ToolsNet SQL Server（只读）
  │ tightening_gateway：并发/QPS/分钟预算/单飞/熔断/审计
  ▼
本地快照（身份主数据 + 白名单工具近期结果 + 程序限值）
  ├─ 页面查询（默认读快照）
  ├─ tightening_alerts：I-MR/Nelson + 规格越限检测
  │    ├─ 异常事件（稳定 ID）
  │    ├─ 预警工单（复用现有闭环）→ notify_outbox → 飞书应用机器人/群 Webhook
  │    └─ 升级（T1/T2）
  └─ tightening_correlation：异常 ↔ 根因条目（统一关联 ID）
```

## 2. TS-04 读取安全与降载

- `conf/tightening_read_policy.json`：`maxConcurrent`、`maxQps`、单飞 TTL、熔断阈值、快照天数、同步周期；阈值需与阿特拉斯负责人评审后调整。
- `services/tightening_gateway.py`：进程内并发信号量 + 令牌桶；全局分钟预算表 `jac_toolsnet_budget`；相同查询 single-flight；连续失败熔断；查询审计 `jac_tightening_query_audit`。
- 本地快照表（`db_schema/sql/tightening.sql`）：
  - `jac_tightening_identity_snapshot`：枪→标识/最近控制器/IP/额定扭矩；
  - `jac_tightening_result_snapshot`：仅白名单工具近期结果，含 Job/程序/控制器/IP；
  - `jac_tightening_program_limit_snapshot`：程序限值，本地算规格限；
  - `jac_tightening_sync_state`：多 worker 同步租约。
- `services/tightening_snapshot.py`：每 1–5 分钟增量同步（`result_id` 水位），首次按时间窗有界回填；页面 `series/cpk/spc/detail/stats/filters` 优先读快照，API 返回 `dataSource`、`dataAsOf`。
- 开关：`JAC_TOOLSNET_SYNC_ENABLED=0` 停止同步；`JAC_TOOLSNET_LIVE=0` 禁止页面回源；`JAC_TOOLSNET_SNAPSHOT_MODE=auto|snapshot|live`。
- 管理接口：`GET /api/v1/tightening/sync/status`、`POST /api/v1/tightening/sync/run`、`GET /api/v1/tightening/audit`。
- 正式上线前需完成：连续 2–4 周查询审计 → 与阿特拉斯负责人确认允许 QPS/并发/时间窗 → 填写读取策略。

## 3. TS-01 拧紧枪标识

- 保留 `serial` 为内部键/接口参数；新增身份 DTO：`ip`、`unitName`、`toolIdentifier`、`primaryLabel`（IP · 工位）、`secondaryLabel`（SN）、`latestJobNo`。
- 结果行通过 `ACDC.Result.UnitID → Unit.IPAddress/Name` 取结果时刻 IP/控制器；Job 通过 `Result.JobResultID` 或 `ResultToJobResult` 取 `JobResultIdentifier/SequenceNumber`；程序取 `Program`。
- `/tightening/filters` 返回增强身份并支持 `q` 搜索；`/detail` 行返回 `ip/unitName/jobNo/programIdentifier`；`/spc` 判异附 `toolIdentity` 与 `jobNos`。
- 前端 Realtime/Detail/SPC：选择器显示 `IP · 工位 · SN`，SN 保留为副标识；支持搜索 IP/Job/SN；明细表新增 IP/控制器与 Job 号列；页头显示数据来源与时间。
- 无 IP 时显示“IP 未绑定（使用 SN）”，不编造。

## 4. TS-03 异常检测与推送

- `conf/tightening_alert_rules.json`：检测窗口、最小点数、聚合窗口、规则启停/等级、抑制窗口、升级 T1/T2、通知开关。
- `conf/tightening_owners.json`：按 `serial > ip > unit > default` 匹配责任人（`uid`/`openId`/`group`）。
- `services/tightening_alerts.py`：
  - 复用 `jac_tightening_spc` 的 I-MR/Nelson 结果，并补充规格上下限（`SUP-SPEC-HIGH/LOW`）检测；
  - 聚合键 `serial|metric|rule|bucket`，稳定 `ANM-TS-*` 异常 ID；重复扫描更新同一事件；
  - 规则命中创建/复用预警工单（`kind=tightening_spc`，来源“拧紧质量”）；抑制窗口只落事件不建单/不推送；
  - `run_escalation()` 在 30/120 分钟未认领/未闭环时向班组/质量组升级；
  - 调度器 `tightening:periodic`（默认 60 秒触发，内部按 300 秒扫描 + 处理 outbox + 检查升级；`JAC_ENV=test` 默认关闭）。
- 飞书：
  - `services/feishu_client.py` 使用环境变量 `JAC_FEISHU_APP_ID` / `JAC_FEISHU_APP_SECRET`，获取并缓存 `tenant_access_token`，向责任人 `open_id` 发送交互卡片；无 `open_id` 时用群 Webhook 兜底。
  - `services/notify_outbox.py`：`jac_notify_outbox` 持久化、按 `dedupe_key` 幂等、失败退避重试；飞书应用权限不足时尝试真实配置的群 Webhook，否则记录失败等待重试。
  - 用户绑定：`jac_user.feishu_open_id` 列；未绑定时尝试通讯录 API 按邮箱/手机解析，失败则走 `conf/tightening_owners.json` 的 `openId` 或 `group`。
  - 测试接口：`GET /api/v1/tightening/feishu/health`、`POST /api/v1/tightening/notify/test`。
- 已知权限要求：飞书应用需在后台开通并发布 `im:message:send_as_bot`（或 `im:message`）权限；否则发送接口返回 `99991672`。当前凭证可正常换取 tenant token，但发送权限需管理员在飞书开放平台开通后生效；群 Webhook 需在 `config/notify_config.json` 配置 `channels.webhook.enabled=true` 与地址。

## 5. TS-05 统一关联 ID

- 异常 ID `ANM-TS-<hash>`；根因条目 `RC-*`（配置 `conf/tightening_rootcause_cases.json`，仅不依赖 BOM 的条目）；关联 ID `CORR-TS-<hash>` 存 `jac_tightening_correlation`，唯一键 `(anomaly_id, case_id)`。
- 自动建议按同指标/规则/关键词匹配，状态 `suggested`；人工确认/排除后为 `confirmed/rejected`，写操作审计。
- 接口：
  - `GET /tightening/alerts`、`GET /tightening/alerts/{id}`（含 links）
  - `GET /tightening/rootcause/cases`、`GET /tightening/rootcause/cases/{case_id}`
  - `GET/POST /tightening/correlations`、`PATCH /tightening/correlations/{corr_id}`
  - `POST /tightening/alerts/scan`（支持 `dryRun`）
- 前端：
  - SPC 判异表每行“查看根因”跳 `/tightening/rootcause?anomaly=...`；可带 `case`/`corr`；
  - 根因页顶部展示关联面板（案例、关联 ID、关联异常、确认/排除）；静态报告案例卡片有 `id=case-RC-*` 锚点，进入后展开并定位高亮；
  - 根因条目关联异常可点回 `/tightening/cpk?serial=...&metric=...&start=...&end=...&anomaly=...`，SPC 预填并高亮异常；单点窗口自动向后扩展 1 小时避免非法时间窗。

## 6. 配置与上线步骤

1. 启动自动建表（`db_schema/sql/tightening.sql`）。
2. 配置 ToolsNet 同步（默认自动），首次可调用 `POST /api/v1/tightening/sync/run` 或等待周期任务。
3. 配置 `conf/tightening_owners.json` 责任人与 `openId`/`group`。
4. 在飞书开放平台为应用开通 `im:message:send_as_bot` 并发布；或在 `config/notify_config.json` 启用飞书自定义机器人 Webhook。
5. 管理员执行一次 `POST /api/v1/tightening/alerts/scan`（先用 `dryRun` 看命中），确认后正式扫描。
6. 如不再需要自动任务：`JAC_TIGHTENING_JOBS_ENABLED=0`。

## 7. 验证

- `pytest -q tests/test_tightening_ts.py`：网关单飞/熔断、快照身份/结果、增量同步幂等、异常扫描/工单/outbox/关联、静默抑制、升级 T1/T2、飞书 mock、关联确认幂等。
- 相关回归：`tests/test_routes_contract.py`、`tests/test_warning_workflow.py` 及现有 tightening 测试。
- 前端：`npm run test:i18n`、`npm run build`。
- 浏览器已验证：Realtime/Detail 显示 IP/Job/本地快照；SPC 定位异常并进入根因页；根因页关联面板与锚点定位；预警工单“查看拧紧异常”跳转 SPC；飞书 token 健康检查通过（发送权限见上文）。

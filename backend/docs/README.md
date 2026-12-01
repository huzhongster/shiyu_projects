# 草莓工业AI小工单 · 后端技术接口设计文档

> 版本：v1.0
> 日期：2026-10-29
> 技术栈：Python 3.11 + FastAPI + SQLAlchemy 2.0 + Alembic + Pydantic v2 + MySQL 8.0
> 对齐基线：`prd/00`–`prd/15`（113 条需求）+ `web/src`（88 个页面定义）+ `ui-spec/`

---

## 一、这套文档解决什么问题

前端的 88 个页面目前运行在内存 mock 之上：

- `web/src/services/registry.ts` 只注册了两个数据源：`wo.list`（工单列表）与 `generic`（其余所有列表/报表页）；
- `PageDataService = (query: PageQuery) => Promise<{ rows, total }>`；
- 表单（F）、详情（D）、配置（C）、看板（B）、移动端（M）五类页面**当前完全不取数**；
- 全仓无 `fetch`、无 `axios`、无 token、无 `/api` 代理。

本套文档给出后端完整设计，并明确**前端只需改 `services/` 一层**即可完成对接，88 个页面定义文件与 `SchemaPage.vue` 保持零改动。

---

## 二、文档地图与阅读顺序

| 序号 | 文档 | 内容 | 主要读者 |
|---|---|---|---|
| — | `README.md` | 索引、编码对照、术语表 | 全部 |
| 00 | [`00_架构与工程规范.md`](./00_架构与工程规范.md) | 分层架构、工程目录、横切规范、权限模型、状态机、错误码 | 后端全体 |
| 01 | [`01_数据库设计_MySQL.md`](./01_数据库设计_MySQL.md) | 类型规范 + 全部 107 张表 / 1 视图的 DDL、索引、种子数据（§十四 为第三批新增 10 表与既有表新增列的补充） | 后端/DBA |
| 02 | [`02_接口总览与规范.md`](./02_接口总览与规范.md) | 接口通用规范 + 全量接口清单（分组·方法·路径·权限码·需求 ID·页面 ID）（§4.15 为第三批新增 84 端点） | 前后端 |
| 03 | [`03_接口详设_生产工单与任务.md`](./03_接口详设_生产工单与任务.md) | 工单列表/详情/进度/增删改/六个状态操作/批量/拆分合并/打印/导入导出/任务派工与领取/领退料/委外 | 后端 |
| 04 | [`04_接口详设_组织基础数据与报工工资.md`](./04_接口详设_组织基础数据与报工工资.md) | 认证会话、部门用户角色权限、审计与通知、基础数据 13 类、报工与工资绩效 | 后端 |
| 05 | [`05_接口详设_库存购销与质量.md`](./05_接口详设_库存购销与质量.md) | 库存单据与台账、盘点、齐套、批次序列号、追溯、采购、销售、质量与设备 | 后端 |
| 06 | [`06_接口详设_报表配置与开放接口.md`](./06_接口详设_报表配置与开放接口.md) | 报表看板与大屏、自定义配置引擎 9 项、导入导出框架、大屏/终端、开放 API 与 Webhook | 后端 |
| 07 | [`07_前端适配层设计.md`](./07_前端适配层设计.md) | 信封适配、枚举与日期映射、注册表改造、24 个模块级数据源、vite 代理 | 前端 |
| 08 | [`08_需求映射与验收附录.md`](./08_需求映射与验收附录.md) | 113 条需求 → 表/接口/验收 全量映射、88 页面覆盖表、验收清单、歧义裁决 | 全体/QA |
| 09 | [`09_测试方案与用例清单.md`](./09_测试方案与用例清单.md) | 自动化测试分层、夹具与工具约定、模块用例清单、离线工具链、当前基线与编写规范 | QA/后端 |
| 10 | [`10_回归报告_自定义字段.md`](./10_回归报告_自定义字段.md) | 自定义字段端到端回归（L1 静态门禁 → L5 边界/额度）、需求点覆盖矩阵、缺陷台账 D-A…D-F、遗留缺口与待决策 | QA/后端/产品 |
| 11 | [`11_验收报告_第一批P0闭环.md`](./11_验收报告_第一批P0闭环.md) | 第一批 P0 闭环 5 个需求点的验收用例（24 条）、执行记录、缺陷台账与遗留风险 | QA/产品/全体 |
| 12 | [`12_验收报告_第二批.md`](./12_验收报告_第二批.md) | 第二批「钱与料」：应收应付、订单成本毛利、MRP 三组需求点的验收用例（38 条）、联动解锁矩阵、缺陷台账与已知限制 | QA/产品/全体 |
| 13 | [`13_验收报告_第三批.md`](./13_验收报告_第三批.md) | 第三批「报价链 / 质检卡点 / 智能选批 / 工程变更」四组需求点的验收用例（55 条）、执行记录、界面取证、缺陷台账、配置开关与演示数据 | QA/产品/全体 |
| 14 | [`14_验收报告_第四批.md`](./14_验收报告_第四批.md) | 第四批「图纸 / 排产甘特 / 安灯 / 售后 / 语音报工 / 开放平台与标签·PDA」六组需求点的验收用例（48 条）、13 个新页面、两个幂等迁移、缺陷台账与遗留风险 | QA/产品/全体 |
| 15 | [`15_全量回归测试方案.md`](./15_全量回归测试方案.md) | 12 类测试矩阵、L0~L10 分层、进入/退出准则、缺陷分级、9 道门禁命令与产物清单 | QA/后端 |
| 16 | [`16_全量回归测试报告.md`](./16_全量回归测试报告.md) | 本轮实测：8220 用例全绿、UAT-01~20 重判（17✅/1🟡/1⚠️/1❌）、9 道门禁结果、缺陷台账 D-01~D-07、未执行清单与遗留项 L-01~L-08 | 全体/QA/产品 |
| 17 | [`17_账号有效期与在线续费.md`](./17_账号有效期与在线续费.md) | 账号失效日期、到期预警、在线续费：领域模型、状态机、402xx 错误码、`/billing/*` 接口、鉴权白名单、定时任务、前端交互、上线检查 | 后端/前端/运维 |
| 18 | [`18_多租户隔离核查.md`](./18_多租户隔离核查.md) | 租户隔离的实现口径、表级/请求级核查方法与结论、越权风险清单 | 后端/QA |
| 19 | [`19_AI语音语义判定与双模式.md`](./19_AI语音语义判定与双模式.md) | 「返工 N 个」vs「不良 N 个」由大模型判定（不让人工二选一）、语音报工/报异常双模式、停线口语信号、责任人文案、音频默认不落盘、降级契约 | 后端/前端/产品 |
| 20 | [`20_全链路业务测试技术方案.md`](./20_全链路业务测试技术方案.md) | 跨模块业务链测试的技术方案：链路建模、状态前置构造、跨单据断言、副作用与幂等核验、门禁设计（C01~C06） | QA/后端 |
| 21 | [`21_业务流程联调矩阵.md`](./21_业务流程联调矩阵.md) | 六条主链（报价→订单→排产→报工→入库→发货→对账）的逐步接口矩阵、每步前置/期望/断言与联动解锁点 | QA/产品/前端 |
| 22 | [`22_语音识别(RTASR)集成测试报告.md`](./22_语音识别(RTASR)集成测试报告.md) | 讯飞 RTASR 真机集成：IAT/RTASR 协议对照、密钥管理、累计结果合并算法、`ls=true` 不下发缺陷的定位与修复、C-01~C-16 用例矩阵、M1~M6 负向对照、降级矩阵 | 后端/QA/运维 |

**推荐顺序**：`README` → `00` → `01` → `02` → 按模块读 `03/04/05/06` → 前端读 `07` → QA 读 `08` → 测试实施读 `09` → **发版前读 `15`（方案）→ `16`（本轮实测报告）→ `20`（链路方案）→ `21`（联调矩阵）** → 涉及计费/有效期读 `17` → 涉及语音/AI 理解读 `19`、接真机语音读 `22`。

---

## 三、编码对照表（必读）

PRD、前端、数据库三处命名体系不一致，本套文档统一如下：

| 概念 | PRD 编码 | 前端模块目录 | 前端路由前缀 | 后端资源名 | 数据库表前缀 |
|---|---|---|---|---|---|
| 报工与工资 | `RPT` | `rpt` | `/rpt` | `work-reports` / `wage` | `work_report` / `wage_` |
| 报表看板 | `RPT-R` | `rs` | `/rs` | `reports` / `dashboards` | `report_` / `dashboard` |
| 生产工单 | `WO` | `wo` | `/wo` | `work-orders` / `tasks` | `work_order` |
| 基础数据 | `BAS` | `bas` | `/bas` | 见 02 清单 | 语义表名（`product` / `process` / `route` / `bom` …） |
| 库存管理 | `INV` | `inv` | `/inv` | `stock-orders` / `stock` | `stock_` |
| 采购管理 | `PUR` | `pur` | `/pur` | `purchase-orders` | `purchase_` |
| 销售管理 | `SAL` | `sal` | `/sal` | `sales-orders` / `sales/quotations` | `sales_` / `quotation_` |
| 质量与设备 | `QC` / `EQP` | `qc` | `/qc` | `quality` / `devices` / `quality/sampling` / `quality/concessions` | `defect_` / `rework_` / `inspection` / `sampling_plan` / `concession_order` |
| 自定义配置 | `CFG` | `cfg` | `/cfg` | `config/*` | `custom_` / `number_` / `validate_` |
| 系统配置 | `SYS` | `sys` | `/sys` | `org` / `system` | `tenant` / `dept` / `user` / `role` |
| 全局壳与通用 | — | `sh` | `/sh` | `auth` / `notifications` | `user_session` / `notification` |
| 移动端 | `SYS-009` | `mobile` | `/mobile` | 复用业务资源 + `/mobile/*` | 复用 |
| 终端与大屏 | — | `terminal` | `/terminal`、`/screen` | `dashboards` / `screen-tokens` | `dashboard` / `screen_token` |
| 工程变更 | `RD` | `rd` | `/rd` | `ecn` | `ecn_` |

> **注意**：前端目录 `rs` 对应 PRD 的报表模块 `RPT-R`；前端目录 `rpt` 对应 PRD 的报工模块 `RPT`。读文档时以本表为准。

---

## 四、模块 ↔ 页面 ↔ 资源速查

| 前端模块 | 页面数 | 页面 ID | 主要后端资源 |
|---|---|---|---|
| `wo` 生产工单 | 10 | WO-01…WO-10 | `/work-orders`、`/tasks`、`/dispatch`、`/outsource-orders` |
| `bas` 基础数据 | 13 | BAS-01…BAS-13 | `/units`、`/products`、`/boms`、`/processes`、`/routes`、`/defect-items`、`/warehouses`、`/employees`、`/price-configs`、`/customers`、`/suppliers`、`/price-lists` |
| `inv` 库存管理 | 10 | INV-01…INV-10 | `/stock/balance`、`/stock-orders`、`/stock/txns`、`/kitting`、`/stock-alerts` |
| `pur` 采购管理 | 2 | PUR-01、PUR-02 | `/purchase-orders`、`/purchase-receipts`、`/purchase-returns` |
| `sal` 销售管理 | 3 | SAL-01…SAL-03 | `/sales-orders`、`/shipments`、`/sales-returns`、`/fulfillment` |
| `qc` 质量与追溯 | 4 | QC-01…QC-04 | `/defect-records`、`/rework-orders`、`/inspections`、`/trace` |
| `rpt` 报工与工资 | 5 | RPT-01…RPT-05 | `/work-reports`、`/wage/report`、`/wage-adjustments` |
| `rs` 报表看板 | 11 | RS-01…RS-11 | `/reports/*`、`/dashboards` |
| `cfg` 自定义配置 | 9 | CFG-01…CFG-09 | `/config/custom-fields`、`/config/number-rules`、`/config/validate-rules`、`/config/print-templates`、`/config/events`、`/config/filter-schemes`、`/config/view-config`、`/config/mobile-cards`、`/config/quota` |
| `sys` 系统配置 | 8 | SYS-01…SYS-08 | `/org/*`、`/system/*`、`/audit-logs`、`/ip-rules`、`/onboarding` |
| `sh` 全局壳与通用 | 5 | SH-01…SH-05 | `/auth/*`、`/me`、`/search`、`/notifications`、`/import-jobs`、`/export-jobs` |
| `terminal` 终端与大屏 | 2 | KIO-01、SCR-01 | `/dashboards`、`/screen-tokens` |
| `mobile` 移动端 | 6 | MOB-01…MOB-06 | `/auth/*`、`/mobile/home`、`/work-reports`、`/tasks`、`/wage/mine` |
| **合计** | **88** | — | — |

### 4.1 基线外新增页面（9 个，不计入 88）

| 模块 | 页面 | 类型 | 后端资源 |
|---|---|---|---|
| `sal` | SAL-07 报价单、SAL-08 报价工作台 | L | `/sales/quotations` |
| `inv` | INV-11 库存账龄分析、INV-12 批次与效期 | L | `/stock/aging`、`/stock/batches` |
| `qc` | QC-07 抽样方案、QC-08 让步接收 | L | `/quality/sampling/plans`、`/quality/concessions` |
| `rd` | RD-17 变更单、RD-18 影响分析、RD-19 变更台账 | C | `/ecn`、`/ecn/{id}/impacts`、`/ecn/ledger` |

> 这些页面通过 `pageMeta.ts` 的 `PAGES` 注册，路由与导航由模块 `routes.ts` / `navigation.ts` 自动生成，不占 88 页基线编号。

---

## 五、术语表

| 术语 | 英文/标识符 | 说明 |
|---|---|---|
| 租户 | `tenant` | 一个工厂 = 一个租户；私有部署固定 `tenant_id=1`；接口从 JWT `tid` 取，禁止客户端传入 |
| 工单 | `work_order` | 一张生产指令，唯一产品，含多条任务 |
| 任务 | `work_order_task` | 工单下按工序展开的一条作业，是报工的挂载点 |
| 报工 | `work_report` | 工人对某任务的产量上报，是产量与工资的唯一来源 |
| 计件 | `PIECE` | 按合格数量计价 |
| 计时 | `TIME` | 按工时计价 |
| 计点 | `POINT` | 按工分计价 |
| 工资方案 | `pay_scheme` | 可配置的计薪规则（模板 + 指标 + 表达式 + 档位 + 分摊） |
| 冲销 | reverse | 不修改历史报工，生成一条负数报工并双向关联 |
| 计入 | counted | 报工处于「审批关闭」或 `APPROVED` 状态，才计入产量/工资/报表 |
| 齐套 | kitting | BOM 展开后判断关键件是否满足开工条件 |
| 移动平均成本 | moving average cost | 入库时按加权平均重算，出库按当前均价 |
| 幂等键 | `Idempotency-Key` | 写接口防重的客户端键，服务端保留 24h |
| 乐观锁 | `version` | 更新时携带版本号，不匹配返回 `40902` |
| 数据范围 | data scope | `ALL / DEPT_AND_CHILDREN / DEPT / SELF / CUSTOM_FILTER_SCHEME` |
| 字段权限 | field permission | `role_field` 控制字段可见/可编辑，服务端序列化时裁剪 |
| 热字段 | HOT field | 落物理列 `cf_<key>`，可检索可报表 |
| 温字段 | WARM field | 落 `cf_ext` JSON，可检索不可报表 |
| 冷字段 | COLD field | 落 `custom_field_value` 行式存储 |
| 大屏令牌 | `screenToken` | 只读、可过期、可吊销、可绑 IP |

---

## 六、快速开始（后端）

```bash
# 1. 安装依赖
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 2. 配置
cp .env.example .env
# 编辑 .env：MYSQL_URL、JWT_SECRET、REDIS_URL

# 3. 建库与迁移
mysql -uroot -p -e "CREATE DATABASE xgd CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;"
alembic upgrade head
python -m app.cli seed      # 内置角色/单位/默认仓库/编号规则

# 4. 启动
uvicorn app.main:app --reload --port 8000
# OpenAPI: http://127.0.0.1:8000/docs
# 健康检查: http://127.0.0.1:8000/api/v1/health
```

前端联调见 `06_前端适配层设计.md`。

---

## 七、不变式（贯穿全部文档）

任何实现都不得违反以下 12 条：

1. 每张业务表都有 `tenant_id`，每个唯一键都包含 `tenant_id`。
2. 跨租户访问返回 **404**，不返回 403。
3. 所有写入产生 `audit_log`（操作者、IP、设备、变更前后摘要）。
4. 软删除；已删除记录不进入任何报表与统计。
5. 所有文档表都有 `version`，更新必须携带，冲突返回 `40902`。
6. `work_report` 一经计入不得修改，只能冲销。
7. `stock_txn` 只追加，不更新不删除；更正只能反向记账。
8. `stock_balance` 由 `stock_txn` 派生，与流水在同一事务内更新。
9. `available_qty = qty - allocated_qty`，由数据库生成列维护，应用不得直接写。
10. 快照原则：任务快照工序与路线；报工快照单价与计薪方案；库存行快照单位换算率。
11. 只有「计入」的报工参与产量、工资、报表：`approve_status IN ('NONE','APPROVED')`。
12. 报表总计必须等于明细求和，导出必须等于分页求和。

---

## 八、与源码的对应关系

| 文档内容 | 对应前端源码 | 对应 PRD |
|---|---|---|
| 分页契约 `{page,pageSize,filters,sort}` → `{rows,total}` | `web/src/types/ui.ts`、`web/src/services/mockClient.ts` | `12` §3 |
| 工单行结构 `WorkOrderRow` + `ProcessNode[]` | `web/src/types/business.ts` | `02` §2.2、`04` |
| WO-01 的 9 个筛选键与默认排序 | `web/src/modules/wo/schemas/wo01.ts`、`web/src/modules/wo/services/workOrderService.ts` | `04` F-WO-001 |
| 行操作 `start/copy/print/view`、`batch-start` | `web/src/modules/wo/actions.ts` | `04` F-WO-004/005/007 |
| 88 页清单与 kind | `web/src/modules/*/definitions.ts` | `ui-spec/README.md` |
| 统一信封与错误码 | 无（前端未接入） | `12` §2–§4 |
| 四层权限 | 无（前端无鉴权） | `11` F-SYS-004 |
| 全部表结构 | 无 | `02`、`15` F-PLT-009 |

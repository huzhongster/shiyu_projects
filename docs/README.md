# 文档索引

华翔 · 峰梅 MES 数据智能体（`huaxiang_project`）。按「你要解决什么问题」挑一篇看。

## 给前端

| 文档 | 是什么 | 什么时候看 |
|---|---|---|
| [`frontend-guide.md`](frontend-guide.md) | **手写联调手册**：信封拆包、错误码→UI、两种返回形态、SSE 协议、上传/下载、状态机、checklist | 动手写代码时（先看这篇） |
| [`api-reference.md`](api-reference.md) | 从 OpenAPI **自动生成**的逐接口参考：138 个端点的参数/请求体/返回形状/错误码 | 查字段名时 |
| [`cc-parity-contract.md`](cc-parity-contract.md) | **前端移植契约**：左侧栏 5 项、质量中心已删、`/api/ts`·`/api/quality`·`/api/oee` 三族、两处 `api.ts` 适配层、品牌与依赖边界；`tools/verify_cc_parity.py` 逐条校验 | 动前端标签/页面之前 |
| [`openapi.json`](openapi.json) | OpenAPI 3.1 原始 spec | 导入 Postman / Apifox，或 `openapi-typescript` 生成类型 |
| `frontend/src/types/api.ts` | 高频接口的 TS 类型声明（纯类型，零运行时） | 想要编辑器补全时 |

三个入口的权威性：**代码 > `api-reference.md` > `frontend-guide.md`**。
参考文档是生成的，不会漂；指南是手写的，讲的是「怎么用」而不是「有什么」。

## 业务规划

| 文档 | 内容 |
|---|---|
| [`电池包生产过程功能扩展规划与可行性报告.md`](电池包生产过程功能扩展规划与可行性报告.md) | 基于 153 张真实表和现有前端能力，规划质量快赢、全链路追溯、过程流/WIP、物料齐套，并给出 Phase 0-3 路线图、可行性矩阵和实施约束 |

## 测试与质量

| 文档 | 内容 |
|---|---|
| [`测试方案与执行报告.md`](测试方案与执行报告.md) | 单元/接口、集成、UAT、安全、性能、回滚/熔断六类测试的方案、执行结果、证据索引、安全修复与业务签收表 |
| [`指标字段审计与修复记录.md`](指标字段审计与修复记录.md) | 前端/后端全量指标字段审计：计划、停机、OEE、质量、能力、底座、巡检、用量的错误字段与修复记录 |

## 给后端 / 数据

| 文档 | 内容 |
|---|---|
| [`usage_api.md`](usage_api.md) | **Agent 用量**（`/api/usage/*`）：7 个接口的字段、费用公式、单价未配置时为何返回 0 |
| [`ai_efficiency_api.md`](ai_efficiency_api.md) | **AI 人效**（`/api/ai-efficiency/*`）：10 个接口、三个口径公式、系数优先级、去重规则、历史回填 |
| [`api.md`](api.md) | 接口的**语义**说明：为什么这样设计、口径、SOP 流程、curl 速查 |
| [`architecture.md`](architecture.md) | 架构：组合根 + Deep Agents 编排 + 确定性工具 + 只读库 |
| [`meta-skills.md`](meta-skills.md) | 元技能链路（领域技能覆盖不了时的兜底） |
| [`skills-subagents-audit.md`](skills-subagents-audit.md) | 技能/子代理历史扫描报告（顶部有 2026-11-29 当前基线） |
| [`skills-subagents-optimization.md`](skills-subagents-optimization.md) | 本次扩展记录：质量/OEE/数据就绪/设备点位/追溯工具、代理挂载、153 表字典与验证结果 |
| [`skill-anomaly-handling.md`](skill-anomaly-handling.md) | 技能发现数据异常时的处置规范 |
| [`sop-flows.md`](sop-flows.md) | 跑得通的端到端流程 + 命令 |
| [`sqlserver-mock-setup.md`](sqlserver-mock-setup.md) | 用 HTML 字典反推 DDL 造 Mock 库 |
| [`docker_build_pack_load_run.md`](docker_build_pack_load_run.md) | **容器化交付**：镜像构建 → 导出 tar.gz → 目标机加载 → 运行验收 → 故障排查（含实测体积与耗时） |
| [`requirements.txt`](requirements.txt) | conda `shiyu` 环境**全量依赖快照**（186 包逐版本锁定），镜像构建专用 |
| [`HSMES_FengMei_SH_MP表结构信息.html`](HSMES_FengMei_SH_MP表结构信息.html) | 历史数据库字典原件（92 表 / 1869 列）；线上字典已同步为 153 表 / 2862 列（`tools/build_data_dict_from_db.py`） |

## 契约维护

接口一改，文档必须跟着改：

```bash
# 1. 重新生成参考文档（docs/api-reference.md + docs/openapi.json）
python tools/gen_api_docs.py

# 2. 校验有没有漂（CI 里跑这个）
python tools/gen_api_docs.py --check
pytest tests/test_docs_in_sync.py
```

`gen_api_docs.py` 有两条硬约束：

- 新增端点但没在 `RESPONSE` 里写 `data` 形状 → 直接报错，不允许出现「返回：见代码」；
- 删了端点却留着形状说明 → 也报错，避免文档里存在不存在的接口。

所以**加接口的正确顺序**是：写路由 → 补 `routes/api_v1/envelope.py` 的
`REQUIRED_ENDPOINTS` → 补 `tools/gen_api_docs.py` 的 `RESPONSE` → 跑生成器。

## 数据库与只读约束

- 物理库：SQL Server 2022 容器 `mssql-linux:1433`，库 `HSMES_FengMei_SH_MP`，schema `dbo`；
- 后端只用只读账号 `mes_ro`，**任何写操作都会被拒**（SQL 守卫 + 账号权限双保险）；
- 所有产出（导出 CSV、上传附件、用量账本）落到本地：`data/exports/`、`data/uploads/`、
  `data/store/service.sqlite3`、`conf/*.json`；
- 字典与物理库一致性由 `tools/audit_db_vs_doc.py` + `tests/test_schema_matches_doc.py` 保证。

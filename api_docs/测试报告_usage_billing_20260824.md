# LLM 用量统计与计费功能 — 测试报告

- **报告日期**：2026-08-24
- **被测特性**：按用户的 LLM 请求次数 / Token 明细（prompt、completion、缓存命中/未命中）统计与计费，支持每日 / 每周 / 每月 / 自定义窗口统计、配额限流（429）、明细与日聚合持久化、定时对账与保留期清理
- **测试结论**：✅ **通过**。计费功能相关用例 **162/162 全部通过（100%）**，并在测试过程中发现并修复 **1 个真实生产 Bug**（`/chat/stream` 配额超限 SSE 错误事件失效）。

---

## 1. 测试范围

| 模块 | 文件 | 覆盖内容 |
|---|---|---|
| Token 用量提取 | `core/usage_tracker.py` | `usage_metadata` / `response_metadata.token_usage` 双来源、DeepSeek 缓存字段优先级、零值、垃圾输入、模型名识别优先级 |
| 追踪上下文 | `core/usage_tracker.py` | ContextVar 并发语义（LangGraph 子任务聚合/隔离契约）、请求 ID 唯一性、上下文重启隔离、多模型累计 |
| 计价 | `core/usage_tracker.py` | 最长前缀匹配、配置缺失/损坏/无 pricing 节兜底、mtime 热加载、部分字段合并、6 位小数舍入、超大数、hit>prompt 钳制 |
| 查询 | `core/usage_store.py` | daily/weekly/monthly/custom/summary/requests 的 SQL 语句、绑定参数、半开区间、分页钳制、匿名哨兵归一化 |
| 对账与清理 | `core/usage_store.py` | `rebuild_daily` 窗口与聚合 SQL、失败降级、`cleanup_old_logs` 截止时间计算、建表幂等 |
| 写入边界 | `core/usage_store.py` | 最小记录缺省值、username/endpoint/error_msg 截断（64/64/512）、`stat_date` 覆盖、partial 状态计数、request_id 幂等 UPSERT |
| 配额 | `core/quota_manager.py` | 跨天重置、恰好等于上限放行、SQL 行数上限、并发槽位获取/释放、全租户概览、异常属性、单例 |
| 调度器 | `tools/usage_stats_scheduler.py` | env 门控、任务注册（cron 00:30 / 03:10）、retention 分支、幂等启动、优雅停机、任务分发与异常降级、CLI |
| 服务端集成 | `server.py` | `_finalize_usage_tracking` / `_check_quota_or_raise` 单元级；`/chat`、`/chat/stream`、`/recommended_questions`、`/api/approve` 四端点的 200 / 429 / 500 / SSE 全路径与落库记录断言 |
| REST 路由 | `routes/usage_routes.py` | 全端点 401（含过期 token、畸形头）、admin/非 admin 数据隔离、默认窗口、跨度上限 400、granularity/过滤器透传、422 边界、500 包装、计价与配额端点 |

## 2. 测试环境与策略

| 项 | 值 |
|---|---|
| Python | `/root/anaconda3/envs/shiyu/bin/python`（3.12，项目 venv） |
| 框架 | pytest + FastAPI TestClient（httpx 传输） |
| 数据库 | **Mock**（`conftest.py` 全局 mock `pymysql.connect` / `redis.Redis`；存储层用例以 `_get_conn` 替换捕获 SQL 与参数） |
| LLM / Agent | **替身**（`FakeAIMessage` / `FakeAgent`，可编程 `astream_events` / `ainvoke` / 异常） |
| 调度器 | 注入伪 `apscheduler` 模块（`sys.modules` 替换，记录任务注册） |
| server 导入 | 模块级 fixture：导入窗口内以接受任意参数的 mock 替换 `pymysql.connect`（各 init 均有"DB 未就绪静默失败"保护） |
| JWT | 真实 `auth.jwt_handler`（HS256 签名/校验），含 `expires_in_hours=-1` 过期令牌 |

## 3. 用例统计

| 测试文件 | 用例数 | 通过 | 失败 | 说明 |
|---|---|---|---|---|
| `tests/test_usage_billing.py`（基础） | 35 | 35 | 0 | 提取/中间件/计价/写入/配额/路由主干 |
| `tests/test_usage_billing_extended.py`（扩展） | 127 | 127 | 0 | 本轮新增，10 大盲区板块 A–J |
| **合计** | **162** | **162** | **0** | **通过率 100%** |

### 扩展文件板块明细（A–J）

| 板块 | 内容 | 用例数 |
|---|---|---|
| A | usage 提取盲区（旧版 SDK 来源、零值、垃圾输入、DeepSeek 字段优先级、模型名回填） | 10 |
| B | ContextVar 并发语义（子任务聚合可见性、追踪前 Task 隔离证明、请求 ID 唯一、重启隔离） | 7 |
| C | 计价盲区（前缀匹配、缺文件/损坏 JSON/缺节点兜底、mtime 热加载、合并、舍入、大数、钳制） | 11 |
| D | 存储查询（daily/weekly/monthly/custom SQL+参数、半开区间、分页钳制、哨兵归一化） | 13 |
| E | 对账重建/清理/建表（窗口计算、失败降级） | 6 |
| F | 写入边界（缺省、三处截断、命名用户空用户名、stat_date 覆盖、partial 计数、幂等 UPSERT） | 8 |
| G | 配额盲区（跨天重置、恰达上限、SQL 行数、并发槽位、全租户概览、异常属性、单例） | 7 |
| H | 调度器（env 门控、任务注册、幂等、停机、分发、异常、非法 env、CLI） | 13 |
| I | server 集成（helpers 9 + /chat 3 + /chat/stream 3 + /recommended_questions 4 + /api/approve 5） | 24 |
| J | 路由扩展（401 扫描、过期 token、权限收敛、默认窗口、400/422 边界、透传、500 包装） | 25 |
| | （另有 fixtures/辅助不算用例） | 合计 **127**（含参数化展开） |

## 4. 需求 → 用例映射（覆盖矩阵）

| 需求点 | 代表用例 |
|---|---|
| 每日/每周/每月统计 | `TestStoreQueries::test_query_daily_sql_and_params`、`test_query_weekly_iso_week_sql`、`test_query_monthly_sql`；路由侧 `test_weekly_default_range_8_weeks`、`test_daily_only_end_date_backfills_start` |
| 自定义窗口统计 | `test_query_custom_half_open_interval`（左闭右开）、`test_custom_granularity_passthrough`（hour/day/week/month 参数化）、`test_custom_date_only_format_accepted`、`test_custom_equal_start_end_400` |
| Token 细节（缓存命中/未命中） | `test_deepseek_cache_fields_override_usage_metadata`、`test_missing_cache_fields_fallback_miss`、`test_response_metadata_only` |
| 费用计算 | `TestPricingExtended` 全部 11 例（单价来源、兜底、热加载、舍入、大数、钳制）、`/api/usage/pricing` 形状 |
| 用户维度（含匿名） | `test_query_summary_sentinel_normalization`、`test_requests_anonymous_row_normalized`、`test_named_user_empty_username_stays_null` |
| 配额限流 429 | `test_chat_quota_429`、`test_stream_quota_error_event`、`test_recommend_quota_429`、`test_approve_quota_429`（四个入口全覆盖）；配额引擎 `TestQuotaManagerExtended` 7 例 |
| 事后 Token 入账超限仅告警 | `test_finalize_quota_exceeded_only_warns` |
| 落库可靠性 | `test_finalize_db_failure_never_raises`、`test_duplicate_request_id_upsert_sql`、`test_save_*` 边界 8 例 |
| 定时对账/清理 | `TestRebuildAndCleanup` 6 例 + `TestUsageStatsScheduler` 13 例 |
| 权限（admin 看全部 / 用户看自己） | `test_weekly_nonadmin_forced_own`、`test_summary_admin_sees_all`、`test_summary_nonadmin_forced_own`、`test_requests_filters_passthrough` |
| 鉴权 | `test_all_protected_endpoints_401`、`test_expired_token_401`、`test_malformed_authorization_header_401` |
| 流式响应携带用量 | `test_stream_happy_path_sse`（done 事件 token_usage）、`test_approve_happy_path_sse` |
| 失败请求也计费 | `test_chat_error_path_saves_error_record`、`test_stream_agent_error_saves_error_record`、`test_recommend_unparsable_llm_output` |

## 5. 发现并修复的缺陷

| # | 严重度 | 位置 | 问题 | 修复 |
|---|---|---|---|---|
| 1 | **高** | `server.py` `/chat/stream` 配额前置检查 | `except QuotaExceededError as _qe:` 块内定义的异步生成器在迭代时引用 `_qe`，而 Python 3 在 except 块结束即删除该变量（PEP 3110），导致超限时抛 `NameError`，**SSE 配额错误事件永远无法发出** | 进入生成器前将 `str(_qe)` 拷贝到普通局部变量 `_quota_err_msg`；由 `test_stream_quota_error_event` 回归锁定 |

> 该缺陷正是"不留死角"测试的价值体现：四个计费入口中唯一的 SSE 配额分支此前无任何用例触达。

## 6. 并发与 ContextVar 语义验证

- **聚合契约**：`start_request_tracking` 之后创建的 `asyncio.Task`（模拟 LangGraph 子 Agent Task）对同一上下文的累加对父协程可见 —— `test_task_created_after_tracking_aggregates`（3 并发子调用，token 三路累加正确）。
- **隔离契约**：追踪启动前创建的 Task 上下文中 ctx 为 None，其用量被静默丢弃 —— `test_task_created_before_tracking_is_isolated`。此为设计约束的**反向证明**：追踪必须在 `agent.astream_events` 之前启动（server 四入口均满足）。
- 每个用例后自动清理 ContextVar（autouse fixture），杜绝跨用例污染；两文件合并运行 162 例全绿亦验证无跨文件状态泄漏。

## 7. 已知局限

1. **数据库为 Mock**：SQL 语句与绑定参数经逐条断言验证，但未在真实 MySQL 上执行（索引行为、`ON DUPLICATE KEY` 真实语义依赖 DDL 正确性，DDL 已由 `init_usage_tables` 用例校验语句形态）。
2. **真实 LLM E2E 未覆盖**：`FakeAgent`/`FakeAIMessage` 替身可控但非真实流式协议；建议上线前以真实 DeepSeek Key 做一次冒烟（观察 `llm_usage_log.prompt_cache_hit_tokens` 与控制台账单一致性）。
3. **server 集成依赖模块导入 Mock**：`server.py` 重导入由模块级 fixture 完成，与 conftest 全局 Mock 叠加；若后续 server 顶层层初始化变更为"失败即退出"，该 fixture 需同步调整。
4. **全仓存量失败与本特性无关**：`tests/` 全量回归另有 27 个失败，分布在 `test_auth_password_login.py`(11)、`test_auth_sms_login.py`(10)、`test_multisource_registration.py`(4)、`test_foam_line_api_live.py`(2)，均为存量问题（登录依赖真实短信/库、数据源注册 `Query.lower` 缺陷、live 数据不一致），与本特性改动文件无交集。

## 8. 结果统计

- 计费特性相关：**162 通过 / 0 失败 / 0 跳过，通过率 100%**
- 执行耗时：约 4.2 秒（两文件合并，含 server 重导入）
- 缺陷发现：1（已修复并回归）
- 全仓回归：846 通过 / 27 存量失败（均不在本特性范围）/ 13 跳过

## 9. 复现命令

```bash
cd /root/projects/shiyu_project/deepagent_plc

# 基础 + 扩展（本特性全部用例）
/root/anaconda3/envs/shiyu/bin/python -m pytest tests/test_usage_billing.py tests/test_usage_billing_extended.py -v

# 全仓回归
/root/anaconda3/envs/shiyu/bin/python -m pytest tests/ -q
```

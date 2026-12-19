<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `usage` 域表结构

- **引擎**: mysql　**表数**: 2
- **说明**: LLM 用量计量与计费（按会话/日的 token 与费用流水）

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`llm_usage_log`](#llm_usage_log) | LLM 请求用量明细表 | 18 | 5 | ✅ |
| [`llm_usage_daily`](#llm_usage_daily) | LLM 用量日聚合表（用户维度） | 14 | 2 | ✅ |

## llm_usage_log

> LLM 请求用量明细表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | - |
| `request_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 请求唯一ID（uuid） |
| `user_id` | BIGINT | ✓ |  | NULL | - | 用户ID（NULL=匿名请求） |
| `username` | VARCHAR(64) | ✓ |  | NULL | - | 用户名快照 |
| `endpoint` | VARCHAR(64) | ✗ |  | - | - | 入口: /chat /chat/stream /api/approve /recommended_questions |
| `model` | VARCHAR(128) | ✓ |  | NULL | - | 产生用量的模型名 |
| `thread_id` | VARCHAR(64) | ✓ |  | NULL | - | 会话线程ID（关联原对话） |
| `intent` | VARCHAR(64) | ✓ |  | NULL | - | 意图预判结果 |
| `llm_call_count` | INT | ✓ |  | 0 | - | 本次请求 LLM 调用次数（含子Agent） |
| `prompt_tokens` | BIGINT | ✓ |  | 0 | - | 输入 token（含缓存命中） |
| `completion_tokens` | BIGINT | ✓ |  | 0 | - | 输出 token |
| `total_tokens` | BIGINT | ✓ |  | 0 | - | 总 token |
| `cache_hit_tokens` | BIGINT | ✓ |  | 0 | - | DeepSeek 缓存命中输入 token |
| `cache_miss_tokens` | BIGINT | ✓ |  | 0 | - | 未命中输入 token |
| `status` | VARCHAR(16) | ✓ |  | 'ok' | - | ok / error / partial |
| `error_msg` | VARCHAR(512) | ✓ |  | NULL | - | 异常摘要 |
| `elapsed_ms` | BIGINT | ✓ |  | 0 | - | 请求耗时（毫秒） |
| `created_at` | DATETIME(3) | ✓ |  | CURRENT_TIMESTAMP | - | 请求时间 |

- 索引 `uk_request_id`: UNIQUE (request_id)
- 索引 `idx_user_created`: (user_id, created_at)
- 索引 `idx_created_at`: (created_at)
- 索引 `idx_endpoint`: (endpoint)
- 索引 `idx_thread_id`: (thread_id)

## llm_usage_daily

> LLM 用量日聚合表（用户维度）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | - |
| `stat_date` | DATE | ✗ |  | - | - | 统计日期 |
| `user_id` | BIGINT | ✗ |  | 0 | - | 用户ID（0=匿名哨兵组） |
| `username` | VARCHAR(64) | ✓ |  | NULL | - | 用户名快照（最近一次写入） |
| `request_count` | INT | ✓ |  | 0 | - | 请求数 |
| `success_count` | INT | ✓ |  | 0 | - | 成功请求数 |
| `error_count` | INT | ✓ |  | 0 | - | 异常请求数 |
| `llm_call_count` | INT | ✓ |  | 0 | - | LLM 调用次数合计 |
| `prompt_tokens` | BIGINT | ✓ |  | 0 | - | 输入 token 合计 |
| `completion_tokens` | BIGINT | ✓ |  | 0 | - | 输出 token 合计 |
| `total_tokens` | BIGINT | ✓ |  | 0 | - | 总 token 合计 |
| `cache_hit_tokens` | BIGINT | ✓ |  | 0 | - | 缓存命中 token 合计 |
| `cache_miss_tokens` | BIGINT | ✓ |  | 0 | - | 未命中 token 合计 |
| `updated_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 最近更新时间 |

- 索引 `uk_date_user`: UNIQUE (stat_date, user_id)
- 索引 `idx_stat_date`: (stat_date)

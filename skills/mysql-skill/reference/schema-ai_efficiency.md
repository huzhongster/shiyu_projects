<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `ai_efficiency` 域表结构

- **引擎**: mysql　**表数**: 2
- **说明**: AI 人效价值分析（AI 协作的等效节省工时与价值流水）

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`ai_efficiency_record`](#ai_efficiency_record) | AI 人效价值明细表（每次 AI 协作一行） | 21 | 7 | ✅ |
| [`ai_efficiency_daily`](#ai_efficiency_daily) | AI 人效价值日聚合表（按 日+用户+维度） | 11 | 4 | ✅ |

## ai_efficiency_record

> AI 人效价值明细表（每次 AI 协作一行）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✗ | 🔴PRI | - |  auto_increment | 自增主键 |
| `event_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 事件唯一ID（uuid） |
| `source_type` | VARCHAR(32) | ✗ |  | 'conversation' | - | 来源: conversation/tool/skill/report |
| `user_id` | BIGINT | ✓ |  | NULL | - | 用户ID（NULL=匿名请求） |
| `username` | VARCHAR(64) | ✓ |  | NULL | - | 用户名快照 |
| `endpoint` | VARCHAR(64) | ✓ |  | NULL | - | 入口: /chat /chat/stream /api/approve /recommended_questions |
| `intent` | VARCHAR(64) | ✓ |  | NULL | - | 意图（root_cause/capacity/...） |
| `skill_name` | VARCHAR(128) | ✓ |  | NULL | - | 技能名（source_type=tool/skill 时有值） |
| `thread_id` | VARCHAR(64) | ✓ |  | NULL | - | 会话线程ID（关联原对话） |
| `request_id` | VARCHAR(64) | ✓ |  | NULL | - | 关联 llm_usage_log.request_id |
| `ai_elapsed_ms` | DECIMAL(14,2) | ✗ |  | 0.00 | - | AI 实际耗时(ms)，人效计算基数 |
| `multiplier` | DECIMAL(10,4) | ✗ |  | 0.0000 | - | 折算系数（AI 1 分钟 ≈ 人工 N 分钟） |
| `multiplier_key` | VARCHAR(64) | ✓ |  | NULL | - | 系数命中键: skill:x / intent:x / endpoint:x / default |
| `hourly_rate` | DECIMAL(10,4) | ✗ |  | 0.0000 | - | 工时单价(元/小时) |
| `saved_hours` | DECIMAL(12,4) | ✗ |  | 0.0000 | - | 等效节省工时(小时) |
| `saved_value` | DECIMAL(14,4) | ✗ |  | 0.0000 | - | 节省价值(元) |
| `currency` | VARCHAR(8) | ✗ |  | 'CNY' | - | 币种 |
| `capped` | TINYINT(1) | ✗ |  | 0 | - | 是否触发 max_saved_hours 封顶 |
| `status` | VARCHAR(16) | ✗ |  | 'ok' | - | ok/error |
| `metadata_json` | JSON | ✓ |  | NULL | - | 扩展元数据（技能列表/工具调用数等） |
| `created_at` | DATETIME | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |

- 索引 `PRIMARY`: UNIQUE (id)
- 索引 `uk_event_id`: UNIQUE (event_id)
- 索引 `idx_created_at`: (created_at)
- 索引 `idx_user_date`: (user_id, created_at)
- 索引 `idx_thread`: (thread_id)
- 索引 `idx_source_skill`: (source_type, skill_name)
- 索引 `idx_intent`: (intent)

## ai_efficiency_daily

> AI 人效价值日聚合表（按 日+用户+维度）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✗ | 🔴PRI | - |  auto_increment | 自增主键 |
| `stat_date` | DATE | ✗ |  | - | - | 统计日期 |
| `user_id` | BIGINT | ✗ |  | 0 | - | 用户ID（0=匿名哨兵） |
| `dimension` | VARCHAR(16) | ✗ |  | 'all' | - | 聚合维度: all/intent/skill/source |
| `dimension_value` | VARCHAR(128) | ✗ |  | '' | - | 维度取值（all 维度为空串） |
| `event_count` | INT | ✗ |  | 0 | - | AI 协作次数 |
| `total_elapsed_ms` | DECIMAL(18,2) | ✗ |  | 0.00 | - | AI 总耗时(ms) |
| `total_saved_hours` | DECIMAL(14,4) | ✗ |  | 0.0000 | - | 等效节省工时合计(小时) |
| `total_saved_value` | DECIMAL(16,4) | ✗ |  | 0.0000 | - | 节省价值合计(元) |
| `currency` | VARCHAR(8) | ✗ |  | 'CNY' | - | 币种 |
| `updated_at` | DATETIME | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `PRIMARY`: UNIQUE (id)
- 索引 `uk_date_user_dim`: UNIQUE (stat_date, user_id, dimension, dimension_value)
- 索引 `idx_stat_date`: (stat_date)
- 索引 `idx_dimension`: (dimension, dimension_value)

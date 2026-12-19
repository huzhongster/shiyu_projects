<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `conversation` 域表结构

- **引擎**: mysql　**表数**: 1
- **说明**: 对话历史归档（conversation_archive，从 SQLite 热库滚动归档）

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`conversation_archive`](#conversation_archive) | 对话历史归档表 | 8 | 5 | ✅ |

## conversation_archive

> 对话历史归档表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | - |
| `conversation_id` | VARCHAR(64) | ✗ |  | - | - | 会话ID（对应 thread_id） |
| `message_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 消息唯一ID |
| `role` | VARCHAR(16) | ✗ |  | - | - | 角色: user / assistant |
| `content` | LONGTEXT | ✗ |  | - | - | 消息正文 |
| `metadata_json` | JSON | ✓ |  | NULL | - | 扩展元数据（JSON格式） |
| `user_id` | INT | ✓ |  | NULL | - | 用户ID（关联 auth 用户表） |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | 消息创建时间 |

- 索引 `idx_conversation_id`: (conversation_id)
- 索引 `idx_created_at`: (created_at)
- 索引 `idx_role`: (role)
- 索引 `idx_user_id`: (user_id)
- 索引 `uk_message_id`: UNIQUE (message_id)

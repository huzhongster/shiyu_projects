<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `auth` 域表结构

- **引擎**: mysql　**表数**: 10
- **说明**: 用户/角色/菜单/权限/资产授权/审计（登录鉴权体系）

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`users`](#users) | 用户表 | 10 | 3 | ✅ |
| [`sms_verification_logs`](#sms_verification_logs) | 短信验证码记录表 | 7 | 2 | ✅ |
| [`menus`](#menus) | 前端菜单表 | 13 | 2 | ✅ |
| [`languages`](#languages) | 语言词条表 | 6 | 0 | ✅ |
| [`role_menus`](#role_menus) | 角色-菜单关联表 | 4 | 3 | ✅ |
| [`roles`](#roles) | 角色表 | 6 | 0 | ✅ |
| [`user_roles`](#user_roles) | 用户-角色关联表 | 4 | 3 | ✅ |
| [`assets`](#assets) | 资产注册表 | 9 | 2 | ✅ |
| [`role_asset_permissions`](#role_asset_permissions) | 角色-资产权限表 | 8 | 3 | ✅ |
| [`access_audit_log`](#access_audit_log) | 访问审计日志表 | 9 | 3 | ✅ |

## users

> 用户表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | - |
| `username` | VARCHAR(64) | ✗ | 🟡UNI | - | - | - |
| `password_hash` | VARCHAR(256) | ✗ |  | - | - | - |
| `phone` | VARCHAR(20) | ✓ |  | '' | - | 手机号，用于短信验证码登录 |
| `email` | VARCHAR(128) | ✓ |  | '' | - | 邮箱 |
| `enterprise` | VARCHAR(128) | ✓ |  | '' | - | 企业/公司名称 |
| `role` | VARCHAR(32) | ✓ |  | 'operator' | - | 角色: admin / operator / viewer |
| `is_active` | TINYINT(1) | ✓ |  | 1 | - | 1=启用 0=禁用 |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |
| `updated_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | - |

- 索引 `idx_username`: (username)
- 索引 `idx_phone`: (phone)
- 索引 `idx_enterprise`: (enterprise)

## sms_verification_logs

> 短信验证码记录表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | - |
| `phone` | VARCHAR(20) | ✗ |  | - | - | 手机号 |
| `code` | VARCHAR(10) | ✗ |  | - | - | 验证码 |
| `purpose` | VARCHAR(32) | ✓ |  | 'login' | - | 用途: login / reset_password |
| `expires_at` | DATETIME | ✗ |  | - | - | 过期时间 |
| `is_used` | TINYINT(1) | ✓ |  | 0 | - | 0=未使用 1=已使用 |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |

- 索引 `idx_phone_purpose`: (phone, purpose)
- 索引 `idx_expires_at`: (expires_at)

## menus

> 前端菜单表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INT | ✓ | 🔴PRI | - |  auto_increment | - |
| `code` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 菜单编码（唯一） |
| `name_zh` | VARCHAR(128) | ✗ |  | '' | - | 中文名称 |
| `name_en` | VARCHAR(128) | ✗ |  | '' | - | 英文名称 |
| `file_path` | VARCHAR(512) | ✗ |  | '' | - | 前端路由/文件路径 |
| `menu_group` | VARCHAR(64) | ✗ |  | '' | - | 菜单分组 |
| `desc_zh` | VARCHAR(512) | ✗ |  | '' | - | 中文描述 |
| `desc_en` | VARCHAR(512) | ✗ |  | '' | - | 英文描述 |
| `icon` | VARCHAR(128) | ✗ |  | '' | - | 图标标识 |
| `sort_order` | INT | ✗ |  | 0 | - | 排序值（小在前） |
| `is_active` | TINYINT(1) | ✗ |  | 1 | - | 1=启用 0=停用 |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |
| `updated_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | - |

- 索引 `idx_menu_group`: (menu_group)
- 索引 `idx_is_active`: (is_active)

## languages

> 语言词条表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INT | ✓ | 🔴PRI | - |  auto_increment | - |
| `code` | VARCHAR(128) | ✗ | 🟡UNI | - | - | 词条编码（唯一） |
| `text_zh` | VARCHAR(512) | ✗ |  | '' | - | 中文 |
| `text_en` | VARCHAR(512) | ✗ |  | '' | - | 英文 |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |
| `updated_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | - |


## role_menus

> 角色-菜单关联表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INT | ✓ | 🔴PRI | - |  auto_increment | - |
| `role_id` | INT | ✗ |  | - | - | 关联 roles.id |
| `menu_id` | INT | ✗ |  | - | - | 关联 menus.id |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |

- 索引 `uk_role_menu`: UNIQUE (role_id, menu_id)
- 索引 `idx_role_id`: (role_id)
- 索引 `idx_menu_id`: (menu_id)
- 外键 `role_id` → `roles.`id` ON DELETE CASCADE
- 外键 `menu_id` → `menus.`id` ON DELETE CASCADE

## roles

> 角色表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INT | ✓ | 🔴PRI | - |  auto_increment | - |
| `name` | VARCHAR(32) | ✗ | 🟡UNI | - | - | 角色名: admin / analyst / operator / viewer |
| `description` | VARCHAR(255) | ✓ |  | '' | - | 角色描述 |
| `is_system` | TINYINT(1) | ✓ |  | 0 | - | 1=系统内置角色（不可删除） |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |
| `updated_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | - |


## user_roles

> 用户-角色关联表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INT | ✓ | 🔴PRI | - |  auto_increment | - |
| `user_id` | BIGINT | ✗ |  | - | - | 关联 users.id |
| `role_id` | INT | ✗ |  | - | - | 关联 roles.id |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |

- 索引 `uk_user_role`: UNIQUE (user_id, role_id)
- 索引 `idx_user_id`: (user_id)
- 索引 `idx_role_id`: (role_id)
- 外键 `user_id` → `users.`id` ON DELETE CASCADE
- 外键 `role_id` → `roles.`id` ON DELETE CASCADE

## assets

> 资产注册表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INT | ✓ | 🔴PRI | - |  auto_increment | - |
| `name` | VARCHAR(128) | ✗ |  | - | - | 资产名称（展示用） |
| `asset_type` | VARCHAR(32) | ✗ |  | - | - | 类型: database_table \| file_directory \| file_path |
| `asset_identifier` | VARCHAR(512) | ✗ |  | - | - | 资产标识（表名或目录绝对路径） |
| `description` | VARCHAR(512) | ✓ |  | '' | - | 描述 |
| `is_sensitive` | TINYINT(1) | ✓ |  | 0 | - | 1=敏感资产 |
| `metadata_json` | JSON | ✓ |  | NULL | - | 扩展元数据 |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |
| `updated_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | - |

- 索引 `uk_asset`: UNIQUE (asset_type, asset_identifier)
- 索引 `idx_asset_type`: (asset_type)

## role_asset_permissions

> 角色-资产权限表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | INT | ✓ | 🔴PRI | - |  auto_increment | - |
| `role_id` | INT | ✗ |  | - | - | 关联 roles.id |
| `asset_id` | INT | ✗ |  | - | - | 关联 assets.id |
| `can_read` | TINYINT(1) | ✓ |  | 0 | - | 1=可读 |
| `can_write` | TINYINT(1) | ✓ |  | 0 | - | 1=可写 |
| `can_admin` | TINYINT(1) | ✓ |  | 0 | - | 1=可管理（删除/修改资产） |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |
| `updated_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | - |

- 索引 `uk_role_asset`: UNIQUE (role_id, asset_id)
- 索引 `idx_role_id`: (role_id)
- 索引 `idx_asset_id`: (asset_id)
- 外键 `role_id` → `roles.`id` ON DELETE CASCADE
- 外键 `asset_id` → `assets.`id` ON DELETE CASCADE

## access_audit_log

> 访问审计日志表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | - |
| `user_id` | BIGINT | ✗ |  | - | - | 用户ID |
| `username` | VARCHAR(64) | ✓ |  | '' | - | 用户名（冗余，便于查询） |
| `asset_type` | VARCHAR(32) | ✓ |  | '' | - | 资产类型 |
| `asset_name` | VARCHAR(256) | ✓ |  | '' | - | 资产标识 |
| `action` | VARCHAR(16) | ✗ |  | - | - | READ \| WRITE \| ADMIN \| DENIED |
| `detail` | TEXT | ✓ |  | NULL | - | 详细信息（SQL语句/文件路径等） |
| `ip_address` | VARCHAR(64) | ✓ |  | '' | - | 客户端IP |
| `created_at` | DATETIME | ✓ |  | CURRENT_TIMESTAMP | - | - |

- 索引 `idx_user_id`: (user_id)
- 索引 `idx_action`: (action)
- 索引 `idx_created_at`: (created_at)

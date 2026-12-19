# DeepAgent PLC 权限管理系统 — 前端接口对接技术文档

> **版本**: v2.0
> **更新日期**: 2026-06-06
> **Base URL**: `http://<host>:8000`
> **适用对象**: 前端工程师 / 客户端开发者

---

## 目录

1. [认证说明](#1-认证说明)
2. [前置概念：数据模型](#2-前置概念数据模型)
3. [API 端点总览](#3-api-端点总览)
4. [接口详细说明](#4-接口详细说明)
   - [4.1 资产管理](#41-资产管理)
   - [4.2 角色管理](#42-角色管理)
   - [4.3 权限分配](#43-权限分配)
   - [4.4 用户-角色关联](#44-用户-角色关联)
   - [4.5 审计日志](#45-审计日志)
   - [4.6 菜单管理](#46-菜单管理)
   - [4.7 角色-菜单关联](#47-角色-菜单关联)
   - [4.8 语言词条管理（i18n）](#48-语言词条管理i18n)
5. [前端页面设计建议](#5-前端页面设计建议)
6. [错误处理](#6-错误处理)
7. [附录：预置种子数据](#7-附录预置种子数据)

---

## 1. 认证说明

### 1.1 获取 Token

所有 API 调用需携带 JWT Token。通过登录接口获取：

```http
POST /auth/login/password
Content-Type: application/json

{
  "username": "admin",
  "password": "your_password"
}
```

**返回**（登录成功后会**根据用户角色返回过滤后的菜单列表**，前端可直接据此渲染左侧菜单）：

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 86400,
  "user": {
    "id": 1,
    "username": "admin",
    "role": "admin",
    "phone": "",
    "email": ""
  },
  "roles": ["admin"],
  "menus": [
    {
      "id": 1,
      "code": "dashboard",
      "name_zh": "首页看板",
      "name_en": "Dashboard",
      "file_path": "/dashboard",
      "menu_group": "概览",
      "desc_zh": "系统总览看板",
      "desc_en": "System overview dashboard",
      "icon": "dashboard",
      "sort_order": 10,
      "is_active": 1,
      "created_at": "2026-06-06 10:00:00",
      "updated_at": "2026-06-06 10:00:00"
    }
  ]
}
```

> 💡 **菜单过滤逻辑**：
> - `admin` 角色 → 返回所有 **启用** 菜单
> - 其他角色 → 返回用户所有角色关联菜单的 **并集**（去重，按 `sort_order` 排序）
> - 登录后也可随时调用 `GET /api/menus/me/list` 重新获取当前用户菜单

### 1.2 请求头

所有后续请求在 `Authorization` 头中携带 Token：

```http
Authorization: Bearer eyJhbGciOiJIUzI1NiIs...
```

### 1.3 权限分级

| 端点类型 | 所需角色 | 说明 |
|---------|---------|------|
| `GET` 查询类 | 任意已认证用户 | 普通用户可查看已有配置 |
| `POST/PUT/DELETE` 修改类 | `admin` | 仅管理员可增删改 |

---

## 2. 前置概念：数据模型

```mermaid
erDiagram
    ROLES ||--o{ USER_ROLES : "多对多"
    USERS ||--o{ USER_ROLES : "多对多"
    ROLES ||--o{ ROLE_ASSET_PERMISSIONS : "一对多"
    ASSETS ||--o{ ROLE_ASSET_PERMISSIONS : "一对多"
    ROLES ||--o{ ROLE_MENUS : "多对多"
    MENUS ||--o{ ROLE_MENUS : "多对多"

    ROLES {
        int id PK
        string name "角色名: admin/analyst/operator/viewer"
        string description
        int is_system "1=内置角色不可删除"
    }

    ASSETS {
        int id PK
        string name "资产显示名称"
        string asset_type "database_table | file_directory"
        string asset_identifier "表名 或 目录绝对路径"
        string description
        int is_sensitive "1=敏感资产"
    }

    ROLE_ASSET_PERMISSIONS {
        int id PK
        int role_id FK
        int asset_id FK
        int can_read "0/1"
        int can_write "0/1"
        int can_admin "0/1"
    }

    USER_ROLES {
        int id PK
        int user_id FK
        int role_id FK
    }

    MENUS {
        int id PK
        string code "菜单编码(唯一)"
        string name_zh "中文名"
        string name_en "英文名"
        string file_path "前端路由/文件路径"
        string menu_group "分组"
        string desc_zh "中文描述"
        string desc_en "英文描述"
        string icon "图标"
        int sort_order "排序"
        int is_active "1=启用"
    }

    ROLE_MENUS {
        int id PK
        int role_id FK
        int menu_id FK
    }

    LANGUAGES {
        int id PK
        string code "词条编码(唯一)"
        string text_zh "中文"
        string text_en "英文"
    }
```

**核心权限模型**：一个用户 → 拥有多个角色 → 每个角色对多个资产有 **(读, 写, 管理)** 三种独立权限 → 取所有角色中的最高权限作为最终权限。

**菜单模型**：一个用户 → 拥有多个角色 → 每个角色关联多个菜单 → 登录时合并去重返回过滤后的菜单列表（`admin` 见全部启用菜单）。

---

## 3. API 端点总览

```
基础路径: /api（认证相关为 /auth）

认证 (Auth)
  POST   /auth/login/password            用户名+密码登录（返回 token + roles + menus）
  POST   /auth/login/sms/verify          短信验证码登录（返回 token + roles + menus）

资产管理 (Assets)
  GET    /api/assets                     列出所有资产
  POST   /api/assets                     注册新资产          [admin]
  PUT    /api/assets/{asset_id}          更新资产            [admin]
  DELETE /api/assets/{asset_id}          删除资产            [admin]

角色管理 (Roles)
  GET    /api/roles                      列出所有角色
  POST   /api/roles                      创建角色            [admin]
  PUT    /api/roles/{role_id}            更新角色            [admin]
  DELETE /api/roles/{role_id}            删除角色            [admin]

权限分配 (Permissions)
  GET    /api/roles/{role_id}/permissions                    查看角色权限
  PUT    /api/roles/{role_id}/permissions                    批量更新角色权限    [admin]
  POST   /api/roles/{role_id}/permissions/{asset_id}         添加/更新单个权限   [admin]
  DELETE /api/roles/{role_id}/permissions/{asset_id}         移除单个权限        [admin]

用户-角色关联 (User-Roles)
  GET    /api/users                       列出所有用户        [admin]
  GET    /api/users/{user_id}/roles       查看用户角色
  PUT    /api/users/{user_id}/roles       设置用户角色        [admin]

审计日志 (Audit)
  GET    /api/audit/access-logs           查询访问审计日志    [admin]

菜单管理 (Menus)
  GET    /api/menus                       列出所有菜单
  GET    /api/menus/{menu_id}             获取菜单详情
  POST   /api/menus                       创建菜单            [admin]
  PUT    /api/menus/{menu_id}             更新菜单            [admin]
  DELETE /api/menus/{menu_id}             删除菜单            [admin]
  GET    /api/menus/me/list               获取当前用户可见菜单（按角色过滤）

角色-菜单关联 (Role-Menus)
  GET    /api/roles/{role_id}/menus       查看角色已分配菜单
  PUT    /api/roles/{role_id}/menus       设置角色菜单        [admin]

语言词条管理 (Languages / i18n)
  GET    /api/languages                   列出/搜索语言词条
  GET    /api/languages/{lang_id}         获取词条详情
  POST   /api/languages                   创建语言词条        [admin]
  PUT    /api/languages/{lang_id}         更新语言词条        [admin]
  DELETE /api/languages/{lang_id}         删除语言词条        [admin]
```

---

## 4. 接口详细说明

### 4.1 资产管理

#### 4.1.1 列出所有资产

> **GET** `/api/assets`

**查询参数**：

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `asset_type` | string | 否 | 筛选类型：`database_table` 或 `file_directory` |

**调用示例**：

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/assets?asset_type=database_table"
```

**响应格式**：

```json
{
  "success": true,
  "total": 23,
  "data": [
    {
      "id": 1,
      "name": "OEE生产记录",
      "asset_type": "database_table",
      "asset_identifier": "oee_production_records",
      "description": "OEE产能/效率原始数据",
      "is_sensitive": 1,
      "created_at": "2026-06-01 10:00:00",
      "updated_at": "2026-06-01 10:00:00"
    }
  ]
}
```

#### 4.1.2 注册新资产 **[admin]**

> **POST** `/api/assets`

**请求体**：

```json
{
  "name": "新数据表",
  "asset_type": "database_table",
  "asset_identifier": "new_table_name",
  "description": "这是新注册的数据库表",
  "is_sensitive": 0
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `name` | string | ✅ | 资产名称，1-128字符 |
| `asset_type` | string | ✅ | `database_table` / `file_directory` / `file_path` |
| `asset_identifier` | string | ✅ | 表名（database_table）或绝对路径（file_directory） |
| `description` | string | 否 | 描述，最长512字符 |
| `is_sensitive` | int | 否 | 0=普通, 1=敏感资产，默认0 |

**成功响应** (200)：

```json
{ "success": true, "asset_id": 24 }
```

#### 4.1.3 更新资产 **[admin]**

> **PUT** `/api/assets/{asset_id}`

**请求体**（所有字段可选）：

```json
{ "name": "更新后的名称", "description": "更新后的描述", "is_sensitive": 1 }
```

#### 4.1.4 删除资产 **[admin]**

> **DELETE** `/api/assets/{asset_id}`

> ⚠️ 删除资产时会级联删除所有角色对该资产的权限。

---

### 4.2 角色管理

#### 4.2.1 列出所有角色

> **GET** `/api/roles`

```json
{
  "success": true,
  "total": 4,
  "data": [
    {
      "id": 1,
      "name": "admin",
      "description": "系统管理员，拥有所有资产的全部权限",
      "is_system": 1,
      "created_at": "2026-06-01 10:00:00",
      "updated_at": "2026-06-01 10:00:00"
    }
  ]
}
```

> ⚠️ `is_system: 1` 的角色为系统内置角色，**前端应禁用删除按钮**。

#### 4.2.2 创建角色 **[admin]**

> **POST** `/api/roles`

```json
{ "name": "quality_inspector", "description": "质量检验员，可读写质检相关数据" }
```

#### 4.2.3 更新角色 **[admin]**

> **PUT** `/api/roles/{role_id}`

#### 4.2.4 删除角色 **[admin]**

> **DELETE** `/api/roles/{role_id}`

> ⚠️ 系统内置角色（`is_system: 1`）不可删除，会返回 400 错误。

---

### 4.3 权限分配

#### 4.3.1 查看角色所有权限

> **GET** `/api/roles/{role_id}/permissions`

```json
{
  "success": true,
  "data": [
    {
      "id": 10,
      "role_id": 2,
      "asset_id": 1,
      "asset_name": "OEE生产记录",
      "asset_type": "database_table",
      "asset_identifier": "oee_production_records",
      "can_read": 1,
      "can_write": 1,
      "can_admin": 0
    }
  ],
  "matrix": {
    "oee_production_records": {"can_read": true, "can_write": true, "can_admin": false}
  }
}
```

#### 4.3.2 批量更新角色权限 **[admin]**

> **PUT** `/api/roles/{role_id}/permissions`

⚠️ **覆盖式更新**：先删除该角色所有现有权限，再批量插入。

```json
{
  "permissions": [
    {"asset_id": 1, "can_read": 1, "can_write": 1, "can_admin": 0},
    {"asset_id": 2, "can_read": 1, "can_write": 0, "can_admin": 0}
  ]
}
```

#### 4.3.3 添加/更新单个权限 **[admin]**

> **POST** `/api/roles/{role_id}/permissions/{asset_id}`

```json
{ "asset_id": 3, "can_read": 1, "can_write": 1, "can_admin": 0 }
```

#### 4.3.4 移除单个权限 **[admin]**

> **DELETE** `/api/roles/{role_id}/permissions/{asset_id}`

---

### 4.4 用户-角色关联

#### 4.4.1 列出所有用户 **[admin]**

> **GET** `/api/users`

**查询参数**：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|------|
| `page` | int | 否 | 1 | 页码，从1开始 |
| `page_size` | int | 否 | 20 | 每页条数，1-200 |

**调用示例**：

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/users?page=1&page_size=20"
```

**响应格式**（分页）：

```json
{
  "success": true,
  "data": [
    {
      "id": 1,
      "username": "admin",
      "phone": "13800000000",
      "email": "admin@example.com",
      "role": "admin",
      "is_active": 1,
      "created_at": "2026-06-01 10:00:00",
      "updated_at": "2026-06-01 10:00:00"
    }
  ],
  "total": 5,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```

> 💡 该接口返回用户基础信息（不含密码哈希），可用于「用户管理」「用户角色分配」页面的用户列表展示。

#### 4.4.2 查看用户的所有角色

> **GET** `/api/users/{user_id}/roles`

```json
{
  "success": true,
  "role_names": ["analyst", "operator"],
  "data": [
    {
      "role_id": 2,
      "role_name": "analyst",
      "role_description": "数据分析师...",
      "assigned_at": "2026-06-01 10:00:00"
    }
  ]
}
```

#### 4.4.3 设置用户角色 **[admin]**

> **PUT** `/api/users/{user_id}/roles`

⚠️ **覆盖式更新**：先删除该用户所有现有角色，再重新设置。

```json
{ "role_ids": [2, 3] }
```

> 💡 修改用户角色后，该用户**下次登录或调用 `/api/menus/me/list`** 时菜单会随之变化。

---

### 4.5 审计日志 **[admin]**

> **GET** `/api/audit/access-logs`

**查询参数**：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|------|
| `user_id` | int | 否 | 0(全部) | 按用户ID筛选 |
| `action` | string | 否 | ""(全部) | READ / WRITE / ADMIN / DENIED |
| `start_date` | string | 否 | "" | 开始日期 `YYYY-MM-DD` |
| `end_date` | string | 否 | "" | 结束日期 `YYYY-MM-DD` |
| `page` | int | 否 | 1 | 页码，从1开始 |
| `page_size` | int | 否 | 50 | 每页条数，1-200 |

```json
{
  "success": true,
  "data": [
    {
      "id": 42,
      "user_id": 5,
      "username": "zhangsan",
      "asset_type": "database_table",
      "asset_name": "users",
      "action": "DENIED",
      "detail": "SQL: SELECT * FROM users | Reason: 无权读取数据库表: users",
      "ip_address": "192.168.1.100",
      "created_at": "2026-06-05 14:32:10"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

---

### 4.6 菜单管理

前端左侧导航菜单的数据来源。菜单字段包含 **编码、中文名、英文名、文件路径、分组、中文描述、英文描述、图标**。

#### 4.6.1 列出所有菜单

> **GET** `/api/menus`

**查询参数**：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|------|
| `menu_group` | string | 否 | "" | 按分组筛选 |
| `only_active` | bool | 否 | false | 仅返回启用菜单（`is_active=1`） |

**调用示例**：

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/menus?only_active=true"
```

**响应格式**：

```json
{
  "success": true,
  "data": [
    {
      "id": 1,
      "code": "dashboard",
      "name_zh": "首页看板",
      "name_en": "Dashboard",
      "file_path": "/dashboard",
      "menu_group": "概览",
      "desc_zh": "系统总览看板",
      "desc_en": "System overview dashboard",
      "icon": "dashboard",
      "sort_order": 10,
      "is_active": 1,
      "created_at": "2026-06-06 10:00:00",
      "updated_at": "2026-06-06 10:00:00"
    }
  ]
}
```

#### 4.6.2 获取菜单详情

> **GET** `/api/menus/{menu_id}`

```json
{ "success": true, "data": { "id": 1, "code": "dashboard", "...": "..." } }
```

#### 4.6.3 创建菜单 **[admin]**

> **POST** `/api/menus`

**请求体**：

```json
{
  "code": "report_center",
  "name_zh": "报表中心",
  "name_en": "Report Center",
  "file_path": "/reports",
  "menu_group": "分析",
  "desc_zh": "各类分析报表",
  "desc_en": "Analysis reports",
  "icon": "chart",
  "sort_order": 45,
  "is_active": 1
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `code` | string | ✅ | 菜单编码，1-64字符，**唯一** |
| `name_zh` | string | 否 | 中文名，最长128字符 |
| `name_en` | string | 否 | 英文名，最长128字符 |
| `file_path` | string | 否 | 前端路由/文件路径，最长512字符 |
| `menu_group` | string | 否 | 分组，最长64字符 |
| `desc_zh` | string | 否 | 中文描述，最长512字符 |
| `desc_en` | string | 否 | 英文描述，最长512字符 |
| `icon` | string | 否 | 图标标识，最长128字符 |
| `sort_order` | int | 否 | 排序值（小在前），默认0 |
| `is_active` | int | 否 | 0=停用, 1=启用，默认1 |

**成功响应** (200)：

```json
{ "success": true, "menu_id": 11 }
```

**失败响应** (400)：

```json
{ "detail": "菜单编码 'report_center' 已存在" }
```

#### 4.6.4 更新菜单 **[admin]**

> **PUT** `/api/menus/{menu_id}`

**请求体**（所有字段可选，仅传需要修改的字段）：

```json
{ "name_zh": "报表中心(新)", "sort_order": 46, "is_active": 0 }
```

#### 4.6.5 删除菜单 **[admin]**

> **DELETE** `/api/menus/{menu_id}`

> ⚠️ 删除菜单时会级联删除所有角色对该菜单的关联（`role_menus`）。

#### 4.6.6 获取当前用户可见菜单（核心）

> **GET** `/api/menus/me/list`

根据**当前登录用户的角色**返回过滤后的菜单列表，前端可用于刷新菜单（与登录响应中的 `menus` 一致）。

**调用示例**：

```bash
curl -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/menus/me/list"
```

**响应格式**：

```json
{
  "success": true,
  "data": [
    { "id": 1, "code": "dashboard", "name_zh": "首页看板", "file_path": "/dashboard", "...": "..." },
    { "id": 2, "code": "root_cause", "name_zh": "根因分析", "file_path": "/analysis/root-cause", "...": "..." }
  ]
}
```

> 💡 `admin` 角色返回全部启用菜单；其他角色返回其所有角色关联菜单的并集（去重 + 按 `sort_order` 排序）。

---

### 4.7 角色-菜单关联

配置"哪个角色能看到哪些菜单"。

#### 4.7.1 查看角色已分配菜单

> **GET** `/api/roles/{role_id}/menus`

**响应格式**（返回菜单 ID 列表，方便前端回填 checkbox）：

```json
{ "success": true, "data": [1, 2, 3, 4, 5] }
```

#### 4.7.2 设置角色菜单 **[admin]**

> **PUT** `/api/roles/{role_id}/menus`

⚠️ **覆盖式更新**：先删除该角色所有现有菜单关联，再按请求体重新设置。

**请求体**：

```json
{ "menu_ids": [1, 2, 3] }
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `menu_ids` | int[] | ✅ | 菜单ID列表（传空数组 `[]` 可清除该角色所有菜单） |

**响应**：

```json
{ "success": true }
```

---

### 4.8 语言词条管理（i18n）

多语言词条的增删改查。词条字段：**编码、中文、英文**。

#### 4.8.1 列出/搜索语言词条

> **GET** `/api/languages`

**查询参数**：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|------|------|
| `keyword` | string | 否 | "" | 按 编码/中文/英文 模糊搜索 |

**响应格式**：

```json
{
  "success": true,
  "data": [
    {
      "id": 1,
      "code": "common.confirm",
      "text_zh": "确认",
      "text_en": "Confirm",
      "created_at": "2026-06-06 10:00:00",
      "updated_at": "2026-06-06 10:00:00"
    }
  ]
}
```

> 💡 前端可一次性拉取全部词条，组装成 `{ [code]: { zh, en } }` 字典供 i18n 框架使用。

#### 4.8.2 获取词条详情

> **GET** `/api/languages/{lang_id}`

#### 4.8.3 创建语言词条 **[admin]**

> **POST** `/api/languages`

```json
{ "code": "menu.report", "text_zh": "报表", "text_en": "Report" }
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `code` | string | ✅ | 词条编码，1-128字符，**唯一** |
| `text_zh` | string | 否 | 中文，最长512字符 |
| `text_en` | string | 否 | 英文，最长512字符 |

**成功响应**：

```json
{ "success": true, "language_id": 10 }
```

**失败响应** (400)：

```json
{ "detail": "词条编码 'menu.report' 已存在" }
```

#### 4.8.4 更新语言词条 **[admin]**

> **PUT** `/api/languages/{lang_id}`

**请求体**（所有字段可选）：

```json
{ "text_zh": "报表(新)", "text_en": "Reports" }
```

#### 4.8.5 删除语言词条 **[admin]**

> **DELETE** `/api/languages/{lang_id}`

---

## 5. 前端页面设计建议

### 5.1 角色列表页 (`/admin/roles`)

```
┌─────────────────────────────────────────────────┐
│  角色管理                          [+ 创建角色]   │
├──────────┬────────────────┬──────────┬──────────┤
│ 角色名称  │ 描述            │ 类型      │ 操作     │
├──────────┼────────────────┼──────────┼──────────┤
│ admin    │ 系统管理员...    │ 🔒内置    │ 权限/菜单 │
│ analyst  │ 数据分析师...    │ 🔒内置    │ 权限/菜单 │
└──────────┴────────────────┴──────────┴──────────┘
```

**交互逻辑**：
- 调用 `GET /api/roles` 获取列表
- 内置角色（`is_system: 1`）显示🔒图标，"删除"按钮置灰
- 行内操作提供"编辑权限"和"分配菜单"两个入口

### 5.2 权限矩阵编辑页 (`/admin/roles/{role_id}/permissions`)

**交互逻辑**：
1. 并行调用 `GET /api/assets` + `GET /api/roles/{role_id}/permissions`
2. 用 `matrix` 字段回填 checkbox
3. 保存时调用 `PUT /api/roles/{role_id}/permissions`

### 5.3 用户角色分配 (`/admin/users/{user_id}/roles`)

**交互逻辑**：
1. `GET /api/users` 拉取用户列表（分页），供选择目标用户
2. `GET /api/users/{user_id}/roles` + `GET /api/roles`
3. 用 `role_names` 回填复选框
4. 保存时 `PUT /api/users/{user_id}/roles`

### 5.4 审计日志页 (`/admin/audit`)

- 调用 `GET /api/audit/access-logs` 带分页和筛选参数
- `action=DENIED` 的行用红色高亮

### 5.5 菜单管理页 (`/admin/menus`)

```
┌──────────────────────────────────────────────────────────────┐
│  菜单管理                                       [+ 新建菜单]   │
├──────────┬──────────┬──────────┬────────┬────────┬──────────┤
│ 编码      │ 中文名    │ 英文名    │ 分组    │ 路径    │ 操作     │
├──────────┼──────────┼──────────┼────────┼────────┼──────────┤
│ dashboard│ 首页看板  │ Dashboard│ 概览    │/dashbd │ 编辑/删除 │
│ capacity │ 产能分析  │ Capacity │ 分析    │/cap.   │ 编辑/删除 │
└──────────┴──────────┴──────────┴────────┴────────┴──────────┘
```

**交互逻辑**：
- 调用 `GET /api/menus` 获取全部菜单列表
- "新建" → 弹窗填写表单 → `POST /api/menus`
- 行内"编辑" → `PUT /api/menus/{id}`，"删除" → `DELETE /api/menus/{id}`
- 可用 `is_active` 开关控制菜单启用/停用

### 5.6 角色菜单分配页 (`/admin/roles/{role_id}/menus`)

```
┌───────────────────────────────────────────┐
│  分配菜单: analyst              [保存]      │
├───────────────────────────────────────────┤
│  概览                                       │
│    ☑ 首页看板 (dashboard)                  │
│  分析                                       │
│    ☑ 根因分析 (root_cause)                 │
│    ☑ 产能分析 (capacity)                   │
│    ☐ 数据查询 (data_query)                 │
│  系统管理                                   │
│    ☐ 角色管理 (admin_roles)                │
└───────────────────────────────────────────┘
```

**交互逻辑**：
1. 并行调用 `GET /api/menus`（全部菜单）+ `GET /api/roles/{role_id}/menus`（已分配菜单ID）
2. 用已分配 ID 列表回填 checkbox，可按 `menu_group` 分组展示
3. 保存时调用 `PUT /api/roles/{role_id}/menus` 传入选中的 `menu_ids`

### 5.7 语言词条管理页 (`/admin/languages`)

```
┌──────────────────────────────────────────────────────┐
│  语言管理            搜索:[____]      [+ 新建词条]     │
├────────────────────┬────────────┬───────────┬────────┤
│ 编码                │ 中文        │ 英文       │ 操作   │
├────────────────────┼────────────┼───────────┼────────┤
│ common.confirm     │ 确认        │ Confirm   │ 编辑/删除│
│ common.cancel      │ 取消        │ Cancel    │ 编辑/删除│
└────────────────────┴────────────┴───────────┴────────┘
```

**交互逻辑**：
- 调用 `GET /api/languages?keyword=xxx` 搜索/列表
- "新建" → `POST /api/languages`；"编辑" → `PUT /api/languages/{id}`；"删除" → `DELETE /api/languages/{id}`

### 5.8 登录后菜单渲染（核心）

```
登录 (POST /auth/login/password)
   │
   ├── 保存 access_token 到 localStorage
   ├── 读取响应中的 menus 字段
   └── 按 menu_group 分组渲染左侧导航
         │
         └── 切换语言时，用 name_zh / name_en 切换菜单显示文案
```

**交互逻辑**：
1. 登录成功后直接使用响应里的 `menus`（无需再次请求）
2. 也可在路由守卫中调用 `GET /api/menus/me/list` 重新拉取（如角色变更后）
3. 国际化：菜单项根据当前语言显示 `name_zh` 或 `name_en`，配合 `/api/languages` 词条字典

---

## 6. 错误处理

### 6.1 HTTP 状态码

| 状态码 | 含义 | 常见场景 |
|--------|------|---------|
| 200 | 成功 | 正常响应 |
| 400 | 请求参数错误 | 角色名/菜单编码/词条编码重复、资产已存在、删除系统内置角色 |
| 401 | 未认证 | Token 过期或无效 |
| 403 | 无权限 | 非 admin 用户尝试修改 |
| 404 | 资源不存在 | 菜单/词条 ID 不存在 |
| 422 | 请求体校验失败 | 必填字段缺失、类型错误 |
| 500 | 服务器内部错误 | 数据库连接失败等 |

### 6.2 错误响应格式

```json
{ "detail": "错误描述信息" }
```

### 6.3 前端推荐处理

```typescript
axios.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      router.push('/login');
      message.error('登录已过期，请重新登录');
    } else if (error.response?.status === 403) {
      message.error('您没有执行此操作的权限');
    } else {
      message.error(error.response?.data?.detail || '请求失败');
    }
    return Promise.reject(error);
  }
);
```

---

## 7. 附录：预置种子数据

### 7.1 预置角色

| ID | 角色名 | 描述 | 可删除 |
|----|--------|------|--------|
| 1 | `admin` | 系统管理员，拥有所有资产的全部权限 | ❌ |
| 2 | `analyst` | 数据分析师，可读写业务数据 | ❌ |
| 3 | `operator` | 产线操作员，业务数据只读 | ❌ |
| 4 | `viewer` | 只读观察者，仅非敏感汇总数据 | ❌ |

### 7.2 预置菜单（10个）

| 编码 | 中文名 | 英文名 | 路径 | 分组 | 图标 |
|------|--------|--------|------|------|------|
| `dashboard` | 首页看板 | Dashboard | `/dashboard` | 概览 | dashboard |
| `root_cause` | 根因分析 | Root Cause | `/analysis/root-cause` | 分析 | alert |
| `capacity` | 产能分析 | Capacity | `/analysis/capacity` | 分析 | chart |
| `data_query` | 数据查询 | Data Query | `/analysis/query` | 分析 | search |
| `conversations` | 对话历史 | Conversations | `/conversations` | 记录 | history |
| `admin_roles` | 角色管理 | Roles | `/admin/roles` | 系统管理 | team |
| `admin_users` | 用户管理 | Users | `/admin/users` | 系统管理 | user |
| `admin_menus` | 菜单管理 | Menus | `/admin/menus` | 系统管理 | menu |
| `admin_languages` | 语言管理 | Languages | `/admin/languages` | 系统管理 | global |
| `admin_audit` | 审计日志 | Audit Logs | `/admin/audit` | 系统管理 | file-text |

### 7.3 各角色默认可见菜单

| 角色 | 可见菜单 |
|------|---------|
| **admin** | 全部菜单（启用） |
| **analyst** | dashboard, root_cause, capacity, data_query, conversations |
| **operator** | dashboard, root_cause, capacity, conversations |
| **viewer** | dashboard, capacity, conversations |

### 7.4 预置语言词条（部分）

| 编码 | 中文 | 英文 |
|------|------|------|
| `common.confirm` | 确认 | Confirm |
| `common.cancel` | 取消 | Cancel |
| `common.save` | 保存 | Save |
| `common.delete` | 删除 | Delete |
| `common.edit` | 编辑 | Edit |
| `login.title` | 登录 | Login |
| `menu.dashboard` | 首页看板 | Dashboard |
| `menu.analysis` | 分析 | Analysis |
| `menu.system` | 系统管理 | System |

### 7.5 预置数据库表资产（16个）

| 资产名称 | 表名 | 敏感 |
|---------|------|------|
| OEE生产记录 | `oee_production_records` | ✅ |
| OEE停机事件 | `oee_downtime_events` | ✅ |
| OEE质量检测 | `oee_quality_inspections` | ✅ |
| OEE日报汇总 | `oee_daily_summary` | ❌ |
| OEE设备配置 | `oee_machine_config` | ❌ |
| 日报警统计 | `daily_alarm_stats` | ✅ |
| 生产周期 | `production_cycles` | ✅ |
| 系统事件 | `system_events` | ✅ |
| 用户表 | `users` | ✅ |
| 对话归档 | `conversation_archive` | ✅ |
| 短信验证日志 | `sms_verification_logs` | ✅ |
| 角色表 | `roles` | ✅ |
| 用户角色关联 | `user_roles` | ✅ |
| 资产注册表 | `assets` | ✅ |
| 角色资产权限 | `role_asset_permissions` | ✅ |
| 访问审计日志 | `access_audit_log` | ✅ |

### 7.6 预置文件目录资产（7个）

| 资产名称 | 路径 | 敏感 |
|---------|------|------|
| PLC日志目录 | `data/Log/` | ✅ |
| 分析输出目录 | `log/output/` | ❌ |
| 分析报告目录 | `data/` | ✅ |
| 技能脚本目录 | `skills/` | ❌ |
| 系统提示词目录 | `prompts/` | ✅ |
| 子Agent配置目录 | `subagents/` | ✅ |
| 字典数据目录 | `dict/` | ❌ |

---

> 📌 **Python 测试样例脚本**：请参考同目录下的 `permission_api_test_samples.py`，包含完整的前端调用链示例（含菜单/语言/角色菜单）。

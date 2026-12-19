# 后端接口文档 v2.0 — 前端对接参考

> **更新日期**: 2026-06-28  
> **Base URL**: `http://<host>:8000`  
> **认证方式**: Bearer Token（Header: `Authorization: Bearer <token>`）  
> **权限体系**: RBAC（用户需在 `user_roles` 表中有角色绑定方可访问管理类接口）

---

## 目录

1. [用户管理接口](#1-用户管理接口)
2. [角色管理接口](#2-角色管理接口)
3. [数据源管理接口](#3-数据源管理接口)

---

## 1. 用户管理接口

### 1.1 用户注册

```
POST /auth/register
```

**请求参数 (JSON Body)**

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| username | string | ✅ | 用户名，2-64 字符 |
| password | string | ✅ | 密码，最少 6 位 |
| phone | string | ✅ | 手机号，11-20 位，需中国大陆格式 |
| code | string | ✅ | 短信验证码（先调 `/auth/login/sms/send` 获取，purpose=register） |
| email | string | ❌ | 邮箱，默认 `""` |
| enterprise | string | ❌ | **新增** — 企业/公司名称，默认 `""` |
| role | string | ❌ | 角色: `admin` / `operator` / `viewer`，默认 `operator` |

**请求示例**
```json
{
  "username": "zhangsan",
  "password": "123456",
  "phone": "13800138000",
  "code": "654321",
  "email": "zhangsan@example.com",
  "enterprise": "某某科技公司",
  "role": "operator"
}
```

**成功响应** `200`
```json
{
  "success": true,
  "message": "注册成功",
  "user_id": 42
}
```

> 📌 注册成功后，后端自动将用户绑定到 `user_roles` 表中对应角色（默认 `operator`），登录后即可看到菜单。

---

### 1.2 用户列表查询

```
GET /auth/users
GET /api/users
```

> 两个路由功能完全一致，任选其一调用。

**权限**: 需 RBAC 角色（`user_roles` 表中有任意角色记录）

**Query 参数**

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| page | int | 1 | 页码，≥1 |
| page_size | int | 20 | 每页条数，≤200（`/api/users` 下 ≤200） |
| keyword | string | `""` | **新增** — 关键字，模糊匹配 `username`/`phone`/`email`/`enterprise` |
| enterprise | string | `""` | **新增** — 企业名称筛选，模糊匹配 |
| role | string | `""` | **新增** — 角色精确筛选: `admin` / `operator` / `viewer` |
| is_active | int | — | **新增** — 状态筛选: `1`=启用, `0`=禁用，不传则不筛选 |

**请求示例**
```
GET /auth/users?page=1&page_size=20&keyword=138&enterprise=科技&role=operator&is_active=1
```

**成功响应** `200`
```json
{
  "success": true,
  "data": [
    {
      "id": 42,
      "username": "zhangsan",
      "phone": "13800138000",
      "email": "zhangsan@example.com",
      "enterprise": "某某科技公司",
      "role": "operator",
      "is_active": 1,
      "created_at": "2026-06-28 10:00:00",
      "updated_at": "2026-06-28 10:00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```

**清空筛选**: 不传任何筛选参数，返回全量用户列表。

---

### 1.3 当前用户信息

```
GET /auth/users/me
```

**权限**: 登录即可

**成功响应** `200`
```json
{
  "success": true,
  "data": {
    "id": 42,
    "username": "zhangsan",
    "phone": "13800138000",
    "email": "zhangsan@example.com",
    "enterprise": "某某科技公司",
    "role": "operator",
    "is_active": 1,
    "created_at": "2026-06-28 10:00:00",
    "updated_at": "2026-06-28 10:00:00"
  }
}
```

---

### 1.4 更新用户信息

```
PUT /auth/users/{user_id}
```

**权限**: RBAC 角色（替代原"仅超级管理员"限制）

**请求参数 (JSON Body)** — 所有字段均可选

| 字段 | 类型 | 说明 |
|------|------|------|
| username | string | 用户名 |
| password | string | 新密码（明文，后端自动哈希） |
| phone | string | 手机号 |
| email | string | 邮箱 |
| enterprise | string | **新增** — 企业名称 |
| role | string | 角色: `admin` / `operator` / `viewer` |
| is_active | int | 状态: `1`=启用, `0`=禁用 |

**请求示例**
```json
{
  "enterprise": "新公司名称",
  "is_active": 0
}
```

**成功响应** `200`
```json
{
  "success": true,
  "message": "更新成功"
}
```

---

### 1.5 删除用户

```
DELETE /auth/users/{user_id}
```

**权限**: RBAC 角色

**成功响应** `200`
```json
{
  "success": true,
  "message": "删除成功"
}
```

---

### 1.6 设置用户角色

```
PUT /api/users/{user_id}/roles
```

**权限**: RBAC 角色（替代原 admin 限制）

**请求参数 (JSON Body)**
```json
{
  "role_ids": [2, 3]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| role_ids | int[] | 角色 ID 列表（覆盖式：先删后插） |

---

### 1.7 查看用户角色

```
GET /api/users/{user_id}/roles
```

**权限**: 登录即可

**成功响应** `200`
```json
{
  "success": true,
  "data": [
    {
      "id": 2,
      "name": "operator",
      "description": "产线操作员，可读取大部分数据但不能写入敏感资产",
      "is_system": 1,
      "created_at": "2026-01-01 00:00:00",
      "updated_at": "2026-01-01 00:00:00"
    }
  ],
  "role_names": ["operator"]
}
```

> ✅ **BUG 已修复**: 对于已存在的旧用户（`user_roles` 表无记录），接口自动回退到 `users.role` 字段查询角色，不再返回空。

---

### 1.8 登录返回的用户对象

`POST /auth/login/password` 和 `POST /auth/login/sms/verify` 返回的 `TokenResponse.user` 字段中新增了 `enterprise`：

```json
{
  "access_token": "eyJ...",
  "token_type": "bearer",
  "expires_in": 86400,
  "user": {
    "id": 42,
    "username": "zhangsan",
    "role": "operator",
    "phone": "138****8000",
    "email": "zhan***@example.com",
    "enterprise": "某某科技公司"
  },
  "roles": ["operator"],
  "menus": [...]
}
```

---

## 2. 角色管理接口

### 2.1 角色列表

```
GET /api/roles
```

**权限**: 登录即可

**成功响应** `200`
```json
{
  "success": true,
  "data": [
    { "id": 1, "name": "admin", "description": "系统管理员...", "is_system": 1, ... },
    { "id": 2, "name": "operator", "description": "产线操作员...", "is_system": 1, ... },
    { "id": 3, "name": "analyst", "description": "数据分析师...", "is_system": 1, ... },
    { "id": 4, "name": "viewer", "description": "只读观察者...", "is_system": 1, ... }
  ],
  "total": 4
}
```

---

### 2.2 查询角色下的所有用户 🆕

```
GET /api/roles/{role_id}/users
```

**权限**: 登录即可

**路径参数**

| 参数 | 说明 |
|------|------|
| role_id | 角色 ID（如 operator=2） |

**请求示例**
```
GET /api/roles/2/users
```

**成功响应** `200`
```json
{
  "success": true,
  "data": [
    {
      "id": 42,
      "username": "zhangsan",
      "phone": "13800138000",
      "email": "zhangsan@example.com",
      "enterprise": "某某科技公司",
      "role": "operator",
      "is_active": 1,
      "created_at": "2026-06-28 10:00:00",
      "updated_at": "2026-06-28 10:00:00"
    }
  ],
  "total": 1
}
```

**错误响应** `404` — 角色不存在

---

### 2.3 角色批量绑定用户

```
POST /api/roles/{role_id}/users
```

**权限**: RBAC 角色

**请求参数 (JSON Body)**
```json
{
  "user_ids": [42, 43, 44]
}
```

**成功响应** `200`
```json
{
  "success": true,
  "role_id": 2,
  "inserted": 3,
  "skipped": 0
}
```

---

## 3. 数据源管理接口

### 3.1 数据源列表查询（已改造）

```
GET /admin/datasources
```

**权限**: 目前无权限限制（后续可扩展）

**Query 参数**

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| tenant_id | string | — | 按租户过滤，不传=全部租户 |
| source_type | string | `""` | **新增** — 数据源类型: `mysql` / `postgresql` / `mongodb` / `file` / `api` / `opcua` |
| keyword | string | `""` | **新增** — 关键字，模糊匹配 `source_id` / `label` / `description` |
| page | int | 1 | **新增** — 页码，≥1 |
| page_size | int | 20 | **新增** — 每页条数，≤200 |

**请求示例 — 分页 + 筛选**
```
GET /admin/datasources?tenant_id=default&source_type=mysql&keyword=main&page=1&page_size=10
```

**请求示例 — 清空筛选返回全量**
```
GET /admin/datasources?page=1&page_size=20
```
或直接
```
GET /admin/datasources
```

**成功响应** `200`
```json
{
  "success": true,
  "count": 2,
  "total": 5,
  "page": 1,
  "page_size": 10,
  "total_pages": 1,
  "sources": [
    {
      "source_id": "enterprise_a_main",
      "tenant_id": "default",
      "source_type": "mysql",
      "label": "主数据库",
      "description": "核心业务数据库",
      "connection_params": {
        "db_config_name": "default",
        "host": "192.168.1.100"
      }
    }
  ]
}
```

> 📌 支持任意组合筛选：`tenant_id` + `source_type` + `keyword` 可单独或组合使用。

---

## 4. 权限与错误码

### 4.1 权限变更说明

| 旧规则 | 新规则 |
|--------|--------|
| `_require_admin` — `users.role == "admin"` 才放行 | `_require_rbac_role` — `user_roles` 表有任意角色绑定即放行 |
| 仅超级管理员可管理用户、角色 | 任何拥有 RBAC 角色的用户均可管理（菜单可见性由 `role_menus` 控制） |

### 4.2 错误码

| 状态码 | 说明 |
|--------|------|
| 401 | Token 无效或已过期 |
| 403 | 权限不足（无 RBAC 角色，或 `user_roles` 表无记录） |
| 404 | 资源不存在（用户/角色） |
| 429 | 短信发送频率限制 |

### 4.3 通用错误响应格式

```json
{
  "detail": "需要管理员或 RBAC 角色权限"
}
```

---

## 5. 前端适配清单

| 页面 | 改动 |
|------|------|
| **用户列表页** | ① 顶部筛选栏增加：关键字输入框、企业下拉/输入、角色下拉、状态下拉；② 列表列增加 `enterprise` 列；③ 支持分页 |
| **用户新增/编辑弹窗** | 表单增加 `enterprise` 字段 |
| **用户详情页** | 展示 `enterprise` 字段 |
| **角色管理页** | 新增「查看用户」按钮，点击调用 `GET /api/roles/{id}/users`，弹窗展示用户列表 |
| **数据源列表页** | ① 底部增加分页组件；② 顶部筛选区增加：租户下拉、类型下拉、关键字输入；③ 「清空筛选」按钮重置所有参数 |
| **菜单权限** | 无 RBAC 角色的用户 → 隐藏「用户管理」「角色管理」「数据源管理」菜单；后端已按 `role_menus` 过滤返回 |
| **登录响应** | `user` 对象新增 `enterprise` 字段，前端可在顶部栏展示企业名 |

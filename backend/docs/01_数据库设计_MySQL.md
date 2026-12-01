# 01 · 数据库设计（MySQL 8.0）

> 本文给出全部表结构、索引、约束与初始化数据。所有表名、列名使用 `snake_case`，API 层转为 `camelCase`。
> 字符集统一 `utf8mb4` / `utf8mb4_0900_ai_ci`；存储引擎 `InnoDB`；字符排序对编码大小写不敏感，业务上再显式 `LOWER()` 比较。

---

## 一、全局约定

### 1.1 类型规范

| 用途 | 类型 | 说明 |
|---|---|---|
| 主键 | `BIGINT UNSIGNED AUTO_INCREMENT` | 不使用 UUID，避免索引膨胀 |
| 租户 | `BIGINT UNSIGNED NOT NULL` | 每表必有，索引首位 |
| 数量 | `DECIMAL(14,4)` | 库存、产量 |
| 金额 | `DECIMAL(14,2)` | 工资、订单金额 |
| 单价/费率/换算率 | `DECIMAL(14,4)` 或 `DECIMAL(18,6)` | 换算率用 18,6 |
| 中间计算 | `DECIMAL(18,6)` | 工资表达式 |
| 百分比 | `DECIMAL(7,4)` | 0–100 |
| 时间 | `DATETIME(3)` | UTC |
| 日期 | `DATE` | 按租户时区切日后再落库 |
| 布尔 | `TINYINT(1)` | 0/1 |
| 枚举 | `VARCHAR(24)` | 大写下划线，应用层校验 |
| 短文本 | `VARCHAR(64/128/255)` | 按语义选择 |
| 长文本 | `TEXT` | 备注、JSON 字符串 |
| 结构化 | `JSON` | 快照、配置、条件 |
| 文件 | `VARCHAR(512)` | 存对象存储 key，不存二进制 |

### 1.2 外键策略

**不建物理外键**。理由：分库/归档友好、批量导入性能、软删语义清晰。
引用完整性由应用层保证，并通过以下手段兜底：

- 删除前做引用检查（`SELECT 1 FROM ... WHERE ref_id=? LIMIT 1`）。
- 每日巡检任务生成孤儿记录报表（不自动删）。
- 组合索引覆盖常见关联查询。

### 1.3 通用列（AUD）

所有业务表包含：

```sql
id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
tenant_id   BIGINT UNSIGNED NOT NULL,
created_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
created_by  BIGINT UNSIGNED NULL,
updated_at  DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
updated_by  BIGINT UNSIGNED NULL,
version     INT NOT NULL DEFAULT 0,
is_deleted  TINYINT(1) NOT NULL DEFAULT 0,
deleted_at  DATETIME(3) NULL,
deleted_by  BIGINT UNSIGNED NULL,
remark      VARCHAR(500) NULL,
PRIMARY KEY (id),
KEY idx_tenant (tenant_id)
```

### 1.4 软删唯一键

```sql
-- 错误做法：UNIQUE(tenant_id, code) —— 删除后无法复用编码
-- 正确做法：包含 is_deleted，删除时置为 id
UNIQUE KEY uk_code (tenant_id, code, is_deleted)
```

删除语句：

```sql
UPDATE product SET is_deleted = id, deleted_at = UTC_TIMESTAMP(3), deleted_by = ?
WHERE tenant_id = ? AND id = ? AND is_deleted = 0;
```

查询必须带 `is_deleted = 0`。建议在 Repository 基类统一注入。

### 1.5 命名规范

- 表：小写单数下划线，如 `work_order`、`stock_balance`。
- 明细表：`<主表>_line`，扩展表：`<主表>_<语义>`。
- 索引：`idx_<列组>`、唯一键 `uk_<语义>`、生成列 `g_<语义>`。
- 时间列统一 `_at` 结尾，日期列 `_date`，布尔 `is_` 前缀。

### 1.6 分区与归档

本期不分区。预留归档策略：

| 表 | 保留 | 归档 |
|---|---|---|
| `audit_log` | 1 年 | 冷库按季度导出 |
| `api_log` | 90 天 | 直接清理 |
| `login_log` | 180 天 | 直接清理 |
| `event_log` | 90 天 | 直接清理 |
| `stock_txn` | 永久 | 只读分区 |

---

## 二、L0 租户层

### 2.1 `tenant`

```sql
CREATE TABLE tenant (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code            CHAR(6)       NOT NULL COMMENT '6 位数字，全局唯一，不可变，用于二维码',
  name            VARCHAR(128)  NOT NULL COMMENT '工厂名',
  logo_url        VARCHAR(512)  NULL,
  timezone        VARCHAR(64)   NOT NULL DEFAULT 'Asia/Shanghai',
  contract_start  DATE          NULL,
  contract_end    DATE          NULL,
  plan            VARCHAR(24)   NOT NULL DEFAULT 'PROFESSIONAL' COMMENT 'PROFESSIONAL/FLAGSHIP',
  status          VARCHAR(16)   NOT NULL DEFAULT 'ACTIVE' COMMENT 'ACTIVE/EXPIRED/READONLY/SUSPENDED',
  scope_strategy  VARCHAR(16)   NOT NULL DEFAULT 'WIDEST' COMMENT 'WIDEST/NARROWEST',
  allow_negative_stock TINYINT(1) NOT NULL DEFAULT 0,
  overproduction_policy VARCHAR(8) NOT NULL DEFAULT 'WARN' COMMENT 'BLOCK/WARN/ALLOW',
  report_approval_enabled TINYINT(1) NOT NULL DEFAULT 0,
  last_data_clear_at DATETIME(3) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 2.2 `subscription`

```sql
CREATE TABLE subscription (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id       BIGINT UNSIGNED NOT NULL,
  plan            VARCHAR(24)   NOT NULL,
  enabled_modules JSON          NOT NULL COMMENT '["wo","inv","qc"]',
  account_quota   INT           NOT NULL DEFAULT 20,
  account_used    INT           NOT NULL DEFAULT 0,
  message_balance INT           NOT NULL DEFAULT 0,
  start_date      DATE          NOT NULL,
  end_date        DATE          NOT NULL,
  status          VARCHAR(16)   NOT NULL DEFAULT 'ACTIVE',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_tenant (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 2.3 `tenant_feature`

```sql
CREATE TABLE tenant_feature (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id    BIGINT UNSIGNED NOT NULL,
  feature_key  VARCHAR(64)  NOT NULL COMMENT 'batch_enabled/expiry_enabled/serial_enabled/multi_unit/rework_enabled/parallel_route/pay_dsl',
  enabled      TINYINT(1)   NOT NULL DEFAULT 0,
  enabled_at   DATETIME(3)  NULL,
  enabled_by   BIGINT UNSIGNED NULL,
  reason       VARCHAR(255) NULL,
  ticket_no    VARCHAR(64)  NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_tenant_feature (tenant_id, feature_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

> `formula_bom` 永久关闭，不建记录。

---

## 三、L1 组织与权限层

### 3.1 `dept`

```sql
CREATE TABLE dept (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id   BIGINT UNSIGNED NOT NULL,
  parent_id   BIGINT UNSIGNED NULL,
  name        VARCHAR(64)  NOT NULL,
  level       TINYINT      NOT NULL DEFAULT 1 COMMENT '1..3',
  level_path  VARCHAR(64)  NOT NULL DEFAULT '/' COMMENT '/1/5/12/',
  manager_id  BIGINT UNSIGNED NULL,
  sort        INT          NOT NULL DEFAULT 0,
  status      TINYINT(1)   NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_dept_name (tenant_id, parent_id, name, is_deleted),
  KEY idx_tenant_path (tenant_id, level_path),
  CONSTRAINT ck_dept_level CHECK (level BETWEEN 1 AND 3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.2 `user`

```sql
CREATE TABLE user (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id     BIGINT UNSIGNED NOT NULL,
  account       VARCHAR(64)  NOT NULL,
  name          VARCHAR(64)  NOT NULL,
  phone         VARCHAR(32)  NULL,
  password_hash VARCHAR(128) NULL COMMENT 'bcrypt；第三方登录可为空',
  identity      VARCHAR(16)  NOT NULL DEFAULT 'WORKER' COMMENT 'BOSS/MANAGER/PLANNER/WORKER/QC/KEEPER',
  dept_id       BIGINT UNSIGNED NULL,
  team_id       BIGINT UNSIGNED NULL,
  login_scope   VARCHAR(16)  NOT NULL DEFAULT 'WEB_APP' COMMENT 'WEB_APP/APP_ONLY',
  wx_openid     VARCHAR(64)  NULL,
  status        TINYINT(1)   NOT NULL DEFAULT 1,
  must_change_pwd TINYINT(1) NOT NULL DEFAULT 0,
  pwd_updated_at DATETIME(3) NULL,
  failed_count  INT          NOT NULL DEFAULT 0,
  locked_until  DATETIME(3)  NULL,
  last_login_at DATETIME(3)  NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_account (tenant_id, account, is_deleted),
  UNIQUE KEY uk_phone (tenant_id, phone, is_deleted),
  KEY idx_dept (tenant_id, dept_id),
  KEY idx_status (tenant_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.3 `team`

```sql
CREATE TABLE team (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  name VARCHAR(64) NOT NULL,
  leader_id BIGINT UNSIGNED NULL,
  dept_id BIGINT UNSIGNED NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_team (tenant_id, name, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.4 `role`

```sql
CREATE TABLE role (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(32) NOT NULL COMMENT 'R1..R6 或自定义',
  name VARCHAR(64) NOT NULL,
  is_builtin TINYINT(1) NOT NULL DEFAULT 0,
  default_device VARCHAR(16) NOT NULL DEFAULT 'WEB' COMMENT 'WEB/MOBILE/PDA',
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_role_code (tenant_id, code, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.5 `user_role`

```sql
CREATE TABLE user_role (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  role_id BIGINT UNSIGNED NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_user_role (tenant_id, user_id, role_id),
  KEY idx_role (tenant_id, role_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.6 `role_permission`

```sql
CREATE TABLE role_permission (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  role_id BIGINT UNSIGNED NOT NULL,
  module VARCHAR(48) NOT NULL COMMENT 'work_order / stock_order / config ...',
  action VARCHAR(24) NOT NULL COMMENT 'read/create/update/delete/approve/reverse/export/import/print/dispatch/confirm/lock/config',
  scope JSON NULL COMMENT '{"type":"DEPT_AND_CHILDREN","deptIds":[3]}',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_role_perm (tenant_id, role_id, module, action)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.7 `role_field`

```sql
CREATE TABLE role_field (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  role_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL COMMENT 'work_report / employee / work_order ...',
  field VARCHAR(64) NOT NULL,
  can_view TINYINT(1) NOT NULL DEFAULT 1,
  can_edit TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uk_role_field (tenant_id, role_id, entity, field)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.8 `user_session`

```sql
CREATE TABLE user_session (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  jti CHAR(32) NOT NULL,
  device VARCHAR(16) NOT NULL COMMENT 'WEB/MOBILE/PDA/KIOSK/SCREEN',
  device_token_id BIGINT UNSIGNED NULL,
  ip VARCHAR(64) NULL,
  user_agent VARCHAR(255) NULL,
  issued_at DATETIME(3) NOT NULL,
  expires_at DATETIME(3) NOT NULL,
  revoked_at DATETIME(3) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_jti (jti),
  KEY idx_user (tenant_id, user_id, revoked_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 3.9 `login_log`

```sql
CREATE TABLE login_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NULL,
  user_id BIGINT UNSIGNED NULL,
  account VARCHAR(64) NULL,
  device VARCHAR(16) NULL,
  ip VARCHAR(64) NULL,
  user_agent VARCHAR(255) NULL,
  result VARCHAR(16) NOT NULL COMMENT 'SUCCESS/FAIL/LOCKED',
  reason VARCHAR(128) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_ip_time (ip, created_at),
  KEY idx_user_time (tenant_id, user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 四、L2 基础数据层

### 4.1 `unit`

```sql
CREATE TABLE unit (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(32) NOT NULL,
  name VARCHAR(32) NOT NULL,
  dimension VARCHAR(16) NOT NULL COMMENT 'QTY/WEIGHT/LENGTH/AREA/VOLUME/TIME',
  decimal_places TINYINT NOT NULL DEFAULT 0,
  is_base TINYINT(1) NOT NULL DEFAULT 0,
  rate DECIMAL(18,6) NOT NULL DEFAULT 1,
  rate_type VARCHAR(16) NOT NULL DEFAULT 'FIXED' COMMENT 'FIXED/FLOATING',
  sort INT NOT NULL DEFAULT 0,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_unit_code (tenant_id, code, is_deleted),
  CONSTRAINT ck_unit_dp CHECK (decimal_places BETWEEN 0 AND 4)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.2 `product`

```sql
CREATE TABLE product (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(64) NOT NULL,
  name VARCHAR(128) NOT NULL,
  spec VARCHAR(255) NULL,
  category VARCHAR(16) NOT NULL DEFAULT 'FG' COMMENT 'FG/SFG/RM/VIRTUAL',
  unit_id BIGINT UNSIGNED NOT NULL,
  base_unit_id BIGINT UNSIGNED NULL,
  route_id BIGINT UNSIGNED NULL,
  std_price DECIMAL(14,4) NOT NULL DEFAULT 0,
  drawing_url VARCHAR(512) NULL,
  safety_stock DECIMAL(14,4) NOT NULL DEFAULT 0,
  trace_mode VARCHAR(16) NOT NULL DEFAULT 'NONE' COMMENT 'NONE/BATCH/SERIAL',
  batch_gen_mode VARCHAR(16) NOT NULL DEFAULT 'MANUAL' COMMENT 'MANUAL/AUTO_DATE',
  shelf_life_days INT NULL,
  expiry_warning_days INT NULL,
  fifo_policy VARCHAR(8) NOT NULL DEFAULT 'NONE' COMMENT 'NONE/FIFO/FEFO',
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_product_code (tenant_id, code, is_deleted),
  KEY idx_category (tenant_id, category, status),
  KEY idx_name (tenant_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.3 `product_unit`

```sql
CREATE TABLE product_unit (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  unit_id BIGINT UNSIGNED NOT NULL,
  rate DECIMAL(18,6) NOT NULL DEFAULT 1 COMMENT '1 辅助单位 = rate 基本单位',
  is_base TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_product_unit (tenant_id, product_id, unit_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.4 `attachment`

```sql
CREATE TABLE attachment (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL,
  entity_id BIGINT UNSIGNED NOT NULL,
  file_name VARCHAR(255) NOT NULL,
  file_url VARCHAR(512) NOT NULL COMMENT '对象存储 key',
  file_type VARCHAR(64) NULL,
  file_size BIGINT UNSIGNED NULL,
  uploaded_by BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_entity (tenant_id, entity, entity_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.5 `bom`

```sql
CREATE TABLE bom (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  parent_id BIGINT UNSIGNED NOT NULL COMMENT '父件 product',
  child_id BIGINT UNSIGNED NOT NULL COMMENT '子件 product',
  qty_per DECIMAL(14,4) NOT NULL,
  loss_rate DECIMAL(7,4) NOT NULL DEFAULT 0 COMMENT '0..100',
  level TINYINT NOT NULL DEFAULT 1,
  is_key TINYINT(1) NOT NULL DEFAULT 0 COMMENT '关键件，影响齐套',
  effective_from DATE NULL,
  effective_to DATE NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_bom (tenant_id, parent_id, child_id, is_deleted),
  KEY idx_child (tenant_id, child_id),
  KEY idx_parent (tenant_id, parent_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

> 层级 ≤3、无环、`parent_id != child_id` 由 `bom_service` 校验。

### 4.6 `process`

```sql
CREATE TABLE process (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(64) NOT NULL,
  name VARCHAR(64) NOT NULL,
  type VARCHAR(16) NOT NULL DEFAULT 'INTERNAL' COMMENT 'INTERNAL/OUTSOURCE/INSPECT',
  std_hours DECIMAL(10,4) NOT NULL DEFAULT 0 COMMENT '单件标准工时',
  std_points DECIMAL(10,4) NOT NULL DEFAULT 0,
  need_sop TINYINT(1) NOT NULL DEFAULT 0,
  allow_multi_report TINYINT(1) NOT NULL DEFAULT 0,
  report_approval TINYINT(1) NULL COMMENT 'NULL=继承租户',
  pay_scheme_id BIGINT UNSIGNED NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_process_code (tenant_id, code, is_deleted),
  KEY idx_name (tenant_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.7 `process_report_auth`

```sql
CREATE TABLE process_report_auth (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  process_id BIGINT UNSIGNED NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_process_user (tenant_id, process_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.8 `route`

```sql
CREATE TABLE route (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(64) NULL,
  name VARCHAR(64) NOT NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_route_name (tenant_id, name, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.9 `route_step`

```sql
CREATE TABLE route_step (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  route_id BIGINT UNSIGNED NOT NULL,
  seq INT NOT NULL,
  process_id BIGINT UNSIGNED NOT NULL,
  is_last TINYINT(1) NOT NULL DEFAULT 0,
  is_primary_last TINYINT(1) NOT NULL DEFAULT 0 COMMENT '多终态时唯一主终态',
  report_ratio DECIMAL(7,4) NOT NULL DEFAULT 100,
  plan_qty_ratio DECIMAL(7,4) NOT NULL DEFAULT 100,
  allow_skip TINYINT(1) NOT NULL DEFAULT 0,
  allow_overreport TINYINT(1) NOT NULL DEFAULT 0,
  rel_type VARCHAR(24) NOT NULL DEFAULT 'SEQUENTIAL'
    COMMENT 'SEQUENTIAL/PARALLEL/CONVERGE/REWORK/OUTSOURCE_RETURN/OPTIONAL',
  pre_ids JSON NULL COMMENT '前置 step id 数组',
  branch_expr VARCHAR(255) NULL,
  rework_to BIGINT UNSIGNED NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_route_seq (tenant_id, route_id, seq),
  KEY idx_route (tenant_id, route_id, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.10 `route_edge`

```sql
CREATE TABLE route_edge (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  route_id BIGINT UNSIGNED NOT NULL,
  from_step_id BIGINT UNSIGNED NOT NULL,
  to_step_id BIGINT UNSIGNED NOT NULL,
  type VARCHAR(24) NOT NULL DEFAULT 'SEQUENTIAL',
  PRIMARY KEY (id),
  UNIQUE KEY uk_edge (tenant_id, route_id, from_step_id, to_step_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.11 `defect_item`

```sql
CREATE TABLE defect_item (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(64) NOT NULL,
  name VARCHAR(64) NOT NULL,
  process_ids JSON NULL COMMENT '适用范围，空=全部工序',
  disposition VARCHAR(24) NOT NULL DEFAULT 'REWORK' COMMENT 'REWORK/SCRAP/CONCESSION',
  responsibility VARCHAR(24) NOT NULL DEFAULT 'SELF' COMMENT 'SELF/PREV/MATERIAL/DEVICE/OTHER',
  is_deductible TINYINT(1) NOT NULL DEFAULT 0,
  deduct_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_defect_code (tenant_id, code, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.12 `warehouse`

```sql
CREATE TABLE warehouse (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(32) NOT NULL,
  name VARCHAR(64) NOT NULL,
  type VARCHAR(16) NOT NULL DEFAULT 'RAW' COMMENT 'RAW/SFG/FG/DEFECT/OUTSOURCE',
  is_default TINYINT(1) NOT NULL DEFAULT 0,
  location_enabled TINYINT(1) NOT NULL DEFAULT 0,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  g_default_key TINYINT GENERATED ALWAYS AS (IF(is_default = 1, 1, NULL)) STORED,
  PRIMARY KEY (id),
  UNIQUE KEY uk_wh_code (tenant_id, code, is_deleted),
  UNIQUE KEY uk_wh_default_one (tenant_id, g_default_key, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

> 同租户只允许一个默认仓：`g_default_key` 对非默认行为 `NULL`，`NULL` 在唯一索引中互不冲突；默认行为 `1`，因此最多存在一条未删除的默认仓记录。MySQL 不支持部分索引，这也是全库「条件唯一」的统一写法。

### 4.13 `location`

```sql
CREATE TABLE location (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  warehouse_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(32) NOT NULL,
  name VARCHAR(64) NOT NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_loc (tenant_id, warehouse_id, code, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.14 `customer`

```sql
CREATE TABLE customer (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(64) NOT NULL,
  name VARCHAR(128) NOT NULL,
  short_name VARCHAR(64) NULL,
  contact VARCHAR(64) NULL,
  phone VARCHAR(32) NULL,
  address VARCHAR(255) NULL,
  tax_no VARCHAR(64) NULL,
  invoice_info VARCHAR(255) NULL,
  credit_limit DECIMAL(14,2) NOT NULL DEFAULT 0,
  settlement_method VARCHAR(32) NULL,
  default_price_list_id BIGINT UNSIGNED NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_customer_code (tenant_id, code, is_deleted),
  KEY idx_name (tenant_id, name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.15 `supplier`

```sql
CREATE TABLE supplier (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(64) NOT NULL,
  name VARCHAR(128) NOT NULL,
  contact VARCHAR(64) NULL,
  phone VARCHAR(32) NULL,
  address VARCHAR(255) NULL,
  tax_no VARCHAR(64) NULL,
  default_tax_rate DECIMAL(7,4) NOT NULL DEFAULT 13,
  settlement_method VARCHAR(32) NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_supplier_code (tenant_id, code, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.16 `employee`

```sql
CREATE TABLE employee (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  employee_no VARCHAR(32) NOT NULL,
  name VARCHAR(64) NOT NULL,
  phone VARCHAR(32) NULL,
  dept_id BIGINT UNSIGNED NULL,
  team_id BIGINT UNSIGNED NULL,
  pay_type VARCHAR(16) NOT NULL DEFAULT 'PIECE' COMMENT 'PIECE/TIME/MIXED/NONE',
  user_id BIGINT UNSIGNED NULL COMMENT '可为空：无登录账号的工人',
  hire_date DATE NULL,
  leave_date DATE NULL,
  qr_code VARCHAR(64) NULL COMMENT 'EMP:{tenantCode}:{employeeNo}',
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_emp_no (tenant_id, employee_no, is_deleted),
  KEY idx_user (tenant_id, user_id),
  KEY idx_dept (tenant_id, dept_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.17 `price_config`

```sql
CREATE TABLE price_config (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NULL COMMENT 'NULL=产品通配',
  process_id BIGINT UNSIGNED NOT NULL,
  pricing_type VARCHAR(16) NOT NULL DEFAULT 'PIECE' COMMENT 'PIECE/TIME/POINT',
  unit_price DECIMAL(14,4) NOT NULL DEFAULT 0,
  defect_deduction_rule VARCHAR(24) NOT NULL DEFAULT 'NONE' COMMENT 'NONE/FIXED/RATE',
  defect_deduction_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  effective_from DATE NOT NULL,
  effective_to DATE NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  KEY idx_match (tenant_id, process_id, product_id, effective_from, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

**匹配优先级**：`product_id=报工产品` > `product_id IS NULL`；同等再按 `effective_from DESC`、`id ASC` 取第一条启用记录。

### 4.18 `price_list`

```sql
CREATE TABLE price_list (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  name VARCHAR(64) NOT NULL,
  customer_id BIGINT UNSIGNED NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  unit_price DECIMAL(14,4) NOT NULL,
  currency CHAR(3) NOT NULL DEFAULT 'CNY',
  min_order_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  effective_from DATE NULL,
  effective_to DATE NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  KEY idx_customer (tenant_id, customer_id, product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.19 `sop_doc`

```sql
CREATE TABLE sop_doc (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  target_type VARCHAR(16) NOT NULL COMMENT 'PROCESS/PRODUCT',
  target_id BIGINT UNSIGNED NOT NULL,
  title VARCHAR(128) NOT NULL,
  type VARCHAR(16) NOT NULL DEFAULT 'DOC' COMMENT 'DOC/IMAGE/VIDEO_LINK',
  file_url VARCHAR(512) NULL,
  version VARCHAR(32) NOT NULL DEFAULT '1.0',
  effective_date DATE NULL,
  required_before_report TINYINT(1) NOT NULL DEFAULT 0,
  status TINYINT(1) NOT NULL DEFAULT 1,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_target (tenant_id, target_type, target_id, effective_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 4.20 `device`

```sql
CREATE TABLE device (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(64) NOT NULL,
  name VARCHAR(64) NOT NULL,
  model VARCHAR(64) NULL,
  workshop_id BIGINT UNSIGNED NULL COMMENT 'dept_id',
  process_id BIGINT UNSIGNED NULL,
  owner_id BIGINT UNSIGNED NULL,
  purchase_date DATE NULL,
  maintenance_cycle_days INT NULL,
  next_maintenance_date DATE NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' COMMENT 'ACTIVE/IDLE/MAINTAIN/SCRAPPED',
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_device_code (tenant_id, code, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 五、L3 业务单据层

### 5.1 `work_order`

```sql
CREATE TABLE work_order (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  wo_no VARCHAR(64) NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  plan_qty DECIMAL(14,4) NOT NULL,
  unit_id BIGINT UNSIGNED NOT NULL,
  route_id BIGINT UNSIGNED NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' COMMENT 'DRAFT/RUNNING/FINISHED/CANCELLED',
  priority TINYINT NOT NULL DEFAULT 0 COMMENT '0 普通 / 1 加急',
  urgent_reason VARCHAR(255) NULL,
  plan_start_at DATETIME(3) NULL,
  plan_end_at DATETIME(3) NULL,
  actual_start_at DATETIME(3) NULL,
  actual_end_at DATETIME(3) NULL,
  customer_id BIGINT UNSIGNED NULL,
  sales_order_id BIGINT UNSIGNED NULL,
  src_wo_id BIGINT UNSIGNED NULL COMMENT '拆单来源',
  merged_into_id BIGINT UNSIGNED NULL,
  split_from_id BIGINT UNSIGNED NULL,
  good_qty_total DECIMAL(14,4) NOT NULL DEFAULT 0,
  defect_qty_total DECIMAL(14,4) NOT NULL DEFAULT 0,
  progress DECIMAL(7,4) NOT NULL DEFAULT 0,
  is_delayed TINYINT(1) NOT NULL DEFAULT 0,
  delay_count INT NOT NULL DEFAULT 0,
  cancel_reason VARCHAR(255) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_wo_no (tenant_id, wo_no, is_deleted),
  KEY idx_status_end (tenant_id, status, plan_end_at),
  KEY idx_product (tenant_id, product_id),
  KEY idx_created (tenant_id, created_at),
  KEY idx_priority (tenant_id, status, priority, plan_end_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.2 `work_order_task`

```sql
CREATE TABLE work_order_task (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  wo_id BIGINT UNSIGNED NOT NULL,
  seq INT NOT NULL,
  process_id BIGINT UNSIGNED NOT NULL,
  process_name_snapshot VARCHAR(64) NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
    COMMENT 'PENDING/READY/DISPATCHED/RUNNING/DONE/SKIPPED',
  task_type VARCHAR(24) NOT NULL DEFAULT 'NORMAL' COMMENT 'NORMAL/REWORK/OUTSOURCE_RETURN',
  plan_qty DECIMAL(14,4) NOT NULL,
  good_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  defect_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  dispatched_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  assignee_type VARCHAR(16) NULL COMMENT 'USER/TEAM/DEVICE',
  assignee_id BIGINT UNSIGNED NULL,
  claimed_by BIGINT UNSIGNED NULL,
  claimed_at DATETIME(3) NULL,
  plan_start_at DATETIME(3) NULL,
  plan_end_at DATETIME(3) NULL,
  actual_start_at DATETIME(3) NULL,
  actual_end_at DATETIME(3) NULL,
  is_last TINYINT(1) NOT NULL DEFAULT 0,
  outsource_status VARCHAR(16) NOT NULL DEFAULT 'NONE' COMMENT 'NONE/SENT/RETURNED',
  pre_task_ids JSON NULL,
  rework_to BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_task_seq (tenant_id, wo_id, seq),
  KEY idx_assignee (tenant_id, assignee_id, status),
  KEY idx_status (tenant_id, status, plan_end_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.3 `dispatch_record`

```sql
CREATE TABLE dispatch_record (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  task_id BIGINT UNSIGNED NOT NULL,
  assignee_type VARCHAR(16) NOT NULL,
  assignee_id BIGINT UNSIGNED NOT NULL,
  dispatch_qty DECIMAL(14,4) NOT NULL,
  plan_start_at DATETIME(3) NULL,
  plan_end_at DATETIME(3) NULL,
  reason VARCHAR(255) NULL,
  operator_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_task (tenant_id, task_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.4 `outsource_order`

```sql
CREATE TABLE outsource_order (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  order_no VARCHAR(64) NOT NULL,
  wo_task_id BIGINT UNSIGNED NOT NULL,
  supplier_id BIGINT UNSIGNED NOT NULL,
  send_qty DECIMAL(14,4) NOT NULL,
  send_at DATETIME(3) NULL,
  return_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  return_at DATETIME(3) NULL,
  defect_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  unit_price DECIMAL(14,4) NOT NULL DEFAULT 0,
  status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' COMMENT 'DRAFT/SENT/PARTIAL/RETURNED/CLOSED',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_outs_no (tenant_id, order_no, is_deleted),
  KEY idx_task (tenant_id, wo_task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.5 `work_report`

```sql
CREATE TABLE work_report (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  report_no VARCHAR(64) NULL,
  wo_id BIGINT UNSIGNED NOT NULL,
  task_id BIGINT UNSIGNED NOT NULL,
  process_id BIGINT UNSIGNED NOT NULL,
  reporter_id BIGINT UNSIGNED NOT NULL COMMENT 'employee.id',
  report_qty DECIMAL(14,4) NOT NULL COMMENT '= good_qty + defect_qty，写入时计算',
  good_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  defect_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  defect_items JSON NULL COMMENT '[{"defectItemId":3,"qty":"2.0000","disposition":"REWORK"}]',
  start_at DATETIME(3) NULL,
  end_at DATETIME(3) NULL,
  duration_min INT NULL,
  pricing_type VARCHAR(16) NULL COMMENT 'PIECE/TIME/POINT',
  unit_price DECIMAL(14,4) NOT NULL DEFAULT 0,
  wage_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  point_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  metric_value DECIMAL(14,4) NULL,
  pay_snapshot JSON NULL COMMENT 'schemeId/schemeExpr/tier/unitPrice/split',
  approve_status VARCHAR(16) NOT NULL DEFAULT 'NONE'
    COMMENT 'NONE/PENDING/APPROVED/REJECTED/REVERSED',
  approver_id BIGINT UNSIGNED NULL,
  approved_at DATETIME(3) NULL,
  reject_reason VARCHAR(255) NULL,
  source VARCHAR(16) NOT NULL DEFAULT 'WEB'
    COMMENT 'WEB/MP/PDA/KIOSK/IMPORT/EVENT/OUTSOURCE/REWORK',
  client_uuid CHAR(36) NULL COMMENT '离线去重',
  reversed_by BIGINT UNSIGNED NULL COMMENT '指向冲销单 id',
  reverses_id BIGINT UNSIGNED NULL COMMENT '冲销单指向原单',
  is_reverse TINYINT(1) NOT NULL DEFAULT 0,
  import_batch_no VARCHAR(64) NULL,
  sop_viewed_at DATETIME(3) NULL,
  price_missing TINYINT(1) NOT NULL DEFAULT 0,
  device_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  deleted_by BIGINT UNSIGNED NULL,
  remark VARCHAR(500) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_client_uuid (tenant_id, client_uuid),
  KEY idx_reporter_time (tenant_id, reporter_id, created_at),
  KEY idx_task (tenant_id, task_id),
  KEY idx_wo (tenant_id, wo_id),
  KEY idx_approve (tenant_id, approve_status, created_at),
  KEY idx_counted (tenant_id, wo_id, approve_status, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

> `report_qty` 由服务端写入时计算 `good_qty + defect_qty`，不接受客户端覆盖；查询时直接返回该列以兼容前端字段。

**计入视图**：

```sql
CREATE OR REPLACE VIEW v_counted_report AS
SELECT * FROM work_report
WHERE tenant_id IS NOT NULL
  AND is_deleted = 0
  AND approve_status IN ('NONE', 'APPROVED')
  AND reversed_by IS NULL
  AND is_reverse = 0;
```

### 5.6 `defect_record`

```sql
CREATE TABLE defect_record (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  defect_no VARCHAR(64) NULL,
  report_id BIGINT UNSIGNED NULL,
  wo_id BIGINT UNSIGNED NULL,
  product_id BIGINT UNSIGNED NULL,
  process_id BIGINT UNSIGNED NULL,
  defect_item_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(14,4) NOT NULL,
  found_at DATETIME(3) NULL,
  found_by BIGINT UNSIGNED NULL,
  responsibility VARCHAR(24) NULL,
  disposition VARCHAR(24) NOT NULL DEFAULT 'REWORK' COMMENT 'REWORK/SCRAP/CONCESSION',
  photos JSON NULL COMMENT '最多 3 张 url',
  status VARCHAR(16) NOT NULL DEFAULT 'OPEN' COMMENT 'OPEN/PROCESSING/CLOSED/VOIDED',
  void_reason VARCHAR(255) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_report (tenant_id, report_id),
  KEY idx_wo (tenant_id, wo_id, found_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.7 `rework_order`

```sql
CREATE TABLE rework_order (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  rework_no VARCHAR(64) NOT NULL,
  source_defect_id BIGINT UNSIGNED NULL,
  wo_id BIGINT UNSIGNED NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(14,4) NOT NULL,
  rework_processes JSON NULL,
  responsible_party VARCHAR(64) NULL,
  plan_finish_at DATETIME(3) NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
    COMMENT 'PENDING/IN_PROGRESS/COMPLETED/SCRAPPED',
  rework_minutes INT NULL,
  rework_cost DECIMAL(14,2) NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rework_no (tenant_id, rework_no, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.8 `inspection`

```sql
CREATE TABLE inspection (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  inspection_no VARCHAR(64) NOT NULL,
  type VARCHAR(16) NOT NULL COMMENT 'FIRST/PATROL/FINAL/INCOMING',
  wo_id BIGINT UNSIGNED NULL,
  task_id BIGINT UNSIGNED NULL,
  product_id BIGINT UNSIGNED NULL,
  batch_id BIGINT UNSIGNED NULL,
  sample_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  good_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  bad_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  items JSON NULL COMMENT '[{"name":"外观","standard":"无划痕","value":"合格"}]',
  result VARCHAR(16) NOT NULL DEFAULT 'PASS' COMMENT 'PASS/FAIL/CONCESSION',
  disposition VARCHAR(255) NULL,
  inspector_id BIGINT UNSIGNED NULL,
  inspected_at DATETIME(3) NULL,
  attachments JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_insp_no (tenant_id, inspection_no, is_deleted),
  KEY idx_wo (tenant_id, wo_id, inspected_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.9 `stock_order` / `stock_order_line`

```sql
CREATE TABLE stock_order (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  order_no VARCHAR(64) NOT NULL,
  type VARCHAR(24) NOT NULL
    COMMENT 'PUR_IN/PROD_IN/RETURN_IN/SALES_OUT/PICK_OUT/TRANSFER/STOCKTAKE/ADJUST/PUR_RETURN/SALES_RETURN/OUTSOURCE_OUT/OUTSOURCE_IN',
  status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' COMMENT 'DRAFT/CONFIRMED/VOID',
  warehouse_id BIGINT UNSIGNED NULL,
  location_id BIGINT UNSIGNED NULL,
  to_warehouse_id BIGINT UNSIGNED NULL COMMENT '调拨目标仓',
  to_location_id BIGINT UNSIGNED NULL,
  biz_time DATETIME(3) NOT NULL,
  related_order_type VARCHAR(24) NULL COMMENT 'WORK_ORDER/PURCHASE/SALES/STOCKTAKE',
  related_order_id BIGINT UNSIGNED NULL,
  operator_id BIGINT UNSIGNED NULL,
  auto_generated TINYINT(1) NOT NULL DEFAULT 0,
  source_event_id VARCHAR(64) NULL,
  void_reason VARCHAR(255) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  deleted_at DATETIME(3) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_stock_no (tenant_id, order_no, is_deleted),
  KEY idx_type_status (tenant_id, type, status, biz_time),
  KEY idx_related (tenant_id, related_order_type, related_order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE stock_order_line (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  order_id BIGINT UNSIGNED NOT NULL,
  line_no INT NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  batch_no VARCHAR(64) NULL,
  qty DECIMAL(14,4) NOT NULL,
  input_qty DECIMAL(14,4) NULL COMMENT '用户录入数量',
  input_unit_id BIGINT UNSIGNED NULL,
  unit_rate_snapshot DECIMAL(18,6) NOT NULL DEFAULT 1,
  unit_cost DECIMAL(14,4) NOT NULL DEFAULT 0,
  amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  serial_nos JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_order (tenant_id, order_id, line_no),
  KEY idx_product (tenant_id, product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.10 `stocktake_order` / `stocktake_line`

```sql
CREATE TABLE stocktake_order (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  order_no VARCHAR(64) NOT NULL,
  warehouse_id BIGINT UNSIGNED NOT NULL,
  scope_json JSON NULL COMMENT '库位/分类过滤条件',
  status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' COMMENT 'DRAFT/COUNTING/CONFIRMED/VOID',
  counted_at DATETIME(3) NULL,
  confirmed_by BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_st_no (tenant_id, order_no, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE stocktake_line (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  order_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  location_id BIGINT UNSIGNED NULL,
  batch_no VARCHAR(64) NULL,
  book_qty DECIMAL(14,4) NOT NULL COMMENT '快照账面数',
  actual_qty DECIMAL(14,4) NULL,
  variance_qty DECIMAL(14,4) GENERATED ALWAYS AS (actual_qty - book_qty) STORED,
  variance_amount DECIMAL(14,2) NULL,
  counter_id BIGINT UNSIGNED NULL,
  recount_qty DECIMAL(14,4) NULL,
  PRIMARY KEY (id),
  KEY idx_order (tenant_id, order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.11 采购

```sql
CREATE TABLE purchase_order (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  po_no VARCHAR(64) NOT NULL,
  supplier_id BIGINT UNSIGNED NOT NULL,
  order_date DATE NOT NULL,
  expected_date DATE NULL,
  buyer_id BIGINT UNSIGNED NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'DRAFT'
    COMMENT 'DRAFT/PENDING_AUDIT/AUDITED/PARTIALLY_EXECUTED/CLOSED/REJECTED/CANCELLED',
  amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  tax_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  total_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  attachments JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_po_no (tenant_id, po_no, is_deleted),
  KEY idx_supplier (tenant_id, supplier_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE purchase_order_line (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  po_id BIGINT UNSIGNED NOT NULL,
  line_no INT NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(14,4) NOT NULL,
  price DECIMAL(14,4) NOT NULL,
  tax_rate DECIMAL(7,4) NOT NULL DEFAULT 0,
  amount DECIMAL(14,2) NOT NULL,
  need_date DATE NULL,
  wo_id BIGINT UNSIGNED NULL,
  received_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  line_status VARCHAR(24) NOT NULL DEFAULT 'NOT_EXECUTED'
    COMMENT 'NOT_EXECUTED/PARTIALLY_EXECUTED/EXECUTED/CLOSED',
  PRIMARY KEY (id),
  KEY idx_po (tenant_id, po_id, line_no),
  KEY idx_product (tenant_id, product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE purchase_receipt (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  receipt_no VARCHAR(64) NOT NULL,
  po_id BIGINT UNSIGNED NULL,
  supplier_id BIGINT UNSIGNED NOT NULL,
  received_at DATETIME(3) NOT NULL,
  warehouse_id BIGINT UNSIGNED NOT NULL,
  location_id BIGINT UNSIGNED NULL,
  inspection_result VARCHAR(16) NULL,
  stock_order_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_pr_no (tenant_id, receipt_no, is_deleted),
  KEY idx_po (tenant_id, po_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE purchase_receipt_line (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  receipt_id BIGINT UNSIGNED NOT NULL,
  po_line_id BIGINT UNSIGNED NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  ordered_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  received_qty DECIMAL(14,4) NOT NULL,
  good_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  defect_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  defect_item_id BIGINT UNSIGNED NULL,
  disposition VARCHAR(24) NULL COMMENT 'RETURN/CONCESSION/REWORK',
  batch_no VARCHAR(64) NULL,
  PRIMARY KEY (id),
  KEY idx_receipt (tenant_id, receipt_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE purchase_return (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  return_no VARCHAR(64) NOT NULL,
  receipt_id BIGINT UNSIGNED NOT NULL,
  supplier_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(14,4) NOT NULL,
  reason VARCHAR(255) NULL,
  refund_method VARCHAR(32) NULL,
  stock_order_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_ret_no (tenant_id, return_no, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.12 销售

```sql
CREATE TABLE sales_order (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  so_no VARCHAR(64) NOT NULL,
  customer_id BIGINT UNSIGNED NOT NULL,
  order_date DATE NOT NULL,
  delivery_date DATE NULL,
  salesperson_id BIGINT UNSIGNED NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'DRAFT'
    COMMENT 'DRAFT/PENDING_AUDIT/AUDITED/PARTIALLY_EXECUTED/CLOSED/REJECTED/CANCELLED',
  amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  tax_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  total_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  attachments JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_so_no (tenant_id, so_no, is_deleted),
  KEY idx_customer (tenant_id, customer_id, status),
  KEY idx_delivery (tenant_id, delivery_date, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE sales_order_line (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  so_id BIGINT UNSIGNED NOT NULL,
  line_no INT NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(14,4) NOT NULL,
  price DECIMAL(14,4) NOT NULL,
  amount DECIMAL(14,2) NOT NULL,
  delivery_date DATE NULL,
  make_to_order TINYINT(1) NOT NULL DEFAULT 0,
  shipped_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  line_status VARCHAR(24) NOT NULL DEFAULT 'NOT_EXECUTED'
    COMMENT 'NOT_EXECUTED/PARTIALLY_EXECUTED/EXECUTED/CLOSED',
  work_order_id BIGINT UNSIGNED NULL,
  PRIMARY KEY (id),
  KEY idx_so (tenant_id, so_id, line_no),
  KEY idx_product (tenant_id, product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE shipment (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  shipment_no VARCHAR(64) NOT NULL,
  so_id BIGINT UNSIGNED NULL,
  customer_id BIGINT UNSIGNED NOT NULL,
  shipped_at DATETIME(3) NOT NULL,
  warehouse_id BIGINT UNSIGNED NOT NULL,
  logistics_company VARCHAR(64) NULL,
  tracking_no VARCHAR(64) NULL,
  stock_order_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_ship_no (tenant_id, shipment_no, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE shipment_line (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  shipment_id BIGINT UNSIGNED NOT NULL,
  so_line_id BIGINT UNSIGNED NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  ordered_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  shipped_qty DECIMAL(14,4) NOT NULL,
  price DECIMAL(14,4) NOT NULL DEFAULT 0,
  batch_no VARCHAR(64) NULL,
  PRIMARY KEY (id),
  KEY idx_shipment (tenant_id, shipment_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE sales_return (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  return_no VARCHAR(64) NOT NULL,
  shipment_id BIGINT UNSIGNED NULL,
  customer_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(14,4) NOT NULL,
  reason VARCHAR(255) NULL,
  rework_required TINYINT(1) NOT NULL DEFAULT 0,
  stock_order_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_sret_no (tenant_id, return_no, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 5.13 `device_daily`

```sql
CREATE TABLE device_daily (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  device_id BIGINT UNSIGNED NOT NULL,
  stat_date DATE NOT NULL,
  run_hours DECIMAL(10,2) NOT NULL DEFAULT 0,
  down_hours DECIMAL(10,2) NOT NULL DEFAULT 0,
  available_hours DECIMAL(10,2) NOT NULL DEFAULT 8,
  PRIMARY KEY (id),
  UNIQUE KEY uk_device_date (tenant_id, device_id, stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 六、L4 台账与工资层

### 6.1 `stock_txn`（只追加）

```sql
CREATE TABLE stock_txn (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  txn_no VARCHAR(64) NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  warehouse_id BIGINT UNSIGNED NOT NULL,
  location_id BIGINT UNSIGNED NULL,
  batch_no VARCHAR(64) NULL,
  direction TINYINT NOT NULL COMMENT '1 入 / -1 出',
  qty DECIMAL(14,4) NOT NULL COMMENT '始终为正',
  signed_qty DECIMAL(14,4) GENERATED ALWAYS AS (direction * qty) STORED,
  biz_type VARCHAR(24) NOT NULL
    COMMENT 'PUR_IN/SALES_OUT/PROD_IN/PICK_OUT/RETURN_IN/ADJUST/TRANSFER_IN/TRANSFER_OUT/STOCKTAKE/PUR_RETURN/SALES_RETURN/OUTSOURCE_OUT/OUTSOURCE_IN',
  biz_order_id BIGINT UNSIGNED NULL,
  biz_order_no VARCHAR(64) NULL,
  unit_cost DECIMAL(14,4) NOT NULL DEFAULT 0,
  amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  occurred_at DATETIME(3) NOT NULL,
  serial_ids JSON NULL,
  operator_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_product_time (tenant_id, product_id, occurred_at),
  KEY idx_order (tenant_id, biz_order_no),
  KEY idx_wh_time (tenant_id, warehouse_id, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

> 无 `updated_at` / `version` / `is_deleted`：台账不可变。更正只能追加反向流水。

### 6.2 `stock_balance`

```sql
CREATE TABLE stock_balance (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  warehouse_id BIGINT UNSIGNED NOT NULL,
  location_id BIGINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '0=未启用库位',
  batch_no VARCHAR(64) NOT NULL DEFAULT '' COMMENT '空串=未启用批次',
  qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  allocated_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  available_qty DECIMAL(14,4)
    GENERATED ALWAYS AS (qty - allocated_qty) STORED,
  avg_cost DECIMAL(14,4) NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
    ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_balance (tenant_id, product_id, warehouse_id, location_id, batch_no),
  KEY idx_wh (tenant_id, warehouse_id, product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 6.3 `batch` / `serial_no`

```sql
CREATE TABLE batch (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  batch_no VARCHAR(64) NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  mfg_date DATE NULL,
  expiry_date DATE NULL,
  supplier_id BIGINT UNSIGNED NULL,
  source_doc VARCHAR(64) NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'NORMAL' COMMENT 'NORMAL/NEAR_EXPIRY/EXPIRED/FROZEN',
  attrs JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_batch (tenant_id, product_id, batch_no),
  KEY idx_expiry (tenant_id, expiry_date, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE serial_no (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  serial_no VARCHAR(64) NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  batch_id BIGINT UNSIGNED NULL,
  stock_order_id BIGINT UNSIGNED NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'IN_STOCK'
    COMMENT 'IN_STOCK/OUT_STOCK/SCRAPPED',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_serial (tenant_id, product_id, serial_no),
  KEY idx_batch (tenant_id, batch_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 6.4 `stock_allocation`

```sql
CREATE TABLE stock_allocation (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  warehouse_id BIGINT UNSIGNED NOT NULL,
  qty DECIMAL(14,4) NOT NULL,
  source_type VARCHAR(24) NOT NULL COMMENT 'WORK_ORDER/PURCHASE_ORDER/SALES_ORDER/MANUAL',
  source_id BIGINT UNSIGNED NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' COMMENT 'ACTIVE/RELEASED/CONSUMED',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_source (tenant_id, source_type, source_id),
  KEY idx_product (tenant_id, product_id, warehouse_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 6.5 `inventory_alert`

```sql
CREATE TABLE inventory_alert (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  product_id BIGINT UNSIGNED NOT NULL,
  warehouse_id BIGINT UNSIGNED NULL,
  available_qty DECIMAL(14,4) NOT NULL,
  safety_stock DECIMAL(14,4) NOT NULL,
  gap_qty DECIMAL(14,4) NOT NULL,
  suggested_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  last_inbound_at DATETIME(3) NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'OPEN' COMMENT 'OPEN/IGNORED/RESOLVED',
  ignored_until DATETIME(3) NULL,
  ignored_by BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_status (tenant_id, status, created_at),
  KEY idx_product (tenant_id, product_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 6.6 计薪方案

```sql
CREATE TABLE pay_scheme (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(32) NOT NULL,
  name VARCHAR(64) NOT NULL,
  template VARCHAR(16) NOT NULL DEFAULT 'PIECE'
    COMMENT 'PIECE/TIME/POINT/WEIGHT/LENGTH/AREA/CYCLE/CUSTOM/MIXED',
  metric VARCHAR(16) NOT NULL DEFAULT 'QTY'
    COMMENT 'QTY/WEIGHT/LENGTH/AREA/TIME/CYCLE/POINT/BATCH',
  metric_unit_id BIGINT UNSIGNED NULL,
  expr VARCHAR(500) NOT NULL DEFAULT 'unit_price * good_qty'
    COMMENT 'DSL 表达式，白名单函数 MIN/MAX/ROUND/FLOOR/CEIL/ABS/IF/ZEROIF',
  defect_pricing VARCHAR(16) NOT NULL DEFAULT 'ZERO' COMMENT 'ZERO/HALF/FULL',
  defect_rate DECIMAL(7,4) NOT NULL DEFAULT 0,
  rework_pricing VARCHAR(16) NOT NULL DEFAULT 'FULL' COMMENT 'ZERO/HALF/FULL',
  tier_basis VARCHAR(16) NOT NULL DEFAULT 'DAILY' COMMENT 'DAILY/MONTHLY',
  allocation_method VARCHAR(24) NOT NULL DEFAULT 'PERSONAL'
    COMMENT 'PERSONAL/EQUAL/HOURS/HEADCOUNT/WEIGHT',
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_scheme_code (tenant_id, code, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE pay_tier (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  scheme_id BIGINT UNSIGNED NOT NULL,
  seq INT NOT NULL,
  lower_bound DECIMAL(14,4) NOT NULL DEFAULT 0,
  upper_bound DECIMAL(14,4) NULL COMMENT 'NULL=无上限',
  unit_price DECIMAL(14,4) NOT NULL,
  price_mode VARCHAR(16) NOT NULL DEFAULT 'FIXED' COMMENT 'FIXED/INCREMENT',
  PRIMARY KEY (id),
  KEY idx_scheme (tenant_id, scheme_id, seq)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE pay_split (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  scheme_id BIGINT UNSIGNED NOT NULL,
  staff_id BIGINT UNSIGNED NOT NULL COMMENT 'employee.id',
  weight DECIMAL(10,4) NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uk_split (tenant_id, scheme_id, staff_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 6.7 工资

```sql
CREATE TABLE wage_detail (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  employee_id BIGINT UNSIGNED NOT NULL,
  work_date DATE NOT NULL,
  piece_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  piece_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  time_minutes INT NOT NULL DEFAULT 0,
  time_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  point_qty DECIMAL(14,4) NOT NULL DEFAULT 0,
  point_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  metric_value DECIMAL(14,4) NULL,
  tier_applied VARCHAR(64) NULL,
  deduct_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  round_adjust DECIMAL(14,2) NOT NULL DEFAULT 0,
  total_amount DECIMAL(14,2) NOT NULL DEFAULT 0,
  locked TINYINT(1) NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_emp_date (tenant_id, employee_id, work_date),
  KEY idx_date (tenant_id, work_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE wage_period (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  period_month CHAR(7) NOT NULL COMMENT 'YYYY-MM',
  status VARCHAR(16) NOT NULL DEFAULT 'OPEN' COMMENT 'OPEN/LOCKED',
  locked_by BIGINT UNSIGNED NULL,
  locked_at DATETIME(3) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_period (tenant_id, period_month)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE wage_adjustment (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  adjust_no VARCHAR(64) NOT NULL,
  employee_id BIGINT UNSIGNED NOT NULL,
  period_month CHAR(7) NOT NULL,
  type VARCHAR(16) NOT NULL COMMENT 'SUPPLEMENT/DEDUCT/BONUS/FINE/OTHER',
  amount DECIMAL(14,2) NOT NULL COMMENT '正负均可',
  reason VARCHAR(500) NOT NULL COMMENT '≥10 字',
  related_report_id BIGINT UNSIGNED NULL,
  approver_id BIGINT UNSIGNED NULL,
  approval_status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
    COMMENT 'PENDING/APPROVED/REJECTED',
  effective_status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
    COMMENT 'PENDING/EFFECTIVE',
  second_level TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_adj_no (tenant_id, adjust_no, is_deleted),
  KEY idx_emp_month (tenant_id, employee_id, period_month)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE wage_recalc_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  batch_id VARCHAR(64) NOT NULL,
  from_date DATE NOT NULL,
  to_date DATE NOT NULL,
  diff_count INT NOT NULL DEFAULT 0,
  detail JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_batch (tenant_id, batch_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 七、L5 配置引擎层

### 7.1 自定义字段

```sql
CREATE TABLE custom_field (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL
    COMMENT 'product/work_order/work_report/task/stock_order/purchase_order/sales_order/user/customer/supplier',
  field_key VARCHAR(64) NOT NULL COMMENT '不可变',
  label VARCHAR(64) NOT NULL,
  widget VARCHAR(24) NOT NULL
    COMMENT 'text/textarea/number/money/date/datetime/select/multiselect/switch/file/user/ref',
  required TINYINT(1) NOT NULL DEFAULT 0,
  default_value VARCHAR(255) NULL,
  options JSON NULL,
  rules JSON NULL,
  searchable TINYINT(1) NOT NULL DEFAULT 0,
  reportable TINYINT(1) NOT NULL DEFAULT 0,
  scope VARCHAR(16) NOT NULL DEFAULT 'TENANT' COMMENT 'TENANT/ROLE',
  sort INT NOT NULL DEFAULT 0,
  status VARCHAR(16) NOT NULL DEFAULT 'ENABLED' COMMENT 'DRAFT/ENABLED/DISABLED',
  storage_layer VARCHAR(8) NOT NULL DEFAULT 'COLD' COMMENT 'HOT/WARM/COLD',
  source_pack_id BIGINT UNSIGNED NULL,
  pack_default TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  updated_by BIGINT UNSIGNED NULL,
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_cf_key (tenant_id, entity, field_key, is_deleted),
  KEY idx_entity (tenant_id, entity, status, sort)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE custom_field_value (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL,
  entity_id BIGINT UNSIGNED NOT NULL,
  field_key VARCHAR(64) NOT NULL,
  value_text VARCHAR(2000) NULL,
  value_num DECIMAL(18,6) NULL,
  value_date DATETIME(3) NULL,
  value_json JSON NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_cfv (tenant_id, entity, entity_id, field_key),
  KEY idx_field (tenant_id, entity, field_key, value_num)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE field_storage_meta (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL,
  field_key VARCHAR(64) NOT NULL,
  layer VARCHAR(8) NOT NULL DEFAULT 'COLD' COMMENT 'HOT/WARM/COLD',
  hot_column VARCHAR(64) NULL COMMENT 'cf_<key>',
  indexed TINYINT(1) NOT NULL DEFAULT 0,
  promoted_at DATETIME(3) NULL,
  migrate_job_id VARCHAR(64) NULL,
  freq_30d BIGINT NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_fsm (tenant_id, entity, field_key),
  KEY idx_layer (tenant_id, entity, layer)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

> 热字段物理列通过迁移脚本 `ALTER TABLE product ADD COLUMN cf_<key> ...` 动态添加，写入 `field_storage_meta.hot_column` 记录。

### 7.2 表单布局

```sql
CREATE TABLE form_layout (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL,
  name VARCHAR(64) NOT NULL,
  role_ids JSON NULL COMMENT '空=全部角色',
  dept_ids JSON NULL,
  layout JSON NOT NULL COMMENT '{"groups":[{"key":"base","title":"基本信息","columns":2,"fields":["code","name"]}]}',
  is_default TINYINT(1) NOT NULL DEFAULT 0,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_entity (tenant_id, entity, is_default)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 7.3 编号规则

```sql
CREATE TABLE number_rule (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  object_type VARCHAR(48) NOT NULL COMMENT 'work_order/work_report/stock_order/purchase_order/sales_order/...',
  prefix VARCHAR(16) NOT NULL DEFAULT '',
  date_pattern VARCHAR(16) NOT NULL DEFAULT 'yyyyMMdd' COMMENT 'NONE/yyyy/yyyyMM/yyyyMMdd',
  serial_length TINYINT NOT NULL DEFAULT 4,
  reset_policy VARCHAR(8) NOT NULL DEFAULT 'DAY' COMMENT 'NONE/DAY/MONTH/YEAR',
  suffix VARCHAR(16) NOT NULL DEFAULT '',
  conflict_policy VARCHAR(16) NOT NULL DEFAULT 'ERROR' COMMENT 'ERROR/SKIP',
  status TINYINT(1) NOT NULL DEFAULT 1,
  source_pack_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rule_object (tenant_id, object_type, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE number_serial (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  rule_id BIGINT UNSIGNED NOT NULL,
  period_key VARCHAR(16) NOT NULL COMMENT 'yyyy / yyyyMM / yyyyMMdd / -',
  next_value BIGINT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_serial (tenant_id, rule_id, period_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

生成算法：

```sql
INSERT INTO number_serial (tenant_id, rule_id, period_key, next_value)
VALUES (?, ?, ?, 1)
ON DUPLICATE KEY UPDATE next_value = next_value + 1;
SELECT next_value FROM number_serial WHERE tenant_id=? AND rule_id=? AND period_key=?;
```

### 7.4 校验规则

```sql
CREATE TABLE validate_rule (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL,
  name VARCHAR(64) NOT NULL,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  `when` JSON NOT NULL COMMENT '{"field":"planQty","op":"gt","value":0}',
  `then` JSON NOT NULL COMMENT '{"action":"require","field":"customerId","message":"请选择客户"}',
  priority INT NOT NULL DEFAULT 0,
  mode VARCHAR(8) NOT NULL DEFAULT 'BLOCK' COMMENT 'WARN/BLOCK',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_entity (tenant_id, entity, enabled, priority)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 7.5 打印模板

```sql
CREATE TABLE print_template (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  document_type VARCHAR(48) NOT NULL COMMENT 'work_order/flow_card/label/stock_order/sales_order/purchase_order',
  name VARCHAR(64) NOT NULL,
  current_version_id BIGINT UNSIGNED NULL,
  status TINYINT(1) NOT NULL DEFAULT 1,
  source_pack_id BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_doc (tenant_id, document_type, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE print_template_version (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  template_id BIGINT UNSIGNED NOT NULL,
  version_no INT NOT NULL,
  file_url VARCHAR(512) NOT NULL COMMENT 'xlsx 模板',
  page_size VARCHAR(32) NULL COMMENT 'A4/40x30/60x40',
  placeholders JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  created_by BIGINT UNSIGNED NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_tpl_ver (tenant_id, template_id, version_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 7.6 自定义事件

```sql
CREATE TABLE custom_event (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  name VARCHAR(64) NOT NULL,
  trigger_entity VARCHAR(48) NOT NULL,
  trigger_mode VARCHAR(16) NOT NULL DEFAULT 'ON_CREATE' COMMENT 'ON_CREATE/ON_UPDATE/ON_STATUS',
  trigger_action VARCHAR(32) NULL,
  condition_json JSON NULL,
  actions JSON NOT NULL COMMENT '[{"type":"WEBHOOK","url":"..."},{"type":"NOTIFY","to":"role:R3"}]',
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_entity (tenant_id, trigger_entity, enabled)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE event_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  event_id VARCHAR(64) NOT NULL,
  event_type VARCHAR(64) NOT NULL,
  source_id BIGINT UNSIGNED NULL,
  event_config_id BIGINT UNSIGNED NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING/SUCCESS/FAILED/DEAD',
  attempts INT NOT NULL DEFAULT 0,
  request JSON NULL,
  response JSON NULL,
  duration_ms INT NULL,
  error VARCHAR(500) NULL,
  next_retry_at DATETIME(3) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_event_source (tenant_id, event_id, source_id),
  KEY idx_status (tenant_id, status, next_retry_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 7.7 列表配置与筛选方案

```sql
CREATE TABLE view_config (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  list_key VARCHAR(64) NOT NULL COMMENT '页面或资源标识，如 wo.list',
  columns JSON NOT NULL COMMENT '[{"key":"code","visible":true,"width":176,"order":1}]',
  sort_json JSON NULL,
  row_height VARCHAR(8) NOT NULL DEFAULT 'STANDARD' COMMENT 'STANDARD/COMPACT/LOOSE',
  PRIMARY KEY (id),
  UNIQUE KEY uk_view (tenant_id, user_id, list_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE filter_scheme (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  name VARCHAR(64) NOT NULL,
  entity VARCHAR(48) NOT NULL,
  conditions JSON NOT NULL COMMENT '{"logic":"AND","rules":[{"field":"status","op":"in","value":["RUNNING"]}]}',
  scope VARCHAR(16) NOT NULL DEFAULT 'ALL' COMMENT 'ALL/ROLE/USER',
  role_ids JSON NULL,
  user_ids JSON NULL,
  is_default TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_entity (tenant_id, entity, is_default)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

### 7.8 移动端卡片与额度

```sql
CREATE TABLE mobile_card_config (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  card_key VARCHAR(48) NOT NULL COMMENT 'output/task/wage/notice',
  title VARCHAR(64) NOT NULL,
  card_type VARCHAR(24) NOT NULL,
  fields JSON NULL,
  sort INT NOT NULL DEFAULT 0,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  role_ids JSON NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_card (tenant_id, card_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE quota_usage (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  quota_key VARCHAR(48) NOT NULL COMMENT 'custom_field_total/field_reportable/field_searchable/hot_field/report_count/dashboard_count/account',
  used INT NOT NULL DEFAULT 0,
  `limit` INT NOT NULL DEFAULT 0,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_quota (tenant_id, quota_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 八、报表与看板

```sql
CREATE TABLE report_def (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  code VARCHAR(48) NOT NULL COMMENT 'production_progress/output_stat/...',
  name VARCHAR(64) NOT NULL,
  data_source VARCHAR(64) NOT NULL COMMENT '白名单数据源 key',
  dimensions JSON NULL,
  metrics JSON NULL,
  filters JSON NULL,
  chart_type VARCHAR(24) NULL,
  permissions JSON NULL,
  is_builtin TINYINT(1) NOT NULL DEFAULT 0,
  status TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  UNIQUE KEY uk_report_code (tenant_id, code, is_deleted)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE report_column (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  report_id BIGINT UNSIGNED NOT NULL,
  column_key VARCHAR(64) NOT NULL,
  title VARCHAR(64) NOT NULL,
  agg VARCHAR(16) NULL COMMENT 'SUM/AVG/COUNT/MAX/MIN',
  format VARCHAR(24) NULL,
  width INT NULL,
  sort INT NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE report_metric (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  report_id BIGINT UNSIGNED NOT NULL,
  metric_key VARCHAR(64) NOT NULL,
  label VARCHAR(64) NOT NULL,
  formula VARCHAR(255) NOT NULL,
  format VARCHAR(24) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE report_filter (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  report_id BIGINT UNSIGNED NOT NULL,
  filter_key VARCHAR(64) NOT NULL,
  label VARCHAR(64) NOT NULL,
  type VARCHAR(16) NOT NULL COMMENT 'date/date-range/select/multi-select/input',
  options JSON NULL,
  default_value VARCHAR(255) NULL,
  sort INT NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE report_subscription (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  report_code VARCHAR(48) NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  cron_expr VARCHAR(64) NOT NULL,
  channel VARCHAR(16) NOT NULL COMMENT 'WECHAT/EMAIL/INAPP',
  params JSON NULL,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  last_sent_at DATETIME(3) NULL,
  PRIMARY KEY (id),
  KEY idx_user (tenant_id, user_id, enabled)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE report_cache (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  cache_key CHAR(64) NOT NULL COMMENT 'sha256(reportCode+params)',
  payload JSON NOT NULL,
  data_time DATETIME(3) NOT NULL,
  expires_at DATETIME(3) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_cache (tenant_id, cache_key),
  KEY idx_expire (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE report_daily_agg (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  stat_date DATE NOT NULL,
  report_code VARCHAR(48) NOT NULL,
  dim_hash CHAR(32) NOT NULL COMMENT '维度组合哈希',
  dims JSON NOT NULL,
  metrics JSON NOT NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_agg (tenant_id, stat_date, report_code, dim_hash),
  KEY idx_report_date (tenant_id, report_code, stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE dashboard (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  name VARCHAR(64) NOT NULL,
  type VARCHAR(16) NOT NULL DEFAULT 'SCREEN' COMMENT 'BOARD/SCREEN',
  canvas JSON NULL COMMENT '{"w":1920,"h":1080,"grid":12}',
  theme VARCHAR(8) NOT NULL DEFAULT 'DARK',
  refresh_interval INT NOT NULL DEFAULT 30 COMMENT '秒',
  status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' COMMENT 'DRAFT/PUBLISHED',
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  version INT NOT NULL DEFAULT 0,
  is_deleted TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_type (tenant_id, type, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE dashboard_widget (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  dashboard_id BIGINT UNSIGNED NOT NULL,
  widget_type VARCHAR(24) NOT NULL
    COMMENT 'NUMBER_CARD/PROGRESS_RANK/BAR/LINE/PIE/SCROLL_LIST/IMAGE/CLOCK',
  title VARCHAR(64) NULL,
  report_code VARCHAR(48) NULL,
  params JSON NULL,
  layout JSON NOT NULL COMMENT '{"x":0,"y":0,"w":6,"h":3}',
  sort INT NOT NULL DEFAULT 0,
  PRIMARY KEY (id),
  KEY idx_dashboard (tenant_id, dashboard_id, sort)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE screen_token (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  dashboard_id BIGINT UNSIGNED NOT NULL,
  token CHAR(48) NOT NULL,
  expires_at DATETIME(3) NULL COMMENT 'NULL=永久',
  revoked_at DATETIME(3) NULL,
  ip_binding VARCHAR(64) NULL,
  created_by BIGINT UNSIGNED NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_stoken (token),
  KEY idx_dash (tenant_id, dashboard_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 九、系统支撑表

```sql
CREATE TABLE audit_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  actor_id BIGINT UNSIGNED NULL,
  actor_name VARCHAR(64) NULL,
  actor_role VARCHAR(64) NULL,
  ip VARCHAR(64) NULL,
  device VARCHAR(16) NULL,
  user_agent VARCHAR(255) NULL,
  module VARCHAR(48) NOT NULL,
  entity VARCHAR(48) NOT NULL,
  entity_id BIGINT UNSIGNED NULL,
  entity_no VARCHAR(64) NULL,
  action VARCHAR(24) NOT NULL,
  before_json JSON NULL,
  after_json JSON NULL,
  diff_json JSON NULL,
  result VARCHAR(16) NOT NULL DEFAULT 'SUCCESS',
  is_critical TINYINT(1) NOT NULL DEFAULT 0,
  trace_id CHAR(32) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_entity (tenant_id, entity, entity_id, created_at),
  KEY idx_time (tenant_id, created_at),
  KEY idx_actor (tenant_id, actor_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE api_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NULL,
  user_id BIGINT UNSIGNED NULL,
  method VARCHAR(8) NOT NULL,
  path VARCHAR(255) NOT NULL,
  status INT NOT NULL,
  code INT NULL,
  duration_ms INT NOT NULL,
  request_bytes INT NULL,
  response_bytes INT NULL,
  ip VARCHAR(64) NULL,
  trace_id CHAR(32) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_time (created_at),
  KEY idx_tenant_time (tenant_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE notification (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  category VARCHAR(32) NOT NULL COMMENT 'SYSTEM/WORK_ORDER/REPORT/STOCK/WAGE',
  title VARCHAR(128) NOT NULL,
  content VARCHAR(1000) NULL,
  link VARCHAR(255) NULL,
  read_at DATETIME(3) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_user_unread (tenant_id, user_id, read_at, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE notification_rule (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  event_type VARCHAR(64) NOT NULL,
  channel VARCHAR(16) NOT NULL COMMENT 'INAPP/WECHAT/SMS',
  role_ids JSON NULL,
  user_ids JSON NULL,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uk_rule (tenant_id, event_type, channel)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE ip_rule (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  scope VARCHAR(16) NOT NULL COMMENT 'FACTORY/USER/DEVICE',
  scope_id BIGINT UNSIGNED NULL,
  cidrs JSON NOT NULL,
  policy VARCHAR(24) NOT NULL COMMENT 'UNRESTRICTED/BLOCK_ACCESS/CAPTCHA_ONLY',
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  KEY idx_scope (tenant_id, scope, scope_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE user_ip_policy (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  user_id BIGINT UNSIGNED NOT NULL,
  cidrs JSON NOT NULL,
  policy VARCHAR(24) NOT NULL DEFAULT 'UNRESTRICTED',
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uk_user_policy (tenant_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE import_job (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  job_no VARCHAR(48) NOT NULL,
  template_type VARCHAR(48) NOT NULL,
  file_name VARCHAR(255) NOT NULL,
  file_url VARCHAR(512) NOT NULL,
  file_hash CHAR(64) NULL,
  row_cnt INT NOT NULL DEFAULT 0,
  ok_cnt INT NOT NULL DEFAULT 0,
  err_cnt INT NOT NULL DEFAULT 0,
  skip_cnt INT NOT NULL DEFAULT 0,
  mode VARCHAR(16) NOT NULL DEFAULT 'ADD_ONLY' COMMENT 'ADD_ONLY/MERGE/REPLACE',
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING'
    COMMENT 'PENDING/VALIDATING/RUNNING/SUCCESS/PARTIAL/FAILED',
  err_report_url VARCHAR(512) NULL,
  created_by BIGINT UNSIGNED NULL,
  started_at DATETIME(3) NULL,
  finished_at DATETIME(3) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_job_no (tenant_id, job_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE export_job (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  job_no VARCHAR(48) NOT NULL,
  resource VARCHAR(64) NOT NULL,
  params JSON NULL,
  format VARCHAR(8) NOT NULL DEFAULT 'XLSX' COMMENT 'XLSX/CSV/PDF',
  row_cnt INT NOT NULL DEFAULT 0,
  status VARCHAR(16) NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING/RUNNING/SUCCESS/FAILED',
  file_url VARCHAR(512) NULL,
  expires_at DATETIME(3) NULL,
  created_by BIGINT UNSIGNED NULL,
  started_at DATETIME(3) NULL,
  finished_at DATETIME(3) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_exp_no (tenant_id, job_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE idempotency_key (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  idem_key VARCHAR(128) NOT NULL,
  endpoint VARCHAR(128) NOT NULL,
  response_json JSON NULL,
  status_code INT NULL,
  expires_at DATETIME(3) NOT NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_idem (tenant_id, idem_key, endpoint),
  KEY idx_expire (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE term_alias (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  scope VARCHAR(16) NOT NULL DEFAULT 'TENANT' COMMENT 'TENANT/ROLE/DEVICE',
  scope_id BIGINT UNSIGNED NULL,
  entity VARCHAR(48) NOT NULL,
  field VARCHAR(64) NOT NULL,
  alias VARCHAR(64) NOT NULL,
  short_alias VARCHAR(32) NULL,
  enabled TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uk_alias (tenant_id, scope, scope_id, entity, field)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE config_override (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  module VARCHAR(48) NOT NULL,
  business_key VARCHAR(128) NOT NULL,
  override_value JSON NOT NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_override (tenant_id, module, business_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE pack (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  code VARCHAR(48) NOT NULL,
  name VARCHAR(64) NOT NULL,
  industry VARCHAR(32) NULL,
  version VARCHAR(16) NOT NULL,
  min_platform_version VARCHAR(16) NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'DRAFT',
  checksum CHAR(64) NULL,
  manifest JSON NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_pack_ver (code, version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE tenant_pack (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  pack_id BIGINT UNSIGNED NOT NULL,
  installed_version VARCHAR(16) NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'INSTALLED',
  installed_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_tenant_pack (tenant_id, pack_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE search_index (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  tenant_id BIGINT UNSIGNED NOT NULL,
  entity VARCHAR(48) NOT NULL,
  entity_id BIGINT UNSIGNED NOT NULL,
  title VARCHAR(255) NOT NULL,
  subtitle VARCHAR(255) NULL,
  keywords VARCHAR(500) NULL COMMENT '含拼音首字母',
  path VARCHAR(255) NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_search (tenant_id, entity, entity_id),
  KEY idx_keywords (tenant_id, entity, keywords)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 十、索引与性能基线

### 10.1 必建索引清单

| 表 | 索引 | 用途 |
|---|---|---|
| `work_order` | `uk_wo_no(tenant_id, wo_no, is_deleted)` | 编号唯一 |
| `work_order` | `idx_status_end(tenant_id, status, plan_end_at)` | 列表默认排序、延期扫描 |
| `work_order` | `idx_priority(tenant_id, status, priority, plan_end_at)` | 加急置顶 |
| `work_order_task` | `uk_task_seq(tenant_id, wo_id, seq)` | 泳道展开 |
| `work_order_task` | `idx_assignee(tenant_id, assignee_id, status)` | 我的任务 |
| `work_report` | `idx_reporter_time(tenant_id, reporter_id, created_at)` | 我的产量 |
| `work_report` | `idx_task(tenant_id, task_id)` | 任务汇总 |
| `work_report` | `uk_client_uuid(tenant_id, client_uuid)` | 离线去重 |
| `work_report` | `idx_counted(tenant_id, wo_id, approve_status, is_deleted)` | 计入统计 |
| `stock_txn` | `idx_product_time(tenant_id, product_id, occurred_at)` | 收发明细 |
| `stock_balance` | `uk_balance(...)` | 余额唯一 |
| `wage_detail` | `uk_emp_date(tenant_id, employee_id, work_date)` | 日工资唯一 |
| `audit_log` | `idx_entity(tenant_id, entity, entity_id, created_at)` | 操作记录 |
| `custom_field_value` | `uk_cfv(...)` | 字段值唯一 |

### 10.2 查询注意事项

- 工单列表 10 万行需 P95 ≤ 800ms：必须走 `idx_status_end`，禁止对 `processes` 做 N+1 查询，用一次批量 `WHERE wo_id IN (...)` 组装。
- 报工统计禁止 `COUNT(*)` 全表；用 `wage_detail` 与 `work_order.good_qty_total` 增量维护。
- 报表走 `report_daily_agg`，日聚合每日 02:00 重算最近 90 天。
- 大列表分页超过 10 万偏移拒绝，引导导出。

### 10.3 生成列限制

- `stock_balance.available_qty` 与 `stocktake_line.variance_qty` 为 `STORED` 生成列，**不可写入**。
- 生成列不可建联合索引的最左前缀之外的位置时需注意；本设计的 `available_qty` 只用于读取。

---

## 十一、初始化数据（seed）

### 11.1 内置角色

| code | name | default_device | is_builtin |
|---|---|---|---|
| `R1` | 系统管理员 | WEB | 1 |
| `R2` | 计划员 | WEB | 1 |
| `R3` | 车间主任/班组长 | WEB | 1 |
| `R4` | 工人 | MOBILE | 1 |
| `R5` | 品管 | WEB | 1 |
| `R6` | 库管 | WEB | 1 |

每角色预置权限（节选）：

```sql
-- R1：全部
INSERT INTO role_permission (tenant_id, role_id, module, action, scope)
SELECT 1, r.id, m.module, a.action, JSON_OBJECT('type','ALL')
FROM role r
CROSS JOIN (SELECT 'work_order' AS module UNION ALL SELECT 'work_report' UNION ALL
            SELECT 'stock_order' UNION ALL SELECT 'config' UNION ALL SELECT 'system') m
CROSS JOIN (SELECT 'read' AS action UNION ALL SELECT 'create' UNION ALL SELECT 'update'
            UNION ALL SELECT 'delete' UNION ALL SELECT 'approve' UNION ALL SELECT 'export') a
WHERE r.code = 'R1';

-- R4：仅报工与本人数据
INSERT INTO role_permission (tenant_id, role_id, module, action, scope) VALUES
 (1, (SELECT id FROM role WHERE code='R4'), 'work_report', 'read',   JSON_OBJECT('type','SELF')),
 (1, (SELECT id FROM role WHERE code='R4'), 'work_report', 'create', JSON_OBJECT('type','SELF')),
 (1, (SELECT id FROM role WHERE code='R4'), 'work_order',  'read',   JSON_OBJECT('type','SELF')),
 (1, (SELECT id FROM role WHERE code='R4'), 'wage',        'read',   JSON_OBJECT('type','SELF'));
```

### 11.2 默认单位

`PCS 件(QTY,0)`、`SET 套(QTY,0)`、`KG 千克(WEIGHT,3)`、`M 米(LENGTH,2)`、`M2 平方米(AREA,2)`、`H 小时(TIME,2)`。

### 11.3 默认仓库

`RAW 原料仓`、`SFG 半成品仓`、`FG 成品仓`（`is_default=1`）、`DEFECT 不良品仓`。

### 11.4 默认编号规则

| object_type | prefix | date_pattern | serial_length | reset_policy | 示例 |
|---|---|---|---|---|---|
| `work_order` | `GD` | `yyyyMMdd` | 4 | DAY | `GD202610290001` |
| `work_report` | `BG` | `yyyyMMdd` | 5 | DAY | `BG2026102900001` |
| `stock_order` | `KC` | `yyyyMMdd` | 4 | DAY | `KC202610290001` |
| `purchase_order` | `CG` | `yyyyMMdd` | 3 | DAY | `CG20261029001` |
| `sales_order` | `XS` | `yyyyMMdd` | 3 | DAY | `XS20261029001` |
| `rework_order` | `FG` | `yyyyMMdd` | 3 | DAY | `FG20261029001` |
| `inspection` | `JY` | `yyyyMMdd` | 3 | DAY | `JY20261029001` |
| `outsource_order` | `WW` | `yyyyMMdd` | 3 | DAY | `WW20261029001` |
| `wage_adjustment` | `TZ` | `yyyyMM` | 4 | MONTH | `TZ2026100001` |
| `stocktake_order` | `PD` | `yyyyMMdd` | 3 | DAY | `PD20261029001` |

### 11.5 默认计薪方案

| code | name | template | expr | 说明 |
|---|---|---|---|---|
| `PIECE_STD` | 标准计件 | `PIECE` | `unit_price * good_qty` | 默认 |
| `TIME_STD` | 标准计时 | `TIME` | `unit_price * duration_min / 60` | |
| `POINT_STD` | 标准计点 | `POINT` | `unit_price * point_qty` | |

### 11.6 默认特性开关

| feature_key | 默认 |
|---|---|
| `batch_enabled` | 0 |
| `expiry_enabled` | 0 |
| `serial_enabled` | 0 |
| `multi_unit` | 0 |
| `rework_enabled` | 0 |
| `parallel_route` | 0 |
| `pay_dsl` | 1 |

### 11.7 初始配额

| quota_key | PROFESSIONAL | FLAGSHIP |
|---|---|---|
| `custom_field_total` | 80 | 200 |
| `field_reportable` | 20 | 40 |
| `field_searchable` | 30 | 60 |
| `hot_field` | 12 | 20 |
| `field_indexed` | 5 | 8 |
| `report_count` | 20 | 50 |
| `dashboard_count` | 5 | 20 |

---

## 十二、迁移注意事项（PostgreSQL → MySQL）

| PRD 写法 | MySQL 落地 |
|---|---|
| `jsonb` | `JSON`（不做 GIN 索引；需要索引的路径用生成列） |
| `timestamptz` | `DATETIME(3)`，统一存 UTC |
| `bigserial` | `BIGINT UNSIGNED AUTO_INCREMENT` |
| `bigint[]`（如 `report_auth_user_ids`） | 关联表 `process_report_auth` |
| `GENERATED ... AS (...) STORED` | 同语法支持 |
| 部分索引（`WHERE is_deleted = 0`） | 生成列 + 唯一索引；普通索引用 `is_deleted` 前置列 |
| RLS（行级安全） | 应用层强制 `tenant_id` + 受限数据库账号 |
| `ON CONFLICT DO UPDATE` | `INSERT ... ON DUPLICATE KEY UPDATE` |
| `ILIKE` | `LIKE`（`utf8mb4_0900_ai_ci` 本身不区分大小写） |

---

## 十三、表清单统计

| 分层 | 表数 | 表名 |
|---|---|---|
| L0 租户 | 3 | `tenant`、`subscription`、`tenant_feature` |
| L1 组织权限 | 9 | `dept`、`user`、`team`、`role`、`user_role`、`role_permission`、`role_field`、`user_session`、`login_log` |
| L2 基础数据 | 20 | `unit`、`product`、`product_unit`、`attachment`、`bom`、`process`、`process_report_auth`、`route`、`route_step`、`route_edge`、`defect_item`、`warehouse`、`location`、`customer`、`supplier`、`employee`、`price_config`、`price_list`、`sop_doc`、`device` |
| L3 业务单据 | 23 | `work_order`、`work_order_task`、`dispatch_record`、`outsource_order`、`work_report`、`defect_record`、`rework_order`、`inspection`、`stock_order`、`stock_order_line`、`stocktake_order`、`stocktake_line`、`purchase_order`、`purchase_order_line`、`purchase_receipt`、`purchase_receipt_line`、`purchase_return`、`sales_order`、`sales_order_line`、`shipment`、`shipment_line`、`sales_return`、`device_daily` |
| L4 台账工资 | 13 | `stock_txn`、`stock_balance`、`batch`、`serial_no`、`stock_allocation`、`inventory_alert`、`pay_scheme`、`pay_tier`、`pay_split`、`wage_detail`、`wage_period`、`wage_adjustment`、`wage_recalc_log` |
| L5 配置引擎 | 15 | `custom_field`、`custom_field_value`、`field_storage_meta`、`form_layout`、`number_rule`、`number_serial`、`validate_rule`、`print_template`、`print_template_version`、`custom_event`、`event_log`、`view_config`、`filter_scheme`、`mobile_card_config`、`quota_usage` |
| 报表看板 | 10 | `report_def`、`report_column`、`report_metric`、`report_filter`、`report_subscription`、`report_cache`、`report_daily_agg`、`dashboard`、`dashboard_widget`、`screen_token` |
| 系统支撑 | 15 | `audit_log`、`api_log`、`notification`、`notification_rule`、`ip_rule`、`user_ip_policy`、`import_job`、`export_job`、`idempotency_key`、`term_alias`、`config_override`、`pack`、`tenant_pack`、`search_index`、`v_counted_report`(视图) |
| **合计** | **108**（107 表 + 1 视图） | — |

---

## 十四、第三批新增与变更（2026-11-03）

> 上文十一章是 P0 基线；第三批（报价链 / 质检卡点 / 智能选批 / 工程变更）在已实现代码中
> 新增了 10 张表并给 2 张既有表加了列，这里按「与代码一致」的口径补齐，**公共列不再重复**
> （全部业务表继承 `AuditModel`：`tenant_id`、`created_at/updated_at`、
> `created_by/updated_by`、`is_deleted/deleted_at/deleted_by`、`version`、`remark`）。

### 14.1 新增表一览

| 表 | 层 | 说明 | 关键索引 |
|---|---|---|---|
| `quotation` | L3 | 报价单（含版本链、毛利、AI 依据） | `quote_no`、`status`、`customer_id`、`valid_until`、`version_group` |
| `quotation_line` | L3 | 报价明细（价格 / 成本 / 毛利三元组） | `quote_id`、`product_id` |
| `quotation_cost_line` | L3 | 成本测算明细（材料 / 人工 / 制造 / 外协 / 包装） | `quote_id`、`line_id`、`category` |
| `quotation_price_ref` | L3 | 取价依据（价格表 / 历史成交 / 相似单） | `quote_id`、`line_id`、`product_id` |
| `sampling_plan` | L2 | AQL 抽样方案（GB2828 级别 + AQL + 固定样本） | `code`、`scope`、`product_id`、`status` |
| `concession_order` | L3 | 让步接收单（技术 + 客户双签、放行数量） | `concession_no`、`status`、`inspection_id`、`source` |
| `ecn_doc` | L3 | 工程变更单（审批 / 执行 / 核对全流程） | `ecn_no`、`status`、`change_type`、`product_id`、`verify_due_at` |
| `ecn_line` | L3 | 变更明细（修改 / 新增 / 停用用量与工艺） | `ecn_id`、`material_id` |
| `ecn_approval` | L3 | 审批节点（串行链，逐节点留痕） | `ecn_id`、`status` |
| `ecn_impact` | L4 | 执行影响快照（四类对象 + 跟进标记） | `ecn_id`、`object_type` |

### 14.2 报价链 `quotation*`

**`quotation`**（41 列，本域主表）

| 字段 | 类型 | 说明 |
|---|---|---|
| `quote_no` | VARCHAR(64) NOT NULL | 报价单号，唯一 |
| `inquiry_no` | VARCHAR(64) | 客户询价单号（AI 解析来源） |
| `customer_id` / `customer_name` | BIGINT / VARCHAR(128) | 客户（冗余名称便于打印） |
| `status` | VARCHAR(24) DEFAULT 'DRAFT' | 复用 `biz_doc` 状态机：DRAFT/PENDING_AUDIT/AUDITED/REJECTED/CANCELLED/PARTIAL/CLOSED/EXPIRED |
| `version_no` / `version_group` / `is_final` | INT / VARCHAR(64) / INT | 版本链：同组内版本号递增，`is_final=1` 为当前有效版本 |
| `valid_from` / `valid_until` | DATE | 有效期，默认 `created + quote_valid_days` |
| `currency` / `tax_rate` | VARCHAR(8) / NUMERIC(8,4) | 币种与税率 |
| `total_qty` / `total_amount` | NUMERIC(18,4) / NUMERIC(18,2) | 合计（明细汇总，服务层重算） |
| `cost_total` / `gross_margin` / `min_margin_rate` | NUMERIC | 成本合计、毛利率、毛利底线（底线取自客户/产品配置） |
| `price_source` | VARCHAR(16) | 取价来源：PRICE_LIST / HISTORY / MANUAL / AI |
| `applicant_id` / `applicant_name` / `audited_at` / `audited_by` / `rejected_reason` | — | 审批留痕 |
| `converted_order_id` / `converted_order_no` / `converted_at` | — | 转销售订单后的回写 |
| `locked_at` | DATETIME | 锁定时间（已转单/已关闭后只读） |
| `ai_basis` | JSON | AI 建议价的推理依据（可降级为空） |

**`quotation_line`**：`quote_id` + `seq`；`product_id/product_code/product_name/spec`、
`is_temp_product`（临时产品报价）、`qty/unit_id/unit_name`、`price/amount`、
`cost_unit/cost_amount/gross_margin`、`lead_days/delivery_date`、
`process_options`(JSON 工艺选项)、`price_list_id/price_list_line_id`（取价可追溯）。

**`quotation_cost_line`**：`category`（MATERIAL/LABOR/OVERHEAD/OUTSOURCE/PACK）、
`item_code/item_name/spec`、`qty/unit/unit_cost/amount`、`source`（BOM/工时/手工）、
`is_manual`（1 = 人工覆盖，重算时保留）。

**`quotation_price_ref`**：`ref_type`（PRICE_LIST/HISTORY/SIMILAR）、`ref_id/ref_no`、
`ref_price/ref_qty/ref_date`、`customer_name`、`similarity`（相似度，0~1）。

### 14.3 质检 `sampling_plan` / `concession_order`

**`sampling_plan`**（24 列）

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` / `name` | VARCHAR | 方案编码与名称 |
| `scope` | VARCHAR(16) DEFAULT 'GENERAL' | GENERAL/IQC/FQC/OQC/FIRST（首检） |
| `level` | VARCHAR(16) DEFAULT 'II' | GB2828 一般检验水平 S-1~S-4 / I~III |
| `aql` / `aql_critical` | NUMERIC(8,4) | 主要 / 致命缺陷 AQL（如 1.0 / 0.65） |
| `fixed_sample_size` | INT | 固定样本量（非 0 时跳过码字表） |
| `max_sample_size` | INT | 样本量上限（超大批量削顶） |
| `product_id` / `product_category` | — | 适用范围（产品 / 品类） |
| `is_default` / `status` | SMALLINT / VARCHAR | 默认方案标记、ACTIVE/INACTIVE |

**`concession_order`**（44 列）

| 字段 | 类型 | 说明 |
|---|---|---|
| `concession_no` | VARCHAR(64) | 让步单号 |
| `source` | VARCHAR(16) DEFAULT 'IQC' | IQC/OQC/REWORK/OTHER 来源 |
| `inspection_id` / `ins_no` / `receipt_id` / `wo_id` / `shipment_id` | — | 来源单据 |
| `product_id` / `product_code` / `product_name` / `batch_no` | — | 对象与批次 |
| `qty` / `severity` / `defect_desc` | — | 让步数量、缺陷等级（CRITICAL/MAJOR/MINOR）、缺陷描述 |
| `discount_amount` | NUMERIC(18,2) | 让步折价金额（可用于冲减应收） |
| `status` | VARCHAR(24) DEFAULT 'DRAFT' | DRAFT/PENDING_TECH/TECH_REJECTED/PENDING_CUSTOMER/CUSTOMER_REJECTED/APPROVED/CLOSED/CANCELLED |
| `tech_user_id/tech_user_name/tech_comment/tech_at` | — | 技术节点签署 |
| `customer_contact/customer_comment/customer_at/customer_evidence` | — | 客户确认（`customer_evidence` 存凭证 JSON） |
| `approved_at/approved_by/valid_until` | — | 批准信息与有效期 |
| `released_qty/released_at` | NUMERIC(18,4) / DATETIME | 已放行数量（批准时解锁对应批次库存） |

### 14.4 工程变更 `ecn_*`

**`ecn_doc`**（43 列）

| 字段 | 类型 | 说明 |
|---|---|---|
| `ecn_no` | VARCHAR(64) | 变更单号 |
| `title` | VARCHAR(255) | 变更标题 |
| `change_type` | VARCHAR(16) DEFAULT 'BOM' | BOM/ROUTE/DRAWING/MATERIAL |
| `source` | VARCHAR(16) | CUSTOMER/INTERNAL/QUALITY/COST |
| `product_id/product_name` / `bom_id` / `route_id` | — | 变更对象 |
| `reason` / `description` | TEXT | 变更原因与说明（必填原因） |
| `risk_level` | VARCHAR(16) DEFAULT 'MID' | LOW/MID/HIGH（高风险强制 BOSS 节点） |
| `effect_mode` | VARCHAR(16) DEFAULT 'IMMEDIATE' | IMMEDIATE（立即）/ DATE（指定日期）/ USE_UP（旧料用尽） |
| `effect_date` | DATE | `DATE` 方式生效日 |
| `switch_when_qty` | NUMERIC(18,4) | `USE_UP` 方式写下的切换阈值（执行时按旧料结存计算） |
| `status` | VARCHAR(24) DEFAULT 'DRAFT' | DRAFT/PENDING/APPROVED/REJECTED/EXECUTED/CLOSED/CANCELLED |
| `urgent` | SMALLINT | 加急标记 |
| `applicant_id/applicant_name/submitted_at/approved_at/rejected_reason` | — | 审批留痕 |
| `executed_at` / `closed_at` | DATETIME | 执行 / 归档时间 |
| `verify_due_at` / `verify_result` / `verified_at` | — | 执行后核对（RD-022）：期限、结论（DONE/OVERDUE）、核对时间 |
| `new_bom_id` / `new_bom_version` / `new_route_id` | — | 执行产物：克隆出的新 BOM / 新工艺及其版本号 |
| `execute_note` | TEXT | 执行备注与核对备注追加 |

**`ecn_line`**：`ecn_id` + `seq`；`action`（UPDATE/ADD/DELETE）；
`material_id/material_code/material_name`、`unit_id/unit_name`、
`old_qty/new_qty`、`old_loss_rate/new_loss_rate`、
`new_material_id/new_material_code/new_material_name`（换料）、
`old_process_id/old_process_name/new_process_id/new_process_name`（工艺变更）。

**`ecn_approval`**：`ecn_id` + `seq` + `node`（PROCESS/PRODUCTION/BOSS）、
`node_name`、`status`（PENDING/APPROVED/REJECTED/SKIPPED）、
`approver_user_id/approver_name`、`comment`、`acted_at`。串行链：前一节点通过才激活下一节点。

**`ecn_impact`**：`ecn_id`；`object_type`（WORK_ORDER/PURCHASE/STOCK/SHIPMENT）+
`object_id/object_no`；`product_id/product_name`；`qty/amount`（影响数量与金额）；
`status`（对象原状态）、`stage`（NOT_ISSUED/ISSUED/REMAINING 等阶段）；
`detail`(JSON 快照)；`handled/handled_at/note`（跟进标记，重算时按「类型 + ID」保留）。

### 14.5 既有表新增列

| 表 | 新增列 | 说明 |
|---|---|---|
| `product` | `shelf_life_days`、`expiry_warning_days`、`pick_policy`、`require_iqc`、`require_fqc`、`require_oqc` | 保质期与临期预警；智能选批策略（NONE/FEFO/FIFO）；三类质检卡点开关 |
| `batch` | `lock_reason`、`locked_at`、`locked_by`、`lock_source` | 效期/质检/让步/人工锁定留痕（`lock_source` = EXPIRY/QC/CONCESSION/MANUAL） |
| `stock_order` | `expiry_override_reason`、`pick_policy`、`pick_result` | 过期批次出库的书面原因；本单选批策略与选批结果快照 |

---

## 十五、第四批新增与变更（2026-11-03）

### 15.1 新增表一览（27 张）

| 域 | 表 | 用途 |
|---|---|---|
| 图纸（RD-001~009） | `drawing` | 图纸主档：编号/名称/类别/产品/负责人/受控状态/下载打印开关/通知人 |
| | `drawing_version` | 版本链：版本号、文件指纹、预览类型、受控状态、审批人、OCR 文本 |
| | `drawing_link` | 关联产品 / BOM 行 / 工序（被引用则不可删，BR-48） |
| | `drawing_access_log` | 访问留痕：`VIEW/DOWNLOAD/PRINT/DENIED` + 水印文本 + IP/UA |
| | `drawing_snapshot` | 派工快照：工单 → 受控版本与文件指纹（BR-47） |
| 排产（MF-011~016） | `capacity_calendar` | 产能日历：范围类型（全厂/部门/设备/班组）、工作日、日工时 |
| | `capacity_exception` | 产能例外：`HOLIDAY/OVERTIME/DOWNTIME/MAINTENANCE` + 区间 |
| | `schedule_run` | 排产运行留痕：模式（手工/EDD/PRIORITY/SPT/CHANGEOVER/INSERT/AI）、前后时间、操作人 |
| 安灯（MF-055~059） | `andon_sla_rule` | SLA 时限规则：范围 + 类型 → 分钟数 |
| | `andon_call` | 安灯单：类型/等级/状态/时限/停线标记/恢复时间/升级标记 |
| | `andon_action` | 处置流水：`ACK/HANDLE/TRANSFER/RESOLVE/CLOSE/CANCEL/REOPEN` + 意见与耗时 |
| 售后（AS-001~023） | `complaint` | 客诉主单：客户/批次/来源/类别/严重度/优先级/状态/响应时限/重复标记/合并指向 |
| | `complaint_action` | 处置履历（状态推进、升级、回访、责任判定） |
| | `complaint_improvement` | 改进措施：`PENDING/DOING/DONE/VERIFIED/CANCELLED` + 验证人与结论 |
| | `complaint_knowledge` | 知识库：症状/机型/处置方案/命中计数 |
| | `after_sales_order` | 售后工单：六类型（退货/换货/返修/补发/上门/索赔）+ 审批 + 关联退货单 |
| | `after_sales_cost` | 售后费用：六类费用 + 承担方 + 归集目标 |
| 语音（AI-011~022） | `voice_log` | 语音留痕：原始转写 / 归一文本 / 解析快照 / 置信度 / 轮次 / 代理标记 / 命中的工单任务与报工（BR-86） |
| | `voice_config` | 租户配置：开关、ASR 提供方与端点、确认要求、最大轮次、降级阈值、超量比例、别名表 |
| 标签（WM-036~040） | `label_template` | 标签模板：场景/尺寸/间距/协议/字段项/变量/条码类型与模式/默认标记 |
| | `label_print_job` | 打印流水：模板、载荷、**协议指令原文**、份数、打印机、状态、重打指向 |
| 开放平台（IF-21/22） | `open_app` | 应用：`app_key`、密钥密文与提示、scope 集合、状态、限流、IP 白名单、调用计数 |
| | `open_nonce` | 防重放：应用 + nonce + 过期时间（10 分钟窗口） |
| | `open_idempotency` | 幂等：`external_id` + 方法/路径 → 首次响应快照 + 命中计数 |
| | `webhook_endpoint` | 订阅：编码/名称/地址/密钥密文/事件集/自定义头/启用/连续失败数 |
| | `webhook_delivery` | 投递：事件 ID/类型/实体、载荷、状态、尝试次数、下次重试、响应码与耗时、签名、重放指向 |
| | `open_api_call_stat` | 调用日汇总：应用 × 日期 × 路径 → 总数/成功/失败/平均耗时 |

### 15.2 关键约束与索引

| 表 | 约束/索引 | 理由 |
|---|---|---|
| `drawing` / `drawing_version` | `current_version_id` 单值；版本受控状态由服务层互斥（BR-46） | 受控版本唯一，不依赖 DB 唯一键（作废旧版本需要历史行） |
| `drawing_access_log` | `(tenant_id, drawing_id, action)` + `created_at` 索引 | 审计查询与 `DENIED` 筛查 |
| `schedule_run` | `task_id`、`created_at` 索引 | 拖拽审计回溯 |
| `andon_call` | `status`、`due_at` 索引 | 看板与超时扫描 |
| `complaint` | `status`、`customer_id`、`batch_no`、`created_at` 索引 | 台账筛选、查重与客诉率窗口 |
| `voice_config` | `tenant_id` **唯一** | 一租户一份配置 |
| `open_app` | `app_key`、`status` 索引 | 鉴权与启用筛查 |
| `open_nonce` | `(app_id, nonce)` 索引 + `expires_at` 清理 | 防重放判定与定期清理 |
| `open_idempotency` | `(app_id, external_id)` 索引 | 幂等命中 |
| `webhook_delivery` | `status`、`event_type`、`next_retry_at` 索引 | 投递调度与死信重排 |
| `open_api_call_stat` | `(app_id, stat_date)` 索引 | 日汇总查询 |

### 15.3 既有表新增列

| 表 | 新增列 | 说明 |
|---|---|---|
| `api_log` | `app_id`、`event` | 开放平台调用方（站内请求为空）与事件名，用于调用审计与投递统计 |

### 15.4 迁移

| 版本 | 内容 |
|---|---|
| `b6f1c8d47a20` | 开放平台 6 表 + 标签 2 表 + 语音 2 表 |
| `c7a2e95f1b63`（head） | 图纸 5 表 + 排产 3 表 + 安灯 3 表 + 售后 6 表 + 存量补建 11 表 + `api_log` 补列 |

两条迁移均**幂等**（DDL 前探测 `_tables()/_columns()/_indexes()`）：项目运行时用
`create_all` 建表，存在「物理表已存在但 `alembic_version` 落后」的库。空库
`alembic upgrade head` 结果为 **178 张表**，列与索引与 ORM 完全一致。


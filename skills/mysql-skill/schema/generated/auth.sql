-- 生成物：auth 域建表 DDL（与 models 源码常量逐字节等价）
-- 来源: auth/models.py, auth/menu_models.py, auth/permission_models.py
-- 生成时间: 2026-09-14T15:22:26

-- ==== users ====
CREATE TABLE IF NOT EXISTS users (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    username    VARCHAR(64)  NOT NULL UNIQUE,
    password_hash VARCHAR(256) NOT NULL,
    phone       VARCHAR(20)  DEFAULT '' COMMENT '手机号，用于短信验证码登录',
    email       VARCHAR(128) DEFAULT '' COMMENT '邮箱',
    enterprise  VARCHAR(128) DEFAULT '' COMMENT '企业/公司名称',
    role        VARCHAR(32)  DEFAULT 'operator' COMMENT '角色: admin / operator / viewer',
    is_active   TINYINT(1)   DEFAULT 1 COMMENT '1=启用 0=禁用',
    created_at  DATETIME     DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_username (username),
    INDEX idx_phone (phone),
    INDEX idx_enterprise (enterprise)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表';

-- ==== sms_verification_logs ====
CREATE TABLE IF NOT EXISTS sms_verification_logs (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    phone       VARCHAR(20)  NOT NULL COMMENT '手机号',
    code        VARCHAR(10)  NOT NULL COMMENT '验证码',
    purpose     VARCHAR(32)  DEFAULT 'login' COMMENT '用途: login / reset_password',
    expires_at  DATETIME     NOT NULL COMMENT '过期时间',
    is_used     TINYINT(1)   DEFAULT 0 COMMENT '0=未使用 1=已使用',
    created_at  DATETIME     DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_phone_purpose (phone, purpose),
    INDEX idx_expires_at (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='短信验证码记录表';

-- ==== menus ====
CREATE TABLE IF NOT EXISTS menus (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    code          VARCHAR(64)  NOT NULL UNIQUE COMMENT '菜单编码（唯一）',
    name_zh       VARCHAR(128) NOT NULL DEFAULT '' COMMENT '中文名称',
    name_en       VARCHAR(128) NOT NULL DEFAULT '' COMMENT '英文名称',
    file_path     VARCHAR(512) NOT NULL DEFAULT '' COMMENT '前端路由/文件路径',
    menu_group    VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '菜单分组',
    desc_zh       VARCHAR(512) NOT NULL DEFAULT '' COMMENT '中文描述',
    desc_en       VARCHAR(512) NOT NULL DEFAULT '' COMMENT '英文描述',
    icon          VARCHAR(128) NOT NULL DEFAULT '' COMMENT '图标标识',
    sort_order    INT          NOT NULL DEFAULT 0 COMMENT '排序值（小在前）',
    is_active     TINYINT(1)   NOT NULL DEFAULT 1 COMMENT '1=启用 0=停用',
    created_at    DATETIME     DEFAULT CURRENT_TIMESTAMP,
    updated_at    DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_menu_group (menu_group),
    INDEX idx_is_active (is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='前端菜单表';

-- ==== languages ====
CREATE TABLE IF NOT EXISTS languages (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    code        VARCHAR(128) NOT NULL UNIQUE COMMENT '词条编码（唯一）',
    text_zh     VARCHAR(512) NOT NULL DEFAULT '' COMMENT '中文',
    text_en     VARCHAR(512) NOT NULL DEFAULT '' COMMENT '英文',
    created_at  DATETIME     DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='语言词条表';

-- ==== role_menus ====
CREATE TABLE IF NOT EXISTS role_menus (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    role_id     INT NOT NULL COMMENT '关联 roles.id',
    menu_id     INT NOT NULL COMMENT '关联 menus.id',
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_role_menu (role_id, menu_id),
    INDEX idx_role_id (role_id),
    INDEX idx_menu_id (menu_id),
    FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE,
    FOREIGN KEY (menu_id) REFERENCES menus(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色-菜单关联表';

-- ==== roles ====
CREATE TABLE IF NOT EXISTS roles (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    name        VARCHAR(32)  NOT NULL UNIQUE COMMENT '角色名: admin / analyst / operator / viewer',
    description VARCHAR(255) DEFAULT '' COMMENT '角色描述',
    is_system   TINYINT(1)   DEFAULT 0 COMMENT '1=系统内置角色（不可删除）',
    created_at  DATETIME     DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色表';

-- ==== user_roles ====
CREATE TABLE IF NOT EXISTS user_roles (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    user_id     BIGINT NOT NULL COMMENT '关联 users.id',
    role_id     INT    NOT NULL COMMENT '关联 roles.id',
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uk_user_role (user_id, role_id),
    INDEX idx_user_id (user_id),
    INDEX idx_role_id (role_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户-角色关联表';

-- ==== assets ====
CREATE TABLE IF NOT EXISTS assets (
    id               INT AUTO_INCREMENT PRIMARY KEY,
    name             VARCHAR(128) NOT NULL COMMENT '资产名称（展示用）',
    asset_type       VARCHAR(32)  NOT NULL COMMENT '类型: database_table | file_directory | file_path',
    asset_identifier VARCHAR(512) NOT NULL COMMENT '资产标识（表名或目录绝对路径）',
    description      VARCHAR(512) DEFAULT '' COMMENT '描述',
    is_sensitive     TINYINT(1)   DEFAULT 0 COMMENT '1=敏感资产',
    metadata_json    JSON         DEFAULT NULL COMMENT '扩展元数据',
    created_at       DATETIME     DEFAULT CURRENT_TIMESTAMP,
    updated_at       DATETIME     DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_asset (asset_type, asset_identifier),
    INDEX idx_asset_type (asset_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='资产注册表';

-- ==== role_asset_permissions ====
CREATE TABLE IF NOT EXISTS role_asset_permissions (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    role_id     INT NOT NULL COMMENT '关联 roles.id',
    asset_id    INT NOT NULL COMMENT '关联 assets.id',
    can_read    TINYINT(1) DEFAULT 0 COMMENT '1=可读',
    can_write   TINYINT(1) DEFAULT 0 COMMENT '1=可写',
    can_admin   TINYINT(1) DEFAULT 0 COMMENT '1=可管理（删除/修改资产）',
    created_at  DATETIME   DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME   DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_role_asset (role_id, asset_id),
    INDEX idx_role_id (role_id),
    INDEX idx_asset_id (asset_id),
    FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE,
    FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色-资产权限表';

-- ==== access_audit_log ====
CREATE TABLE IF NOT EXISTS access_audit_log (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    user_id     BIGINT       NOT NULL COMMENT '用户ID',
    username    VARCHAR(64)  DEFAULT '' COMMENT '用户名（冗余，便于查询）',
    asset_type  VARCHAR(32)  DEFAULT '' COMMENT '资产类型',
    asset_name  VARCHAR(256) DEFAULT '' COMMENT '资产标识',
    action      VARCHAR(16)  NOT NULL COMMENT 'READ | WRITE | ADMIN | DENIED',
    detail      TEXT         DEFAULT NULL COMMENT '详细信息（SQL语句/文件路径等）',
    ip_address  VARCHAR(64)  DEFAULT '' COMMENT '客户端IP',
    created_at  DATETIME     DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_user_id (user_id),
    INDEX idx_action (action),
    INDEX idx_created_at (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='访问审计日志表';

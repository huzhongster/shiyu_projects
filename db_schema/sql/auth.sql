-- ═══════════════════════════════════════════════════════════════════════════
-- 账号与登录认证（用户名/密码注册、登录、会话、图形验证码）
--
-- 表：
--   jac_user          用户账号（PBKDF2 密码哈希、角色、锁定状态）
--   jac_user_session  服务端会话（只存 Token 的 SHA-256，可即时吊销）
--   jac_captcha       一次性图形验证码（4 位数字，5 分钟过期）
--
-- 说明：时间列由应用层写入 UTC naive 时间，不依赖 MySQL 专有函数，
--       兼容 GaussDB M 兼容模式。
-- ═══════════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_user (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  username        VARCHAR(64)  NOT NULL COMMENT '用户名（展示用原始大小写）',
  user_uid        VARCHAR(64)  NULL COMMENT '公开随机用户 ID（256 位随机值）',
  username_norm   VARCHAR(64)  NOT NULL COMMENT '小写归一用户名（唯一键，兼容大小写敏感库）',
  password_hash   VARCHAR(255) NOT NULL COMMENT 'PBKDF2-HMAC-SHA256 哈希',
  display_name    VARCHAR(64)  NOT NULL DEFAULT '' COMMENT '显示名',
  role            VARCHAR(32)  NOT NULL DEFAULT 'quality' COMMENT '角色：admin/quality/process/engineer/supplier',
  status          TINYINT      NOT NULL DEFAULT 1 COMMENT '1 启用 0 禁用 2 待审批',
  account_expires_at DATETIME  NULL COMMENT '账号有效期（UTC）',
  must_change_password TINYINT NOT NULL DEFAULT 0 COMMENT '首次登录/重置后必须改密',
  temp_password_expires_at DATETIME NULL COMMENT '临时密码有效期（UTC）',
  password_changed_at DATETIME NULL COMMENT '最近改密时间（UTC）',
  password_expires_at DATETIME NULL COMMENT '密码过期时间（UTC）',
  email           VARCHAR(128) NULL COMMENT '绑定邮箱',
  phone           VARCHAR(32)  NULL COMMENT '绑定手机号',
  birthday        DATE         NULL COMMENT '生日（仅用于禁止作为密码）',
  failed_attempts INT          NOT NULL DEFAULT 0 COMMENT '连续登录失败次数',
  locked_until    DATETIME     NULL COMMENT '锁定截止时间（UTC）',
  last_login_at   DATETIME     NULL COMMENT '最近登录时间（UTC）',
  created_at      DATETIME     NOT NULL,
  updated_at      DATETIME     NOT NULL,
  UNIQUE KEY jac_user_uk_username_norm (username_norm),
  UNIQUE KEY jac_user_uk_user_uid (user_uid),
  KEY jac_user_idx_role (role),
  KEY jac_user_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户账号';

CREATE TABLE IF NOT EXISTS jac_user_session (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  user_id      BIGINT      NOT NULL COMMENT 'jac_user.id',
  token_hash   CHAR(64)    NOT NULL COMMENT 'Bearer Token 的 SHA-256',
  expires_at   DATETIME    NOT NULL COMMENT '过期时间（UTC）',
  revoked_at   DATETIME    NULL COMMENT '吊销时间（UTC）',
  ip           VARCHAR(64)  NOT NULL DEFAULT '',
  user_agent   VARCHAR(255) NOT NULL DEFAULT '',
  created_at   DATETIME     NOT NULL,
  last_seen_at DATETIME     NULL,
  UNIQUE KEY jac_user_session_uk_token_hash (token_hash),
  KEY jac_user_session_idx_user (user_id),
  KEY jac_user_session_idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户登录会话';

CREATE TABLE IF NOT EXISTS jac_captcha (
  id         VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '验证码 ID（UUID）',
  code       CHAR(4)     NOT NULL COMMENT '4 位数字答案',
  expires_at DATETIME    NOT NULL COMMENT '过期时间（UTC）',
  used_at    DATETIME    NULL COMMENT '使用/作废时间（UTC）',
  created_at DATETIME    NOT NULL,
  KEY jac_captcha_idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次性图形验证码';

-- ═══════════════════════════════════════════════════════════════════════════
-- 服务端 Cookie 会话、设备签名、自动登录与防重放（auth v2）
--
-- 旧 jac_user_session / jac_captcha 仅保留历史数据，不再参与认证。
-- 验证码只保存带服务端密钥的摘要，避免库内明文直接泄露答案。
-- ═══════════════════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_auth_captcha (
  id         VARCHAR(64) NOT NULL PRIMARY KEY COMMENT '验证码 ID',
  code_hash  CHAR(64)    NOT NULL COMMENT '带服务端密钥的验证码摘要',
  expires_at DATETIME    NOT NULL COMMENT '过期时间（UTC）',
  used_at    DATETIME    NULL COMMENT '使用/作废时间（UTC）',
  created_at DATETIME    NOT NULL,
  KEY jac_auth_captcha_idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次性图形验证码（摘要存储）';

CREATE TABLE IF NOT EXISTS jac_auth_device (
  id           BIGINT AUTO_INCREMENT PRIMARY KEY,
  device_id    VARCHAR(64) NOT NULL COMMENT '浏览器生成的不透明设备标识',
  user_id      BIGINT      NOT NULL COMMENT 'jac_user.id',
  public_key   TEXT        NOT NULL COMMENT 'WebCrypto ECDSA P-256 公钥 JWK',
  status       VARCHAR(16) NOT NULL DEFAULT 'pending' COMMENT 'pending/active/revoked',
  label        VARCHAR(128) NOT NULL DEFAULT '' COMMENT '设备说明',
  created_at   DATETIME    NOT NULL,
  activated_at DATETIME    NULL,
  revoked_at   DATETIME    NULL,
  last_seen_at DATETIME    NULL,
  UNIQUE KEY jac_auth_device_uk_user_device (user_id, device_id),
  KEY jac_auth_device_idx_device (device_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户设备公钥';

CREATE TABLE IF NOT EXISTS jac_auth_session (
  id                 BIGINT AUTO_INCREMENT PRIMARY KEY,
  session_hash       CHAR(64)    NOT NULL COMMENT 'Cookie 会话标识的 SHA-256',
  user_id            BIGINT      NOT NULL,
  device_id          VARCHAR(64) NOT NULL,
  epoch              BIGINT      NOT NULL COMMENT '签发时的 jac_user.session_epoch',
  activated_at       DATETIME    NULL COMMENT '完成设备证明后激活；NULL 为待激活',
  remember_requested TINYINT     NOT NULL DEFAULT 0 COMMENT '登录时是否勾选保持登录',
  scheme             VARCHAR(8)  NOT NULL DEFAULT 'https' COMMENT '签发通道',
  idle_expires_at    DATETIME    NOT NULL,
  absolute_expires_at DATETIME   NOT NULL,
  revoked_at         DATETIME    NULL,
  ip                 VARCHAR(64)  NOT NULL DEFAULT '',
  user_agent         VARCHAR(255) NOT NULL DEFAULT '',
  created_at         DATETIME    NOT NULL,
  last_seen_at       DATETIME    NULL,
  UNIQUE KEY jac_auth_session_uk_hash (session_hash),
  KEY jac_auth_session_idx_user (user_id),
  KEY jac_auth_session_idx_device (device_id),
  KEY jac_auth_session_idx_expires (idle_expires_at),
  KEY jac_auth_session_idx_absolute (absolute_expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='服务端认证会话';

CREATE TABLE IF NOT EXISTS jac_auth_global_lock (
  id          TINYINT     NOT NULL PRIMARY KEY,
  updated_at  DATETIME(3) NOT NULL COMMENT '会话容量并发锁行'
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话全局并发容量锁';

CREATE TABLE IF NOT EXISTS jac_auth_remember (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  token_hash       CHAR(64)    NOT NULL COMMENT '自动登录令牌 SHA-256',
  family_id        VARCHAR(64) NOT NULL COMMENT '轮换族；重用即整族作废',
  user_id          BIGINT      NOT NULL,
  device_id        VARCHAR(64) NOT NULL,
  expires_at       DATETIME    NOT NULL,
  used_at          DATETIME    NULL,
  revoked_at       DATETIME    NULL,
  replaced_by_hash CHAR(64)    NULL,
  created_at       DATETIME    NOT NULL,
  UNIQUE KEY jac_auth_remember_uk_hash (token_hash),
  KEY jac_auth_remember_idx_user (user_id),
  KEY jac_auth_remember_idx_family (family_id),
  KEY jac_auth_remember_idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='自动登录轮换令牌';

CREATE TABLE IF NOT EXISTS jac_auth_nonce (
  device_id  VARCHAR(64)  NOT NULL,
  nonce      VARCHAR(128) NOT NULL,
  expires_at DATETIME     NOT NULL,
  PRIMARY KEY (device_id, nonce),
  KEY jac_auth_nonce_idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='请求防重放序号';

CREATE TABLE IF NOT EXISTS jac_auth_throttle (
  key_hash        CHAR(64)    NOT NULL PRIMARY KEY COMMENT '账号/IP 伪名摘要',
  scope           VARCHAR(16) NOT NULL COMMENT 'user/ip/signature',
  failures        INT         NOT NULL DEFAULT 0,
  lock_count      INT         NOT NULL DEFAULT 0,
  first_failed_at DATETIME    NOT NULL,
  locked_until    DATETIME    NULL,
  updated_at      DATETIME    NOT NULL,
  KEY jac_auth_throttle_idx_lock (locked_until)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录与签名失败限流';

CREATE TABLE IF NOT EXISTS jac_auth_audit (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  user_id    BIGINT      NULL,
  username   VARCHAR(64) NOT NULL DEFAULT '',
  event      VARCHAR(64) NOT NULL,
  ip         VARCHAR(64) NOT NULL DEFAULT '',
  detail     VARCHAR(255) NOT NULL DEFAULT '',
  created_at DATETIME    NOT NULL,
  KEY jac_auth_audit_idx_user (user_id),
  KEY jac_auth_audit_idx_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='认证安全审计';

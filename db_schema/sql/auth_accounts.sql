-- ═══════════════════════════════════════════════════════════════
-- 账号生命周期、密码历史、一次性验证码与动作令牌
-- ═══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS jac_user_password_history (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  user_id       BIGINT       NOT NULL COMMENT 'jac_user.id',
  password_hash VARCHAR(255) NOT NULL,
  changed_at    DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY jac_user_password_history_idx_user (user_id, changed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='密码历史（禁止复用）';

CREATE TABLE IF NOT EXISTS jac_auth_otp (
  id              VARCHAR(64)  NOT NULL PRIMARY KEY COMMENT '一次性验证码 ID',
  user_id         BIGINT       NULL COMMENT '关联用户（注册前可为空）',
  purpose         VARCHAR(32)  NOT NULL COMMENT 'register / reset_password / bind_contact',
  channel         VARCHAR(16)  NOT NULL COMMENT 'email / sms',
  destination_hash CHAR(64)    NOT NULL COMMENT '联系方式 HMAC，不存明文',
  code_hash       CHAR(64)     NOT NULL COMMENT '验证码 HMAC',
  context         MEDIUMTEXT   NULL COMMENT '注册等流程的待处理上下文（仅存密码哈希，不存明文密码）',
  expires_at      DATETIME     NOT NULL,
  attempts        INT          NOT NULL DEFAULT 0,
  max_attempts    INT          NOT NULL DEFAULT 5,
  used_at         DATETIME     NULL,
  created_at      DATETIME     NOT NULL,
  KEY jac_auth_otp_idx_user (user_id),
  KEY jac_auth_otp_idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='一次性邮箱/短信验证码';

CREATE TABLE IF NOT EXISTS jac_auth_action_token (
  token_hash  CHAR(64)    NOT NULL PRIMARY KEY,
  user_id     BIGINT      NULL,
  purpose     VARCHAR(32) NOT NULL COMMENT 'reset_password / register',
  context     MEDIUMTEXT  NULL,
  expires_at  DATETIME    NOT NULL,
  used_at     DATETIME    NULL,
  created_at  DATETIME    NOT NULL,
  KEY jac_auth_action_token_idx_user (user_id),
  KEY jac_auth_action_token_idx_expires (expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='短时一次性动作令牌';

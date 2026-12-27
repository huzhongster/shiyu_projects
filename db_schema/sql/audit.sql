-- 安全审计日志锚点（日志本体在独立卷 /var/log/jac-audit）
CREATE TABLE IF NOT EXISTS jac_audit_anchor (
  id         BIGINT AUTO_INCREMENT PRIMARY KEY,
  stream_id  VARCHAR(64)  NOT NULL COMMENT '审计日志流标识',
  day        CHAR(8)      NOT NULL COMMENT 'UTC 日期 YYYYMMDD',
  seq        BIGINT       NOT NULL COMMENT '链序号',
  hash       CHAR(64)     NOT NULL COMMENT '记录 HMAC',
  key_id     VARCHAR(32)  NOT NULL DEFAULT 'v1',
  created_at DATETIME(3)  NOT NULL,
  UNIQUE KEY jac_audit_anchor_uk_stream_day_seq (stream_id, day, seq),
  KEY jac_audit_anchor_idx_day (day)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='审计日志哈希链锚点';

CREATE TABLE IF NOT EXISTS jac_auth_config_state (
  id              INT PRIMARY KEY,
  config_hash     CHAR(64)    NOT NULL,
  config_snapshot MEDIUMTEXT  NOT NULL,
  updated_at      DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='认证安全配置基线（变更审计）';

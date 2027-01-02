-- 按账号资源配额（最小保底 / 最大封顶）与每日用量
CREATE TABLE IF NOT EXISTS jac_resource_quota (
  user_id                    BIGINT      NOT NULL PRIMARY KEY,
  min_concurrent_requests    INT         NOT NULL DEFAULT 1,
  max_concurrent_requests    INT         NOT NULL DEFAULT 1000,
  min_requests_per_minute    INT         NOT NULL DEFAULT 10,
  max_requests_per_minute    INT         NOT NULL DEFAULT 60000,
  min_upload_bytes_per_day   BIGINT      NOT NULL DEFAULT 1048576,
  max_upload_bytes_per_day   BIGINT      NOT NULL DEFAULT 104857600,
  max_sessions               INT         NOT NULL DEFAULT 1,
  max_request_body_bytes     BIGINT      NOT NULL DEFAULT 33554432,
  updated_by                 VARCHAR(64) NOT NULL DEFAULT '',
  updated_at                 DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号资源配额';

CREATE TABLE IF NOT EXISTS jac_resource_usage (
  user_id        BIGINT      NOT NULL,
  day            CHAR(8)     NOT NULL COMMENT 'UTC 日期 YYYYMMDD',
  request_bytes  BIGINT      NOT NULL DEFAULT 0,
  request_count  BIGINT      NOT NULL DEFAULT 0,
  updated_at     DATETIME(3) NOT NULL,
  PRIMARY KEY (user_id, day)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号每日资源用量';

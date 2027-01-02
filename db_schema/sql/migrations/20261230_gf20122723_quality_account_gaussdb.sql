-- 单账号迁移：朱锐（GF20122723，质量角色）
-- 目标表：jac_paint_agent.jac_user
-- 仅保存 PBKDF2-HMAC-SHA256 密码哈希，不包含明文密码。
-- 以 username_norm 唯一键幂等写入；重复执行会覆盖密码并对已有会话失效。

SET search_path TO jac_paint_agent;

BEGIN;

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_SpoZJA4qo7StP_InhQuLOUn75DZH68sLbetJLXEEXPA', 'GF20122723', 'gf20122723', 'pbkdf2_sha256$200000$w7f7XzdM13vjC1oeECPltw==$n8dc0rKI7WRZZyZdUve9vpL3iID+SHC/BYeG3xmdmf8=',
  '朱锐', 'quality', 1, NULL, 0, NULL,
  CURRENT_TIMESTAMP, DATE_ADD(CURRENT_TIMESTAMP, INTERVAL 180 DAY), 0, NULL,
  0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
)
ON DUPLICATE KEY UPDATE
  user_uid = COALESCE(user_uid, VALUES(user_uid)),
  display_name = VALUES(display_name),
  role = VALUES(role),
  status = VALUES(status),
  account_expires_at = VALUES(account_expires_at),
  must_change_password = VALUES(must_change_password),
  temp_password_expires_at = VALUES(temp_password_expires_at),
  password_hash = VALUES(password_hash),
  password_changed_at = VALUES(password_changed_at),
  password_expires_at = VALUES(password_expires_at),
  failed_attempts = VALUES(failed_attempts),
  locked_until = VALUES(locked_until),
  session_epoch = session_epoch + 1,
  updated_at = VALUES(updated_at);

COMMIT;

-- 执行结果核对：应返回 1 行，role=quality，status=1，must_change_password=0。
SELECT username, display_name, role, status, must_change_password,
       password_changed_at, password_expires_at
FROM jac_user
WHERE username_norm = 'gf20122723';

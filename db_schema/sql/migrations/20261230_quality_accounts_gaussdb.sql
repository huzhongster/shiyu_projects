-- 质量角色账号迁移脚本（GaussDB M 兼容模式）
-- 目标表：jac_paint_agent.jac_user
--
-- 执行方式：在目标 GaussDB 上使用 gsql 执行本文件，例如：
--   gsql -d <database> -U <user> -f 20261230_quality_accounts_gaussdb.sql
--
-- 说明：
--   1. 仅保存 PBKDF2-HMAC-SHA256 密码哈希，不包含明文密码。
--   2. 以 username_norm 唯一键做幂等写入；重复执行会同步这些账号的
--      显示名、角色、状态和密码，并使已有会话失效。
--   3. 密码有效期从脚本执行时间起 180 天，账号不设置到期时间。
--   4. 如目标 schema 不叫 jac_paint_agent，请先修改下面的 search_path。

SET search_path TO jac_paint_agent;

BEGIN;

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_Zs9pqAZCvpt5H6xLh0UhB8mRAePsuT-0keJ7Z2vrQvM', 'JK20240002', 'jk20240002', 'pbkdf2_sha256$200000$mPkv0mruexXKrtpvYfah2w==$kovPvX/J0Bt/06IhtKK5/niy/0YDBBxCnjlQRwwzEGs=',
  '魏大卫', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_dlaDAvSL2z2c2FtJWbPrjaM_kUbyi5vXIC3x2mlIEhA', 'JK20240021', 'jk20240021', 'pbkdf2_sha256$200000$Tk3aLjKGMD12Nu6JS1KAfA==$7X8Xt7D03AOgSZzzSAyCfKTvP4LNLKjMeNyhT3dZ7yw=',
  '毛亮', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_AKyrWoajPLDGEP8bg5btVw4PhwCapLjO1OOYMp14m44', 'JK20080935', 'jk20080935', 'pbkdf2_sha256$200000$tJJ/yOkRA1NQ5dB0MM2uyA==$gqolQQmprkeQFGfxYacY+y6e5Jg9ixmUQH7wmEnvzsI=',
  '刘云鹏', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_Ld9Zh2BQp6iyc0tOmPgh-y0d0yg8CbDlBDT6wTy5pwo', 'JK20101671', 'jk20101671', 'pbkdf2_sha256$200000$ZYifTj4DuZoJWZhMGmpiMw==$hH/2lLIlLDwZiGiVp6ibEPB3T/Jsg9qQ3cUmMOMEleY=',
  '荣传甲', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_u40e-Cn-ax1iyNbhXq0iLO098UKOVJFZeQtWBZK3W0M', 'JK20250917', 'jk20250917', 'pbkdf2_sha256$200000$GoAuGPAb80aMhoSXPLBW8g==$fj74eKAe2gQmRLWAOk2xyl3PdnEJ/bzwA49dTDevxRk=',
  '汪郁媚', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_uiVpu36NBMBYs_dY-3Ui5C4gPMk8L80g31pf4X4vE5w', 'JK20251015', 'jk20251015', 'pbkdf2_sha256$200000$qVmQ8AH8uEmbIYH4qB6gZg==$+5I6DFqI17csRD83BtNw9iui0ba9NADpswKvCrEQmlI=',
  '万雪松', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_36ctGQkEfwxFvYIQ0LoUIdhdF0HKvjFGrRijnm5336w', 'JK20251170', 'jk20251170', 'pbkdf2_sha256$200000$mBYWOEqB0lIgg1mG2yLQkw==$tWuuZZ9f2I7HRadD7umNbw3C13zoUWwXf7NLLqJKlLo=',
  '刘熙', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_yNRBG4MTp_rly3XfZAxWvQhAPpJSLVW-Csb_AS_02cg', 'JK20240212', 'jk20240212', 'pbkdf2_sha256$200000$vhgHswoizb/JmJL88GwHNA==$9U+m9vv9TfdwIn1jhs4ANOzLRmT3AEG4d5tQCQojw8Q=',
  '倪翔', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_H0dP_HVybkWzFfHEZ2xMBYEtfcZwzPz5DWxx3L2VzXo', 'JK20261307', 'jk20261307', 'pbkdf2_sha256$200000$kJ01ioc6FkpymSSc6ihNzw==$1rkKI9rsjgNC/vMN13pRQJvSKbnPrrbmtvk7mkM0cUw=',
  '王海刚', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr_WRKbObo77DrbVSTiwQJRGxbesh2cXiEbXSxhc4nq48E', 'JK20071012', 'jk20071012', 'pbkdf2_sha256$200000$nRIDvCTR624Gdo3Qu1fWAA==$fAULZavoTm0v9mYxlX76V45rBSvgLXsXVpREE7BcM8E=',
  '潘瑞虎', 'quality', 1, NULL, 0, NULL,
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

INSERT INTO jac_user (
  user_uid, username, username_norm, password_hash, display_name, role, status,
  account_expires_at, must_change_password, temp_password_expires_at,
  password_changed_at, password_expires_at, failed_attempts, locked_until,
  session_epoch, created_at, updated_at
) VALUES (
  'usr__Km9EdCCg8AxGyYbd15nqy5Vr3d6CZGUHwm7sK28wBI', 'JK20240274', 'jk20240274', 'pbkdf2_sha256$200000$swGNwUvEdEA2qj95fc2ugg==$ACcB4X56YazxX+FS0oOXKATnztv3Xz+TtVZ/YkF9RTA=',
  '朱凯琦', 'quality', 1, NULL, 0, NULL,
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

-- 执行结果核对：应返回 12 行，role 均为 quality，status 均为 1。
SELECT username, display_name, role, status, must_change_password,
       password_changed_at, password_expires_at
FROM jac_user
WHERE username_norm IN ('jk20240002', 'jk20240021', 'jk20080935', 'jk20101671', 'jk20250917', 'jk20251015', 'jk20251170', 'jk20240212', 'jk20261307', 'jk20071012', 'jk20240274', 'gf20122723')
ORDER BY username;

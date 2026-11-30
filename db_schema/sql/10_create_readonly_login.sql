-- =============================================================================
-- 10_create_readonly_login.sql
-- 创建 MES 智能体的只读登录（默认名 mes_ro）。
--
-- 【推荐用法】直接用脚本，它会读 config/db_config.json 里的 user / password，
-- 账号名与口令自动和配置一致，且建完会实测 SELECT / INSERT / UPDATE / DELETE：
--     python -m tools.bootstrap_readonly_login          # 建号 + 验证
--     python -m tools.bootstrap_readonly_login --check  # 只看将要执行的 SQL
--
-- 本文件是**手工执行的等价版本**，用于不方便跑 Python 的环境。
-- 注意：下面的账号名要和 config/db_config.json 的 "user" 一致，否则应用连不上。
--
-- 用法（不要把口令写进仓库）：
--   sqlcmd -S 127.0.0.1 -U sa -P '<sa 口令>' -d HSMES_FengMei_SH_MP \
--          -v MES_RO_PASSWORD='<强口令>' -i db_schema/sql/10_create_readonly_login.sql
--
-- 设计要点：
--   1. 只给 db_datareader —— 所有业务表的 SELECT 都够用，包括视图与系统目录；
--   2. 显式 DENY 写操作 —— 即使将来误加了角色，权限也不会被继承放大
--      （DENY 优先于 GRANT）；
--   3. 拒绝 EXECUTE —— 存储过程可能间接写库，直接掐掉；
--   4. 口令由 sqlcmd 变量传入，本文件不含任何真实凭据。
--
-- 注意（踩过的坑）：不要在数据库范围 DENY CONTROL / TAKE OWNERSHIP。
--   CONTROL 是数据库的“总权限”，一旦 DENY，SQL Server 会连带否决该库上的
--   所有子权限，包括 CONNECT。表现为登录能连到 master，但一连
--   HSMES_FengMei_SH_MP 就报 18456（Reason: Failed to open the explicitly
--   specified database），看起来像“数据库没启动”。只读账号本来就只有
--   db_datareader，不需要再 DENY CONTROL。
-- =============================================================================

IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = N'mes_ro')
BEGIN
    CREATE LOGIN [mes_ro]
        WITH PASSWORD = N'$(MES_RO_PASSWORD)',
             CHECK_POLICY = ON,
             CHECK_EXPIRATION = OFF,
             DEFAULT_DATABASE = [HSMES_FengMei_SH_MP];
END
GO

USE [HSMES_FengMei_SH_MP];
GO

IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'mes_ro')
BEGIN
    CREATE USER [mes_ro] FOR LOGIN [mes_ro];
END
GO

ALTER ROLE [db_datareader] ADD MEMBER [mes_ro];
GO

-- 仅 DENY 具体写权限；CONTROL / TAKE OWNERSHIP 见文件头说明，切勿加回。
DENY INSERT, UPDATE, DELETE, ALTER, EXECUTE
    TO [mes_ro];
GO

DENY CREATE TABLE, CREATE VIEW, CREATE PROCEDURE, CREATE FUNCTION
    TO [mes_ro];
GO

-- 校验 1：必须以 mes_ro 自己的安全上下文求值，用 sa 求值永远得到 1。
EXECUTE AS LOGIN = N'mes_ro';
GO
SELECT  [user_name]     = USER_NAME(),
        [can_select]    = HAS_PERMS_BY_NAME(N'dbo.Pack_BatteryScrew', 'OBJECT', 'SELECT'),
        [can_insert]    = HAS_PERMS_BY_NAME(N'dbo.Pack_BatteryScrew', 'OBJECT', 'INSERT'),
        [can_update]    = HAS_PERMS_BY_NAME(N'dbo.Pack_BatteryScrew', 'OBJECT', 'UPDATE'),
        [can_delete]    = HAS_PERMS_BY_NAME(N'dbo.Pack_BatteryScrew', 'OBJECT', 'DELETE'),
        [can_ddl]       = HAS_PERMS_BY_NAME(N'dbo', 'SCHEMA', 'ALTER');
REVERT;
GO

-- 校验 2：预期 reader = 1（应看到 1 | 1 | 0 | 0 | 0 | 0）
SELECT  [user_name] = dp.name,
        [db_datareader] = ISNULL((
            SELECT 1 FROM sys.database_role_members rm
            JOIN sys.database_principals r ON r.principal_id = rm.role_principal_id
            WHERE rm.member_principal_id = dp.principal_id
              AND r.name = 'db_datareader'), 0)
FROM    sys.database_principals dp
WHERE   dp.name = N'mes_ro';
GO

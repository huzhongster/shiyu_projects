-- 0003 运行时可覆盖的应用配置（技能生效目录等）
--
-- 与 .env 的分工：
--   .env            提供出厂默认值（部署时设定，改动需重启）
--   app_settings    存运行时通过界面修改的覆盖值（立即生效，无需重启）
-- 读取顺序：本表优先，缺失时回落到 .env。

CREATE TABLE app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

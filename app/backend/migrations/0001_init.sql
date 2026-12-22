-- 0001 初始 schema：用户、刷新令牌、技能目录、安装关系

CREATE TABLE users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         VARCHAR(255) NOT NULL,
    display_name  VARCHAR(80)  NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role          VARCHAR(20)  NOT NULL DEFAULT 'user',
    is_active     BOOLEAN      NOT NULL DEFAULT 1,
    created_at    DATETIME     NOT NULL DEFAULT (datetime('now')),
    last_login_at DATETIME
);

CREATE UNIQUE INDEX ux_users_email ON users (lower(email));

CREATE TABLE refresh_tokens (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER      NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash VARCHAR(64)  NOT NULL,
    expires_at DATETIME     NOT NULL,
    revoked_at DATETIME,
    created_at DATETIME     NOT NULL DEFAULT (datetime('now')),
    user_agent VARCHAR(255),
    client_ip  VARCHAR(64)
);

CREATE UNIQUE INDEX ux_refresh_tokens_hash ON refresh_tokens (token_hash);
CREATE INDEX ix_refresh_tokens_user ON refresh_tokens (user_id);

CREATE TABLE skills (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    slug             VARCHAR(120) NOT NULL,
    display_name     VARCHAR(200) NOT NULL,
    category         VARCHAR(60)  NOT NULL,
    category_label   VARCHAR(60)  NOT NULL DEFAULT '',
    priority         VARCHAR(4)   NOT NULL DEFAULT 'P3',
    sequence         INTEGER      NOT NULL DEFAULT 0,
    scene            VARCHAR(200) NOT NULL DEFAULT '',
    capability       TEXT         NOT NULL DEFAULT '',
    value            TEXT         NOT NULL DEFAULT '',
    acceptance       TEXT         NOT NULL DEFAULT '',
    default_table    VARCHAR(120) NOT NULL DEFAULT '',
    metric_count     INTEGER      NOT NULL DEFAULT 0,
    root_cause_count INTEGER      NOT NULL DEFAULT 0,
    data_sources     VARCHAR(120) NOT NULL DEFAULT 'csv',
    source_path      TEXT         NOT NULL DEFAULT '',
    created_at       DATETIME     NOT NULL DEFAULT (datetime('now')),
    updated_at       DATETIME     NOT NULL DEFAULT (datetime('now'))
);

CREATE UNIQUE INDEX ux_skills_slug ON skills (slug);
CREATE INDEX ix_skills_category ON skills (category);
CREATE INDEX ix_skills_priority ON skills (priority);

CREATE TABLE installations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER  NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    skill_id     INTEGER  NOT NULL REFERENCES skills (id) ON DELETE CASCADE,
    installed_at DATETIME NOT NULL DEFAULT (datetime('now')),
    created_at   DATETIME NOT NULL DEFAULT (datetime('now'))
);

CREATE UNIQUE INDEX uq_installation_user_skill ON installations (user_id, skill_id);
CREATE INDEX ix_installations_user_created ON installations (user_id, installed_at DESC);
CREATE INDEX ix_installations_skill ON installations (skill_id);

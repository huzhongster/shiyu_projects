#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立脚本：在 GaussDB 中初始化/升级增量功能表结构与字段（M 兼容模式）。

覆盖本项目在 ``init_auth_gaussdb.py`` / ``init_fmea_gaussdb.py`` /
``init_vision_gaussdb.py`` 之后新增的功能模块：

  * 认证与会话安全 v2：``jac_auth_captcha / device / session / global_lock /
    remember / nonce / throttle / audit``，以及 ``jac_user`` 新增字段
    （``user_uid``、账号/密码有效期、绑定信息、``session_epoch`` 等）；
  * 账号生命周期：``jac_user_password_history``、``jac_auth_otp``、
    ``jac_auth_action_token``；
  * 安全审计与配置基线：``jac_audit_anchor``、``jac_auth_config_state``；
  * 资源控制：``jac_resource_quota``、``jac_resource_usage``；
  * 文件上传与 BLOB 存储：``jac_file``、``jac_file_chunk``，以及
    ``jac_attachment / jac_kb_document / jac_report`` 的 ``file_id``；
  * 整改闭环：``jac_rectify_ticket`` 最新字段与索引、``jac_rectify_event``；
  * 其他此前通过启动迁移补列的表：``jac_supplier_alert``、``jac_conversation``、
    ``jac_message``、``jac_request_log``、``jac_evidence``，以及配套的
    ``jac_kb_chunk`` 等基础表（``CREATE TABLE IF NOT EXISTS``，已有表不丢数据）。

实现约定（与现有三个 init_*_gaussdb.py 保持一致，并针对本脚本增强）：
  * 不依赖本项目任何其他文件，只需要安装 psycopg2：
        pip install psycopg2-binary
  * 连接配置默认写死为生产 GaussDB，可用环境变量覆盖，便于私有化现场部署：
        JAC_DB_HOST / JAC_DB_PORT / JAC_DB_USER / JAC_DB_PASSWORD
        JAC_GAUSS_DB_NAME / JAC_GAUSS_ADMIN_DB / JAC_ARCHIVE_DB_SCHEMA
  * GaussDB 库必须为 M（MySQL）兼容模式，脚本自动创建/校验；
  * 幂等：建表使用 IF NOT EXISTS；索引先查 pg_indexes；已有旧表由
    ``ensure_columns`` 对比 information_schema 后自动 ALTER 补缺失字段；
    可重复执行，不会删除或覆盖数据；
  * 所有 SQL 直接使用 GaussDB M 模式类型（TIMESTAMP/SMALLINT/TEXT/CLOB 兜底），
    注释统一走独立的 COMMENT ON TABLE/COLUMN，避免 MySQL 内联 COMMENT 语法；
  * 内置数据快照：同目录 ``init_features_gaussdb_data.py`` 由 MySQL archive
    库导出，包含持久化账号/设备/密码历史、文件、会话消息、报告、供应商预警、
    存证、整改工单/时间线等数据；默认按主键/唯一键幂等插入，重复行跳过，并在
    导入后重置自增序列。运行期临时表（会话、验证码、OTP、动作令牌、审计锚点、
    资源用量、配置基线）不随快照迁移；文件含敏感数据，禁止提交 Git/外发。
  * 系统状态行 jac_auth_global_lock id=1 会被幂等补齐；默认同步 sysadmin
    与 sysadmin0~sysadmin10 共 12 个系统管理员账号（按需求指定的 PBKDF2 哈希）
    并清理其旧会话。
  * 默认同步质量（quality）账号：只存 PBKDF2 哈希，重复执行会重置这些
    账号的密码/显示名/角色并清理旧会话；账号不设到期时间，密码有效期 180 天。

用法：
    python tools/init_features_gaussdb.py --dry-run       # 只打印计划，不连库
    python tools/init_features_gaussdb.py                 # 建表/补列/索引 + 数据初始化
    python tools/init_features_gaussdb.py --no-seed       # 不写内置表数据与系统状态行
    python tools/init_features_gaussdb.py --no-table-data # 只写系统状态行，不写表数据
    python tools/init_features_gaussdb.py --seed-only     # 跳过建表，只写内置数据与系统状态行
    python tools/init_features_gaussdb.py --quality-only  # 只同步质量账号并校验
    python tools/init_features_gaussdb.py --verify        # 只读校验表/字段/索引/系统行
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

# ═══════════════════════════════════════════════════════════════════════════
# 生产 GaussDB 连接配置（默认写死；私有化现场可用环境变量覆盖）
# ═══════════════════════════════════════════════════════════════════════════
GAUSS_HOST = os.environ.get("JAC_DB_HOST") or "10.120.35.2"
GAUSS_PORT = int(os.environ.get("JAC_DB_PORT") or 8000)
GAUSS_USER = os.environ.get("JAC_DB_USER") or "root"
GAUSS_PASSWORD = os.environ.get("JAC_DB_PASSWORD") or "Jqjt@2024"
GAUSS_DB = os.environ.get("JAC_GAUSS_DB_NAME") or "jac_paint_agent"
GAUSS_ADMIN_DB = os.environ.get("JAC_GAUSS_ADMIN_DB") or "postgres"
TARGET_SCHEMA = (
    os.environ.get("JAC_ARCHIVE_DB_SCHEMA")
    or os.environ.get("JAC_DB_SCHEMA")
    or "jac_paint_agent"
)
CONNECT_TIMEOUT = int(os.environ.get("JAC_DB_CONNECT_TIMEOUT") or 15)

# 需求指定的系统管理员账号（sysadmin + sysadmin0~sysadmin10 共 12 个）
# 登录密码统一为需求指定口令，仅存 PBKDF2-SHA256 哈希；脚本执行时同步到 jac_user
SYSADMIN_USERNAME = "sysadmin"
SYSADMIN_EXTRA_USERNAMES = tuple(f"sysadmin{i}" for i in range(11))
SYSADMIN_SEED_USERNAMES = (SYSADMIN_USERNAME, *SYSADMIN_EXTRA_USERNAMES)
SYSADMIN_PASSWORD_HASH = (
    "pbkdf2_sha256$200000$xYvUrIGVtbCPbu4AFmS4PQ==$"
    "f0frt32zxY5OsuN5LKH0Vu4BCmXZTR/YEh2PsQH76SE="
)
SYSADMIN_PASSWORD_VALID_DAYS = 90
SYSADMIN_ACCOUNT_VALID_DAYS = 180

# 质量账号：显示名、登录账号、PBKDF2-SHA256 密码哈希（不保存明文密码）
QUALITY_ACCOUNT_PASSWORD_VALID_DAYS = 180
QUALITY_ACCOUNT_SEED: tuple[tuple[str, str, str], ...] = (
    ("JK20240002", "魏大卫",
     "pbkdf2_sha256$200000$mPkv0mruexXKrtpvYfah2w==$kovPvX/J0Bt/06IhtKK5/niy/0YDBBxCnjlQRwwzEGs="),
    ("JK20240021", "毛亮",
     "pbkdf2_sha256$200000$Tk3aLjKGMD12Nu6JS1KAfA==$7X8Xt7D03AOgSZzzSAyCfKTvP4LNLKjMeNyhT3dZ7yw="),
    ("JK20080935", "刘云鹏",
     "pbkdf2_sha256$200000$tJJ/yOkRA1NQ5dB0MM2uyA==$gqolQQmprkeQFGfxYacY+y6e5Jg9ixmUQH7wmEnvzsI="),
    ("JK20101671", "荣传甲",
     "pbkdf2_sha256$200000$ZYifTj4DuZoJWZhMGmpiMw==$hH/2lLIlLDwZiGiVp6ibEPB3T/Jsg9qQ3cUmMOMEleY="),
    ("JK20250917", "汪郁媚",
     "pbkdf2_sha256$200000$GoAuGPAb80aMhoSXPLBW8g==$fj74eKAe2gQmRLWAOk2xyl3PdnEJ/bzwA49dTDevxRk="),
    ("JK20251015", "万雪松",
     "pbkdf2_sha256$200000$qVmQ8AH8uEmbIYH4qB6gZg==$+5I6DFqI17csRD83BtNw9iui0ba9NADpswKvCrEQmlI="),
    ("JK20251170", "刘熙",
     "pbkdf2_sha256$200000$mBYWOEqB0lIgg1mG2yLQkw==$tWuuZZ9f2I7HRadD7umNbw3C13zoUWwXf7NLLqJKlLo="),
    ("JK20240212", "倪翔",
     "pbkdf2_sha256$200000$vhgHswoizb/JmJL88GwHNA==$9U+m9vv9TfdwIn1jhs4ANOzLRmT3AEG4d5tQCQojw8Q="),
    ("JK20261307", "王海刚",
     "pbkdf2_sha256$200000$kJ01ioc6FkpymSSc6ihNzw==$1rkKI9rsjgNC/vMN13pRQJvSKbnPrrbmtvk7mkM0cUw="),
    ("JK20071012", "潘瑞虎",
     "pbkdf2_sha256$200000$nRIDvCTR624Gdo3Qu1fWAA==$fAULZavoTm0v9mYxlX76V45rBSvgLXsXVpREE7BcM8E="),
    ("JK20240274", "朱凯琦",
     "pbkdf2_sha256$200000$swGNwUvEdEA2qj95fc2ugg==$ACcB4X56YazxX+FS0oOXKATnztv3Xz+TtVZ/YkF9RTA="),
    ("GF20122723", "朱锐",
     "pbkdf2_sha256$200000$w7f7XzdM13vjC1oeECPltw==$n8dc0rKI7WRZZyZdUve9vpL3iID+SHC/BYeG3xmdmf8="),
)

# 保留字列名需要反引号（GaussDB M 兼容模式支持反引号标识符）
_RESERVED_COLUMNS = {
    "usage", "rows", "key", "order", "group", "index", "table", "user",
    "primary", "unique", "constraint", "default", "check", "references",
}


def _q(name: str) -> str:
    """按需给标识符加反引号；普通标识符保持裸名，便于阅读与比对。"""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) and name.lower() not in _RESERVED_COLUMNS:
        return name
    return "`" + name.replace("`", "``") + "`"


def _lit(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


# ═══════════════════════════════════════════════════════════════════════════
# 表定义（GaussDB M 兼容，类型已转换；列注释随后生成 COMMENT ON）
# columns: (列名, 列定义, 注释)
# indexes: (是否唯一, 索引名, 列名列表)
#   软删表（如 jac_conversation）用生成列 active_<key>（活跃行=业务键，软删=NULL）
#   + 普通唯一索引，保证只对活跃行唯一；旧严格唯一索引在新索引确认存在后自动清理。
#   GaussDB M 兼容模式不支持部分索引 WHERE / 表达式索引。
# ═══════════════════════════════════════════════════════════════════════════
LEGACY_UNIQUE_INDEX_REPLACEMENTS: dict[str, str] = {
    "jac_conversation_uk_thread_id": "jac_conversation_uk_thread_active",
}

TABLE_SPECS: list[dict[str, Any]] = [
    # ── 用户账号（兼容旧 init_auth_gaussdb.py 创建的旧表，缺列会自动补）──
    {
        "name": "jac_user",
        "comment": "用户账号",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("username", "VARCHAR(64) NOT NULL", "用户名（展示用原始大小写）"),
            ("user_uid", "VARCHAR(64) NULL", "公开随机用户 ID"),
            ("username_norm", "VARCHAR(64) NOT NULL", "小写归一用户名（唯一键）"),
            ("password_hash", "VARCHAR(255) NOT NULL", "PBKDF2-HMAC-SHA256 哈希"),
            ("display_name", "VARCHAR(64) NOT NULL DEFAULT ''", "显示名"),
            ("role", "VARCHAR(32) NOT NULL DEFAULT 'quality'", "角色"),
            ("status", "SMALLINT NOT NULL DEFAULT 1", "1 启用 0 禁用 2 待审批"),
            ("account_expires_at", "TIMESTAMP NULL", "账号有效期（UTC）"),
            ("must_change_password", "SMALLINT NOT NULL DEFAULT 0", "必须修改密码"),
            ("temp_password_expires_at", "TIMESTAMP NULL", "临时密码有效期（UTC）"),
            ("password_changed_at", "TIMESTAMP NULL", "最近改密时间（UTC）"),
            ("password_expires_at", "TIMESTAMP NULL", "密码过期时间（UTC）"),
            ("email", "VARCHAR(128) NULL", "绑定邮箱"),
            ("phone", "VARCHAR(32) NULL", "绑定手机号"),
            ("birthday", "DATE NULL", "生日（仅用于禁止作为密码）"),
            ("failed_attempts", "INT NOT NULL DEFAULT 0", "连续登录失败次数"),
            ("locked_until", "TIMESTAMP NULL", "锁定截止时间（UTC）"),
            ("last_login_at", "TIMESTAMP NULL", "最近登录时间（UTC）"),
            ("session_epoch", "BIGINT NOT NULL DEFAULT 0", "当前有效会话代次"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
            ("updated_at", "TIMESTAMP NOT NULL", "更新时间（UTC）"),
        ],
        "indexes": [
            (True, "jac_user_uk_username_norm", ["username_norm"]),
            (True, "jac_user_uk_user_uid", ["user_uid"]),
            (False, "jac_user_idx_role", ["role"]),
            (False, "jac_user_idx_created", ["created_at"]),
        ],
    },
    # ── 认证 v2：Cookie 会话 / 设备签名 / 自动登录 / 防重放 / 限流 ──
    {
        "name": "jac_auth_captcha",
        "comment": "一次性图形验证码（摘要存储）",
        "columns": [
            ("id", "VARCHAR(64) NOT NULL PRIMARY KEY", "验证码 ID"),
            ("code_hash", "CHAR(64) NOT NULL", "带服务端密钥的验证码摘要"),
            ("expires_at", "TIMESTAMP NOT NULL", "过期时间（UTC）"),
            ("used_at", "TIMESTAMP NULL", "使用/作废时间（UTC）"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
        ],
        "indexes": [
            (False, "jac_auth_captcha_idx_expires", ["expires_at"]),
        ],
    },
    {
        "name": "jac_auth_device",
        "comment": "用户设备公钥",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("device_id", "VARCHAR(64) NOT NULL", "浏览器生成的不透明设备标识"),
            ("user_id", "BIGINT NOT NULL", "jac_user.id"),
            ("public_key", "TEXT NOT NULL", "WebCrypto ECDSA P-256 公钥 JWK"),
            ("status", "VARCHAR(16) NOT NULL DEFAULT 'pending'", "pending/active/revoked"),
            ("label", "VARCHAR(128) NOT NULL DEFAULT ''", "设备说明"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
            ("activated_at", "TIMESTAMP NULL", "激活时间（UTC）"),
            ("revoked_at", "TIMESTAMP NULL", "吊销时间（UTC）"),
            ("last_seen_at", "TIMESTAMP NULL", "最近使用时间（UTC）"),
        ],
        "indexes": [
            (True, "jac_auth_device_uk_user_device", ["user_id", "device_id"]),
            (False, "jac_auth_device_idx_device", ["device_id"]),
        ],
    },
    {
        "name": "jac_auth_session",
        "comment": "服务端认证会话",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("session_hash", "CHAR(64) NOT NULL", "Cookie 会话标识的 SHA-256"),
            ("user_id", "BIGINT NOT NULL", "jac_user.id"),
            ("device_id", "VARCHAR(64) NOT NULL", "设备标识"),
            ("epoch", "BIGINT NOT NULL", "签发时的 jac_user.session_epoch"),
            ("activated_at", "TIMESTAMP NULL", "完成设备证明后激活；NULL 为待激活"),
            ("remember_requested", "SMALLINT NOT NULL DEFAULT 0", "登录时是否勾选保持登录"),
            ("scheme", "VARCHAR(8) NOT NULL DEFAULT 'https'", "签发通道"),
            ("idle_expires_at", "TIMESTAMP NOT NULL", "闲置过期时间（UTC）"),
            ("absolute_expires_at", "TIMESTAMP NOT NULL", "绝对过期时间（UTC）"),
            ("revoked_at", "TIMESTAMP NULL", "吊销时间（UTC）"),
            ("revoke_reason", "VARCHAR(32) NULL", "会话吊销原因"),
            ("ip", "VARCHAR(64) NOT NULL DEFAULT ''", "登录 IP"),
            ("user_agent", "VARCHAR(255) NOT NULL DEFAULT ''", "登录 User-Agent"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
            ("last_seen_at", "TIMESTAMP NULL", "最近活跃时间（UTC）"),
        ],
        "indexes": [
            (True, "jac_auth_session_uk_hash", ["session_hash"]),
            (False, "jac_auth_session_idx_user", ["user_id"]),
            (False, "jac_auth_session_idx_device", ["device_id"]),
            (False, "jac_auth_session_idx_expires", ["idle_expires_at"]),
            (False, "jac_auth_session_idx_absolute", ["absolute_expires_at"]),
        ],
    },
    {
        "name": "jac_auth_global_lock",
        "comment": "会话全局并发容量锁",
        "columns": [
            ("id", "SMALLINT NOT NULL PRIMARY KEY", "固定为 1"),
            ("updated_at", "TIMESTAMP(3) NOT NULL", "会话容量并发锁行"),
        ],
        "indexes": [],
    },
    {
        "name": "jac_auth_remember",
        "comment": "自动登录轮换令牌",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("token_hash", "CHAR(64) NOT NULL", "自动登录令牌 SHA-256"),
            ("family_id", "VARCHAR(64) NOT NULL", "轮换族；重用即整族作废"),
            ("user_id", "BIGINT NOT NULL", "jac_user.id"),
            ("device_id", "VARCHAR(64) NOT NULL", "设备标识"),
            ("expires_at", "TIMESTAMP NOT NULL", "过期时间（UTC）"),
            ("used_at", "TIMESTAMP NULL", "使用时间（UTC）"),
            ("revoked_at", "TIMESTAMP NULL", "吊销时间（UTC）"),
            ("replaced_by_hash", "CHAR(64) NULL", "轮换后的新令牌摘要"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
        ],
        "indexes": [
            (True, "jac_auth_remember_uk_hash", ["token_hash"]),
            (False, "jac_auth_remember_idx_user", ["user_id"]),
            (False, "jac_auth_remember_idx_family", ["family_id"]),
            (False, "jac_auth_remember_idx_expires", ["expires_at"]),
        ],
    },
    {
        "name": "jac_auth_nonce",
        "comment": "请求防重放序号",
        "columns": [
            ("device_id", "VARCHAR(64) NOT NULL", "设备标识"),
            ("nonce", "VARCHAR(128) NOT NULL", "一次性请求序号"),
            ("expires_at", "TIMESTAMP NOT NULL", "过期时间（UTC）"),
        ],
        "constraints": ["PRIMARY KEY (device_id, nonce)"],
        "indexes": [
            (False, "jac_auth_nonce_idx_expires", ["expires_at"]),
        ],
    },
    {
        "name": "jac_auth_throttle",
        "comment": "登录与签名失败限流",
        "columns": [
            ("key_hash", "CHAR(64) NOT NULL PRIMARY KEY", "账号/IP 伪名摘要"),
            ("scope", "VARCHAR(16) NOT NULL", "user/ip/signature"),
            ("failures", "INT NOT NULL DEFAULT 0", "连续失败次数"),
            ("lock_count", "INT NOT NULL DEFAULT 0", "连续锁定次数"),
            ("first_failed_at", "TIMESTAMP NOT NULL", "首次失败时间（UTC）"),
            ("locked_until", "TIMESTAMP NULL", "锁定截止时间（UTC）"),
            ("updated_at", "TIMESTAMP NOT NULL", "更新时间（UTC）"),
        ],
        "indexes": [
            (False, "jac_auth_throttle_idx_lock", ["locked_until"]),
        ],
    },
    {
        "name": "jac_auth_audit",
        "comment": "认证安全审计",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("user_id", "BIGINT NULL", "jac_user.id"),
            ("username", "VARCHAR(64) NOT NULL DEFAULT ''", "用户名"),
            ("event", "VARCHAR(64) NOT NULL", "事件名"),
            ("ip", "VARCHAR(64) NOT NULL DEFAULT ''", "来源 IP"),
            ("detail", "VARCHAR(255) NOT NULL DEFAULT ''", "说明"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
        ],
        "indexes": [
            (False, "jac_auth_audit_idx_user", ["user_id"]),
            (False, "jac_auth_audit_idx_created", ["created_at"]),
        ],
    },
    # ── 账号生命周期：密码历史 / OTP / 动作令牌 ──
    {
        "name": "jac_user_password_history",
        "comment": "密码历史（禁止复用）",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("user_id", "BIGINT NOT NULL", "jac_user.id"),
            ("password_hash", "VARCHAR(255) NOT NULL", "历史密码哈希"),
            ("changed_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "改密时间（UTC）"),
        ],
        "indexes": [
            (False, "jac_user_password_history_idx_user", ["user_id", "changed_at"]),
        ],
    },
    {
        "name": "jac_auth_otp",
        "comment": "一次性邮箱/短信验证码",
        "columns": [
            ("id", "VARCHAR(64) NOT NULL PRIMARY KEY", "一次性验证码 ID"),
            ("user_id", "BIGINT NULL", "关联用户（注册前可为空）"),
            ("purpose", "VARCHAR(32) NOT NULL", "register/reset_password/bind_contact"),
            ("channel", "VARCHAR(16) NOT NULL", "email/sms"),
            ("destination_hash", "CHAR(64) NOT NULL", "联系方式 HMAC，不存明文"),
            ("code_hash", "CHAR(64) NOT NULL", "验证码 HMAC"),
            ("context", "TEXT NULL", "流程待处理上下文（仅存密码哈希等）"),
            ("expires_at", "TIMESTAMP NOT NULL", "过期时间（UTC）"),
            ("attempts", "INT NOT NULL DEFAULT 0", "已尝试次数"),
            ("max_attempts", "INT NOT NULL DEFAULT 5", "最大尝试次数"),
            ("used_at", "TIMESTAMP NULL", "使用时间（UTC）"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
        ],
        "indexes": [
            (False, "jac_auth_otp_idx_user", ["user_id"]),
            (False, "jac_auth_otp_idx_expires", ["expires_at"]),
        ],
    },
    {
        "name": "jac_auth_action_token",
        "comment": "短时一次性动作令牌",
        "columns": [
            ("token_hash", "CHAR(64) NOT NULL PRIMARY KEY", "令牌 SHA-256"),
            ("user_id", "BIGINT NULL", "关联用户"),
            ("purpose", "VARCHAR(32) NOT NULL", "reset_password/register"),
            ("context", "TEXT NULL", "待处理上下文"),
            ("expires_at", "TIMESTAMP NOT NULL", "过期时间（UTC）"),
            ("used_at", "TIMESTAMP NULL", "使用时间（UTC）"),
            ("created_at", "TIMESTAMP NOT NULL", "创建时间（UTC）"),
        ],
        "indexes": [
            (False, "jac_auth_action_token_idx_user", ["user_id"]),
            (False, "jac_auth_action_token_idx_expires", ["expires_at"]),
        ],
    },
    # ── 安全审计锚点 / 配置基线 ──
    {
        "name": "jac_audit_anchor",
        "comment": "审计日志哈希链锚点",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("stream_id", "VARCHAR(64) NOT NULL", "审计日志流标识"),
            ("day", "CHAR(8) NOT NULL", "UTC 日期 YYYYMMDD"),
            ("seq", "BIGINT NOT NULL", "链序号"),
            ("hash", "CHAR(64) NOT NULL", "记录 HMAC"),
            ("key_id", "VARCHAR(32) NOT NULL DEFAULT 'v1'", "密钥版本"),
            ("created_at", "TIMESTAMP(3) NOT NULL", "创建时间（UTC）"),
        ],
        "indexes": [
            (True, "jac_audit_anchor_uk_stream_day_seq", ["stream_id", "day", "seq"]),
            (False, "jac_audit_anchor_idx_day", ["day"]),
        ],
    },
    {
        "name": "jac_auth_config_state",
        "comment": "认证安全配置基线（变更审计）",
        "columns": [
            ("id", "INT PRIMARY KEY", "固定为 1"),
            ("config_hash", "CHAR(64) NOT NULL", "配置快照哈希"),
            ("config_snapshot", "TEXT NOT NULL", "脱敏后的配置快照 JSON"),
            ("updated_at", "TIMESTAMP(3) NOT NULL", "更新时间（UTC）"),
        ],
        "indexes": [],
    },
    # ── 资源控制 ──
    {
        "name": "jac_resource_quota",
        "comment": "账号资源配额",
        "columns": [
            ("user_id", "BIGINT NOT NULL PRIMARY KEY", "jac_user.id"),
            ("min_concurrent_requests", "INT NOT NULL DEFAULT 1", "最小并发保底"),
            ("max_concurrent_requests", "INT NOT NULL DEFAULT 1000", "最大并发请求数"),
            ("min_requests_per_minute", "INT NOT NULL DEFAULT 10", "最小每分钟请求保底"),
            ("max_requests_per_minute", "INT NOT NULL DEFAULT 60000", "最大每分钟请求数"),
            ("min_upload_bytes_per_day", "BIGINT NOT NULL DEFAULT 1048576", "每日最小请求字节"),
            ("max_upload_bytes_per_day", "BIGINT NOT NULL DEFAULT 104857600", "每日最大请求字节"),
            ("max_sessions", "INT NOT NULL DEFAULT 1", "账号最大并发会话数"),
            ("max_request_body_bytes", "BIGINT NOT NULL DEFAULT 33554432", "单请求体最大字节"),
            ("updated_by", "VARCHAR(64) NOT NULL DEFAULT ''", "最近修改人"),
            ("updated_at", "TIMESTAMP(3) NOT NULL", "更新时间（UTC）"),
        ],
        "indexes": [],
    },
    {
        "name": "jac_resource_usage",
        "comment": "账号每日资源用量",
        "columns": [
            ("user_id", "BIGINT NOT NULL", "jac_user.id"),
            ("day", "CHAR(8) NOT NULL", "UTC 日期 YYYYMMDD"),
            ("request_bytes", "BIGINT NOT NULL DEFAULT 0", "当日请求体字节数"),
            ("request_count", "BIGINT NOT NULL DEFAULT 0", "当日请求次数"),
            ("updated_at", "TIMESTAMP(3) NOT NULL", "更新时间（UTC）"),
        ],
        "constraints": ["PRIMARY KEY (user_id, day)"],
        "indexes": [],
    },
    # ── 文件存储（登记 + Base64 分块）──
    {
        "name": "jac_file",
        "comment": "服务端文件登记与白名单",
        "columns": [
            ("file_id", "VARCHAR(48) NOT NULL PRIMARY KEY", "服务端文件 ID（fil-...）"),
            ("purpose", "VARCHAR(24) NOT NULL", "attachment/kb/report/vision_image/vision_annotation"),
            ("filename", "VARCHAR(255) NOT NULL DEFAULT ''", "清洗后的展示文件名"),
            ("ext", "VARCHAR(16) NOT NULL DEFAULT ''", "小写扩展名，含点"),
            ("mime", "VARCHAR(128) NOT NULL DEFAULT ''", "服务端校验后确定的 MIME"),
            ("bytes", "BIGINT NOT NULL DEFAULT 0", "文件字节数"),
            ("sha256", "CHAR(64) NOT NULL DEFAULT ''", "文件 SHA-256"),
            ("chunk_count", "INT NOT NULL DEFAULT 0", "分块数量"),
            ("status", "VARCHAR(16) NOT NULL DEFAULT 'ready'", "ready/rejected"),
            ("created_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间（UTC）"),
        ],
        "indexes": [
            (False, "jac_file_idx_purpose", ["purpose"]),
            (False, "jac_file_idx_sha", ["sha256"]),
            (False, "jac_file_idx_created", ["created_at"]),
        ],
    },
    {
        "name": "jac_file_chunk",
        "comment": "数据库文件内容分块",
        "columns": [
            ("file_id", "VARCHAR(48) NOT NULL", "jac_file.file_id"),
            ("seq", "INT NOT NULL", "从 0 开始的块序号"),
            ("data", "LONGTEXT NOT NULL", "Base64 编码的文件块"),
            ("bytes", "INT NOT NULL DEFAULT 0", "解码后的字节数"),
        ],
        "constraints": ["PRIMARY KEY (file_id, seq)"],
        "indexes": [],
    },
    # ── 会话归档 / 报告 / 请求日志（含此前新增字段）──
    {
        "name": "jac_conversation",
        "comment": "会话索引（一个 thread 一行）",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("thread_id", "VARCHAR(64) NOT NULL", "LangGraph thread_id（UUID）"),
            ("title", "VARCHAR(255) NOT NULL DEFAULT ''", "会话标题"),
            ("message_count", "INT NOT NULL DEFAULT 0", "消息条数"),
            ("turn_count", "INT NOT NULL DEFAULT 0", "对话轮数"),
            ("last_status", "VARCHAR(16) NOT NULL DEFAULT 'ok'", "ok/error/running"),
            ("is_deleted", "SMALLINT NOT NULL DEFAULT 0", "1 = 软删"),
            ("active_thread_id", "VARCHAR(64) GENERATED ALWAYS AS (CASE WHEN is_deleted = 0 THEN thread_id ELSE NULL END) STORED", "仅活跃行生成 thread_id，软删为 NULL（活跃唯一索引列）"),
            ("created_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间"),
            ("updated_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "更新时间"),
        ],
        "indexes": [
            (True, "jac_conversation_uk_thread_active", ["active_thread_id"]),
            (False, "jac_conversation_idx_updated_at", ["updated_at"]),
            (False, "jac_conversation_idx_deleted_updated", ["is_deleted", "updated_at"]),
        ],
    },
    {
        "name": "jac_message",
        "comment": "会话消息流水",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("thread_id", "VARCHAR(64) NOT NULL", "会话 thread_id"),
            ("role", "VARCHAR(16) NOT NULL", "user/assistant/system/tool"),
            ("content", "TEXT NULL", "消息正文"),
            ("tool_calls", "JSON NULL", "本轮工具调用精简记录"),
            ("subagents", "JSON NULL", "本轮触发的子 Agent 名称"),
            ("attachments", "JSON NULL", "本轮附件 DTO 快照"),
            ("artifacts", "JSON NULL", "本轮报告/图表产物"),
            ("trace", "JSON NULL", "执行过程步骤快照"),
            ("usage", "JSON NULL", "本轮 token 用量"),
            ("elapsed_ms", "INT NULL", "本轮总耗时毫秒"),
            ("feedback", "SMALLINT NULL", "1 = 有用 0 = 无用 NULL = 未评价"),
            ("feedback_note", "VARCHAR(255) NULL", "反馈原因"),
            ("created_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间"),
        ],
        "indexes": [
            (False, "jac_message_idx_thread_created", ["thread_id", "created_at"]),
            (False, "jac_message_idx_role", ["role"]),
        ],
    },
    {
        "name": "jac_report",
        "comment": "finalize_report 落盘登记",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("thread_id", "VARCHAR(64) NOT NULL", "会话 thread_id"),
            ("file_id", "VARCHAR(48) NOT NULL DEFAULT ''", "jac_file.file_id"),
            ("title", "VARCHAR(255) NOT NULL DEFAULT ''", "报告标题"),
            ("md_path", "VARCHAR(512) NOT NULL", "历史路径（新数据走 file_id）"),
            ("html_path", "VARCHAR(512) NULL", "历史 HTML 路径"),
            ("bytes", "BIGINT NOT NULL DEFAULT 0", "文件字节数"),
            ("created_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间"),
        ],
        "indexes": [
            (False, "jac_report_idx_thread", ["thread_id"]),
            (False, "jac_report_idx_created", ["created_at"]),
        ],
    },
    {
        "name": "jac_request_log",
        "comment": "一次 /chat 请求的审计行",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("thread_id", "VARCHAR(64) NOT NULL", "会话 thread_id"),
            ("request_id", "VARCHAR(64) NOT NULL", "请求 ID"),
            ("path", "VARCHAR(255) NOT NULL DEFAULT ''", "请求路径"),
            ("question", "TEXT NULL", "用户原始问题（截断 2000 字）"),
            ("answer_chars", "INT NOT NULL DEFAULT 0", "回答字数"),
            ("tool_calls", "INT NOT NULL DEFAULT 0", "工具调用次数"),
            ("skill_reads", "INT NOT NULL DEFAULT 0", "技能读取次数"),
            ("subagents", "JSON NULL", "子 Agent 名称与次数"),
            ("duration_ms", "INT NOT NULL DEFAULT 0", "耗时毫秒"),
            ("status", "VARCHAR(16) NOT NULL DEFAULT 'ok'", "ok/error/abort"),
            ("error", "VARCHAR(512) NULL", "错误说明"),
            ("created_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间"),
        ],
        "indexes": [
            (True, "jac_request_log_uk_request_id", ["request_id"]),
            (False, "jac_request_log_idx_thread_created", ["thread_id", "created_at"]),
            (False, "jac_request_log_idx_status", ["status"]),
            (False, "jac_request_log_idx_path", ["path"]),
        ],
    },
    # ── 运维：供应商预警 / 存证（合并历史补列后的完整字段）──
    {
        "name": "jac_supplier_alert",
        "comment": "供应商风险预警推送",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("alert_id", "VARCHAR(64) NOT NULL", "业务键，如 SAL-20261109-NBJG"),
            ("target_dept", "VARCHAR(64) NOT NULL DEFAULT ''", "推送目标部门"),
            ("target_person", "VARCHAR(64) NOT NULL DEFAULT ''", "推送目标责任人"),
            ("supplier_code", "VARCHAR(32) NOT NULL DEFAULT ''", "供应商编码"),
            ("supplier_name", "VARCHAR(128) NOT NULL DEFAULT ''", "供应商名称"),
            ("title", "VARCHAR(255) NOT NULL DEFAULT ''", "预警标题"),
            ("content", "VARCHAR(2048) NOT NULL DEFAULT ''", "预警正文"),
            ("level", "VARCHAR(8) NOT NULL DEFAULT '中'", "高/中/低"),
            ("grade", "VARCHAR(2) NULL", "画像评级 A/B/C/D/E"),
            ("risk_score", "DECIMAL(6,2) NULL", "风险分 0-100"),
            ("alarm_level", "VARCHAR(8) NULL", "红灯/判异/预警"),
            ("rule_code", "VARCHAR(32) NULL", "触发规则码"),
            ("rule_name", "VARCHAR(64) NULL", "触发规则中文名"),
            ("dim_code", "VARCHAR(16) NULL", "所属维度码"),
            ("metric_key", "VARCHAR(32) NULL", "触发指标键"),
            ("metric_value", "DECIMAL(14,4) NULL", "指标实际值"),
            ("threshold_value", "DECIMAL(14,4) NULL", "阈值"),
            ("score_delta", "DECIMAL(6,2) NULL", "较上快照的分差"),
            ("status", "VARCHAR(16) NOT NULL DEFAULT 'open'", "open/acked/dispatched/closed"),
            ("fingerprint", "VARCHAR(48) NULL", "幂等指纹"),
            ("action_rw", "VARCHAR(32) NULL", "联动生成的整改工单号"),
            ("snapshot_date", "DATE NULL", "来源快照日期"),
            ("pushed_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "推送时间"),
            ("closed_at", "TIMESTAMP(3) NULL", "关闭时间"),
        ],
        "indexes": [
            (True, "jac_supplier_alert_uk_alert_id", ["alert_id"]),
            (False, "jac_supplier_alert_idx_supplier", ["supplier_code"]),
            (False, "jac_supplier_alert_idx_level_time", ["level", "pushed_at"]),
        ],
    },
    {
        "name": "jac_evidence",
        "comment": "区块链存证台账",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("kind", "VARCHAR(16) NOT NULL", "trace/spc/rca/rectify/supplier/inspect/ts/report"),
            ("ref_id", "VARCHAR(64) NOT NULL", "被存证对象的业务 ID"),
            ("summary", "VARCHAR(512) NOT NULL DEFAULT ''", "人读摘要"),
            ("occurred_at", "TIMESTAMP(3) NULL", "业务事件发生时间"),
            ("sha256", "CHAR(64) NOT NULL", "规范化 JSON 的 SHA-256"),
            ("payload", "TEXT NULL", "被存证内容（规范化 JSON）"),
            ("mode", "VARCHAR(16) NOT NULL DEFAULT 'local_hash'", "local_hash/mock/baas"),
            ("encrypt_flag", "SMALLINT NOT NULL DEFAULT 0", "0 = 明文上链"),
            ("data_id", "VARCHAR(80) NULL", "BaaS 返回的 dataId"),
            ("chain_hash", "VARCHAR(80) NULL", "BaaS 返回的 dataHash"),
            ("block_number", "BIGINT NULL", "区块高度"),
            ("chain_time", "TIMESTAMP(3) NULL", "上链时间"),
            ("account", "VARCHAR(64) NULL", "上链账户"),
            ("status", "VARCHAR(16) NOT NULL DEFAULT 'local_hash'", "上链状态"),
            ("attempts", "INT NOT NULL DEFAULT 0", "上链尝试次数"),
            ("last_error", "VARCHAR(512) NULL", "最近一次失败原因"),
            ("batch_id", "VARCHAR(48) NULL", "同一批次上链的批次号"),
            ("verified_at", "TIMESTAMP(3) NULL", "最近一次链上校验时间"),
            ("verify_result", "VARCHAR(32) NULL", "校验结论"),
            ("chained_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "台账首次登记时间"),
        ],
        "indexes": [
            (True, "jac_evidence_uk_kind_ref", ["kind", "ref_id"]),
            (False, "jac_evidence_idx_chained", ["chained_at"]),
            (False, "jac_evidence_idx_status", ["status", "occurred_at"]),
            (False, "jac_evidence_idx_data_id", ["data_id"]),
        ],
    },
    # ── 问答附件 / 知识库（含 file_id 与 KB 分片）──
    {
        "name": "jac_attachment",
        "comment": "问答附件（上传后解析，随会话分轮内联）",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("attachment_id", "VARCHAR(40) NOT NULL", "对外 ID（att-xxxxxxxx）"),
            ("file_id", "VARCHAR(48) NOT NULL DEFAULT ''", "jac_file.file_id"),
            ("thread_id", "VARCHAR(64) NOT NULL DEFAULT ''", "所属会话"),
            ("kind", "VARCHAR(16) NOT NULL DEFAULT 'document'", "image/document"),
            ("filename", "VARCHAR(255) NOT NULL DEFAULT ''", "原始文件名（已清洗）"),
            ("ext", "VARCHAR(16) NOT NULL DEFAULT ''", "小写后缀，含点"),
            ("mime", "VARCHAR(128) NOT NULL DEFAULT ''", "MIME 类型"),
            ("bytes", "BIGINT NOT NULL DEFAULT 0", "文件字节数"),
            ("sha256", "CHAR(64) NOT NULL DEFAULT ''", "文件 SHA-256"),
            ("stored_path", "VARCHAR(512) NOT NULL DEFAULT ''", "历史存储路径"),
            ("status", "VARCHAR(16) NOT NULL DEFAULT 'ready'", "ready/failed"),
            ("parse_format", "VARCHAR(32) NOT NULL DEFAULT ''", "解析格式"),
            ("pages", "INT NOT NULL DEFAULT 0", "页数"),
            ("sheets", "INT NOT NULL DEFAULT 0", "工作表数"),
            ("rows", "INT NOT NULL DEFAULT 0", "行数"),
            ("chars", "INT NOT NULL DEFAULT 0", "字符数"),
            ("summary", "TEXT NULL", "内联进 Prompt 的解析摘要"),
            ("mm_text", "TEXT NULL", "图片多模态理解结果"),
            ("error", "VARCHAR(512) NULL", "解析失败原因"),
            ("created_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间"),
        ],
        "indexes": [
            (True, "jac_attachment_uk_attachment_id", ["attachment_id"]),
            (False, "jac_attachment_idx_thread_created", ["thread_id", "created_at"]),
            (False, "jac_attachment_idx_sha", ["sha256"]),
            (False, "jac_attachment_idx_created", ["created_at"]),
        ],
    },
    {
        "name": "jac_kb_document",
        "comment": "知识库文档元数据",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("doc_id", "VARCHAR(40) NOT NULL", "业务 ID，如 KB-20261112-0001"),
            ("title", "VARCHAR(255) NOT NULL DEFAULT ''", "文档标题"),
            ("doc_type", "VARCHAR(16) NOT NULL DEFAULT 'md'", "md/html/pdf/docx/txt"),
            ("file_id", "VARCHAR(48) NOT NULL DEFAULT ''", "jac_file.file_id"),
            ("category", "VARCHAR(64) NOT NULL DEFAULT '未分类'", "文档分类"),
            ("version", "VARCHAR(32) NOT NULL DEFAULT 'v1'", "版本号"),
            ("sha256", "CHAR(64) NOT NULL", "文件内容哈希"),
            ("bytes", "BIGINT NOT NULL DEFAULT 0", "文件字节数"),
            ("stored_path", "VARCHAR(512) NOT NULL", "历史存储路径"),
            ("parse_status", "VARCHAR(16) NOT NULL DEFAULT 'pending'", "解析状态"),
            ("parse_msg", "VARCHAR(512) NULL", "解析失败/降级原因"),
            ("chunk_count", "INT NOT NULL DEFAULT 0", "分片数量"),
            ("uploaded_by", "VARCHAR(64) NULL", "上传人"),
            ("uploaded_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "上传时间"),
            ("parsed_at", "TIMESTAMP(3) NULL", "解析时间"),
        ],
        "indexes": [
            (True, "jac_kb_document_uk_doc_id", ["doc_id"]),
            (False, "jac_kb_document_idx_sha", ["sha256"]),
            (False, "jac_kb_document_idx_category", ["category"]),
            (False, "jac_kb_document_idx_uploaded", ["uploaded_at"]),
        ],
    },
    {
        "name": "jac_kb_chunk",
        "comment": "知识库分片",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("doc_id", "VARCHAR(40) NOT NULL", "知识库文档 ID"),
            ("seq", "INT NOT NULL", "片序（从 1 起）"),
            ("section_path", "VARCHAR(512) NOT NULL DEFAULT ''", "章节层级"),
            ("content", "TEXT NOT NULL", "分片正文"),
            ("chars", "INT NOT NULL DEFAULT 0", "正文字符数"),
            ("embedding", "JSON NULL", "向量占位"),
            ("created_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间"),
        ],
        "indexes": [
            (True, "jac_kb_chunk_uk_doc_seq", ["doc_id", "seq"]),
            (False, "jac_kb_chunk_idx_doc", ["doc_id"]),
        ],
    },
    # ── 整改闭环 ──
    {
        "name": "jac_rectify_ticket",
        "comment": "运行期整改工单（可写）",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("rw_no", "VARCHAR(32) NOT NULL", "工单号，如 RW009"),
            ("source", "VARCHAR(32) NOT NULL DEFAULT '缺陷'", "SPC判异/缺陷/预测维护等"),
            ("problem_desc", "VARCHAR(1024) NOT NULL DEFAULT ''", "问题描述"),
            ("resp_dept", "VARCHAR(64) NOT NULL DEFAULT ''", "责任部门"),
            ("resp_person", "VARCHAR(64) NOT NULL DEFAULT ''", "责任人"),
            ("create_time", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "创建时间"),
            ("measure", "VARCHAR(1024) NULL", "整改措施"),
            ("plan_finish", "TIMESTAMP(3) NULL", "计划完成时间"),
            ("actual_finish", "TIMESTAMP(3) NULL", "实际完成时间"),
            ("status", "VARCHAR(16) NOT NULL DEFAULT '进行中'", "待处理/进行中/已闭环"),
            ("verify_result", "VARCHAR(512) NULL", "验证结论"),
            ("feedback_kb", "VARCHAR(8) NOT NULL DEFAULT '否'", "是否回流知识库：是/否"),
            ("link_type", "VARCHAR(16) NULL", "关联对象类型"),
            ("link_ref", "VARCHAR(64) NULL", "关联对象 ID"),
            ("thread_id", "VARCHAR(64) NULL", "产生工单的对话 thread_id"),
            ("supplier_code", "VARCHAR(32) NULL", "责任供应商"),
            ("owner_type", "VARCHAR(8) NOT NULL DEFAULT '内部'", "责任方 内部/供应商"),
            ("d8_stage", "VARCHAR(4) NULL", "8D 阶段 D1-D8"),
            ("d8_due", "DATE NULL", "8D 计划完成日"),
            ("verify_passed", "SMALLINT NULL", "效果验证是否通过 1/0"),
            ("verified_at", "TIMESTAMP(3) NULL", "最近效果验证时间"),
            ("verified_by", "VARCHAR(64) NULL", "最近效果验证人"),
            ("kb_doc_id", "VARCHAR(40) NULL", "知识库整改案例文档 ID"),
            ("updated_by", "VARCHAR(64) NULL", "最近更新人"),
            ("version", "INT NOT NULL DEFAULT 1", "乐观锁版本号"),
            ("updated_at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "更新时间"),
        ],
        "indexes": [
            (True, "jac_rectify_ticket_uk_rw_no", ["rw_no"]),
            (False, "jac_rectify_ticket_idx_status", ["status"]),
            (False, "jac_rectify_ticket_idx_created", ["create_time"]),
            (False, "jac_rectify_ticket_idx_thread", ["thread_id"]),
            (False, "jac_rectify_ticket_idx_link", ["link_type", "link_ref"]),
            (False, "jac_rectify_ticket_idx_supplier", ["supplier_code"]),
            (False, "jac_rectify_ticket_idx_d8", ["d8_stage"]),
        ],
    },
    {
        "name": "jac_rectify_event",
        "comment": "整改工单时间线",
        "columns": [
            ("id", "BIGINT AUTO_INCREMENT PRIMARY KEY", "主键"),
            ("rw_no", "VARCHAR(32) NOT NULL", "工单号"),
            ("at", "TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)", "发生时间"),
            ("action", "VARCHAR(16) NOT NULL", "created/assigned/feedback/verified/closed/updated"),
            ("actor", "VARCHAR(64) NULL", "操作人"),
            ("note", "VARCHAR(1024) NULL", "说明"),
            ("payload", "JSON NULL", "结构化附加信息"),
        ],
        "indexes": [
            (False, "jac_rectify_event_idx_rw_at", ["rw_no", "at"]),
            (False, "jac_rectify_event_idx_action", ["action"]),
        ],
    },
]


# ═══════════════════════════════════════════════════════════════════════════
# 由表定义生成 GaussDB DDL（建表 / 注释 / 索引分阶段执行，便于旧表先补列）
# ═══════════════════════════════════════════════════════════════════════════
def build_ddl() -> dict[str, Any]:
    setup_ddl: list[str] = [
        f"CREATE SCHEMA IF NOT EXISTS {TARGET_SCHEMA}",
        f"SET search_path TO {TARGET_SCHEMA}, public",
    ]
    table_ddl: list[str] = []
    comment_ddl: list[str] = []
    index_ddl: list[str] = []
    expected_indexes: list[str] = []

    for spec in TABLE_SPECS:
        name = str(spec["name"])
        body: list[str] = []
        for col, col_ddl, _comment in spec["columns"]:
            body.append(f"  {_q(str(col))} {col_ddl}")
        for constraint in spec.get("constraints") or []:
            body.append(f"  {constraint}")
        table_ddl.append(
            f"CREATE TABLE IF NOT EXISTS {name} (\n" + ",\n".join(body) + "\n)"
        )

        comment_ddl.append(
            f"COMMENT ON TABLE {name} IS {_lit(str(spec.get('comment') or ''))}"
        )
        for col, _col_ddl, comment in spec["columns"]:
            if comment:
                comment_ddl.append(
                    f"COMMENT ON COLUMN {name}.{_q(str(col))} IS {_lit(str(comment))}"
                )

        for idx_spec in spec.get("indexes") or []:
            unique, idx_name, idx_cols = idx_spec[0], idx_spec[1], idx_spec[2]
            predicate = str(idx_spec[3]).strip() if len(idx_spec) > 3 else ""
            prefix = "UNIQUE " if unique else ""
            cols_sql = ", ".join(_q(str(c)) for c in idx_cols)
            stmt = f"CREATE {prefix}INDEX {idx_name}\n  ON {name} ({cols_sql})"
            if predicate:
                stmt += f"\n  WHERE {predicate}"
            index_ddl.append(stmt)
            expected_indexes.append(str(idx_name))

    return {
        "setup": setup_ddl,
        "tables": table_ddl,
        "comments": comment_ddl,
        "indexes": index_ddl,
        "expected_indexes": expected_indexes,
    }


_DDL = build_ddl()
SETUP_DDL: list[str] = _DDL["setup"]
TABLE_DDL: list[str] = _DDL["tables"]
COMMENT_DDL: list[str] = _DDL["comments"]
INDEX_DDL: list[str] = _DDL["indexes"]
EXPECTED_INDEXES: list[str] = _DDL["expected_indexes"]


# ═══════════════════════════════════════════════════════════════════════════
# 基础工具
# ═══════════════════════════════════════════════════════════════════════════
def log(msg: str = "") -> None:
    print(msg, flush=True)


def _require_psycopg2():
    try:
        import psycopg2  # noqa: PLC0415
    except ImportError as exc:
        raise SystemExit(
            "缺少 psycopg2，请先安装：pip install psycopg2-binary\n"
            f"（原始错误：{exc}）"
        ) from exc
    return psycopg2


def connect(psycopg2, database: str):
    conn = psycopg2.connect(
        host=GAUSS_HOST,
        port=GAUSS_PORT,
        user=GAUSS_USER,
        password=GAUSS_PASSWORD,
        dbname=database,
        connect_timeout=CONNECT_TIMEOUT,
        client_encoding="UTF8",
    )
    conn.autocommit = True
    return conn


def ensure_m_database(psycopg2) -> None:
    """目标库不存在则创建 M 兼容库；存在则校验必须是 M 兼容模式。"""
    conn = connect(psycopg2, GAUSS_ADMIN_DB)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT datcompatibility FROM pg_database WHERE datname = %s",
            (GAUSS_DB,),
        )
        row = cur.fetchone()
        if row:
            compat = str(row[0] or "").upper()
            log(f"目标库已存在：{GAUSS_DB}（DBCOMPATIBILITY={compat or '未声明'}）")
            if compat and compat != "M":
                raise SystemExit(
                    f"目标库 {GAUSS_DB} 是 {compat} 兼容模式，本项目需要 M（MySQL）"
                    "兼容模式。\n请换库名，或确认无用后手工 DROP 再重建：\n"
                    f"  CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem;"
                )
            return

        last: Exception | None = None
        for stmt in (
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem",
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M'",
        ):
            try:
                cur.execute(stmt)
                log(f"✓ 已创建目标库 {GAUSS_DB}（M 兼容）")
                return
            except Exception as exc:  # noqa: BLE001 - 依次降级尝试
                last = exc
                log(f"  · 建库失败，降级重试：{exc}")
        raise SystemExit(f"创建目标库 {GAUSS_DB} 失败：{last}")
    finally:
        conn.close()


def _cell(row: Any, key: str, idx: int = 0) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    return row[idx] if row is not None else None


def _index_exists(cur, index_name: str) -> bool:
    """GaussDB 不支持 CREATE INDEX IF NOT EXISTS，先查 pg_indexes。"""
    try:
        cur.execute(
            "SELECT 1 FROM pg_indexes WHERE schemaname = %s AND indexname = %s LIMIT 1",
            (TARGET_SCHEMA, index_name),
        )
        return cur.fetchone() is not None
    except Exception:  # noqa: BLE001 - 目录不可用时退回试错路径
        return False


def _execute_create_table(cur, stmt: str) -> tuple[bool, str]:
    """建表；jac_file_chunk.data 的大文本类型按 LONGTEXT→TEXT→CLOB 降级。"""
    if "jac_file_chunk" not in stmt or "LONGTEXT" not in stmt:
        try:
            cur.execute(stmt)
            return True, ""
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "pgcode", "") or ""
            return False, f"[{code}] {str(exc).strip().replace(chr(10), ' ')}"

    last_msg = ""
    for col_type in ("LONGTEXT", "TEXT", "CLOB"):
        candidate = stmt.replace("LONGTEXT", col_type)
        try:
            cur.execute(candidate)
            if col_type != "LONGTEXT":
                log(f"  · jac_file_chunk.data 类型降级为 {col_type}")
            return True, ""
        except Exception as exc:  # noqa: BLE001 - 尝试下一种兼容类型
            code = getattr(exc, "pgcode", "") or ""
            last_msg = f"[{code}] {str(exc).strip().replace(chr(10), ' ')}"
    return False, last_msg


def _table_columns(cur, table: str) -> set[str]:
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s",
        (TARGET_SCHEMA, table),
    )
    return {str(_cell(row, "column_name", 0) or "") for row in cur.fetchall()}


def ensure_columns(cur) -> tuple[int, int, int]:
    """对已存在的旧表补齐表定义中缺失的字段（幂等）。"""
    log("\n=== 补全旧表缺失字段 ===")
    added = skipped = failed = 0
    for spec in TABLE_SPECS:
        table = str(spec["name"])
        existing = _table_columns(cur, table)
        if not existing:
            log(f"  ! 表不存在，跳过补列：{table}")
            failed += 1
            continue
        for col, col_ddl, _comment in spec["columns"]:
            col = str(col)
            if col in existing:
                skipped += 1
                continue
            if "PRIMARY KEY" in str(col_ddl).upper():
                log(f"  ✗ 表已存在但缺主键列 {table}.{col}，不自动 ALTER，请人工核查")
                failed += 1
                continue
            try:
                cur.execute(
                    f"ALTER TABLE {TARGET_SCHEMA}.{_q(table)} "
                    f"ADD COLUMN {_q(col)} {col_ddl}"
                )
                added += 1
                log(f"  + 已补列：{table}.{col}")
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                failed += 1
                log(f"  ✗ 补列失败 {table}.{col} [{code}] {msg}")
    log(
        f"  字段检查完成：新增 {added}，已存在跳过 {skipped}，失败 {failed}"
    )
    return added, skipped, failed


def run_ddl(psycopg2) -> tuple[int, int]:
    """执行建库、建表、补列、注释与索引；返回 ``(failed, warnings)``。"""
    log("\n=== 建库 ===")
    ensure_m_database(psycopg2)

    log("\n=== 建 Schema / 表 / 索引 ===")
    conn = connect(psycopg2, GAUSS_DB)
    failed = 0
    warned = 0
    try:
        cur = conn.cursor()

        for idx, stmt in enumerate(SETUP_DDL, 1):
            try:
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                failed += 1
                log(f"  ✗ 初始化语句 {idx} 失败 [{code}] {msg}")
                log(f"    SQL：{stmt.splitlines()[0]}")

        log(f"\n-- 建表（{len(TABLE_DDL)} 张）--")
        for idx, stmt in enumerate(TABLE_DDL, 1):
            table = str(TABLE_SPECS[idx - 1]["name"])
            ok, err = _execute_create_table(cur, stmt)
            if not ok:
                failed += 1
                log(f"  ✗ 建表失败 {table} {err}")
                log(f"    SQL：{stmt.splitlines()[0]}")
            else:
                log(f"  ✓ {table}")

        added, _skipped, col_failed = ensure_columns(cur)
        failed += col_failed
        log(f"  本次补列合计：{added} 个")

        log(f"\n-- 表/列注释（{len(COMMENT_DDL)} 条）--")
        for stmt in COMMENT_DDL:
            try:
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001 - 注释失败不阻断建表
                warned += 1
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ! 注释失败（忽略）[{code}] {msg} | {stmt.splitlines()[0]}")

        log(f"\n-- 索引（{len(INDEX_DDL)} 个）--")
        for stmt in INDEX_DDL:
            first = stmt.splitlines()[0]
            name = first.split()[2] if first.upper().startswith("CREATE INDEX") else first.split()[3]
            name = name.strip('`"')
            if _index_exists(cur, name):
                continue
            try:
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001 - 并发下可能刚被建好
                if "already exists" in str(exc).lower():
                    continue
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                failed += 1
                log(f"  ✗ 索引创建失败 {name} [{code}] {msg}")
        log(f"  索引检查完成：期望 {len(INDEX_DDL)} 个")

        # 旧严格唯一索引会阻止软删后复用业务键：必须等新部分唯一索引确认存在
        # 后再删除；新索引未确认时保留旧索引，避免唯一约束出现空窗。
        for legacy_name, active_name in LEGACY_UNIQUE_INDEX_REPLACEMENTS.items():
            if not _index_exists(cur, legacy_name):
                continue
            if not _index_exists(cur, active_name):
                warned += 1
                log(
                    f"  ! 活跃唯一索引 {active_name} 尚未确认存在，"
                    f"保留旧严格唯一索引 {legacy_name}"
                )
                continue
            try:
                cur.execute(f"DROP INDEX IF EXISTS {TARGET_SCHEMA}.{legacy_name}")
                log(f"  - 已清理旧严格唯一索引：{legacy_name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ 删除旧严格唯一索引失败 {legacy_name} [{code}] {msg}")
    finally:
        conn.close()
    return failed, warned


AUTO_INC_TABLES: set[str] = {
    str(spec["name"])
    for spec in TABLE_SPECS
    if any(
        str(col) == "id" and "AUTO_INCREMENT" in str(col_ddl).upper()
        for col, col_ddl, _comment in spec["columns"]
    )
}


def _load_seed_data() -> tuple[dict[str, list[dict[str, Any]]], dict[str, Any]]:
    """加载同目录的 init_features_gaussdb_data.py（不存在则返回空数据）。"""
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "init_features_gaussdb_data.py",
    )
    if not os.path.isfile(path):
        return {}, {}
    try:
        name = "_jac_features_gaussdb_seed_data"
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"无法加载 {path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        data = getattr(mod, "SEED_DATA", None)
        meta = getattr(mod, "SEED_META", None)
        if not isinstance(data, dict):
            raise ValueError("SEED_DATA 必须是 dict")
        return (
            {str(k): list(v) for k, v in data.items() if isinstance(v, list)},
            dict(meta) if isinstance(meta, dict) else {},
        )
    except Exception as exc:  # noqa: BLE001
        log(f"! 读取内置数据文件失败（跳过表数据）：{exc}")
        return {}, {}


def _adapt_seed_value(value: Any) -> Any:
    """把快照值转成 psycopg2 参数；JSON 对象序列化为字符串。"""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def _is_duplicate_key(exc: Exception) -> bool:
    code = str(getattr(exc, "pgcode", "") or "")
    if code in ("23505", "23000"):
        return True
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in (
            "duplicate key", "duplicate entry", "unique constraint",
            "unique violation", "already exists",
        )
    )


def _reset_auto_increment(cur, table: str) -> bool:
    """显式插入主键后推进 GaussDB 的 AUTO_INCREMENT 序列，避免后续插入撞主键。"""
    if table not in AUTO_INC_TABLES:
        return True
    try:
        cur.execute(
            f"SELECT COALESCE(MAX(id), 0) + 1 AS n FROM {TARGET_SCHEMA}.{_q(table)}"
        )
        row = cur.fetchone()
        nxt = int(_cell(row, "n", 0) or 1)
        if nxt < 1:
            nxt = 1
        cur.execute(f"ALTER TABLE {TARGET_SCHEMA}.{_q(table)} AUTO_INCREMENT = {nxt}")
        log(f"  · 自增序列已对齐：{table} -> {nxt}")
        return True
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "pgcode", "") or ""
        msg = str(exc).strip().replace("\n", " ")
        log(f"  ✗ 重置自增序列失败 {table} [{code}] {msg}")
        return False


def seed_table_data(
    psycopg2,
    seed_data: dict[str, list[dict[str, Any]]],
) -> tuple[int, int, int]:
    """把内置 MySQL 快照数据幂等写入 GaussDB。返回 (新增, 跳过, 失败)。"""
    log("\n=== 写入内置表数据 ===")
    if not seed_data:
        log("  未找到内置数据，已跳过")
        return 0, 0, 0

    known = {str(spec["name"]): spec for spec in TABLE_SPECS}
    conn = connect(psycopg2, GAUSS_DB)
    total_inserted = total_skipped = total_failed = 0
    try:
        cur = conn.cursor()
        cur.execute(f"SET search_path TO {TARGET_SCHEMA}, public")

        for spec in TABLE_SPECS:
            table = str(spec["name"])
            rows = seed_data.get(table) or []
            if not rows:
                continue
            if table not in known:
                log(f"  ! 跳过未知表：{table}")
                continue

            columns = list(rows[0].keys())
            valid_cols = {str(c[0]) for c in spec["columns"]}
            bad_cols = [c for c in columns if str(c) not in valid_cols]
            if bad_cols:
                log(f"  ✗ {table} 数据包含未知字段，已跳过：{', '.join(map(str, bad_cols))}")
                total_failed += 1
                continue

            col_sql = ", ".join(_q(str(c)) for c in columns)
            val_sql = ", ".join(["%s"] * len(columns))
            insert_sql = (
                f"INSERT INTO {TARGET_SCHEMA}.{_q(table)} ({col_sql}) "
                f"VALUES ({val_sql})"
            )

            inserted = skipped = failed = 0
            logged_errors = 0
            for row in rows:
                vals = [_adapt_seed_value(row.get(c)) for c in columns]
                try:
                    cur.execute(insert_sql, vals)
                    inserted += 1
                except Exception as exc:  # noqa: BLE001
                    if _is_duplicate_key(exc):
                        skipped += 1
                        continue
                    failed += 1
                    if logged_errors < 5:
                        logged_errors += 1
                        code = getattr(exc, "pgcode", "") or ""
                        msg = str(exc).strip().replace("\n", " ")
                        log(f"  ✗ {table} 写入失败 [{code}] {msg}")

            if inserted or skipped:
                if not _reset_auto_increment(cur, table):
                    failed += 1

            total_inserted += inserted
            total_skipped += skipped
            total_failed += failed
            log(
                f"  {table}：快照 {len(rows)} 行，新增 {inserted}，"
                f"已存在跳过 {skipped}，失败 {failed}"
            )
    finally:
        conn.close()
    log(
        f"  内置数据合计：新增 {total_inserted}，已存在跳过 {total_skipped}，"
        f"失败 {total_failed}"
    )
    return total_inserted, total_skipped, total_failed


def seed_system_rows(psycopg2) -> tuple[int, int, int]:
    """幂等写入 jac_auth_global_lock id=1（会话并发容量锁必需行）。"""
    log("\n=== 写入系统状态行 ===")
    conn = connect(psycopg2, GAUSS_DB)
    inserted = skipped = failed = 0
    try:
        cur = conn.cursor()
        cur.execute(f"SET search_path TO {TARGET_SCHEMA}, public")
        cur.execute("SELECT 1 FROM jac_auth_global_lock WHERE id = 1")
        if cur.fetchone() is not None:
            skipped = 1
            log("  · jac_auth_global_lock id=1 已存在，跳过")
        else:
            try:
                cur.execute(
                    "INSERT INTO jac_auth_global_lock (id, updated_at) "
                    "VALUES (1, CURRENT_TIMESTAMP(3))"
                )
                inserted = 1
                log("  ✓ 已写入 jac_auth_global_lock id=1")
            except Exception as exc:  # noqa: BLE001
                failed = 1
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ 写入 jac_auth_global_lock 失败 [{code}] {msg}")
        log(f"  系统行：新增 {inserted}，已存在跳过 {skipped}，失败 {failed}")
    finally:
        conn.close()
    return inserted, skipped, failed


def seed_sysadmin_password(psycopg2) -> tuple[int, int, int]:
    """将 sysadmin 及 sysadmin0~sysadmin10 的密码/角色同步为脚本内置配置，并清理旧会话。"""
    log("\n=== 同步系统管理员账号（sysadmin + sysadmin0~sysadmin10）===")
    conn = connect(psycopg2, GAUSS_DB)
    inserted = updated = failed = 0
    try:
        cur = conn.cursor()
        cur.execute(f"SET search_path TO {TARGET_SCHEMA}, public")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        now_s = now.strftime("%Y-%m-%d %H:%M:%S")
        exp_s = (now + timedelta(days=SYSADMIN_PASSWORD_VALID_DAYS)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        acct_exp_s = (now + timedelta(days=SYSADMIN_ACCOUNT_VALID_DAYS)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        for username in SYSADMIN_SEED_USERNAMES:
            try:
                cur.execute(
                    "SELECT id, user_uid FROM jac_user WHERE username_norm = %s FOR UPDATE",
                    (username,),
                )
                row = cur.fetchone()
                if row:
                    uid = int(_cell(row, "id", 0) or 0)
                    user_uid = str(_cell(row, "user_uid", 1) or "").strip() or (
                        "usr_" + secrets.token_urlsafe(32)
                    )
                    cur.execute(
                        "UPDATE jac_user SET user_uid=%s, "
                        "display_name=CASE WHEN display_name IS NULL OR display_name='' "
                        "THEN %s ELSE display_name END, role='sysadmin', "
                        "password_hash=%s, must_change_password=0, "
                        "temp_password_expires_at=NULL, password_changed_at=%s, "
                        "password_expires_at=%s, account_expires_at=%s, "
                        "failed_attempts=0, locked_until=NULL, status=1, "
                        "session_epoch=session_epoch+1, updated_at=%s WHERE id=%s",
                        (user_uid, username, SYSADMIN_PASSWORD_HASH, now_s, exp_s,
                         acct_exp_s, now_s, uid),
                    )
                    cur.execute("DELETE FROM jac_auth_session WHERE user_id=%s", (uid,))
                    cur.execute("DELETE FROM jac_auth_remember WHERE user_id=%s", (uid,))
                    updated += 1
                    log(f"  ✓ 已更新 {username} 密码与角色并清理旧会话")
                else:
                    user_uid = "usr_" + secrets.token_urlsafe(32)
                    cur.execute(
                        "INSERT INTO jac_user "
                        "(user_uid, username, username_norm, password_hash, display_name, "
                        "role, status, account_expires_at, must_change_password, "
                        "temp_password_expires_at, password_changed_at, password_expires_at, "
                        "session_epoch, failed_attempts, locked_until, last_login_at, "
                        "created_at, updated_at) "
                        "VALUES (%s,%s,%s,%s,%s,'sysadmin',1,%s,0,NULL,%s,%s,0,0,NULL,NULL,%s,%s)",
                        (user_uid, username, username, SYSADMIN_PASSWORD_HASH, username,
                         acct_exp_s, now_s, exp_s, now_s, now_s),
                    )
                    inserted += 1
                    log(f"  ✓ 已创建 {username} 账号并设置密码")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ {username} 同步失败 [{code}] {msg}")
        log(
            f"  系统管理员账号同步：新增 {inserted}，更新 {updated}，失败 {failed}"
            f"（共 {len(SYSADMIN_SEED_USERNAMES)} 个）"
        )
    finally:
        conn.close()
    return inserted, updated, failed


def seed_quality_accounts(psycopg2) -> tuple[int, int, int]:
    """同步质量账号；已存在的账号重置密码/角色并清理旧会话。"""
    log(f"\n=== 同步质量账号（{len(QUALITY_ACCOUNT_SEED)} 个）===")
    conn = connect(psycopg2, GAUSS_DB)
    inserted = updated = failed = 0
    try:
        cur = conn.cursor()
        cur.execute(f"SET search_path TO {TARGET_SCHEMA}, public")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        now_s = now.strftime("%Y-%m-%d %H:%M:%S")
        exp_s = (
            now + timedelta(days=QUALITY_ACCOUNT_PASSWORD_VALID_DAYS)
        ).strftime("%Y-%m-%d %H:%M:%S")
        for username, display_name, password_hash in QUALITY_ACCOUNT_SEED:
            norm = username.lower()
            try:
                cur.execute(
                    "SELECT id, user_uid FROM jac_user WHERE username_norm = %s FOR UPDATE",
                    (norm,),
                )
                row = cur.fetchone()
                if row:
                    uid = int(_cell(row, "id", 0) or 0)
                    user_uid = str(_cell(row, "user_uid", 1) or "").strip() or (
                        "usr_" + secrets.token_urlsafe(32)
                    )
                    cur.execute(
                        "UPDATE jac_user SET user_uid=%s, display_name=%s, "
                        "role='quality', status=1, account_expires_at=NULL, "
                        "must_change_password=0, temp_password_expires_at=NULL, "
                        "password_hash=%s, password_changed_at=%s, "
                        "password_expires_at=%s, failed_attempts=0, locked_until=NULL, "
                        "session_epoch=session_epoch+1, updated_at=%s WHERE id=%s",
                        (user_uid, display_name, password_hash, now_s, exp_s, now_s, uid),
                    )
                    cur.execute("DELETE FROM jac_auth_session WHERE user_id=%s", (uid,))
                    cur.execute("DELETE FROM jac_auth_remember WHERE user_id=%s", (uid,))
                    updated += 1
                    log(f"  ✓ 已更新 {username}（{display_name} / quality）并清理旧会话")
                else:
                    user_uid = "usr_" + secrets.token_urlsafe(32)
                    cur.execute(
                        "INSERT INTO jac_user "
                        "(user_uid, username, username_norm, password_hash, display_name, "
                        "role, status, account_expires_at, must_change_password, "
                        "temp_password_expires_at, password_changed_at, password_expires_at, "
                        "session_epoch, failed_attempts, locked_until, last_login_at, "
                        "created_at, updated_at) "
                        "VALUES (%s,%s,%s,%s,%s,'quality',1,NULL,0,NULL,%s,%s,0,0,NULL,NULL,%s,%s)",
                        (user_uid, username, norm, password_hash, display_name,
                         now_s, exp_s, now_s, now_s),
                    )
                    inserted += 1
                    log(f"  ✓ 已创建 {username}（{display_name} / quality）")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ {username} 同步失败 [{code}] {msg}")
        log(
            f"  质量账号同步：新增 {inserted}，更新 {updated}，失败 {failed}"
            f"（共 {len(QUALITY_ACCOUNT_SEED)} 个）"
        )
    finally:
        conn.close()
    return inserted, updated, failed


def _check_quality_accounts(cur) -> int:
    """检查质量账号是否存在且处于可登录状态，返回问题数。"""
    log("\n=== 质量账号检查 ===")
    bad = 0
    for username, display_name, _ in QUALITY_ACCOUNT_SEED:
        try:
            cur.execute(
                "SELECT 1 FROM jac_user WHERE username_norm=%s AND display_name=%s "
                "AND role='quality' AND status=1 AND must_change_password=0 "
                "AND password_expires_at IS NOT NULL "
                "AND password_expires_at > CURRENT_TIMESTAMP",
                (username.lower(), display_name),
            )
            if cur.fetchone() is not None:
                log(f"  ✓ {username}（{display_name} / quality / 启用）")
            else:
                log(f"  ✗ 缺少有效质量账号：{username}（{display_name}）")
                bad += 1
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"  ✗ {username} 检查失败 [{code}] {msg}")
            bad += 1
    return bad


def verify(psycopg2, *, quality_only: bool = False) -> int:
    """只读检查表、字段、索引和系统状态行是否齐全。"""
    conn = connect(psycopg2, GAUSS_DB)
    bad = 0
    try:
        cur = conn.cursor()
        cur.execute(f"SET search_path TO {TARGET_SCHEMA}, public")
        if quality_only:
            bad = _check_quality_accounts(cur)
            if bad:
                log(f"\n检查完成：{bad} 项存在问题")
            else:
                log(f"\n检查完成：{len(QUALITY_ACCOUNT_SEED)} 个质量账号全部齐全")
            return 1 if bad else 0

        log("\n=== 表 / 字段检查 ===")
        for spec in TABLE_SPECS:
            table = str(spec["name"])
            expected_cols = [str(c[0]) for c in spec["columns"]]
            existing = _table_columns(cur, table)
            if not existing:
                log(f"  ✗ 表不存在：{TARGET_SCHEMA}.{table}")
                bad += 1
                continue
            missing = [c for c in expected_cols if c not in existing]
            if missing:
                log(f"  ✗ {TARGET_SCHEMA}.{table} 缺字段：{', '.join(missing)}")
                bad += 1
            else:
                log(f"  ✓ {TARGET_SCHEMA}.{table}（{len(expected_cols)} 个字段齐全）")

        log("\n=== 索引检查 ===")
        try:
            cur.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = %s",
                (TARGET_SCHEMA,),
            )
            existing_idx = {
                str(_cell(r, "indexname", 0) or "") for r in cur.fetchall()
            }
            missing_idx = [n for n in EXPECTED_INDEXES if n not in existing_idx]
            if missing_idx:
                log(f"  ✗ 缺少索引（{len(missing_idx)} 个）：{', '.join(missing_idx)}")
                bad += 1
            else:
                log(f"  ✓ 索引 {len(EXPECTED_INDEXES)} 个齐全")
            stale_idx = [
                legacy for legacy in LEGACY_UNIQUE_INDEX_REPLACEMENTS
                if legacy in existing_idx
            ]
            if stale_idx:
                log(
                    "  ✗ 仍存在旧严格唯一索引（会阻止软删后复用业务键）："
                    + ", ".join(stale_idx)
                )
                bad += 1
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"  ✗ 索引检查失败 [{code}] {msg}")
            bad += 1

        log("\n=== 系统状态行检查 ===")
        try:
            cur.execute("SELECT 1 FROM jac_auth_global_lock WHERE id = 1")
            if cur.fetchone() is not None:
                log("  ✓ jac_auth_global_lock id=1 存在")
            else:
                log("  ✗ 缺少 jac_auth_global_lock id=1")
                bad += 1
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"  ✗ 系统状态行检查失败 [{code}] {msg}")
            bad += 1

        log("\n=== 系统管理员账号检查 ===")
        for username in SYSADMIN_SEED_USERNAMES:
            try:
                cur.execute(
                    "SELECT 1 FROM jac_user WHERE username_norm=%s AND role='sysadmin' AND status=1",
                    (username,),
                )
                if cur.fetchone() is not None:
                    log(f"  ✓ {username}（sysadmin / 启用）")
                else:
                    log(f"  ✗ 缺少启用状态的系统管理员账号：{username}")
                    bad += 1
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ {username} 检查失败 [{code}] {msg}")
                bad += 1

        bad += _check_quality_accounts(cur)

        if bad:
            log(f"\n检查完成：{bad} 项存在问题")
        else:
            log(
                f"\n检查完成：{len(TABLE_SPECS)} 张表、"
                f"{len(EXPECTED_INDEXES)} 个索引、系统状态行、"
                f"{len(SYSADMIN_SEED_USERNAMES)} 个系统管理员账号与 "
                f"{len(QUALITY_ACCOUNT_SEED)} 个质量账号全部齐全"
            )
        return 1 if bad else 0
    finally:
        conn.close()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="在 GaussDB 中初始化增量功能表结构并补全旧表字段（M 兼容，配置默认写死）",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="只打印 SQL 计划与字段/数据摘要，不连接数据库")
    p.add_argument("--verify", action="store_true",
                   help="只读检查表、字段、索引和系统状态行，不执行 DDL")
    p.add_argument("--no-seed", action="store_true",
                   help="不写入内置表数据、系统状态行、管理员账号和质量账号密码")
    p.add_argument("--no-table-data", action="store_true",
                   help="只跳过内置表数据，仍写入系统状态行并同步管理员/质量账号密码")
    p.add_argument("--seed-only", action="store_true",
                   help="跳过建表/补列/索引，只写入内置数据、系统状态行和管理员/质量账号密码")
    p.add_argument("--quality-only", action="store_true",
                   help="只同步质量账号并校验，不执行建表、数据初始化或管理员同步")
    args = p.parse_args(argv)
    if args.dry_run and args.verify:
        p.error("--dry-run 与 --verify 只能二选一")
    if args.no_seed and args.seed_only:
        p.error("--no-seed 与 --seed-only 只能二选一")
    if args.quality_only and any((args.dry_run, args.verify, args.no_seed,
                                  args.no_table_data, args.seed_only)):
        p.error("--quality-only 不能与其他执行模式同时使用")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    seed_data, seed_meta = _load_seed_data()
    row_counts = {
        str(k): len(v) for k, v in seed_data.items() if isinstance(v, list) and v
    }
    total_seed_rows = sum(row_counts.values())

    if args.dry_run:
        log(f"目标库：{GAUSS_DB} @ {GAUSS_HOST}:{GAUSS_PORT}")
        log(f"目标 Schema：{TARGET_SCHEMA}")
        log(f"表定义：{len(TABLE_SPECS)} 张；索引：{len(EXPECTED_INDEXES)} 个；"
            f"建表 SQL：{len(TABLE_DDL)} 条；注释：{len(COMMENT_DDL)} 条")
        for i, spec in enumerate(TABLE_SPECS, 1):
            log(f"{i:02d}. {spec['name']}（{len(spec['columns'])} 列）")
        if args.no_seed:
            log("\n数据初始化：已跳过（--no-seed）")
        else:
            if args.no_table_data:
                log("\n表数据：已跳过（--no-table-data）")
            elif total_seed_rows:
                log(
                    f"\n内置表数据：{len(row_counts)} 张表、{total_seed_rows} 行"
                    f"（来源 {seed_meta.get('source_database', 'unknown')}，"
                    f"生成 {seed_meta.get('generated_at_utc', '未知')}）"
                )
                for table, n in row_counts.items():
                    log(f"  · {table}: {n}")
            else:
                log("\n内置表数据：未找到 init_features_gaussdb_data.py 或数据为空")
            log("系统状态行：jac_auth_global_lock id=1（幂等写入）")
            log(f"系统管理员账号：同步 {len(SYSADMIN_SEED_USERNAMES)} 个账号（sysadmin + sysadmin0~sysadmin10）的密码/角色并清理旧会话")
            log(f"质量账号：同步 {len(QUALITY_ACCOUNT_SEED)} 个账号（quality）的密码/显示名并清理旧会话")
        return 0

    psycopg2 = _require_psycopg2()
    if args.verify:
        return verify(psycopg2)

    log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB} / schema={TARGET_SCHEMA}")
    try:
        if args.quality_only:
            _, _, quality_failed = seed_quality_accounts(psycopg2)
            if quality_failed:
                log("\n完成，但质量账号同步失败，请根据上面的报错处理。")
                return 1
            return verify(psycopg2, quality_only=True)
        if not args.seed_only:
            failed, warned = run_ddl(psycopg2)
            if warned:
                log(f"\n提示：有 {warned} 条注释语句失败（不影响表/字段功能）。")
            if failed:
                log(f"\n完成，但有 {failed} 条 SQL 执行失败，请根据上面的报错处理。")
                return 1
        if not args.no_seed:
            if not args.no_table_data:
                _, _, data_failed = seed_table_data(psycopg2, seed_data)
                if data_failed:
                    log(
                        f"\n完成，但有 {data_failed} 条表数据/序列处理失败，"
                        "请根据上面的报错处理。"
                    )
                    return 1
            _, _, seed_failed = seed_system_rows(psycopg2)
            if seed_failed:
                log(f"\n完成，但有 {seed_failed} 条系统状态行写入失败，请根据上面的报错处理。")
                return 1
            _, _, admin_failed = seed_sysadmin_password(psycopg2)
            if admin_failed:
                log("\n完成，但系统管理员账号同步失败，请根据上面的报错处理。")
                return 1
            _, _, quality_failed = seed_quality_accounts(psycopg2)
            if quality_failed:
                log("\n完成，但质量账号同步失败，请根据上面的报错处理。")
                return 1
        return verify(psycopg2)
    except KeyboardInterrupt:
        log("\n已中断")
        return 130
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if name in ("OperationalError", "InterfaceError"):
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"\n连接 GaussDB 失败：[{code}] {msg}")
            log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
            log("排查：本机到目标端口是否放通、口令是否正确。")
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())

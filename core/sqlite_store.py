# -*- coding: utf-8 -*-
"""服务侧小数据落盘 —— ``data/store/service.sqlite3``（stdlib sqlite3，无 ORM）。

## 为什么不上 ORM

这里存的都是**服务自身的运行账本**（能力快照、token 用量），不是 MES 业务数据。
需求只有「追加一行、按条件查、按天聚合」，SQLAlchemy 会多出迁移、会话、模型三套
概念，收益为零。**MES 库永远只读，一切需要写的东西都落到这里。**

## 两个必须做对的配置

* ``journal_mode=WAL`` —— 读不阻塞写；uvicorn 单进程但 SSE 流与统计接口会并发。
* ``busy_timeout=5000`` —— 默认 0 会让并发写直接抛 ``database is locked``。

连接不跨线程复用（sqlite 默认 ``check_same_thread=True``），每次操作用短连接。
文件只有几十 KB，开连接的开销在微秒级。
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from core import paths

__all__ = [
    "STORE_DIR",
    "DB_PATH",
    "LOCK",
    "connect",
    "init_schema",
    "execute",
    "execute_many",
    "query",
    "scalar",
    "healthy",
]

logger = logging.getLogger("mes.sqlite")

STORE_DIR = paths.DATA_DIR / "store"
DB_PATH = STORE_DIR / "service.sqlite3"
_SCHEMA_LOGGED = False

#: 建表串行化 —— 多个请求同时发现表不存在时，只让一个去建。
LOCK = threading.Lock()

#: 每张表的列声明；``init_schema`` 只会 ``CREATE TABLE IF NOT EXISTS``。
SCHEMA: dict[str, str] = {
    # 过程能力快照：每次算完存一条，趋势图读它（不重算历史）
    "capability_snapshots": """
        CREATE TABLE IF NOT EXISTS capability_snapshots (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            ts            TEXT    NOT NULL,
            table_name    TEXT    NOT NULL,
            column_name   TEXT    NOT NULL,
            group_key     TEXT    NOT NULL DEFAULT '',
            n             INTEGER NOT NULL DEFAULT 0,
            mean          REAL,
            stdev         REAL,
            minimum       REAL,
            maximum       REAL,
            lsl           REAL,
            usl           REAL,
            target        REAL,
            cp            REAL,
            cpk           REAL,
            pp            REAL,
            ppk           REAL,
            ooc           INTEGER,
            ooc_ppm       REAL,
            window_start  TEXT,
            window_end    TEXT,
            status        TEXT    NOT NULL DEFAULT 'ok',
            note          TEXT
        )
    """,
    # SPC 控制限快照：`/api/quality/spc/control-limits` 存下来的 CL/UCL/LCL。
    # 与 capability_snapshots 分开存 —— 控制限是**画图基准**，能力指数是**评级
    # 依据**，两者的采样窗口和刷新节奏都不一样，混在一张表里迟早口径打架。
    "spc_limits": """
        CREATE TABLE IF NOT EXISTS spc_limits (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            ts            TEXT    NOT NULL,
            table_name    TEXT    NOT NULL,
            column_name   TEXT    NOT NULL,
            chart_type    TEXT    NOT NULL DEFAULT 'I-MR',
            center        REAL,
            ucl           REAL,
            lcl           REAL,
            sigma         REAL,
            mr_bar        REAL,
            k             REAL     NOT NULL DEFAULT 3,
            n             INTEGER  NOT NULL DEFAULT 0,
            window_start  TEXT,
            window_end    TEXT,
            source        TEXT    NOT NULL DEFAULT 'calculated',
            note          TEXT
        )
    """,
    # token 用量账本（阶段 E）。后 7 列由 _ensure_columns 追加，见 _ADDED_COLUMNS。
    "usage_events": """
        CREATE TABLE IF NOT EXISTS usage_events (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            ts                  TEXT NOT NULL,
            thread_id           TEXT NOT NULL DEFAULT '',
            kind                TEXT NOT NULL DEFAULT 'chat',
            model               TEXT NOT NULL DEFAULT '',
            prompt_tokens       INTEGER NOT NULL DEFAULT 0,
            completion_tokens   INTEGER NOT NULL DEFAULT 0,
            total_tokens        INTEGER NOT NULL DEFAULT 0,
            elapsed_ms          INTEGER NOT NULL DEFAULT 0,
            tool_calls          INTEGER NOT NULL DEFAULT 0,
            llm_calls           INTEGER NOT NULL DEFAULT 0,
            steps               INTEGER NOT NULL DEFAULT 0,
            ok                  INTEGER NOT NULL DEFAULT 1,
            error               TEXT,
            message_chars       INTEGER NOT NULL DEFAULT 0,
            answer_chars        INTEGER NOT NULL DEFAULT 0,
            request_id          TEXT NOT NULL DEFAULT '',
            endpoint            TEXT NOT NULL DEFAULT '',
            intent              TEXT,
            cache_hit_tokens    INTEGER NOT NULL DEFAULT 0,
            cache_miss_tokens   INTEGER NOT NULL DEFAULT 0,
            user_id             INTEGER NOT NULL DEFAULT 0,
            username            TEXT
        )
    """,
    # AI 人效账本：一次「AI 协作」一行，saved_hours / saved_value 在写入时算好落库，
    # 之后再改配置也不回溯历史（与长城口径一致）。实时聚合，不做日聚合表。
    "ai_efficiency_record": """
        CREATE TABLE IF NOT EXISTS ai_efficiency_record (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id        TEXT    NOT NULL,
            source_type     TEXT    NOT NULL DEFAULT 'conversation',
            user_id         INTEGER NOT NULL DEFAULT 0,
            username        TEXT    NOT NULL DEFAULT '匿名用户',
            endpoint        TEXT    NOT NULL DEFAULT '',
            intent          TEXT,
            skill_name      TEXT,
            thread_id       TEXT    NOT NULL DEFAULT '',
            request_id      TEXT    NOT NULL DEFAULT '',
            ai_elapsed_ms   INTEGER NOT NULL DEFAULT 0,
            multiplier      REAL    NOT NULL DEFAULT 1,
            multiplier_key  TEXT    NOT NULL DEFAULT 'default',
            hourly_rate     REAL    NOT NULL DEFAULT 0,
            saved_hours     REAL    NOT NULL DEFAULT 0,
            saved_value     REAL    NOT NULL DEFAULT 0,
            currency        TEXT    NOT NULL DEFAULT 'CNY',
            capped          INTEGER NOT NULL DEFAULT 0,
            status          TEXT    NOT NULL DEFAULT 'ok',
            metadata_json   TEXT,
            created_at      TEXT    NOT NULL
        )
    """,
    # ── 例行化巡检中心（计划 / 台账 / 告警 / 留痕）────────────────────────
    # 区别于其它三张表：巡检的**运行时真源在这里**，不是 MES，也不是 conf/*.json。
    # conf/inspect_plans.json 只在表为空时播种一次，之后用户的 cron / 阈值改动
    # 都以本表为准（重启不许回滚，见 services/inspect_service.seed_plans）。
    "inspect_task": """
        CREATE TABLE IF NOT EXISTS inspect_task (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id       TEXT    NOT NULL,
            kind          TEXT    NOT NULL DEFAULT 'custom',
            name          TEXT    NOT NULL DEFAULT '',
            cron          TEXT    NOT NULL DEFAULT '*/30 * * * *',
            enabled       INTEGER NOT NULL DEFAULT 1,
            params_json   TEXT    NOT NULL DEFAULT '{}',
            last_run_at   TEXT,
            last_status   TEXT,
            last_hits     INTEGER NOT NULL DEFAULT 0,
            last_error    TEXT,
            revision      INTEGER NOT NULL DEFAULT 1,
            created_at    TEXT    NOT NULL,
            updated_at    TEXT    NOT NULL
        )
    """,
    # 执行台账。幂等基石是 UNIQUE(task_id, scheduled_at)：同一个 cron 槽位
    # 只允许一条，多 worker / 重复触发 / 手工补跑都撞在这条约束上。
    "inspect_run": """
        CREATE TABLE IF NOT EXISTS inspect_run (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id        TEXT    NOT NULL DEFAULT '',
            task_id       TEXT    NOT NULL,
            kind          TEXT    NOT NULL DEFAULT '',
            trigger_kind  TEXT    NOT NULL DEFAULT 'cron',
            scheduled_at  TEXT    NOT NULL,
            started_at    TEXT    NOT NULL DEFAULT '',
            finished_at   TEXT    NOT NULL DEFAULT '',
            elapsed_ms    INTEGER NOT NULL DEFAULT 0,
            status        TEXT    NOT NULL DEFAULT 'running',
            scanned       INTEGER NOT NULL DEFAULT 0,
            hits          INTEGER NOT NULL DEFAULT 0,
            new_hits      INTEGER NOT NULL DEFAULT 0,
            resolved      INTEGER NOT NULL DEFAULT 0,
            notified      INTEGER NOT NULL DEFAULT 0,
            error_text    TEXT,
            meta_json     TEXT
        )
    """,
    # 告警实例。fingerprint = sha1(kind|subject|rule_code|bucket)，同一个业务
    # 命中在同一时间桶里只占一行 —— 重扫只增 happen_count，不新增台账。
    # **人工状态列（status/ack_*/mute_until/rw_no/closed_*）任何时候不许被
    # 自动扫描覆盖**，见 services/inspect_service._UPSERT_ALARM。
    "inspect_alarm": """
        CREATE TABLE IF NOT EXISTS inspect_alarm (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            alarm_id        TEXT    NOT NULL,
            fingerprint     TEXT    NOT NULL,
            kind            TEXT    NOT NULL DEFAULT '',
            level           TEXT    NOT NULL DEFAULT '预警',
            status          TEXT    NOT NULL DEFAULT '待处理',
            source          TEXT    NOT NULL DEFAULT '',
            subject         TEXT    NOT NULL DEFAULT '',
            title           TEXT    NOT NULL DEFAULT '',
            detail          TEXT,
            metric          TEXT    NOT NULL DEFAULT '',
            value           TEXT    NOT NULL DEFAULT '',
            threshold       TEXT    NOT NULL DEFAULT '',
            unit            TEXT    NOT NULL DEFAULT '',
            rule_code       TEXT    NOT NULL DEFAULT '',
            rule_name       TEXT    NOT NULL DEFAULT '',
            bucket          TEXT    NOT NULL DEFAULT '',
            occur_count     INTEGER NOT NULL DEFAULT 1,
            first_seen_at   TEXT    NOT NULL DEFAULT '',
            last_seen_at    TEXT    NOT NULL DEFAULT '',
            ack_by          TEXT,
            ack_at          TEXT,
            ack_note        TEXT,
            mute_until      TEXT,
            mute_by         TEXT,
            rw_no           TEXT,
            dispatch_dept   TEXT,
            dispatch_person TEXT,
            dispatch_measure TEXT,
            plan_finish     TEXT,
            dispatched_at   TEXT,
            closed_at       TEXT,
            closed_by       TEXT,
            close_note      TEXT,
            auto_resolved   INTEGER NOT NULL DEFAULT 0,
            notify_count    INTEGER NOT NULL DEFAULT 0,
            last_notify_at  TEXT,
            payload_json    TEXT
        )
    """,
    # 闭环留痕：每一条状态变更 / 每次通知尝试都追加一行，只增不改。
    # 与 conf/improvement_advices_history.jsonl 同精神，只是换个存储介质。
    "inspect_action": """
        CREATE TABLE IF NOT EXISTS inspect_action (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            alarm_id    TEXT NOT NULL DEFAULT '',
            task_id     TEXT NOT NULL DEFAULT '',
            action      TEXT NOT NULL DEFAULT '',
            operator    TEXT NOT NULL DEFAULT '',
            note        TEXT,
            at          TEXT NOT NULL,
            meta_json   TEXT
        )
    """,
    # 对话附件索引（与长城 cc_chat_attachment 对齐）。
    # 磁盘上的 data/uploads/<thread>/<file> 仍是真身，本表只存**元信息 + 解析摘要**：
    # 摘要要跟着会话历史走，全文只在 attachment_read 调用时才重新解析。
    # stored_name 不是主键：同名文件会被加时间戳/序号，file_id 才是稳定标识。
    "chat_attachment": """
        CREATE TABLE IF NOT EXISTS chat_attachment (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id       TEXT    NOT NULL,
            thread_id     TEXT    NOT NULL DEFAULT '',
            name          TEXT    NOT NULL DEFAULT '',
            stored_name   TEXT    NOT NULL DEFAULT '',
            ext           TEXT    NOT NULL DEFAULT '',
            kind          TEXT    NOT NULL DEFAULT 'document',
            format        TEXT,
            mime          TEXT    NOT NULL DEFAULT 'application/octet-stream',
            bytes         INTEGER NOT NULL DEFAULT 0,
            sha256        TEXT,
            stored_path   TEXT    NOT NULL DEFAULT '',
            status        TEXT    NOT NULL DEFAULT 'sent',
            parse_status  TEXT,
            pages         INTEGER NOT NULL DEFAULT 0,
            sheets        INTEGER NOT NULL DEFAULT 0,
            row_count     INTEGER NOT NULL DEFAULT 0,
            chars         INTEGER NOT NULL DEFAULT 0,
            summary       TEXT,
            parse_error   TEXT,
            parsed_at     TEXT,
            created_at    TEXT    NOT NULL,
            updated_at    TEXT    NOT NULL
        )
    """,
}

#: 老库补列：``{表: {列: 声明}}``。存在则跳过，不重建表、不丢数据。
_ADDED_COLUMNS: dict[str, dict[str, str]] = {
    "usage_events": {
        "request_id": "TEXT NOT NULL DEFAULT ''",
        "endpoint": "TEXT NOT NULL DEFAULT ''",
        "intent": "TEXT",
        "cache_hit_tokens": "INTEGER NOT NULL DEFAULT 0",
        "cache_miss_tokens": "INTEGER NOT NULL DEFAULT 0",
        "user_id": "INTEGER NOT NULL DEFAULT 0",
        "username": "TEXT",
    },
}

_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_cap_key ON capability_snapshots(table_name, column_name, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_cap_ts ON capability_snapshots(ts)",
    "CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage_events(ts)",
    "CREATE INDEX IF NOT EXISTS idx_usage_thread ON usage_events(thread_id)",
    "CREATE INDEX IF NOT EXISTS idx_usage_request ON usage_events(request_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_eff_event ON ai_efficiency_record(event_id)",
    "CREATE INDEX IF NOT EXISTS idx_eff_created ON ai_efficiency_record(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_eff_thread ON ai_efficiency_record(thread_id)",
    "CREATE INDEX IF NOT EXISTS idx_eff_dim ON ai_efficiency_record(intent, skill_name, source_type)",
    # ── 例行化巡检中心 ────────────────────────────────────────────────
    # 幂等基石：一个 cron 槽位只允许一次执行。
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_ins_run_slot ON inspect_run(task_id, scheduled_at)",
    "CREATE INDEX IF NOT EXISTS idx_ins_run_task ON inspect_run(task_id, scheduled_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ins_run_status ON inspect_run(status, scheduled_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ins_task_kind ON inspect_task(kind, enabled)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_ins_task_id ON inspect_task(task_id)",
    # 告警去重双保险：alarm_id 对外可见且可反推，fingerprint 是真正的业务主键。
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_ins_alarm_id ON inspect_alarm(alarm_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_ins_alarm_fp ON inspect_alarm(fingerprint)",
    "CREATE INDEX IF NOT EXISTS idx_ins_alarm_status ON inspect_alarm(status, level, last_seen_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ins_alarm_kind ON inspect_alarm(kind, last_seen_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ins_alarm_seen ON inspect_alarm(last_seen_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ins_action_alarm ON inspect_action(alarm_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_ins_action_at ON inspect_action(at DESC)",
    # ── 对话附件索引 ──────────────────────────────────────────────────
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_att_file_id ON chat_attachment(file_id)",
    "CREATE INDEX IF NOT EXISTS idx_att_thread ON chat_attachment(thread_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_att_stored ON chat_attachment(thread_id, stored_name)",
    "CREATE INDEX IF NOT EXISTS idx_att_sha ON chat_attachment(thread_id, sha256)",
    "CREATE INDEX IF NOT EXISTS idx_att_created ON chat_attachment(created_at)",
)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """短连接 + 自动提交/回滚 + 关掉隐式事务的怪异行为。"""
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    logger.debug("SQLite 连接打开 | path=%s | timeout=5s", DB_PATH)
    conn = sqlite3.connect(str(DB_PATH), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
    finally:
        conn.close()


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """老库补列 —— ``PRAGMA table_info`` 有则不动的幂等 ``ALTER TABLE``。

    sqlite 没有 ``ADD COLUMN IF NOT EXISTS``，而重建表会丢历史数据，
    所以只能先查一遍。跑一万次也只有第一次真正执行 DDL。
    """
    for table, columns in _ADDED_COLUMNS.items():
        existing = {
            str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for name, decl in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def init_schema() -> None:
    """建表 / 补列 / 建索引（幂等，可反复调用）。"""
    global _SCHEMA_LOGGED
    with LOCK:
        with connect() as conn:
            for ddl in SCHEMA.values():
                conn.execute(ddl)
            _ensure_columns(conn)
            for ddl in _INDEXES:
                conn.execute(ddl)
            if not _SCHEMA_LOGGED:
                _SCHEMA_LOGGED = True
                logger.info(
                    "SQLite 服务库就绪 | path=%s | tables=%d | indexes=%d | journal=WAL | busy_timeout=5000ms",
                    DB_PATH, len(SCHEMA), len(_INDEXES),
                )


def _connection():
    """取连接前确保表已就绪（第一次调用时建表）。"""
    init_schema()
    return connect()


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    """执行写语句，返回 ``lastrowid``。"""
    with _connection() as conn:
        cur = conn.execute(sql, tuple(params))
        return int(cur.lastrowid or 0)


def execute_many(sql: str, rows: Iterable[Iterable[Any]]) -> int:
    """批量写，返回影响行数。"""
    payload = [tuple(row) for row in rows]
    if not payload:
        return 0
    with _connection() as conn:
        cur = conn.executemany(sql, payload)
        return int(cur.rowcount or 0)


def query(sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    """查多行，返回 dict 列表。"""
    with _connection() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [dict(row) for row in rows]


def scalar(sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
    """查单个值（``COUNT(*)`` 之类）。"""
    with _connection() as conn:
        row = conn.execute(sql, tuple(params)).fetchone()
    if row is None:
        return default
    value = row[0]
    return default if value is None else value


def healthy() -> dict[str, Any]:
    """自检：文件大小、表行数、是否可写。``/health?deep=1`` 会用到。"""
    try:
        init_schema()
    except sqlite3.Error as exc:  # pragma: no cover - 磁盘/权限问题
        return {"ok": False, "path": str(DB_PATH), "error": str(exc)}
    try:
        counts = {
            name: scalar(f"SELECT COUNT(*) FROM {name}", default=0)
            for name in SCHEMA
        }
        size = Path(DB_PATH).stat().st_size if Path(DB_PATH).is_file() else 0
        return {"ok": True, "path": str(DB_PATH), "bytes": size, "tables": counts}
    except sqlite3.Error as exc:  # pragma: no cover
        return {"ok": False, "path": str(DB_PATH), "error": str(exc)}

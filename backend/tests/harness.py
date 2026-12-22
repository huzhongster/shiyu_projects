"""后端测试基础设施（仅依赖标准库 + SQLAlchemy）。

设计目标
--------
* **可重复**：每次运行都基于夹具/临时库，不污染 `backend/data/faurecia_pms.db`。
* **可移植**：不依赖 Excel 工作簿（本仓库中缺失），改为「快照现有演示库 → JSON 夹具」。
* **字段驱动**：`mock_insert` 依据 SQLite 真实表结构（`PRAGMA table_info`）自动补齐
  NOT NULL 且无默认值的列，避免手工维护列清单。

对外能力
--------
* ``Result``            —— 通过/失败计数与汇总（与既有脚本风格一致）。
* ``TestServer``        —— 用临时 SQLite 库拉起 uvicorn 子进程，健康检查就绪后返回。
* ``free_port``         —— 申请空闲端口。
* ``dump_db``/``load_fixture``/``save_fixture``/``build_db`` —— 夹具快照与还原。
* ``sanitize``          —— 清除测试噪声、把 GR3 复位为「进行中」以支持全流程回归。
* ``mock_insert``/``new_mock_db`` —— 依据表结构 mock 插入（边界测试用）。
* ``http``/``login``    —— 极简 HTTP 客户端（标准库 urllib）。
* ``guard_write_target`` —— 写保护：拒绝把「会写库」的测试指向非临时服务。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
DEMO_DB = BACKEND_DIR / "data" / "faurecia_pms.db"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
CANONICAL_FIXTURE = FIXTURES_DIR / "canonical_seed.json"

DEFAULT_BASE = "http://127.0.0.1:8710"

# 演示库中的业务表（按外键依赖排序，导入时先父后子）。
BUSINESS_TABLES = [
    "projects",
    "pms_phases",
    "roles",
    "team_members",
    "commercial_milestones",
    "project_phase_progress",
    "milestone_trackers",
    "alert_items",
    "users",
    "refresh_tokens",
    "tasks",
    "task_schedules",
    "evidences",
    "task_history",
    "deliverables",
    "gate_reviews",
    "gate_decisions",
    "gate_actions",
    "meetings",
    "invitations",
    "launch_tasks",
    "audit_logs",
]


# ============================================================
# 结果记账
# ============================================================
class Result:
    """与既有 smoke/crud 脚本一致的 PASS/FAIL 记账。"""

    def __init__(self, title: str = "测试") -> None:
        self.title = title
        self.passed: list[str] = []
        self.failed: list[tuple[str, str]] = []
        self._n = 0

    def section(self, title: str) -> None:
        print(f"\n{'=' * 68}\n{title}\n{'=' * 68}")

    def check(self, name: str, cond: bool, extra: str = "") -> bool:
        self._n += 1
        if cond:
            self.passed.append(name)
        else:
            self.failed.append((name, extra))
        mark = "PASS" if cond else "FAIL"
        suffix = f"  {extra}" if extra else ""
        print(f"  [{mark}] {self._n:>3}. {name}{suffix}")
        return bool(cond)

    def summary(self) -> int:
        total = len(self.passed) + len(self.failed)
        print(f"\n{'-' * 68}\n【{self.title}】通过 {len(self.passed)}/{total}")
        if self.failed:
            print("失败项：")
            for name, extra in self.failed:
                print(f"  - {name}" + (f"  {extra}" if extra else ""))
        return 0 if not self.failed else 1


# ============================================================
# 端口
# ============================================================
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# ============================================================
# SQLite 结构反射
# ============================================================
def connect(path: Path | str, *, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    else:
        con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def table_names(con: sqlite3.Connection) -> list[str]:
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


def schema_columns(con: sqlite3.Connection, table: str) -> list[dict]:
    """返回列元数据：name/type/notnull/dflt_value/pk（PRAGMA table_info）。"""
    rows = con.execute(f"PRAGMA table_info({table!r})").fetchall()
    return [
        {
            "name": r["name"],
            "type": (r["type"] or "").upper(),
            "notnull": bool(r["notnull"]),
            "default": r["dflt_value"],
            "pk": bool(r["pk"]),
        }
        for r in rows
    ]


def _type_placeholder(coltype: str) -> object:
    t = coltype.upper()
    if any(k in t for k in ("INT", "BOOL")):
        return 0
    if any(k in t for k in ("REAL", "FLOA", "DOUB", "NUMERIC", "DECIMAL")):
        return 0.0
    return ""


_mock_counter = {"n": 0}


def _auto_value(name: str, coltype: str, n: int) -> object:
    """按列类型给出合法的占位值（NOT NULL 且无 DB 默认的列）。"""
    t = coltype.upper()
    if "DATE" in t or "TIME" in t:  # DATETIME / DATE / TIME
        return datetime.now(timezone.utc).isoformat()
    if "BOOL" in t:
        return 0
    if "INT" in t:
        return n
    if any(k in t for k in ("REAL", "FLOA", "DOUB", "NUMERIC", "DECIMAL")):
        return float(n)
    return f"{name[:8]}-{n}"


def mock_insert(con: sqlite3.Connection, table: str, /, **cols) -> int:
    """依据真实表结构 mock 插入一行，返回 rowid。

    未显式提供的列：若 NOT NULL 且无默认值且非自增主键，则按类型自动填充。
    若表存在 ``UNIQUE`` 约束且自动值冲突，调用方应显式传入关键列。
    """
    meta = schema_columns(con, table)
    values: dict[str, object] = {}
    for col in meta:
        name = col["name"]
        if name in cols:
            values[name] = cols[name]
            continue
        if col["pk"] and col["type"].startswith("INT"):
            continue  # 自增主键
        if col["default"] is not None or not col["notnull"]:
            continue  # 交给数据库默认/NULL
        _mock_counter["n"] += 1
        values[name] = _auto_value(name, col["type"], _mock_counter["n"])
    keys = list(values)
    ph = ", ".join("?" for _ in keys)
    sql = f"INSERT INTO {table} ({', '.join(keys)}) VALUES ({ph})"
    cur = con.execute(sql, [values[k] for k in keys])
    return int(cur.lastrowid)


# ============================================================
# 夹具：快照 / 还原
# ============================================================
def dump_db(path: Path | str = DEMO_DB, *, readonly: bool | None = None) -> dict:
    """把整库导出为可 JSON 序列化的快照（含测试噪声，便于 sanitize 前先看清）。

    演示库默认以只读方式打开，绝不改动原库。
    """
    if readonly is None:
        readonly = Path(path).resolve() == DEMO_DB.resolve()
    con = connect(path, readonly=readonly)
    try:
        tables = [t for t in table_names(con) if t in BUSINESS_TABLES]
        ordered = [t for t in BUSINESS_TABLES if t in tables]
        # 含非业务表也一并保留结构示例
        for t in tables:
            if t not in ordered:
                ordered.append(t)
        data: dict[str, list[dict]] = {}
        for t in ordered:
            rows = con.execute(f"SELECT * FROM {t}").fetchall()
            data[t] = [dict(r) for r in rows]
        return data
    finally:
        con.close()


def save_fixture(fixture: dict, path: Path = CANONICAL_FIXTURE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(fixture, fh, ensure_ascii=False, indent=1, sort_keys=True)


def load_fixture(path: Path = CANONICAL_FIXTURE) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _create_schema(dest: Path) -> None:
    """用 ORM 元数据在目标库建表（与应用启动时完全一致）。"""
    # 让模块级 engine 也绑定到目标库，避免误连演示库
    os.environ["DATABASE_URL"] = f"sqlite+pysqlite:///{Path(dest).resolve()}"
    from app.db import models  # noqa: F401  注册模型
    from app.db.session import Base
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite+pysqlite:///{Path(dest).resolve()}")
    Base.metadata.create_all(bind=engine)
    engine.dispose()


def build_db(dest: Path, fixture: dict | None = None, *, sanitize_first: bool = True) -> Path:
    """在 ``dest`` 生成工作库：先建表，再按夹具写入数据。

    ``fixture=None`` 时从演示库现取快照。``sanitize_first`` 会先清洗噪声。
    """
    dest = Path(dest)
    if dest.exists():
        dest.unlink()
    _create_schema(dest)

    if fixture is None:
        con_src = connect(DEMO_DB, readonly=True)
        try:
            fixture = _dump_live(con_src)
        finally:
            con_src.close()

    con = sqlite3.connect(str(dest))
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys=OFF")
        for table in BUSINESS_TABLES:
            rows = fixture.get(table) or []
            if not rows:
                continue
            exists = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not exists:
                continue
            cols = [c["name"] for c in schema_columns(con, table)]
            for row in rows:
                use = {k: v for k, v in row.items() if k in cols}
                ph = ", ".join("?" for _ in use)
                con.execute(
                    f"INSERT INTO {table} ({', '.join(use)}) VALUES ({ph})",
                    list(use.values()),
                )
        con.commit()
        if sanitize_first:
            sanitize(con)
        con.commit()
    finally:
        con.close()
    return dest


def _dump_live(con: sqlite3.Connection) -> dict:
    data: dict[str, list[dict]] = {}
    for t in BUSINESS_TABLES:
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)
        ).fetchone()
        if not exists:
            continue
        data[t] = [dict(r) for r in con.execute(f"SELECT * FROM {t}").fetchall()]
    return data


def sanitize(con: sqlite3.Connection, *, reset_gates: bool = True) -> None:
    """清除测试噪声并把门评审复位到可全流程回归的状态。

    * 物理删除软删除行（恢复「活跃计数」= Excel 口径）。
    * 清空运行痕迹：refresh_tokens / invitations / audit_logs / task_history。
    * 复位业务状态：任务与投产任务回到「红」；GR3 回到「进行中、待决策」。
    """
    for table in ("tasks", "launch_tasks", "deliverables", "meetings"):
        if _has_table(con, table) and _has_column(con, table, "is_deleted"):
            con.execute(f"DELETE FROM {table} WHERE is_deleted=1")

    for table in ("refresh_tokens", "invitations", "audit_logs", "task_history"):
        if _has_table(con, table):
            con.execute(f"DELETE FROM {table}")

    # 子表孤儿清理：上一步物理删除软删除任务后，其 task_schedules / evidences 行会
    # 变成孤儿。SQLite 无 AUTOINCREMENT 时会复用 rowid（max(id)+1），新建任务很可能
    # 拿到与被删任务相同的 id，从而撞上 task_schedules.task_id 的 UNIQUE 约束，
    # 表现为「创建任务返回 500 / INTERNAL_ERROR」。
    if _has_table(con, "tasks"):
        for child in ("task_schedules", "evidences", "task_history"):
            if _has_column(con, child, "task_id"):
                con.execute(
                    f"DELETE FROM {child} WHERE task_id NOT IN (SELECT id FROM tasks)"
                )

    # 任务/投产：回归红色基线（保证红->黄->绿 流程可测）
    if _has_table(con, "tasks"):
        con.execute(
            "UPDATE tasks SET evidence_uploaded=0, approved=0, deviation=0, status='红'"
        )
    if _has_table(con, "launch_tasks"):
        con.execute("UPDATE launch_tasks SET deviation=0, status='红'")

    if reset_gates and _has_table(con, "gate_reviews"):
        # GR2A/GR2B 保持「已关闭」（历史既定），GR4 保持「待启动」，GR3 复位为进行中
        con.execute(
            "UPDATE gate_reviews SET status='待启动', outcome=NULL, outcome_summary='' "
            "WHERE code='GR4'"
        )
        con.execute(
            "UPDATE gate_reviews SET status='进行中', outcome=NULL, outcome_summary='' "
            "WHERE code='GR3'"
        )
        gr3 = con.execute(
            "SELECT id FROM gate_reviews WHERE code='GR3'"
        ).fetchone()
        if gr3:
            gid = gr3[0]
            con.execute(
                "UPDATE gate_decisions SET decision='待决策', comments='', submitted_at=NULL "
                "WHERE gate_id=?",
                (gid,),
            )
            # 至少保留 1 个未闭环阻塞项，用于验证「阻塞未清不可 Go」
            con.execute(
                "UPDATE gate_actions SET status='未闭环' WHERE gate_id=?", (gid,)
            )
            blockers = con.execute(
                "SELECT COUNT(*) FROM gate_actions WHERE gate_id=? AND is_blocker=1",
                (gid,),
            ).fetchone()[0]
            if blockers == 0:
                con.execute(
                    "UPDATE gate_actions SET is_blocker=1 WHERE gate_id=? AND id="
                    "(SELECT MIN(id) FROM gate_actions WHERE gate_id=?)",
                    (gid, gid),
                )


def _has_table(con: sqlite3.Connection, table: str) -> bool:
    return bool(
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def _has_column(con: sqlite3.Connection, table: str, column: str) -> bool:
    if not _has_table(con, table):
        return False
    return any(c["name"] == column for c in schema_columns(con, table))


# ============================================================
# 测试服务器
# ============================================================
class TestServer:
    """用临时库拉起 uvicorn 子进程，退出时清理。

    用法::

        with TestServer() as srv:
            st, body = http(srv.base, "GET", "/health")
    """

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        fixture: dict | None = None,
        host: str = "127.0.0.1",
        port: int | None = None,
        workdir: Path | None = None,
    ) -> None:
        self.host = host
        self.port = port or free_port()
        self.base = f"http://{host}:{self.port}"
        self._tmpdir = Path(tempfile.mkdtemp(prefix="pms-test-"))
        if db_path is None:
            db_path = self._tmpdir / "work.db"
            build_db(db_path, fixture)
        self.db_path = Path(db_path)
        self._proc: subprocess.Popen | None = None
        self._workdir = workdir or BACKEND_DIR
        self._log = open(self._tmpdir / "server.log", "w", encoding="utf-8")

    def start(self, timeout: float = 30.0) -> "TestServer":
        env = dict(os.environ)
        env["DATABASE_URL"] = f"sqlite+pysqlite:///{self.db_path}"
        env["HOST"] = self.host
        env["PORT"] = str(self.port)
        env["PYTHONUNBUFFERED"] = "1"
        # 让临时服务自报 APP_ENV=test：这是要写库的测试脚本「可否下手」的判据
        # （见 guard_write_target），也保证不会走生产分支的配置校验。
        env["APP_ENV"] = "test"
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--host", self.host, "--port", str(self.port), "--log-level", "warning"],
            cwd=str(self._workdir),
            env=env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(
                    f"服务进程意外退出（code={self._proc.returncode}）：\n{self._read_log()}"
                )
            try:
                st, _ = http(self.base, "GET", "/health", timeout=2)
                if st == 200:
                    return self
            except Exception:
                time.sleep(0.25)
        raise TimeoutError(f"服务在 {timeout}s 内未就绪：\n{self._read_log()}")

    def _read_log(self) -> str:
        try:
            self._log.flush()
            return (self._tmpdir / "server.log").read_text(encoding="utf-8")[-4000:]
        except Exception:
            return ""

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        try:
            self._log.close()
        except Exception:
            pass

    def cleanup(self) -> None:
        self.stop()
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def __enter__(self) -> "TestServer":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.cleanup()


# ============================================================
# HTTP 客户端
# ============================================================
def http(
    base: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    timeout: int = 20,
    headers: dict | None = None,
):
    url = f"{base}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, (json.loads(raw) if raw else None)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def login(base: str, username: str, password: str) -> str:
    st, body = http(base, "POST", "/api/v1/auth/login",
                    body={"username": username, "password": password})
    if st != 200 or "access_token" not in body:
        raise RuntimeError(f"登录失败 {username}: {st} {body}")
    return body["access_token"]


# ============================================================
# 写保护：禁止把「有写操作」的测试指向演示库
# ============================================================
WRITE_GUARD_HINT = (
    "该套件会写库（改任务状态 / 投票归档门评审 / 确认告警 …）。\n"
    "  历史上曾发生：`python smoke_test.py`（不带 --auto）直连 8710 演示库，\n"
    "  把 GR3 投成 6 票 Go 并归档，留下 outcome_summary='端到端冒烟测试：GR3 归档'。\n"
    "选一个：\n"
    "  1) 推荐：用 --auto 自动起「临时库 + 临时服务」（演示库只读）；\n"
    "  2) 确实要打真实服务：显式加 --allow-write（或环境变量 SMOKE_ALLOW_WRITE=1）。"
)


def service_env(base: str, *, timeout: int = 5) -> str | None:
    """读取被测服务的 ``APP_ENV``（``/health`` 暴露）；不可达时返回 None。"""
    try:
        st, body = http(base, "GET", "/health", timeout=timeout)
    except Exception:  # noqa: BLE001 —— 网络异常一律视为「无法确认」
        return None
    if st == 200 and isinstance(body, dict):
        return body.get("env")
    return None


def guard_write_target(
    base: str, *, allow_write: bool, script: str, dry_run_label: str | None = None
) -> bool:
    """拦截「写操作测试直连非测试服务」的情形。

    判据是服务自报的 ``APP_ENV``：``TestServer`` 起的临时服务固定为 ``test``，
    演示库服务为 ``development``。用环境标识而不是端口号，是为了避免「演示库换个
    端口跑」就绕过保护。

    返回 True 表示可以继续；False 表示调用方应直接退出（返回码 2）。
    """
    if allow_write:
        print(f"[写保护] 已通过 {dry_run_label or '--allow-write'} 显式放行，"
              f"目标 {base} 允许写入。")
        return True

    env = service_env(base)
    if env == "test":
        return True

    label = "不可达（无法确认是否演示库）" if env is None else f"APP_ENV={env!r}"
    print(f"[写保护] 拒绝执行：{script} 目标 {base} 不是临时测试服务（{label}）。",
          file=sys.stderr)
    print("  " + WRITE_GUARD_HINT.replace("\n", "\n  "), file=sys.stderr)
    return False


def http_upload(
    base: str, path: str, *, token: str, filename: str,
    content: bytes, field: str = "file", timeout: int = 30,
):
    """multipart/form-data 上传（标准库手写编码，避免额外依赖）。"""
    boundary = "----pmsboundary" + uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    data = head + content + tail
    req = urllib.request.Request(f"{base}{path}", data=data, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, (json.loads(raw) if raw else None)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def q(value: str) -> str:
    return urllib.parse.quote(value)


# ============================================================
# mock 库（边界测试用，不依赖演示库）
# ============================================================
def new_mock_db(path: Path) -> Path:
    """创建一个「仅有表结构、无业务数据」的空库。"""
    path = Path(path)
    if path.exists():
        path.unlink()
    _create_schema(path)
    return path


def sales_demo_accounts() -> dict[str, str]:
    return {
        "PM": "fan.shuling",
        "PSL": "zhang.hao",
        "PDL": "li.wenbo",
        "PML": "wang.jianguo",
        "PPL": "chen.xiaofeng",
        "PQL": "zhao.yaqin",
        "PMC": "feng.dezhu",
        "ADMIN": "admin",
    }

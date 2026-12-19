"""回归：``tools/migrate_to_gaussdb.py`` 的离线中转（``--dump-dir`` / ``--load-dir``）。

## 为什么要有这组用例

开发机能连 MySQL（127.0.0.1:3306），**连不上** GaussDB（10.120.35.2:8000），
所以"直连搬数据"这条路在本地根本跑不了。离线中转把流程拆成两段：

    MySQL 侧  --dump-dir  →  一个纯文件目录（manifest.json + *.jsonl.gz）
    GaussDB 侧 --load-dir →  只读那个目录

导出这一段可以在本机真实跑（有 MySQL），**导入这一段只能靠假连接验证**。这组
用例就是补上"导入"这一半的确定性证据，全部不连库：

* 值编解码（``Decimal`` 精度、``timedelta`` 的 MySQL ``TIME`` 格式、``bytes``、
  ``None``）—— 编错了数据会静默变形，这是最难事后发现的一类 bug；
* 导入时的建表 / 写行 / 自增重置语句序列；
* 清单与数据文件不一致（列数不对、格式版本不对）必须**报错**而不是写脏数据；
* 两种模式不能混用、``--dry-run`` 不能索要口令。

## 人工真实验证（有 GaussDB 时）

::

    python tools/migrate_to_gaussdb.py --dump-dir /tmp/d
    python tools/migrate_to_gaussdb.py --load-dir /tmp/d --dry-run
    python tools/migrate_to_gaussdb.py --load-dir /tmp/d
"""
from __future__ import annotations

import gzip
import importlib.util
import json
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TOOL = ROOT / "tools" / "migrate_to_gaussdb.py"


def _module():
    """以模块方式加载工具（``tools/`` 不是包，不能直接 import）。"""
    name = "_test_migrate_to_gaussdb"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


mig = _module()


# ═══════════════════════════════════════════════════════════════════════════
# 1. 值编解码
# ═══════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize(
    "value",
    [
        None,
        0,
        -7,
        3.5,
        True,
        Decimal("0.00"),
        Decimal("CHANGE_ME7890.CHANGE_ME789"),  # 超过 float 精度，必须原样保留
        datetime(2026, 12, 9, 8, 5, 3, 123000),
        date(2026, 12, 9),
        time(23, 59, 59),
        "中文 文本 '' 引号",
        b"\x00\x01\xff",
    ],
)
def test_encode_decode_roundtrip(value):
    """编码 → JSON → 解码必须与原值等价（这是"数据不变形"的底线）。"""
    encoded = mig._encode_value(value)
    revived = mig._decode_value(json.loads(json.dumps(encoded)))
    if isinstance(value, Decimal):
        # Decimal 走字符串中转，回来是 str —— 精度一致即可（数据库按 numeric 收）
        assert Decimal(revived) == value
    elif isinstance(value, (bytes, bytearray)):
        assert revived == bytes(value)
    elif isinstance(value, datetime):
        assert revived == value.isoformat(sep=" ")
    elif isinstance(value, (date, time)):
        assert revived == value.isoformat()
    else:
        assert revived == value


def test_decimal_is_json_safe_and_lossless():
    """``Decimal`` 直接塞进 json 会抛 TypeError；转 float 会丢精度。"""
    v = Decimal("0.48000000000000001")
    encoded = mig._encode_value(v)
    assert isinstance(encoded, str)
    assert Decimal(json.loads(json.dumps(encoded))) == v


@pytest.mark.parametrize(
    "delta,expect",
    [
        (timedelta(hours=2, minutes=3, seconds=4), "02:03:04"),
        (timedelta(hours=25), "25:00:00"),
        (timedelta(seconds=-90), "-00:01:30"),
    ],
)
def test_timedelta_uses_mysql_time_format(delta, expect):
    """pymysql 把 MySQL ``TIME`` 读成 ``timedelta``，``str()`` 出来是
    ``1 day, 2:03:04`` —— PG/M 兼容库不认，必须自己拼 ``HH:MM:SS``。"""
    assert mig._encode_value(delta) == expect


def test_bytes_uses_marker_not_raw_text():
    encoded = mig._encode_value(b"\x00\xff")
    assert isinstance(encoded, dict) and "$b64" in encoded
    assert mig._decode_value(encoded) == b"\x00\xff"


# ═══════════════════════════════════════════════════════════════════════════
# 2. 导入（假连接）
# ═══════════════════════════════════════════════════════════════════════════
class FakeCursor:
    """按 SQL 内容返回预设行；记录全部执行过的语句。"""

    def __init__(self, log: list):
        self.log = log
        self._sql = ""

    def execute(self, sql, params=None):
        self._sql = sql
        self.log.append(("execute", sql, params))
        return 0

    def executemany(self, sql, seq):
        self.log.append(("executemany", sql, list(seq)))
        return len(seq)

    def fetchone(self):
        s = self._sql.lower()
        if "datcompatibility" in s:
            return {"c": "M"}          # 目标库已存在且是 M 兼容
        if "max(" in s:
            return {"m": 5}            # 目标表最大主键 → 自增应重置为 6
        if "information_schema.tables" in s:
            return {"n": 0}            # 目标表不存在 → 需要建表
        return None

    def fetchall(self):
        return []


class FakeConn:
    def __init__(self):
        self.log: list = []

    def cursor(self):
        return FakeCursor(self.log)

    def close(self):
        pass


def _write_dump(tmp_path: Path, *, columns=None, rows=None, pk=None,
                fmt: int = mig.DUMP_FORMAT) -> Path:
    """造一个最小产物目录（真实 jsonl.gz，不造假文件）。"""
    columns = columns or ["id", "snapshot_date", "total_score", "note"]
    rows = rows if rows is not None else [
        [1, "2026-01-01", "0.50", None],
        [2, "2026-01-02", "1.25", "ok"],
    ]
    d = tmp_path / "dump"
    (d / "jac_paint_agent").mkdir(parents=True)
    with gzip.open(d / "jac_paint_agent" / "t_demo.jsonl.gz", "wt",
                   encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    manifest = {
        "format": fmt,
        "created_at": "2026-12-09T00:00:00",
        "source": {"host": "127.0.0.1", "port": 3306,
                   "databases": {"archive": "jac_paint_agent"}},
        "target": {"db": "jac_paint", "admin_db": "postgres"},
        "tables": [{
            "schema": "jac_paint_agent",
            "table": "t_demo",
            "source_db": "jac_paint_agent",
            "columns": columns,
            "types": ["bigint", "date", "decimal(6,2)", "varchar(32)"],
            "pk": pk if pk is not None else ["id"],
            "rows": len(rows),
            "file": "jac_paint_agent/t_demo.jsonl.gz",
            "bytes": (d / "jac_paint_agent" / "t_demo.jsonl.gz").stat().st_size,
            "ddl": [
                "CREATE TABLE `jac_paint_agent`.`t_demo` (`id` bigint "
                "NOT NULL AUTO_INCREMENT, PRIMARY KEY (`id`))",
                "CREATE INDEX `t_demo_idx_x` ON `jac_paint_agent`.`t_demo` (`id`)",
            ],
        }],
    }
    (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False),
                                     encoding="utf-8")
    return d


def test_load_creates_table_writes_rows_and_resets_autoinc(tmp_path, monkeypatch):
    dump_dir = _write_dump(tmp_path)
    conn = FakeConn()
    monkeypatch.setattr(mig, "connect_target", lambda *a, **k: conn)

    args = mig.parse_args(["--load-dir", str(dump_dir)])
    rc = mig.cmd_load(args)

    assert rc == 0
    sqls = [entry[1] for entry in conn.log]
    assert any(s.startswith("CREATE TABLE `jac_paint_agent`.`t_demo`") for s in sqls)
    # M 兼容库的自增计数器由序列模拟，探测不到序列时必须回退到
    # ALTER TABLE … AUTO_INCREMENT = n（ALTER COLUMN … RESTART WITH 是 identity
    # 列语法，实测 42601，不能再用）。
    assert any("ALTER TABLE `jac_paint_agent`.`t_demo` AUTO_INCREMENT = 6" in s
               for s in sqls), "拷完数据必须推进自增计数器"
    bad = [s for s in sqls if "ALTER COLUMN `id` RESTART WITH" in s]
    assert not bad, f"非 identity 列不能用 ALTER COLUMN … RESTART WITH（42601）: {bad}"
    inserts = [e for e in conn.log if e[0] == "executemany"]
    assert len(inserts) == 1
    sql, payload = inserts[0][1], inserts[0][2]
    assert "INSERT INTO `jac_paint_agent`.`t_demo`" in sql
    # 值按清单列序、NULL 原样
    assert payload[0] == (1, "2026-01-01", "0.50", None)
    assert payload[1] == (2, "2026-01-02", "1.25", "ok")


def test_load_skips_existing_table_unless_force(tmp_path, monkeypatch):
    dump_dir = _write_dump(tmp_path)
    conn = FakeConn()
    monkeypatch.setattr(mig, "connect_target", lambda *a, **k: conn)
    # 表已存在 → 不应再执行建表/建索引
    monkeypatch.setattr(mig, "target_table_exists", lambda *a, **k: True)

    assert mig.cmd_load(mig.parse_args(["--load-dir", str(dump_dir)])) == 0
    sqls = [e[1] for e in conn.log]
    assert not any(s.startswith("CREATE TABLE") for s in sqls)
    assert any(s.startswith("INSERT INTO") for s in sqls)


def test_load_rejects_row_width_mismatch(tmp_path, monkeypatch):
    """数据文件列数与清单不符时**必须报错**，不能按表短列插入静默丢字段。"""
    dump_dir = _write_dump(tmp_path, rows=[[1, "2026-01-01"]])
    conn = FakeConn()
    monkeypatch.setattr(mig, "connect_target", lambda *a, **k: conn)

    args = mig.parse_args(["--load-dir", str(dump_dir)])
    with pytest.raises(RuntimeError, match="列数"):
        mig.cmd_load(args)


def test_load_rejects_format_mismatch(tmp_path):
    dump_dir = _write_dump(tmp_path, fmt=mig.DUMP_FORMAT + 99)
    with pytest.raises(SystemExit, match="格式版本"):
        mig.load_manifest(dump_dir, mig.parse_args([]))


def test_load_rejects_missing_manifest(tmp_path):
    with pytest.raises(SystemExit, match="不存在"):
        mig.load_manifest(tmp_path, mig.parse_args([]))


def test_load_verifies_sha256sums(tmp_path):
    """校验和必须能拦住“搬输了半截”的文件（静默截断是最费时的故障）。"""
    dump_dir = _write_dump(tmp_path)
    manifest = json.loads((dump_dir / "manifest.json").read_text(encoding="utf-8"))
    mig.write_checksums(dump_dir, manifest)
    # 原始产物应该通过
    assert mig.verify_checksums(dump_dir) == 0
    # 把数据文件改一个字节（模拟截断/损坏）
    f = dump_dir / "jac_paint_agent" / "t_demo.jsonl.gz"
    f.write_bytes(f.read_bytes()[:-4])
    with pytest.raises(SystemExit, match="损坏或不完整"):
        mig.verify_checksums(dump_dir)


def test_load_checksums_missing_file_fails(tmp_path):
    dump_dir = _write_dump(tmp_path)
    manifest = json.loads((dump_dir / "manifest.json").read_text(encoding="utf-8"))
    mig.write_checksums(dump_dir, manifest)
    (dump_dir / "jac_paint_agent" / "t_demo.jsonl.gz").unlink()
    with pytest.raises(SystemExit, match="损坏或不完整"):
        mig.verify_checksums(dump_dir)


# ═══════════════════════════════════════════════════════════════════════════
# 3. 命令行边界（子进程，确保零交互）
# ═══════════════════════════════════════════════════════════════════════════
def _run(*argv, timeout: int = 120):
    return subprocess.run(
        [sys.executable, str(TOOL), *argv],
        cwd=str(ROOT), capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=timeout,
    )


def test_load_dry_run_needs_no_credential(tmp_path):
    """``--dry-run`` 不连库，绝不能弹口令（否则无网机器上直接卡死）。"""
    dump_dir = _write_dump(tmp_path)
    proc = _run("--load-dir", str(dump_dir), "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert "未连接数据库" in proc.stdout
    assert "口令" not in (proc.stdout + proc.stderr)


def test_dump_and_load_are_mutually_exclusive(tmp_path):
    dump_dir = _write_dump(tmp_path)
    proc = _run("--dump-dir", str(tmp_path / "o"), "--load-dir", str(dump_dir))
    assert proc.returncode == 2
    assert "只能二选一" in proc.stdout


def test_offline_mode_cannot_mix_with_direct_mode(tmp_path):
    proc = _run("--dump-dir", str(tmp_path / "o"), "--data")
    assert proc.returncode == 2
    assert "不能和" in proc.stdout


# ═══════════════════════════════════════════════════════════════════════════
# 自增重置：M 兼容库是「序列模拟 AUTO_INCREMENT」，不是 identity 列
# ═══════════════════════════════════════════════════════════════════════════
class _SeqCursor:
    """只对序列探针响应；其余语句按 ``fail`` 关键字抛错。"""

    def __init__(self, seq=None, fail=()):
        self.seq = seq
        self.fail = tuple(fail)
        self.log: list[tuple[str, object]] = []

    def execute(self, sql, params=None):
        self.log.append((sql, params))
        for pattern in self.fail:
            if pattern.lower() in sql.lower():
                raise RuntimeError(f"mock failure: {pattern}")
        return 0

    def fetchone(self):
        sql = self.log[-1][0].lower()
        if self.seq and "pg_get_serial_sequence" in sql:
            return {"seq": self.seq}
        return None


def test_reset_autoinc_prefers_alter_table_auto_increment():
    """现场实测：序列两条语句都 0A000，首选必须是 ``ALTER TABLE … AUTO_INCREMENT = n``。"""
    cur = _SeqCursor(seq="jac_paint_agent.t_demo_id_seq")
    ok, detail = mig.reset_autoinc_column(cur, "jac_paint_agent", "t_demo", "id", 6)
    assert ok, detail
    sqls = [s for s, _ in cur.log]
    autoinc = [i for i, s in enumerate(sqls) if "AUTO_INCREMENT = 6" in s]
    seqs = [i for i, s in enumerate(sqls)
            if "ALTER SEQUENCE" in s or "setval" in s]
    assert autoinc, f"没有尝试 AUTO_INCREMENT：{sqls}"
    assert not seqs, f"表选项成功后不应再发序列语句：{sqls}"
    assert detail.startswith("ALTER TABLE … AUTO_INCREMENT ="), detail


def test_reset_autoinc_falls_back_to_sequence_with_schema():
    """若表选项被拒，序列兜底仍要能补全 schema（连接上没有 search_path）。"""
    cur = _SeqCursor(seq="jac_paint_agent.t_demo_id_seq", fail=("AUTO_INCREMENT",))
    ok, detail = mig.reset_autoinc_column(cur, "jac_paint_agent", "t_demo", "id", 6)
    assert ok, detail
    sqls = [s for s, _ in cur.log]
    assert any("ALTER SEQUENCE `jac_paint_agent`.`t_demo_id_seq` RESTART WITH 6" in s
               for s in sqls), sqls
    assert not any("ALTER COLUMN" in s for s in sqls)


def test_reset_autoinc_never_uses_alter_column_first():
    """探测不到序列时也只能试 AUTO_INCREMENT，不能先发 42601 的 identity 语法。"""
    cur = _SeqCursor()
    ok, detail = mig.reset_autoinc_column(cur, "s", "t", "id", 9)
    assert ok, detail
    sqls = [s for s, _ in cur.log]
    assert any("AUTO_INCREMENT = 9" in s for s in sqls), sqls
    order = [i for i, s in enumerate(sqls) if "ALTER COLUMN" in s]
    autoinc = [i for i, s in enumerate(sqls) if "AUTO_INCREMENT = 9" in s]
    assert not order or autoinc[0] < order[0]


def test_reset_autoinc_reports_all_strategies_when_everything_fails():
    cur = _SeqCursor(seq="s.t_id_seq",
                     fail=("ALTER SEQUENCE", "setval", "AUTO_INCREMENT", "ALTER COLUMN"))
    ok, detail = mig.reset_autoinc_column(cur, "s", "t", "id", 3)
    assert not ok
    for label in ("ALTER SEQUENCE", "setval", "AUTO_INCREMENT", "ALTER COLUMN"):
        assert label in detail, detail

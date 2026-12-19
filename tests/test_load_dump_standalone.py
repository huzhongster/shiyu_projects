"""回归：``tools/load_dump_to_gaussdb.py``（独立导入脚本，配置写死）。

开发机能连 MySQL、连不上生产 GaussDB，所以这里只验证**不连库**的那部分：

* ``--dry-run`` 能识别目录与 ``tar.gz`` 两种形态（临时解压目录事后要删掉）；
* 清单/格式/校验和不对时必须**报错退出**，不能半途开始写数据；
* CLI 互斥参数与非法输入有明确错误。

真实导入的人工步骤：见脚本 docstring。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "load_dump_to_gaussdb.py"


def _run(*argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *argv],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        cwd=str(ROOT),
        timeout=120,
    )


def _write_dump(base: Path, *, fmt: int = 1, corrupt: bool = False) -> Path:
    """造一个最小产物：一张表、两行、带 SHA256SUMS。"""
    dump = base / "jac_dump_test"
    schema_dir = dump / "jac_paint_mes"
    schema_dir.mkdir(parents=True)
    rel = "jac_paint_mes/mes_demo.jsonl.gz"
    with gzip.open(dump / rel, "wt", encoding="utf-8") as fh:
        fh.write('["A1",1.5,null]\n')
        fh.write('["A2",2.5,null]\n')
    ddl = [
        "CREATE TABLE `jac_paint_mes`.`mes_demo` ("
        "\n `id` varchar(16) NOT NULL ,"
        "\n `v` DECIMAL(10,2) DEFAULT NULL ,"
        "\n `note` varchar(32) DEFAULT NULL ,"
        "\n PRIMARY KEY (`id`)\n)",
        "CREATE INDEX `mes_demo_idx_v` ON `jac_paint_mes`.`mes_demo` (`v`)",
    ]
    manifest = {
        "format": fmt,
        "created_at": "2026-12-09T00:00:00",
        "source": {"databases": {"mes": "jac_paint_mes"}, "host": "127.0.0.1",
                   "port": 3306},
        "target": {"db": "jac_paint", "admin_db": "postgres"},
        "tables": [{
            "schema": "jac_paint_mes", "table": "mes_demo",
            "source_db": "jac_paint_mes", "columns": ["id", "v", "note"],
            "types": ["varchar(16)", "decimal(10,2)", "varchar(32)"],
            "pk": [], "rows": 2, "file": rel,
            "bytes": (dump / rel).stat().st_size, "ddl": ddl,
        }],
    }
    (dump / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    sums = []
    for name in ["manifest.json", rel]:
        digest = hashlib.sha256((dump / name).read_bytes()).hexdigest()
        sums.append(f"{digest}  {name}")
    (dump / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")

    if corrupt:
        (dump / rel).write_bytes(b"not a gzip")
    return dump


def test_dry_run_on_directory(tmp_path: Path) -> None:
    dump = _write_dump(tmp_path)
    r = _run("--dump-dir", str(dump), "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "1 张表" in r.stdout and "2 行" in r.stdout
    assert "未连接数据库" in r.stdout


def _module():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import load_dump_to_gaussdb as mod  # noqa: PLC0415
    finally:
        sys.path.pop(0)
    return mod


def test_dry_run_on_tarball_and_temp_cleaned(tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch,
                                             capsys: pytest.CaptureFixture[str]) -> None:
    dump = _write_dump(tmp_path)
    tarball = tmp_path / "dump.tar.gz"
    with tarfile.open(tarball, "w:gz") as tf:
        tf.add(dump, arcname=dump.name)

    mod = _module()
    work = tmp_path / "unpack"
    work.mkdir()
    real_mkdtemp = mod.tempfile.mkdtemp

    def fake_mkdtemp(*a, **kw):
        return str(work)

    monkeypatch.setattr(mod.tempfile, "mkdtemp", fake_mkdtemp)
    try:
        rc = mod.main(["--dump-dir", str(tarball), "--dry-run"])
    finally:
        monkeypatch.setattr(mod.tempfile, "mkdtemp", real_mkdtemp)

    out = capsys.readouterr().out
    assert rc == 0, out
    assert "完整性校验：2 个文件通过" in out
    # 临时解压目录在 finally 里被 rmtree 掉
    assert not work.exists()


def test_checksum_mismatch_aborts(tmp_path: Path) -> None:
    dump = _write_dump(tmp_path, corrupt=True)
    r = _run("--dump-dir", str(dump), "--dry-run")
    assert r.returncode != 0
    assert "损坏或不完整" in r.stdout + r.stderr


def test_unsupported_format_aborts(tmp_path: Path) -> None:
    dump = _write_dump(tmp_path, fmt=99)
    r = _run("--dump-dir", str(dump), "--dry-run")
    assert r.returncode != 0
    assert "不一致" in r.stdout + r.stderr


def test_missing_manifest_aborts(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    r = _run("--dump-dir", str(empty), "--dry-run")
    assert r.returncode != 0
    assert "manifest.json" in r.stdout + r.stderr


def test_missing_dump_dir_aborts(tmp_path: Path) -> None:
    r = _run("--dump-dir", str(tmp_path / "nope"), "--dry-run")
    assert r.returncode != 0
    assert "产物不存在" in r.stdout + r.stderr


def test_truncate_and_force_are_mutually_exclusive(tmp_path: Path) -> None:
    dump = _write_dump(tmp_path)
    r = _run("--dump-dir", str(dump), "--truncate", "--force", "--dry-run")
    assert r.returncode == 2
    assert "只能二选一" in r.stderr


def test_batch_must_be_positive(tmp_path: Path) -> None:
    r = _run("--batch", "0", "--dry-run")
    assert r.returncode == 2
    assert "--batch" in r.stderr


@pytest.mark.parametrize("name", ["bad-name", "", "1;DROP"])
def test_safe_ident_rejects(name: str) -> None:
    """库/schema 名会拼进 DDL，非法字符必须挡在建库之前。"""
    with pytest.raises(SystemExit):
        _module()._safe_ident(name)


def test_split_ddl_puts_indexes_last(tmp_path: Path) -> None:
    """索引必须与建表分开：先灌数据、后建索引，否则 60 万行边插边维护索引很慢。"""
    dump = _write_dump(tmp_path)
    manifest = json.loads((dump / "manifest.json").read_text(encoding="utf-8"))
    head, indexes = _module()._split_ddl(manifest["tables"][0]["ddl"])
    assert any(s.startswith("CREATE TABLE") for s in head)
    assert len(indexes) == 1 and indexes[0].startswith("CREATE INDEX")
    assert not any(s.startswith("CREATE INDEX") for s in head)


def test_split_ddl_recognizes_unique_index() -> None:
    """唯一索引同样必须放到数据写完之后建，不能混在 head 里。"""
    head, indexes = _module()._split_ddl([
        "CREATE TABLE `t` (`id` BIGINT)",
        "CREATE UNIQUE INDEX `t_uk` ON `s`.`t` (`id`)",
        "COMMENT ON TABLE `s`.`t` IS 't'",
        "CREATE INDEX `t_idx` ON `s`.`t` (`id`)",
    ])
    assert head == [
        "CREATE TABLE `t` (`id` BIGINT)",
        "COMMENT ON TABLE `s`.`t` IS 't'",
    ]
    assert indexes == [
        "CREATE UNIQUE INDEX `t_uk` ON `s`.`t` (`id`)",
        "CREATE INDEX `t_idx` ON `s`.`t` (`id`)",
    ]


def test_iter_rows_roundtrip_and_width_check(tmp_path: Path) -> None:
    mod = _module()
    dump = _write_dump(tmp_path)
    rows = list(mod.iter_rows(dump / "jac_paint_mes/mes_demo.jsonl.gz", 3))
    assert rows == [("A1", 1.5, None), ("A2", 2.5, None)]

    with pytest.raises(RuntimeError, match="列数"):
        list(mod.iter_rows(dump / "jac_paint_mes/mes_demo.jsonl.gz", 2))


# ── 自增重置：真机踩过的坑（ALTER COLUMN ... RESTART WITH 在 M 兼容库 42601）──
class _FakePgError(Exception):
    def __init__(self, msg: str, code: str = "42601") -> None:
        super().__init__(msg)
        self.pgcode = code


class _FakeCursor:
    """只实现 reset_autoinc / find_auto_sequence 用到的那几条语句。"""

    def __init__(self, *, seq: str | None = None, max_value: int = 4,
                 fail: tuple[str, ...] = ()) -> None:
        self.seq = seq
        self.max_value = max_value
        self.fail = fail
        self.log: list[str] = []
        self._last = ""

    def execute(self, sql: str, params=None) -> None:  # noqa: ANN001
        self._last = sql
        self.log.append(sql)
        for pat in self.fail:
            if pat in sql:
                raise _FakePgError(f'syntax error at or near "{pat}"')

    def fetchone(self):
        sql = self._last
        if "pg_get_serial_sequence" in sql:
            return (self.seq,)
        if "COALESCE(MAX" in sql:
            return (self.max_value,)
        if "column_default" in sql:
            return (None,)
        return None


def test_reset_autoinc_falls_back_to_sequence() -> None:
    """现场实测表选项 AUTO_INCREMENT 才是首选；被拒后才轮到 ALTER SEQUENCE。"""
    cur = _FakeCursor(seq="jac_paint_agent.jac_demo_id_seq",
                      fail=("AUTO_INCREMENT",))
    ok, detail = _module().reset_autoinc(cur, "jac_paint_agent", "jac_demo", "id")
    assert ok, detail
    assert "ALTER SEQUENCE" in detail
    assert any("ALTER SEQUENCE `jac_paint_agent`.`jac_demo_id_seq` RESTART WITH 5" == s
               for s in cur.log)


def test_reset_autoinc_prefers_alter_table_auto_increment() -> None:
    """首选策略：一条表选项语句搞定，不能先发两条注定 0A000 的序列语句。"""
    cur = _FakeCursor(seq="jac_paint_agent.jac_demo_id_seq")
    ok, detail = _module().reset_autoinc(cur, "jac_paint_agent", "jac_demo", "id")
    assert ok, detail
    assert detail.startswith("ALTER TABLE AUTO_INCREMENT"), detail
    autoinc = [i for i, s in enumerate(cur.log) if "AUTO_INCREMENT = 5" in s]
    seqs = [i for i, s in enumerate(cur.log)
            if "ALTER SEQUENCE" in s or "ALTER COLUMN" in s]
    assert autoinc, cur.log
    assert not seqs, f"表选项成功就不该再发注定 0A000 的序列/identity 语句：{cur.log}"


def test_reset_autoinc_prefixes_bare_sequence_name() -> None:
    """column_default 里的序列名可能不带 schema；本脚本不设 search_path，必须补上。"""
    cur = _FakeCursor(seq="jac_demo_id_seq", fail=("AUTO_INCREMENT",))
    ok, detail = _module().reset_autoinc(cur, "jac_paint_agent", "jac_demo", "id")
    assert ok, detail
    assert any("ALTER SEQUENCE `jac_paint_agent`.`jac_demo_id_seq`" in s
               for s in cur.log)


def test_reset_autoinc_skips_when_no_sequence() -> None:
    """只有整型主键、没有 AUTO_INCREMENT 时，什么都不用做，且不能抛异常。"""
    cur = _FakeCursor(seq=None, fail=("AUTO_INCREMENT", "ALTER COLUMN"))
    ok, detail = _module().reset_autoinc(cur, "jac_paint_agent", "jac_demo", "id")
    assert ok is False
    assert "未发现自增序列" in detail


def test_reset_autoinc_reports_all_attempts_when_everything_fails() -> None:
    cur = _FakeCursor(seq="jac.seq",
                      fail=("ALTER SEQUENCE", "setval", "AUTO_INCREMENT", "ALTER COLUMN"))
    ok, detail = _module().reset_autoinc(cur, "jac", "t", "id")
    assert ok is False
    for label in ("ALTER SEQUENCE", "setval", "AUTO_INCREMENT", "ALTER COLUMN"):
        assert label in detail


def test_quote_qualified_uses_backticks() -> None:
    """M 兼容库里双引号是字符串字面量，标识符只能用反引号。"""
    mod = _module()
    assert mod._quote_qualified("jac_paint_agent.seq_1") == "`jac_paint_agent`.`seq_1`"
    assert mod._quote_qualified('"a"."b"') == "`a`.`b`"

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ``--dump-dir`` 产物直接灌进 GaussDB（**独立脚本，不依赖本项目任何模块**）。

与 ``tools/migrate_to_gaussdb.py --load-dir`` 的区别
----------------------------------------------------
* 只有一个职责：**导入**。不碰 MySQL、不做 DDL 翻译（DDL 已在产物里）。
* 配置**写死**在下面的常量里（生产 GaussDB），拷到任何机器上只要装了
  ``psycopg2`` 就能跑，不需要 config/、不需要 core/、不需要 PYTHONPATH。
* 目标库不存在时**自动建一个 M（MySQL）兼容库**；存在则校验必须是 M 模式。

需要的产物
----------
``migrate_to_gaussdb.py --dump-dir`` 生成的目录，或它的 ``tar.gz`` 压缩包::

    jac_dump_20261209/
    ├── manifest.json          # 表/列/DDL/行数都在这里
    ├── SHA256SUMS             # 逐文件校验（缺失则跳过校验）
    ├── jac_paint_mes/*.jsonl.gz
    └── jac_paint_agent/*.jsonl.gz

用法
----
::

    # 0) 先干跑：校验产物完整性、列清单，不连数据库
    python tools/load_dump_to_gaussdb.py --dump-dir ./db_dump/jac_dump_20261209 --dry-run

    # 1) 正式导入（压缩包也行，脚本会自己解到临时目录）
    python tools/load_dump_to_gaussdb.py --dump-dir ./db_dump/jac_dump_20261209.tar.gz

    # 2) 只核对目标库行数（不写数据）
    python tools/load_dump_to_gaussdb.py --dump-dir ./db_dump/jac_dump_20261209 --verify-only

    # 3) 重灌同一批数据：--truncate 先清空（保留表），--force 删表重建
    python tools/load_dump_to_gaussdb.py --dump-dir ./db_dump/jac_dump_20261209 --truncate

设计约束（踩过的坑）
--------------------
1. **建库必须 M 兼容**：反引号、``LIMIT`` 在 M 兼容库才有 MySQL 语义；
   建库语句 ``DBCOMPATIBILITY='M' TEMPLATE=templatem``，模板不可用时降级为不带
   ``TEMPLATE`` 的写法。目标库若已是 PG 兼容模式，**直接报错不写数据**。
2. **索引放到数据写完之后建**：几十万行边插边维护上百个索引非常慢，先建表、
   灌数据、再补索引（普通索引与唯一索引都必须放到这一阶段）。
3. **批次用 ``execute_values``**：psycopg2 的 ``executemany`` 是逐条往返，
   跨网 60 万行会跑到几十分钟；``execute_values`` 一条语句多行 VALUES。
   若目标端拒绝这种写法，加 ``--no-fast`` 退回逐条。
4. **自增要手动重置**：M 兼容库显式插入主键**不推进** AUTO_INCREMENT 计数器，
   灌完必须重置，否则新写入会撞主键。现场实测可用写法只有
   ``ALTER TABLE … AUTO_INCREMENT = max+1``；``ALTER TABLE … ALTER COLUMN id
   RESTART WITH n`` 是 identity 列语法，在 M 兼容库报 42601。
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable, Sequence

# ═══════════════════════════════════════════════════════════════════════════
# 生产 GaussDB 连接配置（写死；要换环境直接改这里）
# ═══════════════════════════════════════════════════════════════════════════
GAUSS_HOST = "10.120.35.2"
GAUSS_PORT = 8000
GAUSS_USER = "root"
GAUSS_PASSWORD = "CHANGE_ME"
GAUSS_DB = "jac_paint_agent"      # 生产唯一库名（MES + 归档同库，两个 schema）
GAUSS_ADMIN_DB = "postgres"       # 建库时先连这个库
CONNECT_TIMEOUT = 15

#: 默认产物目录（相对本脚本所在的仓库根目录）
DEFAULT_DUMP_DIR = Path(__file__).resolve().parents[1] / "db_dump" / "jac_dump_20261209"

MANIFEST_NAME = "manifest.json"
SUMS_NAME = "SHA256SUMS"
#: 与 migrate_to_gaussdb.py 的 DUMP_FORMAT 对齐
SUPPORTED_FORMAT = 1
DEFAULT_BATCH = 1000


# ═══════════════════════════════════════════════════════════════════════════
# 小工具
# ═══════════════════════════════════════════════════════════════════════════
def log(msg: str = "") -> None:
    print(msg, flush=True)


def _require_psycopg2():
    """延迟导入驱动：``--dry-run`` 在没装驱动的机器上也要能用。"""
    try:
        import psycopg2  # noqa: PLC0415
        import psycopg2.extras  # noqa: PLC0415,F401
    except ImportError as exc:  # pragma: no cover - 环境问题
        raise SystemExit(
            "缺少 psycopg2，请先安装：pip install psycopg2-binary\n"
            f"（原始错误：{exc}）"
        ) from exc
    return psycopg2


def _decode_value(v: Any) -> Any:
    """还原 ``migrate_to_gaussdb.py`` 对 bytes 打的 ``{"$b64": ...}`` 标记。"""
    if isinstance(v, dict) and "$b64" in v:
        return base64.b64decode(v["$b64"])
    return v


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_ident(name: str) -> str:
    """库/schema 名只允许字母数字下划线（这些名字会拼进 DDL）。"""
    if not name or not all(c.isalnum() or c == "_" for c in name):
        raise SystemExit(f"非法的标识符：{name!r}（只允许字母、数字、下划线）")
    return name


# ═══════════════════════════════════════════════════════════════════════════
# 产物定位与完整性
# ═══════════════════════════════════════════════════════════════════════════
def resolve_dump_dir(raw: str | os.PathLike[str]) -> tuple[Path, Path | None]:
    """返回 ``(产物目录, 需要清理的临时目录)``。

    支持目录、``.tar.gz`` / ``.tgz`` 压缩包。压缩包解到临时目录，调用方负责删。
    """
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        raise SystemExit(f"产物不存在：{path}")

    if path.is_file():
        if not tarfile.is_tarfile(path):
            raise SystemExit(f"不是 tar 压缩包：{path}")
        tmp = Path(tempfile.mkdtemp(prefix="jac_dump_"))
        log(f"  解压 {path.name} → {tmp}")
        with tarfile.open(path) as tf:
            if hasattr(tarfile, "data_filter"):
                tf.extractall(tmp, filter="data")
            else:  # pragma: no cover - Python < 3.12
                tf.extractall(tmp)
        entries = [p for p in tmp.iterdir() if p.is_dir()]
        dump_dir = entries[0] if len(entries) == 1 else tmp
        if not (dump_dir / MANIFEST_NAME).is_file() and (tmp / MANIFEST_NAME).is_file():
            dump_dir = tmp
        return dump_dir, tmp

    return path, None


def verify_checksums(dump_dir: Path) -> tuple[int, int]:
    """逐文件核对 ``SHA256SUMS``。返回 ``(通过数, 失败数)``；无清单则跳过。"""
    sums = dump_dir / SUMS_NAME
    if not sums.is_file():
        log("  · 无 SHA256SUMS，跳过完整性校验")
        return 0, 0
    ok = bad = 0
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, rel = line.partition("  ")
        target = dump_dir / rel.strip()
        if not target.is_file():
            log(f"  ✗ 缺文件：{rel.strip()}")
            bad += 1
            continue
        if _sha256(target) != digest:
            log(f"  ✗ 校验和不符（文件被截断？）：{rel.strip()}")
            bad += 1
        else:
            ok += 1
    log(f"  完整性校验：{ok} 个文件通过" + (f"，{bad} 个失败" if bad else ""))
    return ok, bad


def load_manifest(dump_dir: Path) -> dict[str, Any]:
    path = dump_dir / MANIFEST_NAME
    if not path.is_file():
        raise SystemExit(f"{path} 不存在 —— 目录里没有 {MANIFEST_NAME}，不是导出产物")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    fmt = int(manifest.get("format") or 0)
    if fmt != SUPPORTED_FORMAT:
        raise SystemExit(f"产物格式 {fmt} 与本脚本（{SUPPORTED_FORMAT}）不一致，"
                         "请用同一版 tools/migrate_to_gaussdb.py 重新导出")
    return manifest


# ═══════════════════════════════════════════════════════════════════════════
# 连接
# ═══════════════════════════════════════════════════════════════════════════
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
    # CREATE DATABASE / 批量导入都不该被隐式事务卡住
    conn.autocommit = True
    return conn


def ensure_m_database(psycopg2, dbname: str) -> None:
    """目标库不存在则建 M 兼容库；存在则校验必须是 M 模式。"""
    dbname = _safe_ident(dbname)
    conn = connect(psycopg2, GAUSS_ADMIN_DB)
    try:
        cur = conn.cursor()
        cur.execute("SELECT datcompatibility FROM pg_database WHERE datname = %s",
                    (dbname,))
        row = cur.fetchone()
        if row:
            compat = str(row[0] or "").upper()
            log(f"  目标库已存在：{dbname}（DBCOMPATIBILITY={compat or '未声明'}）")
            if compat and compat != "M":
                raise SystemExit(
                    f"目标库 {dbname} 是 {compat} 兼容模式，本项目的 SQL 依赖 M（MySQL）语义。\n"
                    f"请换库名，或手工 DROP 后重建：\n"
                    f"  CREATE DATABASE {dbname} DBCOMPATIBILITY='M' TEMPLATE=templatem;"
                )
            return

        last: Exception | None = None
        for stmt in (
            f"CREATE DATABASE {dbname} DBCOMPATIBILITY='M' TEMPLATE=templatem",
            f"CREATE DATABASE {dbname} DBCOMPATIBILITY='M'",
        ):
            try:
                cur.execute(stmt)
                log(f"  ✓ 已创建目标库 {dbname}（M 兼容）")
                return
            except Exception as exc:  # noqa: BLE001 - 依次降级
                last = exc
                log(f"    · 建库失败，降级重试：{exc}")
        raise SystemExit(f"创建目标库 {dbname} 失败：{last}")
    finally:
        conn.close()


def table_exists(cur, schema: str, table: str) -> bool:
    cur.execute(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = %s AND table_name = %s",
        (schema, table),
    )
    return cur.fetchone() is not None


# ═══════════════════════════════════════════════════════════════════════════
# 写数据
# ═══════════════════════════════════════════════════════════════════════════
def _split_ddl(ddl: Sequence[str]) -> tuple[list[str], list[str]]:
    """把产物里的 DDL 拆成「建表/注释」与「建索引」两组（索引放到最后建）。"""
    head: list[str] = []
    indexes: list[str] = []
    index_re = re.compile(r"\s*CREATE\s+(?:UNIQUE\s+)?INDEX\b", re.I)
    for stmt in ddl:
        (indexes if index_re.match(stmt) else head).append(stmt)
    return head, indexes


def iter_rows(path: Path, col_count: int) -> Iterable[tuple[Any, ...]]:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if len(row) != col_count:
                raise RuntimeError(
                    f"{path.name} 第 {lineno} 行列数 {len(row)} ≠ 清单列数 {col_count}"
                    "（产物与 manifest 不匹配）"
                )
            yield tuple(_decode_value(v) for v in row)


def insert_rows(cur, schema: str, table: str, cols: Sequence[str], path: Path,
                batch: int, fast: bool) -> int:
    """把一张表的 jsonl.gz 灌进目标表，返回写入行数。"""
    from psycopg2.extras import execute_values  # noqa: PLC0415

    col_sql = ", ".join(f"`{c}`" for c in cols)
    sql = f"INSERT INTO `{schema}`.`{table}` ({col_sql}) VALUES %s"
    written = 0
    buf: list[tuple[Any, ...]] = []
    started = time.time()

    def flush() -> None:
        nonlocal written
        if not buf:
            return
        if fast:
            execute_values(cur, sql, buf, page_size=len(buf))
        else:
            cur.executemany(
                f"INSERT INTO `{schema}`.`{table}` ({col_sql}) "
                f"VALUES ({', '.join(['%s'] * len(cols))})",
                buf,
            )
        written += len(buf)
        buf.clear()

    for row in iter_rows(path, len(cols)):
        buf.append(row)
        if len(buf) >= batch:
            flush()
            rate = written / max(time.time() - started, 1e-6)
            log(f"    … {table} {written} 行（{rate:,.0f} 行/秒）")
    flush()
    return written


def _quote_qualified(name: str) -> str:
    """``a.b`` → ```a`.`b```（M 兼容库只能用反引号引用标识符）。"""
    parts = [p.replace('"', "").replace("`", "") for p in str(name).split(".") if p]
    return ".".join(f"`{p}`" for p in parts)


def find_auto_sequence(cur, schema: str, table: str, col: str) -> str | None:
    """找出某自增列背后的序列名（``schema.seq``），找不到返回 ``None``。

    为什么要探测而不是直接用一条固定写法：**不同内核/兼容级的自增列实现不同**。
    identity 列能用 ``ALTER COLUMN ... RESTART WITH``；而 M 兼容的
    ``AUTO_INCREMENT`` 列背后是一个序列，只能 ``ALTER SEQUENCE``（直接
    RESTART WITH 会得到 ``42601 syntax error at or near "RESTART"``）。

    三种探测依次降级，任何一种失败都不影响下一种（连接是 autocommit，
    报错不会让会话进事务失败态）。
    """

    def normalize(name: str) -> str:
        """统一成 ``schema.seq``：本脚本的连接**未设** search_path，
        裸序列名会解析到 public 下而找不到。"""
        clean = name.strip().strip("'\"`")
        return clean if "." in clean else f"{schema}.{clean}"

    # ① PG 内置函数（identity / serial / 部分 openGauss 版本支持）
    for expr in (f'"{schema}"."{table}"', f"{schema}.{table}"):
        try:
            cur.execute("SELECT pg_get_serial_sequence(%s, %s)", (expr, col))
            row = cur.fetchone()
            if row and row[0]:
                return normalize(str(row[0]))
        except Exception:  # noqa: BLE001 - 函数不存在/参数不接受，换下一种
            pass

    # ② 列的默认值里写着 nextval('schema.seq'::regclass)
    try:
        cur.execute(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s AND column_name = %s",
            (schema, table, col),
        )
        row = cur.fetchone()
        default = str(row[0]) if row and row[0] else ""
        if "nextval" in default.lower():
            inner = default[default.index("(") + 1:default.rindex(")")]
            name = inner.split("::")[0].strip()
            if name.strip("'\"`"):
                return normalize(name)
    except Exception:  # noqa: BLE001
        pass

    # ③ 按 openGauss 的命名习惯在同 schema 里找序列
    for sql, arg in (
        ("c.relname = %s", f"{table}_{col}_seq"),
        ("c.relname LIKE %s", f"{table}_%_seq"),
        ("c.relname LIKE %s", f"{table}%"),
    ):
        try:
            cur.execute(
                "SELECT c.relname FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = %s AND c.relkind = 'S' AND " + sql,
                (schema, arg),
            )
            row = cur.fetchone()
            if row and row[0]:
                return f"{schema}.{row[0]}"
        except Exception:  # noqa: BLE001
            pass
    return None


def reset_autoinc(cur, schema: str, table: str, col: str) -> tuple[bool, str]:
    """把自增计数器推到 ``max(col)+1``。返回 ``(是否成功, 说明)``，**从不抛异常**。

    显式插入主键不会推进自增序列，不重置的话后续业务写入会主键冲突。
    但重置失败**不能**把整轮导入判失败：数据早就写进去了，而列本身可能根本
    不是自增列（只是整型主键）—— 那种情况下什么都不用做。
    """
    cur.execute(f"SELECT COALESCE(MAX(`{col}`), 0) FROM `{schema}`.`{table}`")
    row = cur.fetchone()
    nxt = int(row[0] or 0) + 1
    seq = find_auto_sequence(cur, schema, table, col)

    errors: list[str] = []
    strategies: list[tuple[str, str]] = []
    # 现场实测（2026-12-09）只有表选项可用：ALTER SEQUENCE / setval 都报 0A000
    # （only supports MAXVALUE, CACHE and OWNER / cannot change sequence owned by
    # auto_increment column），所以把它排到第一位，省掉每张表两次白失败。
    strategies.append(("ALTER TABLE AUTO_INCREMENT",
                       f"ALTER TABLE `{schema}`.`{table}` AUTO_INCREMENT = {nxt}"))
    if seq:
        strategies += [
            ("ALTER SEQUENCE", f"ALTER SEQUENCE {_quote_qualified(seq)} RESTART WITH {nxt}"),
            ("setval", f"SELECT setval('{seq}', {nxt}, false)"),
        ]
    # 真正的 identity 列才用得上这条（M 兼容库报 42601 syntax error at RESTART）
    strategies.append(("ALTER COLUMN RESTART",
                       f"ALTER TABLE `{schema}`.`{table}` "
                       f"ALTER COLUMN `{col}` RESTART WITH {nxt}"))

    for label, sql in strategies:
        try:
            cur.execute(sql)
            return True, f"{label} → {nxt}"
        except Exception as exc:  # noqa: BLE001 - 换下一种写法
            errors.append(f"{label}: {_pg_error(exc)}")

    if not seq:
        return False, ("未发现自增序列（列可能没有 AUTO_INCREMENT，无需重置）")
    return False, "；".join(errors)


# ═══════════════════════════════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════════════════════════════
def cmd_load(args: argparse.Namespace) -> int:
    tmp_dir: Path | None = None
    dump_dir, tmp_dir = resolve_dump_dir(args.dump_dir)
    try:
        log("=== 检查产物 ===")
        ok, bad = verify_checksums(dump_dir)
        if bad:
            raise SystemExit("产物已损坏或不完整，请重新导出/重新传输后再导入")
        manifest = load_manifest(dump_dir)

        tables: list[dict[str, Any]] = list(manifest.get("tables") or [])
        if not tables:
            raise SystemExit("清单里没有任何表")
        total_rows = sum(int(t.get("rows") or 0) for t in tables)
        by_schema: dict[str, int] = {}
        for t in tables:
            by_schema[t["schema"]] = by_schema.get(t["schema"], 0) + 1

        log(f"产物：{dump_dir}")
        log(f"目标：{GAUSS_DB} @ {GAUSS_HOST}:{GAUSS_PORT}")
        log("清单：" + "，".join(f"{k} {v} 张" for k, v in sorted(by_schema.items()))
            + f"，共 {total_rows} 行")

        if args.dry_run:
            missing = 0
            for t in tables:
                f = dump_dir / t["file"]
                if not f.is_file():
                    missing += 1
                    log(f"  ✗ 缺文件 {t['schema']}.{t['table']} → {t['file']}")
            log(f"[dry-run] 产物完整（{len(tables)} 张表、{total_rows} 行），未连接数据库")
            return 1 if missing else 0

        psycopg2 = _require_psycopg2()

        if args.verify_only:
            return verify_only(psycopg2, tables)

        log("\n=== 目标库 ===")
        ensure_m_database(psycopg2, GAUSS_DB)

        conn = connect(psycopg2, GAUSS_DB)
        failed: list[str] = []
        index_issues: list[str] = []
        autoinc_issues: list[str] = []
        created = reused = written_total = 0
        t0 = time.time()
        try:
            cur = conn.cursor()
            log("\n=== 导入 ===")
            for schema in sorted(by_schema):
                cur.execute(f"CREATE SCHEMA IF NOT EXISTS `{schema}`")
                for t in [x for x in tables if x["schema"] == schema]:
                    schema_name, table = t["schema"], t["table"]
                    cols = list(t["columns"])
                    head, indexes = _split_ddl(list(t.get("ddl") or []))

                    # ① 建表 + 灌数据：这一步失败才叫"这张表没导进去"
                    try:
                        exists = table_exists(cur, schema_name, table)
                        if exists and args.force:
                            cur.execute(f"DROP TABLE `{schema_name}`.`{table}`")
                            exists = False
                        if not exists:
                            for stmt in head:
                                cur.execute(stmt)
                            created += 1
                            log(f"  + 建表 {schema_name}.{table}")
                        else:
                            reused += 1
                            if args.truncate:
                                cur.execute(f"TRUNCATE TABLE `{schema_name}`.`{table}`")
                            else:
                                log(f"  - 已存在，直接追加 {schema_name}.{table}")

                        n = insert_rows(cur, schema_name, table, cols,
                                        dump_dir / t["file"], args.batch,
                                        fast=not args.no_fast)
                    except Exception as exc:  # noqa: BLE001
                        failed.append(f"{schema_name}.{table}")
                        log(f"  ✗ {schema_name}.{table}：{_pg_error(exc)}")
                        code = getattr(exc, "pgcode", "") or ""
                        if code == "23505":
                            log("    提示：主键冲突（目标表已有数据）——"
                                "加 --truncate 清空后重灌，或加 --force 重建")
                        elif not args.no_fast and code in ("42601", "42883", "42P01"):
                            log("    提示：可用 --no-fast 退回逐条 executemany 再试")
                        if not args.keep_going:
                            raise
                        continue

                    written_total += n
                    expect = int(t.get("rows") or 0)
                    flag = "✓" if n == expect else f"⚠ 清单 {expect}"
                    log(f"  {flag} {schema_name}.{table}: {n} 行")

                    # ② 建索引 + 重置自增：数据已经写进去了，这两步失败只算警告，
                    #    绝不能因为它们把整轮导入判失败（更不能打 traceback 退出）
                    if not exists:
                        for stmt in indexes:
                            try:
                                cur.execute(stmt)
                            except Exception as exc:  # noqa: BLE001
                                index_issues.append(
                                    f"{schema_name}.{table}: {_pg_error(exc)}")
                    if t.get("pk"):
                        ok_reset, detail = reset_autoinc(
                            cur, schema_name, table, t["pk"][0])
                        if not ok_reset:
                            autoinc_issues.append(f"{schema_name}.{table}：{detail}")
        finally:
            conn.close()

        elapsed = time.time() - t0
        log(f"\n导入完成：新建 {created} 张，沿用 {reused} 张，写入 {written_total} 行，"
            f"耗时 {elapsed:.1f}s" + (f"，失败 {len(failed)} 张" if failed else ""))
        if index_issues:
            log(f"⚠ {len(index_issues)} 个索引未建成（表可用，但查询会变慢）：")
            for item in index_issues[:10]:
                log(f"    - {item}")
        if autoinc_issues:
            log(f"⚠ {len(autoinc_issues)} 张表的自增计数器未重置"
                "（数据已导入；非自增列属正常，自增列请手工核对）：")
            for item in autoinc_issues[:10]:
                log(f"    - {item}")
        if failed:
            log("失败表：" + ", ".join(failed))
            return 1
        if index_issues:
            log("索引未建全，请先修掉上面的报错再重跑（数据不会重复，用 --truncate 重灌）")
            return 1
        log("提示：可再跑一次 --verify-only 复核目标库行数")
        return 0
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def verify_only(psycopg2, tables: Sequence[dict[str, Any]]) -> int:
    """只读：逐表比对目标库 ``COUNT(*)`` 与清单行数。"""
    conn = connect(psycopg2, GAUSS_DB)
    bad = 0
    try:
        cur = conn.cursor()
        log("\n=== 行数核对 ===")
        for t in tables:
            schema, table, expect = t["schema"], t["table"], int(t.get("rows") or 0)
            try:
                cur.execute(f"SELECT COUNT(*) FROM `{schema}`.`{table}`")
                got = int(cur.fetchone()[0])
            except Exception as exc:  # noqa: BLE001
                log(f"  ✗ {schema}.{table}：{_pg_error(exc)}")
                bad += 1
                continue
            if got == expect:
                log(f"  ✓ {schema}.{table}: {got}")
            else:
                log(f"  ✗ {schema}.{table}: 目标 {got} ≠ 清单 {expect}")
                bad += 1
        total_expect = sum(int(t.get("rows") or 0) for t in tables)
        log(f"\n核对结果：{len(tables) - bad}/{len(tables)} 张一致，"
            f"清单合计 {total_expect} 行")
        return 1 if bad else 0
    finally:
        conn.close()


def _pg_error(exc: Exception) -> str:
    code = getattr(exc, "pgcode", "") or ""
    msg = str(exc).strip().replace("\n", " ")
    return f"[{code}] {msg}" if code else msg


# ═══════════════════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════════════════
def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="把 migrate_to_gaussdb.py --dump-dir 的产物直接导入 GaussDB"
                    "（配置写死，脚本独立）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--dump-dir", default=str(DEFAULT_DUMP_DIR),
                   help=f"产物目录或 tar.gz（默认 {DEFAULT_DUMP_DIR}）")
    p.add_argument("--dry-run", action="store_true",
                   help="只校验产物、打印清单，不连数据库")
    p.add_argument("--verify-only", action="store_true",
                   help="只核对目标库行数，不写入")
    p.add_argument("--truncate", action="store_true",
                   help="目标表已存在时先 TRUNCATE（清空数据，保表结构）")
    p.add_argument("--force", action="store_true",
                   help="目标表已存在时 DROP 后重建（慎用）")
    p.add_argument("--keep-going", action="store_true",
                   help="单表失败后继续，最后汇总失败表")
    p.add_argument("--batch", type=int, default=DEFAULT_BATCH,
                   help=f"每批行数（默认 {DEFAULT_BATCH}）")
    p.add_argument("--no-fast", action="store_true",
                   help="用 executemany 逐条写（默认 execute_values 多行 VALUES）")
    args = p.parse_args(argv)
    if args.batch <= 0:
        p.error("--batch 必须大于 0")
    if args.truncate and args.force:
        p.error("--truncate 与 --force 只能二选一")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return cmd_load(args)
    except KeyboardInterrupt:  # pragma: no cover
        log("\n已中断（已写入的批次已提交）")
        return 130
    except Exception as exc:  # noqa: BLE001
        # 网络不通是最常见的失败，别甩一整页 traceback
        if type(exc).__name__ in ("OperationalError", "InterfaceError"):
            log("\n连接 GaussDB 失败：" + _pg_error(exc))
            log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
            log("排查：本机到目标端口是否放通（telnet 10.120.35.2 8000）、"
                "口令是否正确。")
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())

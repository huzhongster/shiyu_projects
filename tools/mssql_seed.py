#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 ``manifest.json`` 向本地 SQL Server 灌入 ToolsNet 测试数据。

配套 ``tools/mssql_ddl_gen.py``：那份脚本产出结构（DDL + manifest），本脚本负责
按 manifest 里的目标行数把数据写进去，最后再把外键以 ``WITH CHECK`` 建起来。

核心策略
--------
**主键预分配 + 外键查表**，这是"外键一定可 join"的关键：

* 每张表的目标行数 ``N = 0 if row_count==0 else min(row_count, cap)``（cap 默认 10 万）。
* 若样本 CSV 的行数 ≥ N（小表），主键直接用**真实值**；
  否则（被截断的表）主键由 ``(表名, 行号)`` **确定性合成**：
  整型 ``i+1``、GUID 用 ``uuid5``、字符串 ``前缀+序号``、复合主键按混合进制展开。
* 外键列的值**不取样本值**，而是从父表已分配的主键池里按行号确定性地取。
  因此子表值必然存在于父表，``ALTER TABLE ... WITH CHECK`` 必定通过，
  也不受插入顺序/循环依赖影响。
* 其余列沿用样本 CSV 的真实值（按 ``__row_no`` 倒序取"最新"若干条做模板轮转），
  按列类型做清洗与截断。

用法
----
容器内（推荐，pyodbc 已随镜像里的 msodbcsql18 可用）::

    python3 /tmp/jac_seed/mssql_seed.py --init --yes

宿主机（不装 pyodbc 时先看方案）::

    python tools/mssql_seed.py --dry-run
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import uuid
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

#: 合成字符串主键的命名空间（保证同表同序号得到同值）
_UUID_NS = uuid.UUID("6f9619ff-8b86-d011-b42d-00c04fc964ff")

#: 时间类列的兜底基准时间
_TIME_BASE = datetime(2026, 12, 1, 0, 0, 0)

_INT_TYPES = ("bigint", "int", "smallint", "tinyint")
_CHAR_TYPES = ("nvarchar", "nchar", "varchar", "char")
_TEXT_TYPES = ("text", "ntext")
_TIME_TYPES = ("datetime", "datetime2", "smalldatetime", "datetimeoffset", "time", "date")
_BIN_TYPES = ("image", "binary", "varbinary")

_GZIP_HEAD = bytes.fromhex("1F8B0800000000000003")

_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
)

_TRUNC_MARK = re.compile(r"\.\.\.\(\d+ bytes\)$")


# --------------------------------------------------------------------------- #
# 日志与工具
# --------------------------------------------------------------------------- #
_T0 = time.time()


def log(msg: str) -> None:
    el = time.time() - _T0
    print(f"[seed {int(el)//60:02d}:{int(el)%60:02d}] {msg}", file=sys.stderr, flush=True)


def q(name: str) -> str:
    return "[" + str(name).replace("]", "]]") + "]"


def qn(schema: str, table: str) -> str:
    return f"{q(schema)}.{q(table)}"


def human(n: int) -> str:
    return f"{n:,}"


# --------------------------------------------------------------------------- #
# manifest
# --------------------------------------------------------------------------- #
class Col:
    __slots__ = (
        "name",
        "type",
        "type_name",
        "nullable",
        "identity",
        "insertable",
        "max_chars",
        "pk",
        "fk",
        "index",
    )

    def __init__(self, raw: dict):
        self.name = raw["name"]
        self.type = raw["type"]
        self.type_name = raw["type_name"]
        self.nullable = bool(raw["nullable"])
        self.identity = bool(raw["identity"])
        self.insertable = bool(raw["insertable"])
        self.max_chars = raw.get("max_chars")
        self.pk = bool(raw.get("pk"))
        self.fk = raw.get("fk")
        self.index = -1

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"<Col {self.name} {self.type}>"


class Table:
    def __init__(self, raw: dict, samples_dir: str | None = None):
        self.full_name: str = raw["full_name"]
        self.schema: str = raw["schema"]
        self.name: str = raw["table"]
        self.row_count: int = int(raw["row_count"])
        self.n: int = int(raw["target_rows"])
        self.truncated: bool = bool(raw["truncated"])
        self.sample_csv: str = (
            str(Path(samples_dir) / Path(raw["sample_csv"]).name)
            if samples_dir
            else raw["sample_csv"]
        )
        self.primary_key: list[str] = list(raw["primary_key"] or [])
        self.columns: list[Col] = [Col(c) for c in raw["columns"]]
        self.insert_columns: list[str] = list(raw["insert_columns"])
        self.foreign_keys: list[dict] = list(raw.get("foreign_keys") or [])
        self._colmap = {c.name: c for c in self.columns}
        for i, name in enumerate(self.insert_columns):
            self._colmap[name].index = i

        # 模板与键池延迟加载
        self._templates: list[dict[str, str]] | None = None
        self._latest: list[dict[str, str]] | None = None
        self._pk_generator: Callable[[int, dict[str, str]], tuple] | None = None
        self._key_len: int = 0

    # -- 访问器 ------------------------------------------------------------- #
    def col(self, name: str) -> Col:
        return self._colmap[name]

    @property
    def insert_cols(self) -> list[Col]:
        return [self._colmap[n] for n in self.insert_columns]

    @property
    def has_identity(self) -> bool:
        return any(c.identity for c in self.columns)

    # -- 模板 --------------------------------------------------------------- #
    def templates(self, cap: int) -> list[dict[str, str]]:
        if self._templates is not None:
            return self._templates
        path = Path(self.sample_csv)
        rows: list[dict[str, str]] = []
        if path.exists():
            with path.open("r", encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    rows.append({k: v for k, v in r.items() if k != "__row_no"})
                    if len(rows) > cap * 2:  # 防御：不应发生
                        break
        if not rows:
            rows = [{}]
        self._templates = rows
        return rows

    def latest_templates(self, cap: int) -> list[dict[str, str]]:
        """按 ``__row_no`` 倒序取"最新"的模板（最多 cap 条）。"""
        if self._latest is not None:
            return self._latest
        path = Path(self.sample_csv)
        rows: list[tuple[int, dict[str, str]]] = []
        if path.exists():
            with path.open("r", encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    rn = r.get("__row_no")
                    try:
                        order = int(rn) if rn not in (None, "") else len(rows)
                    except ValueError:
                        order = len(rows)
                    rows.append((order, {k: v for k, v in r.items() if k != "__row_no"}))
        if not rows:
            self._latest = [{}]
            return self._latest
        rows.sort(key=lambda x: x[0])
        self._latest = [r for _, r in rows[-cap:]] or [{}]
        return self._latest

    def pk_tuple(self, idx: int) -> tuple:
        """第 idx 行已分配的主键元组（供子表外键取用）。"""
        if not self.primary_key:
            return tuple()
        if self._pk_generator is None:
            raise RuntimeError(f"{self.full_name} 尚未 prepare_table")
        return self._pk_generator(idx % max(1, self._key_len), {})


class Manifest:
    def __init__(self, raw: dict, samples_dir: str | None = None):
        self.raw = raw
        self.database: str = raw["database"]
        self.cap: int = int(raw.get("cap") or 100_000)
        self.tables: list[Table] = [Table(t, samples_dir) for t in raw["tables"]]
        self.by_name: dict[str, Table] = {t.full_name: t for t in self.tables}
        self.foreign_keys: list[dict] = list(raw.get("foreign_keys") or [])
        self.samples_dir = samples_dir or raw.get("samples_dir")

    def stats(self) -> dict:
        return {
            "tables": len(self.tables),
            "with_data": sum(1 for t in self.tables if t.n > 0),
            "empty": sum(1 for t in self.tables if t.n == 0),
            "target_rows": sum(t.n for t in self.tables),
        }


# --------------------------------------------------------------------------- #
# 值清洗
# --------------------------------------------------------------------------- #
def parse_time(raw: str) -> datetime | None:
    s = (raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1]
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def coerce(col: Col, raw: Any) -> Any:
    """把 CSV 字符串（或已合成值）转成 pyodbc 可绑定的 Python 值。"""
    if raw is None:
        return None
    t = col.type_name
    if isinstance(raw, (datetime, int, float, bytes)):
        # 已是原生值（主键池/合成值），只做范围修正
        if t in _CHAR_TYPES and not isinstance(raw, str):
            raw = str(raw)
        else:
            return raw

    s = str(raw)
    if s == "":
        return None

    if t in _INT_TYPES:
        try:
            return int(float(s))
        except ValueError:
            return None
    if t in ("float", "real", "decimal", "numeric", "money", "smallmoney"):
        try:
            return float(s)
        except ValueError:
            return None
    if t == "bit":
        return 1 if s.strip().lower() in ("1", "true", "t", "yes", "y") else 0
    if t in _TIME_TYPES:
        return parse_time(s)
    if t in _BIN_TYPES:
        if isinstance(raw, bytes):
            return raw
        if s.startswith("0x") and not _TRUNC_MARK.search(s):
            body = s[2:]
            if len(body) % 2:
                body = body[:-1]
            try:
                return bytes.fromhex(body)
            except ValueError:
                return _GZIP_HEAD
        return _GZIP_HEAD
    if t == "uniqueidentifier":
        try:
            return str(uuid.UUID(s.strip().strip("{}")))
        except ValueError:
            return str(uuid.uuid5(_UUID_NS, s))
    # 字符/其他
    out = s
    if col.max_chars is not None and len(out) > col.max_chars:
        out = out[: col.max_chars]
    return out


def default_for(col: Col) -> Any:
    """非空列在样本值为空时的兜底值。"""
    t = col.type_name
    if t in _INT_TYPES:
        return 0
    if t in ("float", "real", "decimal", "numeric", "money", "smallmoney"):
        return 0.0
    if t == "bit":
        return 0
    if t in _TIME_TYPES:
        return _TIME_BASE
    if t in _BIN_TYPES:
        return _GZIP_HEAD
    if t == "uniqueidentifier":
        return str(uuid.uuid5(_UUID_NS, "null"))
    return ""


def synth_key(col: Col, table: str, idx: int, stem: str | None = None) -> Any:
    """按 ``(表, 行号)`` 确定性合成一个主键值。"""
    t = col.type_name
    if t in _INT_TYPES:
        return idx + 1
    if t == "uniqueidentifier":
        return str(uuid.uuid5(_UUID_NS, f"{table}#{idx}"))
    if t in _TIME_TYPES:
        return _TIME_BASE + timedelta(seconds=idx)
    if t in _CHAR_TYPES:
        base = (stem or "K")[: max(1, (col.max_chars or 64) - 12)]
        out = f"{base}{idx + 1}"
        if col.max_chars is not None:
            out = out[: col.max_chars]
        return out
    return idx + 1


# --------------------------------------------------------------------------- #
# 键池（父表的主键/唯一键视图，按需计算，不物化）
# --------------------------------------------------------------------------- #
class KeyPool:
    """一张被外键引用的父表的"引用键池"。

    ``size`` 池大小，``value(idx)`` 返回 idx 对应位置的键元组。
    对"真实主键"表直接读模板，对"合成主键"表复用同一套确定性算法，
    因此永远不会物化出 10 万个元组。
    """

    def __init__(self, table: Table, columns: Sequence[str], manifest: Manifest, special: list[tuple] | None = None):
        self.table = table
        self.columns = list(columns)
        self._special = special
        if special is not None:
            self.size = len(special)
        else:
            self.size = table._key_len or table.n

    def value(self, idx: int) -> tuple:
        if self._special is not None:
            return self._special[idx % self.size]
        return self.table.pk_tuple(idx)


# --------------------------------------------------------------------------- #
# 生成器
# --------------------------------------------------------------------------- #
class Seeder:
    def __init__(self, man: Manifest, *, cap: int | None = None, conn=None):
        self.man = man
        self.cap = int(cap or man.cap)
        self.conn = conn  # 有连接时，被引用的"非主键唯一键"直接从库里取真实值
        self._pools: dict[tuple[str, tuple[str, ...]], KeyPool] = {}
        self._fk_group_offset: dict[str, int] = {}
        self.warnings: list[str] = []

    # -- 主键生成 ----------------------------------------------------------- #
    def prepare_table(self, t: Table) -> None:
        """决定该表的主键生成方式，并建立各父表键池依赖。"""
        if t._pk_generator is not None:
            return

        templates = t.latest_templates(self.cap)
        n = t.n
        real_ok = len(templates) >= n and n > 0
        t._key_len = n

        if n == 0:
            t._pk_generator = lambda i, tpl, _t=t: tuple()
            return

        if not t.primary_key:
            t._pk_generator = lambda i, tpl, _t=t: tuple()
            return

        if real_ok:
            rows_all = templates
            names = list(t.primary_key)
            cols_pk = [t.col(nm) for nm in names]

            def gen_real(i: int, tpl: dict[str, str]) -> tuple:
                row = rows_all[i]
                return tuple(coerce(c, row.get(c.name)) for c in cols_pk)

            t._pk_generator = gen_real
            return

        # 合成模式：逐列确定"进制"
        specs: list[tuple[Col, int, Callable[[int], Any]]] = []
        for name in t.primary_key:
            c = t.col(name)
            if c.fk:
                ref_table = self.man.by_name.get(c.fk["ref_table"])
                if ref_table is None:
                    raise RuntimeError(f"{t.full_name}.{name}: 外键目标 {c.fk['ref_table']} 不存在")
                self.prepare_table(ref_table)
                pool = self.ref_pool(ref_table, [c.fk["ref_column"]])
                if pool.size == 0:
                    # 父表为空：主键只能自造，外键约束留待 post_load 报告
                    specs.append((c, n, lambda d, _c=c: synth_key(_c, t.full_name, d)))
                else:
                    specs.append((c, pool.size, lambda d, _p=pool: _p.value(d)[0]))
            else:
                stem = self._stem(t, name)
                specs.append((c, n, lambda d, _c=c, _s=stem: synth_key(_c, t.full_name, d, _s)))

        # 让"池最大"的列变化最快，最大化分散度
        order = sorted(range(len(specs)), key=lambda k: specs[k][1])
        ordered = [specs[k] for k in order]
        radix = [s[1] for s in ordered]
        product = 1
        for r in radix:
            product *= max(1, r)
        if product < n:
            self.warnings.append(
                f"{t.full_name}: 主键组合空间 {human(product)} < 目标 {human(n)}，实际只灌 {human(product)} 行"
            )
            t._key_len = product

        idx_of = {specs[k][0].name: k for k in range(len(specs))}

        # 混合进制直接按 i 展开时，小基数的列在前 n 行里几乎不变（进制不进位），
        # 数据分布会非常退化。用一个与 product 互素的步长做置换，既保证 (i -> 组合)
        # 是双射（唯一性不变），又能让小基数的列也被均匀覆盖。
        stride = 1
        if product > 1 and len(ordered) > 1:
            cand = 1000003
            while True:
                if all(cand % r != 0 for r in radix if r > 1):
                    break
                cand += 2
            stride = cand

        def gen_synth(i: int, tpl: dict[str, str], _t: Table = t) -> tuple:
            digits = [0] * len(ordered)
            rem = (i * stride) % product if product > 1 else 0
            for j in range(len(ordered) - 1, -1, -1):
                digits[j] = rem % radix[j]
                rem //= radix[j]
            vals = [None] * len(ordered)
            for j, (_, _, fn) in enumerate(ordered):
                vals[j] = fn(digits[j])
            return tuple(vals[idx_of[name]] for name in _t.primary_key)

        t._pk_generator = gen_synth

    def _stem(self, t: Table, col_name: str) -> str:
        rows = t.templates(self.cap)
        for r in rows[:20]:
            v = (r.get(col_name) or "").strip()
            if v and not v.isdigit():
                return re.sub(r"[^0-9A-Za-z_.-]", "", v)[:12] or "K"
        return (t.name[:6] or "K").upper()

    # -- 键池 --------------------------------------------------------------- #
    def ref_pool(self, parent: Table, ref_columns: Sequence[str]) -> KeyPool:
        key = (parent.full_name, tuple(ref_columns))
        pool = self._pools.get(key)
        if pool is not None:
            return pool

        if list(ref_columns) == list(parent.primary_key) or (
            set(ref_columns) == set(parent.primary_key) and len(ref_columns) == len(parent.primary_key)
        ):
            pool = KeyPool(parent, ref_columns, self.man)
        else:
            # 非主键唯一键：必须取**父表实际写入的值**，不能直接读 CSV 模板——
            # 这些列本身往往也有外键（例如 ResultValueIntegerLookup.ResultValueTypeID
            # 指向 ResultValueType），生成父表数据时已被改写。这三种父表都很小，
            # 直接跑一遍父表的行生成器物化即可。
            cols = [parent.col(c) for c in ref_columns]
            seen: set[tuple] = set()
            uniq: list[tuple] = []
            src = None
            if self.conn is not None:
                # 首选：直接读库里父表的真实取值（父表都是很小的查找表）
                sel = ", ".join(q(c) for c in ref_columns)
                where = " AND ".join(f"{q(c)} IS NOT NULL" for c in ref_columns)
                try:
                    cur = self.conn.cursor()
                    cur.execute(
                        f"SELECT DISTINCT {sel} FROM {qn(parent.schema, parent.name)} WHERE {where}"
                    )
                    raw_rows = cur.fetchall()
                    cur.close()
                    src = (dict(zip(ref_columns, tuple(r))) for r in raw_rows)
                except Exception as exc:  # pragma: no cover - 兜底
                    self.warnings.append(f"{parent.full_name}: 读取唯一键失败 {exc}")
                    src = None
            if src is None and parent.n <= 300_000:
                names = parent.insert_columns
                src = (dict(zip(names, tup)) for tup in self.rows(parent))
            if src is None:  # pragma: no cover - 兜底：超大表退回模板
                self.warnings.append(
                    f"{parent.full_name}: 唯一键 {ref_columns} 无法从库中读取，改用模板近似"
                )
                src = (
                    {c.name: r.get(c.name) for c in cols}
                    for r in parent.latest_templates(self.cap)
                )
            for r in src:
                tup = tuple(coerce(c, r.get(c.name)) for c in cols)
                if any(v is None for v in tup):
                    continue
                if tup in seen:
                    continue
                seen.add(tup)
                uniq.append(tup)
            if not uniq:
                self.warnings.append(f"{parent.full_name}: 唯一键 {ref_columns} 无有效样本值")
            pool = KeyPool(parent, ref_columns, self.man, special=uniq)
        self._pools[key] = pool
        return pool

    # -- 行生成 ------------------------------------------------------------- #
    def rows(self, t: Table) -> Iterator[tuple]:
        n = t._key_len
        if n == 0:
            return
        templates = t.latest_templates(self.cap)
        cols = t.insert_cols
        pk_names = set(t.primary_key)

        # 每列的取值函数（带缓存：模板循环使用时命中率很高）
        convs: list[Callable[[Any], Any]] = []
        for c in cols:
            memo: dict[Any, Any] = {}

            def conv(raw, _c=c, _m=memo):
                try:
                    return _m[raw]
                except (KeyError, TypeError):
                    v = coerce(_c, raw)
                    if v is None and not _c.nullable:
                        v = default_for(_c)
                    if len(_m) < 500_000:
                        try:
                            _m[raw] = v
                        except TypeError:
                            pass
                    return v

            convs.append(conv)

        # 每个外键组：同一组的多列必须取自父表的**同一行**
        fk_groups: list[tuple[KeyPool, int, list[tuple[int, int]]]] = []
        for g in t.foreign_keys:
            ref_table = self.man.by_name.get(f"{g['ref_schema']}.{g['ref_table']}")
            if ref_table is None:
                continue
            self.prepare_table(ref_table)
            pool = self.ref_pool(ref_table, g["ref_columns"])
            off = self._fk_group_offset.setdefault(
                g["name"], zlib.crc32(g["name"].encode()) & 0xFFFF
            )
            pairs: list[tuple[int, int]] = []
            for k, (pcol_name, _rcol_name) in enumerate(zip(g["columns"], g["ref_columns"])):
                if pcol_name in pk_names:
                    continue  # 主键列已由 pk_generator 处理
                pairs.append((t.col(pcol_name).index, k))
            if pairs:
                fk_groups.append((pool, off, pairs))
        # 同一列可能同时属于"复合查找表外键"和"单列外键"（如 ResultValueTypeID 既指向
        # ResultValueType 又是复合键的一部分）。复合外键必须整组一致，所以先处理列数多的组，
        # 已被占用的列不再被后续组覆盖。
        fk_groups.sort(key=lambda x: -len(x[2]))

        gen = t._pk_generator
        assert gen is not None
        pk_positions = [t.col(nm).index for nm in t.primary_key]

        for i in range(n):
            tpl = templates[i % len(templates)]
            vals = [convs[j](tpl.get(c.name)) for j, c in enumerate(cols)]

            # 主键覆盖
            if pk_positions:
                keys = gen(i, tpl)
                for pos, v in zip(pk_positions, keys):
                    cv = coerce(cols[pos], v)
                    vals[pos] = cv if cv is not None else default_for(cols[pos])

            # 外键覆盖（同一组按同一父行取值）
            assigned: set[int] = set(pk_positions)
            for pool, off, pairs in fk_groups:
                todo = [(pos, k) for pos, k in pairs if pos not in assigned]
                if not todo:
                    continue
                assigned.update(pos for pos, _k in todo)
                if pool.size == 0:
                    for pos, _k in todo:
                        vals[pos] = None if cols[pos].nullable else default_for(cols[pos])
                    continue
                mixed = ((i * 0x9E3779B1) ^ (off * 0x85EBCA77)) & 0xFFFFFFFF
                tup = pool.value(mixed % pool.size)
                for pos, k in todo:
                    if k < len(tup):
                        raw = tup[k]
                    elif len(tup) == 1:
                        raw = tup[0]
                    else:
                        raw = None
                    cv = coerce(cols[pos], raw)
                    vals[pos] = cv if cv is not None else default_for(cols[pos])

            yield tuple(vals)


# --------------------------------------------------------------------------- #
# 参数类型描述（仅供 fast_executemany 的 setinputsizes 使用）
# --------------------------------------------------------------------------- #
#: pyodbc ``fast_executemany`` 会按 SQLDescribeParam 返回的列宽预分配参数缓冲区，
#: 而 ``image`` / ``text`` / ``varbinary(max)`` 的宽度是 2GB，直接 MemoryError。
#: 只要表里有这类列，就必须用 ``setinputsizes`` 显式声明更小的尺寸。
_BIG_TYPES = ("image", "text", "ntext", "xml", "varbinary", "binary", "nvarchar", "nchar", "varchar", "char")


def _needs_input_sizes(cols: Sequence[Col]) -> bool:
    for c in cols:
        if c.type_name in ("image", "text", "ntext", "xml"):
            return True
        if c.type_name in _CHAR_TYPES and (c.max_chars is None or c.max_chars > 4000):
            return True
    return False


def _is_long(col: Col) -> bool:
    """宽度不定的列（需要按实际数据算缓冲区大小的列）。"""
    if col.type_name in ("image", "text", "ntext", "xml", "varbinary", "binary"):
        return True
    return col.type_name in _CHAR_TYPES and (col.max_chars is None or col.max_chars > 4000)


def _long_col_maxlen(t: Table, cap: int) -> dict[str, int]:
    """扫描模板，算出每个宽列的**最大字符长度**（决定 setinputsizes 的缓冲区）。"""
    longs = [c for c in t.insert_cols if _is_long(c)]
    if not longs:
        return {}
    need = {c.name: 0 for c in longs}
    for row in t.latest_templates(cap):
        for c in longs:
            v = row.get(c.name)
            if v:
                n = len(v)
                if n > need[c.name]:
                    need[c.name] = n
            if all(need[k] >= 65536 for k in need):
                break
    return need


def _input_sizes(cols: Sequence[Col], maxlen: dict[str, int] | None = None):
    import pyodbc

    maxlen = maxlen or {}
    out = []
    for c in cols:
        t = c.type_name
        if t == "bigint":
            out.append((pyodbc.SQL_BIGINT, 8, 0))
        elif t == "int":
            out.append((pyodbc.SQL_INTEGER, 4, 0))
        elif t == "smallint":
            out.append((pyodbc.SQL_SMALLINT, 2, 0))
        elif t == "tinyint":
            out.append((pyodbc.SQL_TINYINT, 1, 0))
        elif t == "bit":
            out.append((pyodbc.SQL_BIT, 1, 0))
        elif t == "real":
            out.append((pyodbc.SQL_REAL, 4, 0))
        elif t in ("float", "money", "smallmoney"):
            out.append((pyodbc.SQL_DOUBLE, 8, 0))
        elif t in ("decimal", "numeric"):
            m = re.search(r"\((\d+)\s*,\s*(\d+)\)", c.type)
            precision, scale = (int(m.group(1)), int(m.group(2))) if m else (18, 0)
            out.append((pyodbc.SQL_DECIMAL, precision, scale))
        elif t == "date":
            out.append((pyodbc.SQL_TYPE_DATE, 10, 0))
        elif t in ("datetime", "smalldatetime"):
            out.append((pyodbc.SQL_TYPE_TIMESTAMP, 23, 3))
        elif t in ("datetime2", "datetimeoffset", "time"):
            m = re.search(r"\((\d+)\)", c.type)
            out.append((pyodbc.SQL_TYPE_TIMESTAMP, 27, int(m.group(1)) if m else 7))
        elif t == "uniqueidentifier":
            out.append((pyodbc.SQL_GUID, 36, 0))
        elif t in ("text", "ntext"):
            out.append((pyodbc.SQL_WLONGVARCHAR, 8000, 0))
        elif t in ("image", "varbinary", "binary"):
            out.append(
                (pyodbc.SQL_VARBINARY, max(8000, maxlen.get(c.name, 8000) // 2 + 16), 0)
            )
        elif t in ("nvarchar", "nchar"):
            if _is_long(c):
                # 超过 4000 字符时必须用 LONGVARCHAR，SQL_WVARCHAR(>4000) 会报 HY104
                out.append(
                    (pyodbc.SQL_WLONGVARCHAR, maxlen.get(c.name, 4000) * 2 + 16, 0)
                )
            else:
                out.append((pyodbc.SQL_WVARCHAR, min(c.max_chars or 4000, 4000), 0))
        else:  # varchar / char / 其他
            if _is_long(c):
                out.append((pyodbc.SQL_LONGVARCHAR, maxlen.get(c.name, 8000) + 16, 0))
            else:
                out.append((pyodbc.SQL_VARCHAR, min(c.max_chars or 8000, 8000), 0))
    return out


# --------------------------------------------------------------------------- #
# SQL 执行
# --------------------------------------------------------------------------- #
def split_batches(text: str) -> list[str]:
    """按 ``GO`` 行拆分 T-SQL 批。"""
    batches: list[str] = []
    buf: list[str] = []
    for line in text.splitlines():
        if line.strip().upper() == "GO":
            batch = "\n".join(buf).strip()
            if batch:
                batches.append(batch)
            buf = []
        else:
            buf.append(line)
    tail = "\n".join(buf).strip()
    if tail:
        batches.append(tail)
    return batches


def exec_sql_file(cur, path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    n = 0
    for batch in split_batches(text):
        cur.execute(batch)
        while cur.nextset():
            pass
        n += 1
    return n


_CONN_STR = (
    "DRIVER={{ODBC Driver 18 for SQL Server}};"
    "SERVER={server};"
    "UID={user};PWD={password};"
    "Encrypt=no;TrustServerCertificate=yes;"
    "MARS_Connection=yes;"
    "LoginTimeout=30;"
)


def connect(server: str, user: str, password: str, database: str | None = None):
    try:
        import pyodbc  # noqa: F401  (延迟导入：宿主机可能没装)
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(
            "缺少 pyodbc：请先 pip install pyodbc（容器内已随 msodbcsql18 提供驱动）"
        ) from exc
    import pyodbc

    cs = _CONN_STR.format(server=server, user=user, password=password)
    if database:
        cs += f"DATABASE={database};"
    conn = pyodbc.connect(cs, autocommit=True)
    return conn


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def table_filter(man: Manifest, only: list[str] | None, skip: list[str] | None) -> list[Table]:
    out = []
    for t in man.tables:
        if only and not any(re.search(p, t.full_name) for p in only):
            continue
        if skip and any(re.search(p, t.full_name) for p in skip):
            continue
        out.append(t)
    return out


def dry_run(man: Manifest, tables: list[Table], sample: int = 2) -> int:
    seeder = Seeder(man)
    st = man.stats()
    log(
        f"干跑：{st['tables']} 张表，有数据 {st['with_data']}，空表 {st['empty']}，"
        f"目标行数 {human(st['target_rows'])}，cap={human(man.cap)}"
    )
    rows = []
    for t in sorted(tables, key=lambda x: (-x.n, x.full_name)):
        if t.n == 0:
            continue
        seeder.prepare_table(t)
        mode = "真实主键" if len(t.latest_templates(man.cap)) >= t.n else "合成主键"
        rows.append((t.full_name, t.row_count, t._key_len, mode, len(t.primary_key), len(t.foreign_keys)))
    log(f"{'表':46s} {'现场行数':>12s} {'本次':>8s} {'方式':8s} PK FK")
    for r in rows:
        log(f"{r[0]:46s} {human(r[1]):>12s} {human(r[2]):>8s} {r[3]:8s} {r[4]:>2d} {r[5]:>2d}")

    if sample:
        log("样例数据（每表前 %d 行）:" % sample)
        shown = 0
        for t in sorted(tables, key=lambda x: -x.n):
            if t.n == 0 or shown >= 6:
                continue
            seeder.prepare_table(t)
            gen = seeder.rows(t)
            buf = []
            for k, row in enumerate(gen):
                if k >= sample:
                    break
                buf.append(row)
            log(f"  {t.full_name} 列={t.insert_columns}")
            for b in buf:
                log(f"    {b}")
            shown += 1

    for w in seeder.warnings:
        log(f"WARN {w}")
    return 0


def seed(
    man: Manifest,
    tables: list[Table],
    conn,
    *,
    batch: int,
    truncate: bool,
    resume: bool = False,
) -> dict[str, int]:
    seeder = Seeder(man, conn=conn)
    cur = conn.cursor()
    cur.fast_executemany = True
    actual: dict[str, int] = {}

    # 1) 准备所有表的主键生成方式（父表先决）
    for t in tables:
        seeder.prepare_table(t)

    for idx, t in enumerate(tables, 1):
        if t.n == 0:
            actual[t.full_name] = 0
            continue

        want = t._key_len
        if resume and not truncate:
            cur.execute(f"SELECT COUNT_BIG(*) FROM {qn(t.schema, t.name)}")
            have = int(cur.fetchone()[0])
            if have == want:
                actual[t.full_name] = have
                log(f"{idx:3d}/{len(tables)} {t.full_name:46s} {human(have):>8s} 行  已完整，跳过")
                continue
            if have > 0:
                log(f"{idx:3d}/{len(tables)} {t.full_name:46s} 已有 {human(have)} 行（目标 {human(want)}），先清空")
                cur.execute(f"DELETE FROM {qn(t.schema, t.name)}")

        n = want
        t0 = time.time()
        collist = ", ".join(q(c) for c in t.insert_columns)
        placeholders = ", ".join("?" for _ in t.insert_columns)
        sql = f"INSERT INTO {qn(t.schema, t.name)} ({collist}) VALUES ({placeholders})"

        if truncate:
            cur.execute(f"DELETE FROM {qn(t.schema, t.name)}")

        ident = t.has_identity
        if ident:
            cur.execute(f"SET IDENTITY_INSERT {qn(t.schema, t.name)} ON")

        sizes = None
        tbatch = batch
        if _needs_input_sizes(t.insert_cols):
            maxlen = _long_col_maxlen(t, man.cap)
            sizes = _input_sizes(t.insert_cols, maxlen)
            cur.setinputsizes(sizes)
            cur.fast_executemany = True
            # 缓冲区 = 每行字节数 × batch，超过 64MB 就拆小批
            per_row = sum(s[1] for s in sizes) + 64
            if per_row * tbatch > 64 * 1024 * 1024:
                tbatch = max(1, (64 * 1024 * 1024) // per_row)
        else:
            cur.setinputsizes([])

        wrote = 0
        buf: list[tuple] = []

        def flush(rows: list[tuple]) -> None:
            nonlocal wrote
            if not rows:
                return
            try:
                cur.executemany(sql, rows)
            except MemoryError:
                # 兜底：关掉批量参数数组，逐行插
                log(f"WARN {t.full_name}: fast_executemany 内存不足，降级为逐行插入")
                cur.fast_executemany = False
                cur.executemany(sql, rows)
            wrote += len(rows)

        try:
            for row in seeder.rows(t):
                buf.append(row)
                if len(buf) >= tbatch:
                    flush(buf)
                    buf = []
            flush(buf)
            buf = []
        finally:
            cur.fast_executemany = True
            if ident:
                cur.execute(f"SET IDENTITY_INSERT {qn(t.schema, t.name)} OFF")

        actual[t.full_name] = wrote
        el = time.time() - t0
        rate = wrote / el if el > 0 else 0
        log(
            f"{idx:3d}/{len(tables)} {t.full_name:46s} {human(wrote):>8s} 行 "
            f"({el:5.1f}s, {human(int(rate))}/s)"
        )

    cur.close()
    for w in seeder.warnings:
        log(f"WARN {w}")
    return actual


def verify(man: Manifest, tables: list[Table], conn) -> int:
    cur = conn.cursor()
    log("核对行数（目标 vs 实际）:")
    bad = 0
    total = 0
    for t in tables:
        cur.execute(f"SELECT COUNT_BIG(*) FROM {qn(t.schema, t.name)}")
        got = int(cur.fetchone()[0])
        total += got
        want = t._key_len if t.n else 0
        if got != want:
            bad += 1
            log(f"  MISMATCH {t.full_name}: 期望 {human(want)} 实际 {human(got)}")
    cur.execute("SELECT COUNT(*) FROM sys.tables WHERE is_ms_shipped = 0")
    ntables = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*), SUM(CASE WHEN is_not_trusted = 1 THEN 1 ELSE 0 END) FROM sys.foreign_keys")
    fk_total, fk_bad = cur.fetchone()
    fk_bad = int(fk_bad or 0)
    cur.close()
    log(f"表数 {ntables}，总行数 {human(total)}，外键 {fk_total}（不可信 {fk_bad}）")
    if bad or fk_bad:
        log(f"核对失败：{bad} 张表行数不符，{fk_bad} 个外键不可信")
        return 3
    log("核对通过")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mssql_seed.py",
        description="按 manifest.json 向 SQL Server 灌入 ToolsNet 测试数据（主键预分配 + 外键查表）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 mssql_seed.py --dry-run\n"
            "  python3 mssql_seed.py --init --yes\n"
            "  python3 mssql_seed.py --only '^ACDC\\.Result' --yes\n"
            "  python3 mssql_seed.py --verify-only\n"
        ),
    )
    p.add_argument("--manifest", default="manifest.json", help="mssql_ddl_gen.py 产出的 manifest.json")
    p.add_argument("--ddl-dir", default=None, help="DDL 目录（默认取 manifest 所在目录）")
    p.add_argument("--samples-dir", default=None, help="样本 CSV 目录（默认取 manifest 里的路径）")
    p.add_argument("--server", default=os.environ.get("MSSQL_SERVER", "localhost"), help="服务器（默认 localhost）")
    p.add_argument("--user", default=os.environ.get("MSSQL_USER", "sa"), help="用户名（默认 sa）")
    p.add_argument(
        "--password",
        default=os.environ.get("MSSQL_PASSWORD") or os.environ.get("SQLCMDPASSWORD"),
        help="密码（优先环境变量 MSSQL_PASSWORD）",
    )
    p.add_argument("--database", default=None, help="覆盖库名（默认取 manifest）")
    p.add_argument("--cap", type=int, default=None, help="单表最大行数（默认取 manifest）")
    p.add_argument("--batch", type=int, default=5000, help="每批行数（默认 5000）")
    p.add_argument("--init", action="store_true", help="先执行 00-03 的 DDL（会 DROP 同名库）")
    p.add_argument("--no-post-load", action="store_true", help="灌数后不执行 04_post_load.sql（不建外键）")
    p.add_argument("--truncate", action="store_true", help="灌数前清空目标表（默认不清空）")
    p.add_argument("--resume", action="store_true", help="断点续灌：行数已等于目标值的表跳过")
    p.add_argument("--only", action="append", default=None, help="只处理匹配的表（正则，可多次）")
    p.add_argument("--skip", action="append", default=None, help="跳过匹配的表（正则，可多次）")
    p.add_argument("--dry-run", action="store_true", help="不连库，只打印计划与样例")
    p.add_argument("--verify-only", action="store_true", help="只做行数/外键核对")
    p.add_argument("--yes", action="store_true", help="确认执行破坏性操作（--init / --truncate）")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    mpath = Path(args.manifest)
    if not mpath.exists():
        log(f"manifest 不存在：{mpath}")
        return 2
    man = Manifest(json.loads(mpath.read_text(encoding="utf-8")), args.samples_dir)
    ddl_dir = Path(args.ddl_dir) if args.ddl_dir else mpath.parent
    database = args.database or man.database

    tables = table_filter(man, args.only, args.skip)
    log(f"选中 {len(tables)}/{len(man.tables)} 张表")

    if args.dry_run:
        return dry_run(man, tables)

    if (args.init or args.truncate) and not args.yes:
        log("--init / --truncate 是破坏性操作，请加 --yes 确认")
        return 2
    if not args.password:
        log("缺少密码：请设置环境变量 MSSQL_PASSWORD 或传 --password")
        return 2

    conn = connect(args.server, args.user, args.password, None if args.init else database)

    try:
        if args.init:
            log("执行 DDL：00 → 03")
            for name in ("00_create_database.sql", "01_schemas.sql", "02_tables.sql", "03_primary_keys.sql"):
                f = ddl_dir / name
                if not f.exists():
                    log(f"缺少 {f}")
                    return 2
                nb = exec_sql_file(conn.cursor(), f)
                log(f"  {name}: {nb} 批")
            conn.close()
            conn = connect(args.server, args.user, args.password, database)

        if args.verify_only:
            return verify(man, tables, conn)

        actual = seed(
            man, tables, conn, batch=args.batch, truncate=args.truncate, resume=args.resume
        )

        if not args.no_post_load:
            f = ddl_dir / "04_post_load.sql"
            if f.exists():
                log("执行 04_post_load.sql（CHECKIDENT + WITH CHECK 建外键）")
                nb = exec_sql_file(conn.cursor(), f)
                log(f"  {nb} 批完成")
            else:
                log(f"未找到 {f}，跳过外键创建")

        rc = verify(man, tables, conn)
        if rc == 0:
            total = sum(actual.values())
            log(f"完成：{len(actual)} 张表 / {human(total)} 行")
        return rc
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

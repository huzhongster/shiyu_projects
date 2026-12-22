# -*- coding: utf-8 -*-
"""三数据源适配层（TDengine / MySQL / CSV）—— 纯标准库实现，零第三方依赖。

设计原则
--------
1. CSV 通道：纯标准库 (csv + 聚合)，任何环境都能跑，作为离线兜底与单测基线。
2. TDengine 通道：通过 REST SQL 接口 (POST /rest/sql) 访问，仅用 urllib，
   不依赖 taospy / taos 客户端；生产也可换成 taospy（见 references/data-sources.md）。
3. MySQL 通道：优先使用 PyMySQL；若未安装，自动降级为「导出 CSV 后走 CSV 通道」，
   并明确抛出可读提示，绝不静默失败。

统一返回契约
-----------
query(table, columns, time_col, start, end, filters) -> QueryResult
QueryResult:
    rows:   list[dict]      # 每行一条测点/业务记录（列名 -> 值，数值已转 float）
    source: str             # 'csv' | 'tdengine' | 'mysql'
    meta:   dict            # {table, columns, row_count, span, warnings}

上层 Agent 只依赖 QueryResult，因此换数据源不需要改分析逻辑。
"""

from __future__ import annotations

import csv
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, Iterable, List, Optional, Sequence


# --------------------------------------------------------------------------
# 返回契约
# --------------------------------------------------------------------------
@dataclass
class QueryResult:
    rows: List[Dict[str, Any]] = field(default_factory=list)
    source: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def columns(self) -> List[str]:
        return list(self.rows[0].keys()) if self.rows else []

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


class DataSourceError(RuntimeError):
    """数据源不可用 / 查询失败。消息面向使用者，可直接展示。"""


# --------------------------------------------------------------------------
# 工具函数
# --------------------------------------------------------------------------
_NUM_TYPES = (int, float)


def _to_number(v: Any) -> Any:
    """尽力把值转成 float；非数值原样返回。"""
    if v is None or isinstance(v, _NUM_TYPES):
        return v
    s = str(v).strip()
    if s == "" or s.lower() in ("nan", "none", "null", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return s


def _norm_row(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: _to_number(v) for k, v in row.items()}


# --------------------------------------------------------------------------
# 基类
# --------------------------------------------------------------------------
class BaseSource:
    name = "base"

    def query(
        self,
        table: str,
        columns: Optional[Sequence[str]] = None,
        time_col: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
        limit: int = 100000,
    ) -> QueryResult:
        raise NotImplementedError

    # 便捷入口：取单列数值序列（分析脚本最常用）
    def series(
        self,
        table: str,
        column: str,
        time_col: Optional[str] = None,
        start: Optional[str] = None,
        end: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[float]:
        res = self.query(table, [column], time_col, start, end, filters)
        out = []
        for r in res.rows:
            v = r.get(column)
            if isinstance(v, _NUM_TYPES):
                out.append(float(v))
        return out


# --------------------------------------------------------------------------
# CSV 通道（纯标准库，离线兜底）
# --------------------------------------------------------------------------
class CsvSource(BaseSource):
    """CSV 文件数据源。

    目录约定（可自定义）::

        data/
          <table>.csv          # 一行一条记录，首行为表头

    ``table`` 即不带扩展名的文件名。
    """

    name = "csv"

    def __init__(self, root: str):
        self.root = root

    def _path(self, table: str) -> str:
        for cand in ("%s.csv" % table, "%s.CSV" % table):
            p = os.path.join(self.root, cand)
            if os.path.exists(p):
                return p
        raise DataSourceError("CSV 数据源：在 %s 下找不到表 '%s'（期望文件 %s.csv）"
                              % (self.root, table, table))

    def query(self, table, columns=None, time_col=None, start=None, end=None,
              filters=None, limit=100000) -> QueryResult:
        path = self._path(table)
        warns = []
        rows: List[Dict[str, Any]] = []
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            header = reader.fieldnames or []
            for col in (columns or []):
                if col not in header:
                    warns.append("列 '%s' 不存在（可用列：%s）" % (col, ", ".join(header)))
            wants = [c for c in (columns or header) if c in header]
            if time_col and time_col not in header:
                warns.append("时间列 '%s' 不存在，已跳过时间过滤" % time_col)
                time_col = None
            for raw in reader:
                if len(rows) >= limit:
                    warns.append("已达 limit=%d，结果被截断" % limit)
                    break
                if time_col and (start or end):
                    t = str(raw.get(time_col, ""))
                    if start and t < start:
                        continue
                    if end and t > end:
                        continue
                if filters:
                    if not _match_filters(raw, filters):
                        continue
                rows.append(_norm_row({k: raw.get(k) for k in wants}))
        return QueryResult(rows=rows, source=self.name, meta={
            "table": table, "path": path, "columns": wants,
            "row_count": len(rows), "time_col": time_col,
            "warnings": warns,
        })


def _match_filters(row: Dict[str, Any], filters: Dict[str, Any]) -> bool:
    """极简过滤器：支持标量等值 / 序列 in / {'min':,'max':} 区间。"""
    for k, want in filters.items():
        got = row.get(k)
        if isinstance(want, dict):
            g = _to_number(got)
            if not isinstance(g, _NUM_TYPES):
                return False
            if "min" in want and g < want["min"]:
                return False
            if "max" in want and g > want["max"]:
                return False
        elif isinstance(want, (list, tuple, set)):
            if str(got) not in {str(x) for x in want}:
                return False
        else:
            if str(got) != str(want):
                return False
    return True


# --------------------------------------------------------------------------
# TDengine 通道（REST SQL，纯标准库）
# --------------------------------------------------------------------------
class TDengineSource(BaseSource):
    """TDengine 时序库数据源，走 REST SQL 接口。

    连接参数（环境变量优先，其次构造入参）::

        TDENGINE_URL   http://host:6041    REST 服务地址
        TDENGINE_USER  root
        TDENGINE_PASS  taosdata
        TDENGINE_DB    数据库名

    说明：/rest/sql 返回 ``{"code":0,"column_meta":[["ts",9,8],...],"data":[[...]],"rows":N}``。
    本实现只依赖 urllib，无需 taospy；若生产要求高性能/长连接，可改用 taospy，
    见 ``references/data-sources.md`` 的「TDengine 生产接法」。
    """

    name = "tdengine"

    def __init__(self, url=None, user=None, password=None, db=None, timeout=30):
        self.url = (url or os.environ.get("TDENGINE_URL", "")).rstrip("/")
        self.user = user or os.environ.get("TDENGINE_USER", "root")
        self.password = password or os.environ.get("TDENGINE_PASS", "taosdata")
        self.db = db or os.environ.get("TDENGINE_DB", "")
        self.timeout = timeout
        if not self.url:
            raise DataSourceError(
                "TDengine 数据源：缺少 REST 地址。请设置环境变量 TDENGINE_URL，"
                "例如 http://127.0.0.1:6041")

    # -- 底层 SQL ---------------------------------------------------------
    def exec_sql(self, sql: str) -> List[Dict[str, Any]]:
        base = self.url
        if self.db and not sql.strip().lower().startswith("use "):
            pass  # 库名已写入 FROM 子句，REST 请求用 db 参数更稳
        params = {"user": self.user, "password": self.password}
        if self.db:
            params["db"] = self.db
        req_url = "%s/rest/sql?%s" % (base, urllib.parse.urlencode(params))
        req = urllib.request.Request(
            req_url, data=sql.encode("utf-8"),
            headers={"Content-Type": "text/plain; charset=utf-8"},
            method="POST")
        ctx = None
        if req_url.lower().startswith("https"):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=ctx) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise DataSourceError("TDengine REST 返回 HTTP %s：%s"
                                  % (e.code, e.read()[:300]))
        except urllib.error.URLError as e:
            raise DataSourceError("TDengine 连接失败（%s）：%s" % (self.url, e.reason))
        if payload.get("code", 0) != 0:
            raise DataSourceError("TDengine 查询失败 code=%s desc=%s"
                                  % (payload.get("code"), payload.get("desc")))
        cols = [m[0] for m in payload.get("column_meta", [])]
        return [_norm_row(dict(zip(cols, row))) for row in payload.get("data", [])]

    # -- 统一契约 ---------------------------------------------------------
    def query(self, table, columns=None, time_col=None, start=None, end=None,
              filters=None, limit=100000) -> QueryResult:
        sel = ", ".join(columns) if columns else "*"
        sql = "SELECT %s FROM %s" % (sel, table)
        conds = []
        if time_col and (start or end):
            if start:
                conds.append("%s >= '%s'" % (time_col, start))
            if end:
                conds.append("%s <= '%s'" % (time_col, end))
        for k, want in (filters or {}).items():
            if isinstance(want, dict):
                if "min" in want:
                    conds.append("%s >= %s" % (k, want["min"]))
                if "max" in want:
                    conds.append("%s <= %s" % (k, want["max"]))
            elif isinstance(want, (list, tuple, set)):
                conds.append("%s IN (%s)" % (k, ", ".join("'%s'" % x for x in want)))
            else:
                conds.append("%s = '%s'" % (k, want))
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " LIMIT %d" % limit
        rows = self.exec_sql(sql)
        return QueryResult(rows=rows, source=self.name, meta={
            "table": table, "sql": sql, "row_count": len(rows),
            "columns": list(rows[0].keys()) if rows else (list(columns) if columns else []),
            "time_col": time_col, "warnings": [],
        })


# --------------------------------------------------------------------------
# MySQL 通道
# --------------------------------------------------------------------------
class MySQLSource(BaseSource):
    """MySQL 数据源。

    连接参数（环境变量优先，其次构造入参）::

        MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD / MYSQL_DB

    依赖 PyMySQL（``pip install pymysql``）。**未安装时不静默失败**：
    抛出 DataSourceError 并给出两条出路 —— 装 PyMySQL，或把结果导出 CSV 走 CSV 通道。
    """

    name = "mysql"

    def __init__(self, host=None, port=None, user=None, password=None, db=None,
                 charset="utf8mb4"):
        self.host = host or os.environ.get("MYSQL_HOST", "127.0.0.1")
        self.port = int(port or os.environ.get("MYSQL_PORT", 3306))
        self.user = user or os.environ.get("MYSQL_USER", "root")
        self.password = password if password is not None else os.environ.get("MYSQL_PASSWORD", "")
        self.db = db or os.environ.get("MYSQL_DB", "")
        self.charset = charset

    def _connect(self):
        try:
            import pymysql  # noqa: WPS433
        except ImportError as e:
            raise DataSourceError(
                "MySQL 数据源需要 PyMySQL，当前环境未安装。二选一：\n"
                "  A) 安装：pip install pymysql\n"
                "  B) 在 MySQL 侧导出 CSV（SELECT ... INTO OUTFILE 或客户端导出），"
                "再改用 CsvSource 读取 —— 分析逻辑完全不用改。\n"
                "原始错误：%s" % e)
        return pymysql.connect(host=self.host, port=self.port, user=self.user,
                               password=self.password, database=self.db,
                               charset=self.charset, cursorclass=None)

    def query(self, table, columns=None, time_col=None, start=None, end=None,
              filters=None, limit=100000) -> QueryResult:
        conn = self._connect()
        try:
            import pymysql.cursors as _c
            cur = conn.cursor(_c.DictCursor)
            sel = ", ".join("`%s`" % c for c in columns) if columns else "*"
            sql = "SELECT %s FROM `%s`" % (sel, table)
            args = []
            conds = []
            if time_col and (start or end):
                if start:
                    conds.append("`%s` >= %%s" % time_col)
                    args.append(start)
                if end:
                    conds.append("`%s` <= %%s" % time_col)
                    args.append(end)
            for k, want in (filters or {}).items():
                if isinstance(want, dict):
                    if "min" in want:
                        conds.append("`%s` >= %%s" % k)
                        args.append(want["min"])
                    if "max" in want:
                        conds.append("`%s` <= %%s" % k)
                        args.append(want["max"])
                elif isinstance(want, (list, tuple, set)):
                    ph = ", ".join(["%s"] * len(want))
                    conds.append("`%s` IN (%s)" % (k, ph))
                    args.extend(list(want))
                else:
                    conds.append("`%s` = %%s" % k)
                    args.append(want)
            if conds:
                sql += " WHERE " + " AND ".join(conds)
            sql += " LIMIT %s"
            args.append(int(limit))
            cur.execute(sql, args)
            rows = [_norm_row(dict(r)) for r in cur.fetchall()]
            return QueryResult(rows=rows, source=self.name, meta={
                "table": table, "sql": sql, "row_count": len(rows),
                "columns": list(rows[0].keys()) if rows else (list(columns) if columns else []),
                "time_col": time_col, "warnings": [],
            })
        finally:
            conn.close()


# --------------------------------------------------------------------------
# 工厂：按 config 选择数据源
# --------------------------------------------------------------------------
def get_source(cfg: Optional[Dict[str, Any]] = None) -> BaseSource:
    """根据配置构造数据源。

    cfg 形如::

        {"type": "csv",      "root": "./data"}
        {"type": "tdengine", "url": "...", "db": "factory"}
        {"type": "mysql",    "host": "...", "db": "mes"}
    """
    cfg = dict(cfg or {})
    kind = str(cfg.pop("type", os.environ.get("AGENT_DATASOURCE", "csv"))).lower()
    cfg.pop("_alternatives", None)
    if kind == "csv":
        return CsvSource(cfg.pop("root", os.environ.get("AGENT_CSV_ROOT", "./data")))
    cfg.pop("root", None)  # CSV 专属字段，非 CSV 通道忽略
    if kind in ("tdengine", "taos"):
        return TDengineSource(**cfg)
    if kind in ("mysql", "mariadb"):
        return MySQLSource(**cfg)
    raise DataSourceError("未知数据源类型 '%s'（支持 csv / tdengine / mysql）" % kind)


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """读取数据源配置。

    优先级（高 → 低）：
        1. 环境变量 ``AGENT_DATASOURCE``（显式覆盖，用于临时切换/排障）
        2. ``datasource.json``（脚本目录 → skill 根目录 → CWD）
        3. 默认 CSV

    ``datasource.json`` 里可用 ``_alternatives`` 预置 tdengine / mysql 配置块，
    切换时无需改文件，直接用环境变量选类型即可。
    """
    env_kind = os.environ.get("AGENT_DATASOURCE", "").strip().lower()

    found = None
    if path is None:
        here = os.path.dirname(os.path.abspath(__file__))
        for base in (here, os.path.dirname(here), os.getcwd()):
            cand = os.path.join(base, "datasource.json")
            if os.path.exists(cand):
                found = cand
                break
    elif os.path.exists(path):
        found = path

    cfg: Dict[str, Any] = {}
    if found:
        with open(found, "r", encoding="utf-8") as f:
            raw = json.load(f)
        alts = raw.pop("_alternatives", {}) or {}
        kind = env_kind or str(raw.get("type", "csv")).lower()
        cfg = dict(alts.get(kind, {}))   # 先铺预置块
        cfg.update(raw)                  # 再用顶层键覆盖
        cfg["type"] = kind
        if kind == "csv" and not cfg.get("root"):
            cfg["root"] = "./data"
        # 相对 CSV 目录按 datasource.json 所在目录解析，避免受 CWD 影响
        root = cfg.get("root")
        if kind == "csv" and root and not os.path.isabs(root):
            cfg["root"] = os.path.normpath(os.path.join(os.path.dirname(found), root))
        if kind == "csv" and os.environ.get("AGENT_CSV_ROOT"):
            cfg["root"] = os.environ["AGENT_CSV_ROOT"]
        return cfg

    if env_kind and env_kind != "csv":
        # 没有配置文件时，直接用环境变量拼一份最小配置
        return {"type": env_kind}

    return {"type": "csv",
            "root": os.environ.get("AGENT_CSV_ROOT", "./data")}


if __name__ == "__main__":  # 自检
    src = get_source(load_config())
    print("数据源类型：%s" % src.name)

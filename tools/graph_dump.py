# -*- coding: utf-8 -*-
"""tools.graph_dump —— 知识图谱导出/导入的**公共底座**（格式、连接、主键推断）。

``tools/graph_export.py`` 与 ``tools/graph_import.py`` 都只依赖本模块，
避免两边各写一份「格式版本号 / 主键规则 / 属性编码」，出现
「导出能写、导入读不出」这种最难查的漂移。

## 归档格式（``FORMAT`` / ``VERSION``）

一个 gzip 压缩的 **JSON Lines** 文件，逐行一个对象，``t`` 字段区分类型：

.. code-block:: text

    {"t":"meta",  "format":"jac-graph-dump","version":1,...}          # 第 1 行
    {"t":"node",  "nid":"0","labels":["PaintArea"],"props":{...}}     # N 行
    {"t":"rel",   "type":"HAS_SYSTEM","from":"0","to":"3","props":{}}  # R 行

* **节点用 ``nid`` 做内部引用**。Neo4j 的 ``elementId`` 只在单个库实例内有效，
  跨库导入会全部错位；``nid`` 是导出时按顺序生成的自增号，与业务主键无关。
* 关系只记 ``from``/``to`` 的 ``nid``，两端**必须**在文件里出现过
  （导出端保证，导入端会校验）。
* 属性默认原样保留 JSON 原生类型（字符串/数字/布尔/数组/对象）。时间、时长、
  空间点等 Neo4j 专有类型走 ``{"__type__": "...", "__value__": "..."}`` 包装
  （见 :func:`encode_value` / :func:`decode_value`）。

## 为什么导入不能靠 ``elementId`` 或 ``id()``

Neo4j 的 ``id()`` 是**存储层自增**，dump 到另一个库必然复用别人的编号；
``elementId()`` 虽然稳定但也是库内标识。唯一可靠的跨库身份是**业务键**
（``PaintEquipment.uid`` / ``PaintVehicle.vin`` / ``PaintMaterial.no`` …）。
主键来源按优先级推断：

1. 目标库已有的 **UNIQUENESS 约束**（``SHOW CONSTRAINTS``）——最权威；
2. ``dict/graph_dictionary.json`` 的 ``labels[].properties`` + 候选键名
   （``uid``/``id``/``code``/``no``/``lot``/``vin``/``*_code``）启发式挑选；
3. 目标库已有的 **索引**（``SHOW INDEXES``）里等值索引的首列；
4. 都没有 → 该标签**无业务键**，导入端只能 ``CREATE``（会重复，见 ``--on-no-key``）。

推断结果会写进 dump 的 ``meta.keys``，导入端**优先读文件里的 keys**，
这样即使目标库是新库、还没有约束，也能按源库的身份规则重建节点。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from datetime import date, datetime, time as _time, timedelta
from pathlib import Path
from typing import Any

# ─────────────────────────────────────────────────────────────
# 常量
# ─────────────────────────────────────────────────────────────
#: 归档格式标识（导入端会校验，防止把别的东西喂进来）
FORMAT = "jac-graph-dump"
#: 格式版本（不兼容变更时 +1）
VERSION = 1

#: 无约束时用来猜主键的字段名（按优先级）
KEY_CANDIDATES: tuple[str, ...] = (
    "uid", "id", "code", "no", "lot", "vin", "key",
    "area_code", "system_code", "process_code", "supplier_code", "task_id",
)

#: 合法的 Cypher 标识符（label / 关系类型 / 属性名）。加了反引号也不能放进
#: 查询的字符一律拒绝 —— dump 文件是外部输入，必须当不可信数据处理（防注入）。
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,254}$")

ROOT = Path(__file__).resolve().parents[1]


def log(msg: str = "") -> None:
    """统一输出（带 ``[graph]`` 前缀，方便和容器日志一起 grep）。"""
    print(f"[graph] {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"[graph][warn] {msg}", flush=True)


# ─────────────────────────────────────────────────────────────
# 标识符/连接串
# ─────────────────────────────────────────────────────────────
def check_ident(name: str, *, what: str = "标识符") -> str:
    """校验并返回一个可安全插进 Cypher 的标识符。

    Raises:
        ValueError: 名字不合法（含空格、反引号、分号等）。
    """
    text = str(name or "")
    if not _IDENT.match(text):
        raise ValueError(f"{what} 非法：{text!r}（只允许字母/数字/下划线，且不以数字开头）")
    return text


def quote(name: str) -> str:
    """反引号包裹（调用前已 :func:`check_ident`）。"""
    return "`" + check_ident(name) + "`"


def mask_uri(uri: str) -> str:
    """隐去连接串里的口令（``bolt://user:pass@host`` → ``bolt://user:***@host``）。"""
    text = str(uri or "")
    if "@" not in text:
        return text
    head, _, tail = text.partition("@")
    if "//" not in head:
        return text
    scheme, _, cred = head.rpartition("//")
    if ":" not in cred:
        return text
    user = cred.split(":", 1)[0]
    return f"{scheme}//{user}:***@{tail}"


def is_loopback(uri: str) -> bool:
    """连接串是否指向回环地址（生产环境导入导出要拦住）。"""
    text = str(uri or "")
    host = text.split("//")[-1].split("@")[-1].split("/")[0].split(":")[0]
    return host in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


# ─────────────────────────────────────────────────────────────
# 数据源解析（复用项目唯一的解析层）
# ─────────────────────────────────────────────────────────────
def bootstrap() -> None:
    """把仓库根塞进 ``sys.path``，让 ``skills._shared`` 可导入（工具可从任意 cwd 跑）。"""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


def resolve_target(
    *,
    uri: str | None = None,
    user: str | None = None,
    password: str | None = None,
    database: str | None = None,
    allow_loopback: bool = False,
) -> dict[str, Any]:
    """解析 Neo4j 连接参数。

    优先级：**显式参数 > 环境变量 > 环境 profile > 基础 JSON > 内置默认**，
    与 ``skills/_shared/jac_datasource.py`` 完全一致（生产漏配环境变量时会
    fail-fast，而不是静默连上本机空库）。

    Returns:
        ``{"uri","user","password","database","env","source",...}``
    """
    bootstrap()
    from skills._shared import jac_datasource  # noqa: PLC0415

    res = jac_datasource.resolve("neo4j")
    values = dict(res.values)
    if uri:
        values["uri"] = uri
    if user:
        values["user"] = user
    if password is not None:
        values["password"] = password
    if database:
        values["database"] = database
    values.setdefault("max_connection_pool_size", 32)

    explicit = bool(uri or user or password is not None or database)
    if not explicit and not allow_loopback:
        # 走 assert_target：JAC_ENV=prod 时目标是回环地址直接抛 ConfigError
        jac_datasource.assert_target(res)
    elif is_loopback(str(values.get("uri") or "")) and not allow_loopback:
        raise RuntimeError(
            "目标 Neo4j 是回环地址（127.0.0.1/localhost）。\n"
            "  生产环境请用 JAC_NEO4J_URI 指定真实地址；\n"
            "  确实要连本机测试库时加 --allow-loopback。"
        )

    return {
        "uri": str(values.get("uri") or ""),
        "user": str(values.get("user") or ""),
        "password": str(values.get("password") or ""),
        "database": str(values.get("database") or "neo4j") or "neo4j",
        "pool_size": int(values.get("max_connection_pool_size") or 32),
        "env": res.env,
        "source": res.source,
        "sources": dict(res.sources),
    }


def open_driver(target: Mapping[str, Any]):
    """建 Neo4j driver（调用方负责 ``close()``）。"""
    from neo4j import GraphDatabase  # noqa: PLC0415

    if not target.get("user"):
        raise RuntimeError(
            "缺少 Neo4j 用户名：设置 JAC_NEO4J_USER，"
            "或在 config/env/{env}/db_config.json 的 neo4j.user 填值"
        )
    return GraphDatabase.driver(
        str(target["uri"]),
        auth=(str(target["user"]), str(target["password"])),
        max_connection_pool_size=int(target.get("pool_size") or 32),
    )


def open_session(driver, target: Mapping[str, Any]):
    """打开指定 database 的 session。"""
    return driver.session(database=str(target.get("database") or "neo4j"))


def server_info(session) -> dict[str, Any]:
    """服务端版本与 edition（写进 manifest，便于现场核对）。"""
    info: dict[str, Any] = {}
    try:
        rec = session.run(
            "CALL dbms.components() YIELD name, versions, edition "
            "RETURN name, versions[0] AS version, edition LIMIT 1"
        ).single()
        if rec:
            info = {"product": rec["name"], "version": rec["version"], "edition": rec["edition"]}
    except Exception as exc:  # noqa: BLE001 - 老版本没有该过程时不该阻断导出
        info = {"error": f"{type(exc).__name__}: {exc}"}
    return info


# ─────────────────────────────────────────────────────────────
# 主键推断
# ─────────────────────────────────────────────────────────────
def detect_keys(session) -> dict[str, list[str]]:
    """从目标库的 **UNIQUENESS 约束** 推断 ``{label: [属性...]}``。

    Neo4j 5 用 ``SHOW CONSTRAINTS``；4.x 无该语句时退回 ``db.constraints()``
    （已弃用但能读），都失败则返回空表（交给字典启发式）。
    """
    keys: dict[str, list[str]] = {}
    try:
        rows = session.run(
            "SHOW CONSTRAINTS YIELD labelsOrTypes, properties, type "
            "WHERE type IN ['UNIQUENESS', 'NODE_PROPERTY_UNIQUENESS'] "
            "RETURN labelsOrTypes AS labels, properties AS props"
        )
        for rec in rows:
            labels = rec["labels"] or []
            props = [str(p) for p in (rec["props"] or [])]
            if len(labels) != 1 or not props:
                continue
            try:
                name = check_ident(labels[0], what="约束标签")
                [check_ident(p, what="约束属性") for p in props]
            except ValueError:
                continue
            keys.setdefault(name, props)
    except Exception:  # noqa: BLE001 - 无权限/老版本
        pass
    if keys:
        return keys

    try:  # Neo4j 4.x 兜底
        for item in session.run("CALL db.constraints()"):
            text = str(item.get("description") or "")
            m = re.match(r"CONSTRAINT .*? FOR \(n:(\w+)\) ASSERT n\.(\w+) IS UNIQUE", text)
            if m:
                keys.setdefault(m.group(1), [m.group(2)])
    except Exception:  # noqa: BLE001
        pass
    return keys


def indexed_first_columns(session) -> dict[str, list[str]]:
    """从等值索引推断候选键（约束缺失时的第二来源）。"""
    out: dict[str, list[str]] = {}
    try:
        rows = session.run(
            "SHOW INDEXES YIELD labelsOrTypes, properties, owningConstraint, type "
            "WHERE owningConstraint IS NULL AND type IN ['RANGE', 'TEXT', 'POINT', 'LOOKUP'] "
            "RETURN labelsOrTypes AS labels, properties AS props"
        )
        for rec in rows:
            labels = rec["labels"] or []
            props = [str(p) for p in (rec["props"] or [])]
            if len(labels) == 1 and props:
                out.setdefault(str(labels[0]), props)
    except Exception:  # noqa: BLE001
        pass
    return out


def dictionary_keys() -> dict[str, list[str]]:
    """从 ``dict/graph_dictionary.json`` 猜主键（离线可用，不连库）。

    只对 ``labels[].properties`` 里出现过的字段做启发式挑选，避免凭空造键。
    """
    path = ROOT / "dict" / "graph_dictionary.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    labels = doc.get("labels") if isinstance(doc, dict) else None
    if not isinstance(labels, dict):
        return {}
    out: dict[str, list[str]] = {}
    for label, spec in labels.items():
        props = [str(p) for p in ((spec or {}).get("properties") or [])]
        if not props:
            continue
        for cand in KEY_CANDIDATES:
            if cand in props:
                out[str(label)] = [cand]
                break
        else:
            # 末端 *_code 也当候选（area_code/system_code… 已在候选表里全列了）
            code_like = [p for p in props if p.endswith("_code")]
            if len(code_like) == 1:
                out[str(label)] = code_like
    return out


def merge_keys(*sources: Mapping[str, list[str]]) -> dict[str, list[str]]:
    """按顺序合并多份 ``{label: keys}``，**先出现的优先**。"""
    out: dict[str, list[str]] = {}
    for src in sources:
        for label, props in (src or {}).items():
            if label not in out and props:
                out[label] = [str(p) for p in props]
    return out


# ─────────────────────────────────────────────────────────────
# 属性编码
# ─────────────────────────────────────────────────────────────
_NEO4J_TEMPORAL = (datetime, date, _time, timedelta)


def encode_value(value: Any) -> Any:
    """把 Neo4j 返回的 Python 值转成可 JSON 化表示。

    本项目的图谱属性**全是字符串**（``valueType`` 实测 100% ``STRING``），
    这里额外覆盖时间/时长/空间点，是为了以后加了数值或日期属性不至于导出失败。
    """
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, datetime):
        return {"__type__": "datetime", "__value__": value.isoformat()}
    if isinstance(value, date):
        return {"__type__": "date", "__value__": value.isoformat()}
    if isinstance(value, _time):
        return {"__type__": "time", "__value__": value.isoformat()}
    if isinstance(value, timedelta):
        return {"__type__": "duration", "__value__": str(value)}
    if isinstance(value, (list, tuple)):
        return [encode_value(v) for v in value]
    if isinstance(value, Mapping):
        return {str(k): encode_value(v) for k, v in value.items()}
    # Point 等专有类型：str() 是唯一稳定表示
    return {"__type__": type(value).__name__, "__value__": str(value)}


def encode_props(props: Mapping[str, Any] | None) -> dict[str, Any]:
    """节点/关系属性整体编码。"""
    return {str(k): encode_value(v) for k, v in (props or {}).items()}


def decode_value(value: Any) -> Any:
    """:func:`encode_value` 的逆操作（无法还原的类型保持字符串并留痕）。"""
    if isinstance(value, list):
        return [decode_value(v) for v in value]
    if isinstance(value, Mapping):
        if "__type__" in value and "__value__" in value and len(value) == 2:
            kind = str(value["__type__"])
            raw = value["__value__"]
            try:
                if kind == "datetime":
                    return datetime.fromisoformat(str(raw))
                if kind == "date":
                    return date.fromisoformat(str(raw))
                if kind == "time":
                    return _time.fromisoformat(str(raw))
            except ValueError:
                return str(raw)
            return str(raw)  # duration / Point 等：以字符串写入并保留原样
        return {str(k): decode_value(v) for k, v in value.items()}
    return value


def decode_props(props: Mapping[str, Any] | None) -> dict[str, Any]:
    return {str(k): decode_value(v) for k, v in (props or {}).items()}


# ─────────────────────────────────────────────────────────────
# 文件读写
# ─────────────────────────────────────────────────────────────
def open_writer(path: Path, *, compress: bool = True):
    """打开 dump 写入流（按扩展名决定是否 gzip）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if compress:
        return gzip.open(path, "wt", encoding="utf-8", compresslevel=6)
    return path.open("w", encoding="utf-8")


def open_reader(path: Path):
    """打开 dump 读取流（``.gz`` 走 gzip，其余按纯文本）。"""
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open("r", encoding="utf-8")


def write_line(handle, obj: Mapping[str, Any]) -> None:
    handle.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    handle.write("\n")


def iter_lines(handle) -> Iterator[dict[str, Any]]:
    """逐行解析 JSONL；空行跳过，非法行抛 ``ValueError``（带行号）。"""
    for lineno, line in enumerate(handle, 1):
        text = line.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"第 {lineno} 行不是合法 JSON：{exc}") from exc
        if not isinstance(obj, dict):
            raise ValueError(f"第 {lineno} 行不是 JSON 对象")
        yield obj


def sha256_file(path: Path, *, chunk: int = 1 << 20) -> str:
    """分块计算 sha256（大文件不占内存）。"""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def human_size(num: int | float) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f}{unit}" if unit != "B" else f"{int(value)}B"
        value /= 1024
    return f"{value:.1f}GB"


def resolve_labels(
    available: Iterable[str],
    *,
    include: Iterable[str] | None = None,
    exclude: Iterable[str] | None = None,
    prefix: str | None = None,
) -> list[str]:
    """按 ``--label`` / ``--exclude-label`` / ``--prefix`` 过滤标签列表。

    显式 ``--label`` 里写了库里不存在的标签时**直接报错** —— 静默忽略会让人
    以为「导出成功但少了一半数据」。
    """
    names = sorted(set(available))
    wanted = [str(x) for x in (include or []) if str(x).strip()]
    if wanted:
        missing = [w for w in wanted if w not in names]
        if missing:
            raise ValueError(
                f"标签不存在：{missing}\n可用标签：{names}"
            )
        names = wanted
    if prefix:
        names = [n for n in names if n.startswith(prefix)]
    drop = {str(x) for x in (exclude or []) if str(x).strip()}
    return [n for n in names if n not in drop]


__all__ = [
    "FORMAT", "VERSION", "KEY_CANDIDATES", "ROOT", "log", "warn",
    "check_ident", "quote", "mask_uri", "is_loopback",
    "bootstrap", "resolve_target", "open_driver", "open_session", "server_info",
    "detect_keys", "indexed_first_columns", "dictionary_keys", "merge_keys",
    "encode_value", "encode_props", "decode_value", "decode_props",
    "open_writer", "open_reader", "write_line", "iter_lines",
    "sha256_file", "human_size", "resolve_labels",
]

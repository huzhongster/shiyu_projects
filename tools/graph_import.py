#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 graph_export 导出的 dump **导入**到 Neo4j（可跨环境重建图谱）。

本文件**自带全部底座**，不 import ``tools/`` 下任何其它文件：只把
``graph_import.py`` 拷到目标机器（装了 ``neo4j`` 驱动即可）就能单独运行。

连接参数优先级
--------------
``--uri/--user/--password/--database``
> ``JAC_NEO4J_URI / JAC_NEO4J_USER / JAC_NEO4J_PASSWORD / JAC_NEO4J_DATABASE /
JAC_NEO4J_POOL_SIZE``
> ``JAC_DB_CONFIG`` 指向的 JSON（``{"neo4j": {...}}`` 或扁平结构）
> 内置默认（``bolt://localhost:7687`` / 用户 ``neo4j`` / 库 ``neo4j``）

导入是 **幂等** 的：节点按业务主键 ``MERGE``，关系按「两端节点 + 类型」``MERGE``，
同一份文件重复导入只会更新属性、不会产生重复节点/重复关系。所以：

* 目标库只缺一部分 → 直接导入补齐；
* 目标库是空库 → 直接导入，等价于「重建图谱」；
* 目标库脏了想重来 → ``--wipe``（清空后导入，需要 ``--yes`` 二次确认）。

用法
----
::

    # 1) 先离线体检（不连库）：文件结构、端点完整性、计数
    python tools/graph_import.py out/graph_dump/graph-test-xxx.jsonl.gz --dry-run

    # 2) 正式导入（幂等，已存在的会被匹配而不是复制）
    python tools/graph_import.py out/graph_dump/graph-test-xxx.jsonl.gz

    # 3) 清空后重建（危险，必须 --yes）
    python tools/graph_import.py dump.jsonl.gz --wipe --yes

    # 4) 只核对目标库现有规模，不写数据
    python tools/graph_import.py dump.jsonl.gz --verify-only

    # 5) 只导入涂装域子图
    python tools/graph_import.py dump.jsonl.gz --label-prefix Paint

安全设计
--------
1. **主键优先取 dump 里的 ``meta.keys``**（源库的 UNIQUENESS 约束），而不是目标库
   的约束 —— 目标库是新库时还没有约束，靠它才能 MERGE 到同一个节点，而不是每个
   节点建两条。
2. **标识符白名单校验**（本文件内 :func:`_check_ident`）：dump 是外部文件，
   标签/关系类型/属性名要拼进 Cypher，一律拒绝带反引号/分号/空格的输入。
3. **``--wipe`` 必须配合 ``--yes``**，且默认只在事务批里删（``IN TRANSACTIONS``），
   不会一条语句删几百万节点把堆打爆。
4. **关系端点用本会话内的 ``elementId`` 映射**（``nid -> elementId``）。dump 里的
   ``nid`` 只在文件内有意义，绝不能拿它去 ``MATCH`` 数据。
5. **端点没解析出来的关系逐条计数并报错**，不会静默丢掉。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time as _time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Mapping, Sequence

# ─────────────────────────────────────────────────────────────
# 内联底座（原 tools/graph_dump.py 的必需子集）
# 目的：本文件不依赖 tools/ 下任何其它文件，可单独拷走运行。
# ─────────────────────────────────────────────────────────────
#: 归档格式标识（导入端会校验，防止把别的东西喂进来）
FORMAT = "jac-graph-dump"
#: 格式版本（不兼容变更时 +1）
VERSION = 1

#: 合法 Cypher 标识符（防注入：dump 是外部输入，按不可信数据处理）
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,254}$")

#: 连接内置默认（全部可被环境变量/显式参数覆盖）
NEO4J_DEFAULTS: dict[str, Any] = {
    "uri": "bolt://localhost:7687",
    "user": "neo4j",
    "password": "",
    "database": "neo4j",
    "max_connection_pool_size": 32,
}

#: 配置键 → 环境变量名
_ENV_VARS: dict[str, str] = {
    "uri": "JAC_NEO4J_URI",
    "user": "JAC_NEO4J_USER",
    "password": "JAC_NEO4J_PASSWORD",
    "database": "JAC_NEO4J_DATABASE",
    "max_connection_pool_size": "JAC_NEO4J_POOL_SIZE",
}


def _log(msg: str = "") -> None:
    """统一输出（带 ``[graph]`` 前缀，方便和容器日志一起 grep）。"""
    print(f"[graph] {msg}", flush=True)


def _warn(msg: str) -> None:
    print(f"[graph][warn] {msg}", flush=True)


def _check_ident(name: str, *, what: str = "标识符") -> str:
    """校验并返回可安全插进 Cypher 的标识符。

    Raises:
        ValueError: 名字不合法（含空格、反引号、分号等）。
    """
    text = str(name or "")
    if not _IDENT.match(text):
        raise ValueError(f"{what} 非法：{text!r}（只允许字母/数字/下划线，且不以数字开头）")
    return text


def _quote(name: str) -> str:
    """反引号包裹（调用前已校验，不会注入）。"""
    return "`" + _check_ident(name) + "`"


def _mask_uri(uri: str) -> str:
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


def _is_loopback(uri: str) -> bool:
    """连接串是否指向回环地址（生产环境要拦住）。"""
    text = str(uri or "")
    host = text.split("//")[-1].split("@")[-1].split("/")[0].split(":")[0]
    return host in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


@dataclass
class _Resolved:
    values: dict[str, Any]
    env: str
    source: str
    sources: dict[str, str]


def _env_name() -> str:
    return (os.environ.get("JAC_ENV")
            or os.environ.get("JAC_ENVIRONMENT")
            or "dev")


def _load_config_doc() -> dict[str, Any]:
    """可选：读取 ``JAC_DB_CONFIG`` 指向的 JSON（缺省返回空表，不报错）。

    支持 ``{"neo4j": {...}}`` 与扁平 ``{"uri": ...}`` 两种结构。
    """
    path_text = os.environ.get("JAC_DB_CONFIG")
    if not path_text:
        return {}
    path = Path(path_text).expanduser()
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _warn(f"配置文件读不了，忽略：{path}（{type(exc).__name__}: {exc}）")
        return {}
    return doc if isinstance(doc, dict) else {}


def _resolve_neo4j_values() -> _Resolved:
    """按优先级合并：内置默认 → 配置文件 → 环境变量。"""
    env = _env_name()
    values = dict(NEO4J_DEFAULTS)
    sources: dict[str, str] = {}

    doc = _load_config_doc()
    section = doc.get("neo4j") if isinstance(doc.get("neo4j"), dict) else doc
    if isinstance(section, dict):
        for key in values:
            val = section.get(key)
            if val not in (None, ""):
                values[key] = val
                sources[key] = "config"

    for key, var in _ENV_VARS.items():
        val = os.environ.get(var)
        if val not in (None, ""):
            values[key] = val
            sources[key] = f"env:{var}"

    if any(s.startswith("env:") for s in sources.values()):
        source = "env"
    elif any(s == "config" for s in sources.values()):
        source = "config"
    else:
        source = "default"

    return _Resolved(values=values, env=env, source=source, sources=sources)


def _assert_target(res: _Resolved) -> None:
    """生产环境禁止连回环地址；连接串为空直接 fail-fast。"""
    uri = str(res.values.get("uri") or "")
    if not uri:
        raise RuntimeError("未配置 Neo4j 连接串：设置 JAC_NEO4J_URI 或 JAC_DB_CONFIG")
    if res.env.lower() in {"prod", "production"} and _is_loopback(uri):
        raise RuntimeError(
            f"生产环境（JAC_ENV={res.env}）的目标 Neo4j 是回环地址：{uri}\n"
            "  请用 JAC_NEO4J_URI 指向真实地址；本机测试库请加 --allow-loopback。"
        )


def _resolve_target(
    *,
    uri: str | None = None,
    user: str | None = None,
    password: str | None = None,
    database: str | None = None,
    allow_loopback: bool = False,
) -> dict[str, Any]:
    """解析 Neo4j 连接参数（显式参数 > 环境变量 > 配置文件 > 内置默认）。"""
    res = _resolve_neo4j_values()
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
        _assert_target(res)
    elif _is_loopback(str(values.get("uri") or "")) and not allow_loopback:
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
        "source": "cli" if explicit else res.source,
        "sources": dict(res.sources),
    }


def _open_driver(target: Mapping[str, Any]):
    """建 Neo4j driver（调用方负责 ``close()``）。"""
    from neo4j import GraphDatabase  # noqa: PLC0415 - 只有真正连库才需要驱动

    if not target.get("user"):
        raise RuntimeError("缺少 Neo4j 用户名：设置 JAC_NEO4J_USER，或用 --user 显式传入")
    return GraphDatabase.driver(
        str(target["uri"]),
        auth=(str(target["user"]), str(target["password"])),
        max_connection_pool_size=int(target.get("pool_size") or 32),
    )


def _open_session(driver, target: Mapping[str, Any]):
    """打开指定 database 的 session。"""
    return driver.session(database=str(target.get("database") or "neo4j"))


def _server_info(session) -> dict[str, Any]:
    """服务端版本与 edition（写进日志，便于现场核对）。"""
    try:
        rec = session.run(
            "CALL dbms.components() YIELD name, versions, edition "
            "RETURN name, versions[0] AS version, edition LIMIT 1"
        ).single()
        if rec:
            return {
                "product": rec["name"],
                "version": rec["version"],
                "edition": rec["edition"],
            }
        return {}
    except Exception as exc:  # noqa: BLE001 - 老版本没有该过程时不该阻断导入
        return {"error": f"{type(exc).__name__}: {exc}"}


def _decode_value(value: Any) -> Any:
    """把 dump 里的 ``{"__type__","__value__"}`` 包装还原（不可还原的保持字符串）。"""
    if isinstance(value, list):
        return [_decode_value(v) for v in value]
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
            return str(raw)  # duration / Point 等：以字符串写入
        return {str(k): _decode_value(v) for k, v in value.items()}
    return value


def _decode_props(props: Mapping[str, Any] | None) -> dict[str, Any]:
    return {str(k): _decode_value(v) for k, v in (props or {}).items()}


def _open_reader(path: Path):
    """打开 dump 读取流（``.gz`` 走 gzip，其余按纯文本）。"""
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8")
    return path.open("r", encoding="utf-8")


def _iter_lines(handle):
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


def _sha256_file(path: Path, *, chunk: int = 1 << 20) -> str:
    """分块计算 sha256（大文件不占内存）。"""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _resolve_labels(
    available: Iterable[str],
    *,
    include: Iterable[str] | None = None,
    exclude: Iterable[str] | None = None,
    prefix: str | None = None,
) -> list[str]:
    """按 ``--label`` / ``--exclude-label`` / ``--label-prefix`` 过滤标签。

    显式 ``--label`` 写了库里不存在的标签时**直接报错** —— 静默忽略会让人
    以为「导入成功但少了一半数据」。
    """
    names = sorted(set(available))
    wanted = [str(x) for x in (include or []) if str(x).strip()]
    if wanted:
        missing = [w for w in wanted if w not in names]
        if missing:
            raise ValueError(f"标签不存在：{missing}\n可用标签：{names}")
        names = wanted
    if prefix:
        names = [n for n in names if n.startswith(prefix)]
    drop = {str(x) for x in (exclude or []) if str(x).strip()}
    return [n for n in names if n not in drop]


#: 供下方导入逻辑使用的命名空间（保持原有 ``gd.xxx`` 调用形态不变）
gd = SimpleNamespace(
    FORMAT=FORMAT,
    VERSION=VERSION,
    log=_log,
    warn=_warn,
    check_ident=_check_ident,
    quote=_quote,
    mask_uri=_mask_uri,
    is_loopback=_is_loopback,
    resolve_target=_resolve_target,
    open_driver=_open_driver,
    open_session=_open_session,
    server_info=_server_info,
    decode_value=_decode_value,
    decode_props=_decode_props,
    open_reader=_open_reader,
    iter_lines=_iter_lines,
    sha256_file=_sha256_file,
    resolve_labels=_resolve_labels,
)

DEFAULT_BATCH = 500


# ─────────────────────────────────────────────────────────────
# 读取与校验
# ─────────────────────────────────────────────────────────────
def read_dump(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """一次性读入 dump（9k 节点量级完全放得下）。

    Returns:
        ``(meta, nodes, rels)``

    Raises:
        ValueError: 格式/版本不对、缺 meta、``nid`` 重复、关系端点不存在。
    """
    if not path.exists():
        raise ValueError(f"文件不存在：{path}")
    nodes: list[dict[str, Any]] = []
    rels: list[dict[str, Any]] = []
    meta: dict[str, Any] | None = None
    seen_nid: set[str] = set()

    with gd.open_reader(path) as handle:
        for obj in gd.iter_lines(handle):
            kind = obj.get("t")
            if kind == "meta":
                if meta is not None:
                    raise ValueError("dump 里出现了多行 meta（只允许第 1 行）")
                meta = obj
                if obj.get("format") != gd.FORMAT:
                    raise ValueError(
                        f"格式不匹配：{obj.get('format')!r}，期望 {gd.FORMAT!r}。"
                        "这不是本工具导出的文件。"
                    )
                if int(obj.get("version") or 0) != gd.VERSION:
                    raise ValueError(
                        f"格式版本不兼容：文件 {obj.get('version')}，本工具 {gd.VERSION}。"
                        "请用与导出端相同版本的工具导入。"
                    )
            elif kind == "node":
                nid = str(obj.get("nid"))
                if nid in seen_nid:
                    raise ValueError(f"nid 重复：{nid}（文件已损坏）")
                seen_nid.add(nid)
                nodes.append(obj)
            elif kind == "rel":
                rels.append(obj)
            else:
                raise ValueError(f"未知行类型：{kind!r}")
    if meta is None:
        raise ValueError("dump 缺少 meta 行（文件被截断或不是本工具产物）")

    dangling = 0
    for rel in rels:
        if str(rel.get("from")) not in seen_nid or str(rel.get("to")) not in seen_nid:
            dangling += 1
    if dangling:
        raise ValueError(
            f"{dangling} 条关系的端点 nid 不在文件里，文件已损坏。"
            " 可用 --skip-dangling 强制忽略这些关系。"
        )
    return meta, nodes, rels


def verify_manifest(path: Path) -> str | None:
    """若同目录有 ``.manifest.json``，比对数据文件的 sha256。

    路径两种命名都认：``x.jsonl.gz.manifest.json`` 与 ``x.jsonl.manifest.json``。
    """
    candidates = [path.parent / (path.name + ".manifest.json")]
    if path.name.endswith(".gz"):
        candidates.append(path.with_suffix("").with_suffix(".manifest.json"))
    candidates.append(path.with_suffix(".manifest.json"))
    manifest = next((p for p in candidates if p.exists()), None)
    if manifest is None:
        return None
    try:
        doc = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        gd.warn(f"清单文件读不了，跳过校验：{manifest}")
        return None
    expect = str(doc.get("sha256") or "")
    if not expect:
        return None
    actual = gd.sha256_file(path)
    if expect != actual:
        raise ValueError(
            f"校验和不匹配：清单 {expect[:16]}… 文件 {actual[:16]}…"
            f"（{path.name} 被改动或损坏；确认无误可加 --no-verify 跳过）"
        )
    gd.log(f"完整性校验通过（sha256 {actual[:16]}…）")
    return expect


# ─────────────────────────────────────────────────────────────
# 导入核心
# ─────────────────────────────────────────────────────────────
def cmd_import(args: argparse.Namespace) -> int:
    started = time.time()
    path = Path(args.file).expanduser().resolve()

    # ── 离线阶段：解析 + 结构校验 + 过滤 ───────────────────────
    if not args.no_verify:
        verify_manifest(path)
    meta, nodes, rels = read_dump(path)
    gd.log(f"读取 {path.name}：meta ok，节点 {len(nodes)}，关系 {len(rels)}")

    keys_meta: dict[str, list[str]] = {
        str(k): [str(x) for x in v] for k, v in (meta.get("keys") or {}).items()
    }
    all_labels = sorted({lab for n in nodes for lab in (n.get("labels") or [])})
    for label in keys_meta:
        if label not in all_labels and label not in (meta.get("labels") or []):
            gd.warn(f"meta.keys 里的标签 {label} 在数据里没出现（忽略）")

    if args.label or args.label_prefix or args.exclude_label:
        keep = set(gd.resolve_labels(
            all_labels, include=args.label, exclude=args.exclude_label, prefix=args.label_prefix
        ))
        kept_nodes, kept_nids, dropped = [], set(), 0
        for node in nodes:
            labels = list(node.get("labels") or [])
            if any(lab in keep for lab in labels):
                kept_nodes.append(node)
                kept_nids.add(str(node.get("nid")))
            else:
                dropped += 1
        kept_rels = [r for r in rels if str(r.get("from")) in kept_nids and str(r.get("to")) in kept_nids]
        gd.log(f"标签过滤：保留节点 {len(kept_nodes)}/{len(nodes)}，关系 {len(kept_rels)}/{len(rels)}"
               f"（丢弃节点 {dropped}）")
        if not kept_nodes:
            gd.log("过滤后没有任何节点，终止")
            return 2
        nodes, rels = kept_nodes, kept_rels

    # ── dry-run：到此为止 ─────────────────────────────────────
    if args.dry_run:
        _dry_report(meta, nodes, rels, keys_meta)
        gd.log(f"干跑完成（未连库），用时 {time.time() - started:.1f}s")
        return 0

    # ── 连库 ─────────────────────────────────────────────────
    target = gd.resolve_target(
        uri=args.uri, user=args.user, password=args.password,
        database=args.database, allow_loopback=args.allow_loopback,
    )
    gd.log(f"目标 {gd.mask_uri(target['uri'])} db={target['database']} "
           f"env={target['env']} (来源 {target['source']})")

    driver = gd.open_driver(target)
    try:
        with gd.open_session(driver, target) as session:
            if args.verify_only:
                return _verify_only(session, meta, nodes, rels, started)
            return _import_session(session, meta, nodes, rels, keys_meta, args, started)
    finally:
        driver.close()


def _import_session(session, meta, nodes, rels, keys_meta, args, started) -> int:
    info = gd.server_info(session)
    gd.log(f"Neo4j {info.get('version') or '?'} ({info.get('edition') or '?'})")

    before = _counts(session)
    gd.log(f"导入前：节点 {before['nodes']} / 关系 {before['rels']}")

    # ── 1) 清空 ─────────────────────────────────────────────
    if args.wipe:
        if not args.yes:
            gd.log("--wipe 会删除目标库全部数据，必须同时加 --yes 确认。已终止。")
            return 2
        gd.log("清空中（DETACH DELETE，按事务分批）…")
        _wipe(session, args.wipe_labels)
        after_wipe = _counts(session)
        gd.log(f"清空后：节点 {after_wipe['nodes']} / 关系 {after_wipe['rels']}")

    # ── 2) 节点分组 ─────────────────────────────────────────
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    no_key: Counter[str] = Counter()
    for node in nodes:
        labels = [str(x) for x in (node.get("labels") or [])]
        if not labels:
            gd.warn(f"nid={node.get('nid')} 没有标签，跳过")
            no_key["<无标签>"] += 1
            continue
        for label in labels:
            gd.check_ident(label, what="标签")
        groups[tuple(labels)].append(node)
    label_order = sorted(groups, key=lambda t: (-len(groups[t]), t))

    # ── 3) 约束（让 MERGE 走索引，同时保证唯一性语义）────────
    if args.create_constraints:
        _ensure_constraints(session, keys_meta, sorted({labels[0] for labels in groups}))

    # ── 4) 节点 ─────────────────────────────────────────────
    id_map: dict[str, str] = {}
    created_nodes = 0
    for labels in label_order:
        rows = groups[labels]
        key = keys_meta.get(labels[0])
        if key:
            need = set(key)
            keyed = [r for r in rows if need <= set(r.get("props") or {})]
            keyless = [r for r in rows if not need <= set(r.get("props") or {})]
            if keyed:
                _merge_by_key(session, labels, key, keyed, id_map, args)
            if keyless:
                no_key[labels[0]] += len(keyless)
                _create_without_key(session, labels, keyless, id_map, args)
        else:
            no_key[labels[0]] += len(rows)
            _create_without_key(session, labels, rows, id_map, args)
        created_nodes += len(rows)
        gd.log(f"  节点 {':'.join(labels)} {len(rows)}"
               f"{'' if key else '  ← 无业务键，按 CREATE 写入'}")

    if no_key and args.on_no_key == "create":
        gd.warn(
            "以下标签没有业务键，按 CREATE 写入（重复导入会产生重复节点，"
            f"可改用 --on-no-key skip）：{dict(no_key)}"
        )

    gd.log(f"节点写入完成，nid→elementId 映射 {len(id_map)}/{len(nodes)}")

    # ── 5) 关系 ─────────────────────────────────────────────
    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unresolved = 0
    unresolved_examples: list[str] = []
    for rel in rels:
        src = id_map.get(str(rel.get("from")))
        dst = id_map.get(str(rel.get("to")))
        if src is None or dst is None:
            unresolved += 1
            if len(unresolved_examples) < 5:
                unresolved_examples.append(
                    f"{rel.get('type')}({rel.get('from')}→{rel.get('to')})"
                )
            continue
        by_type[str(rel.get("type"))].append({"s": src, "t": dst, "p": gd.decode_props(rel.get("props"))})

    written_rels = 0
    for rel_type, rows in by_type.items():
        gd.check_ident(rel_type, what="关系类型")
        written_rels += _merge_rels(session, rel_type, rows, args)
        gd.log(f"  关系 [:{rel_type}] {len(rows)}")

    if unresolved:
        gd.warn(f"{unresolved} 条关系的端点节点没写成功，已跳过；样例 {unresolved_examples}")
        if args.strict:
            return 3

    after = _counts(session)
    created = after["nodes"] - before["nodes"]
    created_r = after["rels"] - before["rels"]
    gd.log("─" * 56)
    gd.log(f"节点：处理 {created_nodes}，库内 {before['nodes']} → {after['nodes']}（新增 {created}）")
    gd.log(f"关系：处理 {written_rels}，库内 {before['rels']} → {after['rels']}（新增 {created_r}）")
    expect_nodes = int((meta.get("counts") or {}).get("nodes") or 0)
    expect_rels = int((meta.get("counts") or {}).get("relationships") or 0)
    if expect_nodes and after["nodes"] != expect_nodes:
        gd.warn(f"目标库节点 {after['nodes']} 与源库 {expect_nodes} 不一致"
                "（目标库可能本来就有其它数据，或用了标签过滤）")
    if expect_rels and after["rels"] != expect_rels:
        gd.warn(f"目标库关系 {after['rels']} 与源库 {expect_rels} 不一致"
                "（同上；也检查是否有端点解析失败）")
    gd.log(f"用时 {time.time() - started:.1f}s")
    return 0


def _merge_by_key(session, labels: list[str], key: list[str], rows, id_map, args) -> None:
    """按业务键 MERGE 节点，并回填 ``nid -> elementId``。"""
    first = gd.quote(labels[0])
    pattern = ", ".join(f"{gd.quote(k)}: row.p.{gd.quote(k)}" for k in key)
    set_extra = "".join(f" SET n:{gd.quote(x)}" for x in labels[1:])
    cypher = (
        f"UNWIND $rows AS row "
        f"MERGE (n:{first} {{{pattern}}}) "
        "SET n += row.p"
        f"{set_extra} "
        "RETURN row.n AS nid, elementId(n) AS eid"
    )
    for chunk in _chunks(rows, args.batch):
        payload = [{"n": str(r.get("nid")), "p": gd.decode_props(r.get("props"))} for r in chunk]
        for rec in session.run(cypher, rows=payload):
            id_map[str(rec["nid"])] = rec["eid"]


def _create_without_key(session, labels: list[str], rows, id_map, args) -> None:
    """没有业务键的标签：``CREATE`` + 全属性覆盖（``--on-no-key skip`` 时跳过）。"""
    if args.on_no_key == "skip":
        gd.warn(f"跳过无键标签 {labels} 的 {len(rows)} 个节点（--on-no-key skip）")
        return
    if args.on_no_key == "error":
        raise ValueError(f"标签 {labels} 没有业务键（--on-no-key error）")
    first = gd.quote(labels[0])
    set_extra = "".join(f" SET n:{gd.quote(x)}" for x in labels[1:])
    cypher = (
        f"UNWIND $rows AS row CREATE (n:{first}) "
        "SET n = row.p"
        f"{set_extra} "
        "RETURN row.n AS nid, elementId(n) AS eid"
    )
    for chunk in _chunks(rows, args.batch):
        payload = [{"n": str(r.get("nid")), "p": gd.decode_props(r.get("props"))} for r in chunk]
        for rec in session.run(cypher, rows=payload):
            id_map[str(rec["nid"])] = rec["eid"]


def _merge_rels(session, rel_type: str, rows: list[dict[str, Any]], args) -> int:
    """关系按「起止节点 elementId + 类型」MERGE。"""
    cypher = (
        "UNWIND $rows AS row "
        "MATCH (a) WHERE elementId(a) = row.s "
        "MATCH (b) WHERE elementId(b) = row.t "
        f"MERGE (a)-[r:{gd.quote(rel_type)}]->(b) "
        "RETURN count(r) AS c"
    )
    with_props = (
        "UNWIND $rows AS row "
        "MATCH (a) WHERE elementId(a) = row.s "
        "MATCH (b) WHERE elementId(b) = row.t "
        f"MERGE (a)-[r:{gd.quote(rel_type)}]->(b) "
        "SET r += row.p "
        "RETURN count(r) AS c"
    )
    done = 0
    missing = 0
    for chunk in _chunks(rows, args.batch):
        has_props = any(r.get("p") for r in chunk)
        rec = session.run(with_props if has_props else cypher, rows=chunk).single()
        got = int(rec["c"]) if rec else 0
        done += got
        missing += len(chunk) - got
    if missing:
        gd.warn(f"[{rel_type}] 有 {missing} 条关系没写进去（端点不存在）")
    return done


def _existing_uniqueness(session) -> tuple[set[str], set[tuple[str, tuple[str, ...]]]]:
    """返回目标库已有的约束名集合与 (标签, 属性元组) 集合（用于去重建约束）。"""
    names: set[str] = set()
    schemas: set[tuple[str, tuple[str, ...]]] = set()
    try:
        rows = session.run(
            "SHOW CONSTRAINTS YIELD name, labelsOrTypes, properties, type "
            "WHERE type IN ['UNIQUENESS', 'NODE_PROPERTY_UNIQUENESS'] "
            "RETURN name, labelsOrTypes AS labels, properties AS props"
        )
        for rec in rows:
            names.add(str(rec["name"]))
            labels = rec["labels"] or []
            if len(labels) == 1:
                schemas.add((str(labels[0]), tuple(sorted(str(p) for p in (rec["props"] or [])))))
    except Exception as exc:  # noqa: BLE001 - 老版本/无权限时退化为「按名字去重」
        gd.warn(f"读取现有约束失败（{type(exc).__name__}），只能按名字去重")
    return names, schemas


def _ensure_constraints(session, keys_meta: dict[str, list[str]], all_labels: Iterable[str] | None) -> None:
    """按 dump 的主键建唯一约束（幂等：已存在同名或**等价约束**则跳过）。

    Neo4j 允许同名 ``IF NOT EXISTS``，但对「同一个 (标签, 属性) 已唯一」再建一个
    不同名的等价约束会报错，所以先按 schema 比对，避免在别人的库上堆垃圾约束。
    """
    existing_names, existing_schemas = _existing_uniqueness(session)
    wanted = list(all_labels) if all_labels else list(keys_meta)
    created = 0
    skipped = 0
    for label in wanted:
        key = keys_meta.get(label)
        if not key:
            continue
        try:
            gd.check_ident(label, what="标签")
            for prop in key:
                gd.check_ident(prop, what="属性")
        except ValueError as exc:
            gd.warn(str(exc))
            continue
        if (label, tuple(sorted(key))) in existing_schemas:
            skipped += 1
            continue
        name = "jac_dump_" + label + "_" + "_".join(key)
        if name in existing_names:
            skipped += 1
            continue
        body = "(" + ", ".join(f"n.{gd.quote(p)}" for p in key) + ")" if len(key) > 1 \
            else f"n.{gd.quote(key[0])}"
        cypher = (
            f"CREATE CONSTRAINT {gd.quote(name)} IF NOT EXISTS "
            f"FOR (n:{gd.quote(label)}) REQUIRE {body} IS UNIQUE"
        )
        try:
            session.run(cypher).consume()
            created += 1
        except Exception as exc:  # noqa: BLE001 - 已有冲突数据/权限不足时不该中断导入
            gd.warn(f"建约束失败 {label}{key}：{type(exc).__name__}: {exc}")
    gd.log(f"唯一约束：新建 {created}，已有/等价 {skipped}")


def _wipe(session, labels: Iterable[str] | None) -> None:
    if labels:
        for label in labels:
            cypher = (
                f"MATCH (n:{gd.quote(label)}) "
                "CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 1000 ROWS"
            )
            session.run(cypher).consume()
            gd.log(f"  已清空 :{label}")
    else:
        session.run(
            "MATCH (n) CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 1000 ROWS"
        ).consume()


def _counts(session) -> dict[str, int]:
    rec = session.run(
        "MATCH (n) WITH count(n) AS nodes "
        "OPTIONAL MATCH ()-[r]->() RETURN nodes, count(r) AS rels"
    ).single()
    return {"nodes": int(rec["nodes"] or 0), "rels": int(rec["rels"] or 0)}


def _verify_only(session, meta, nodes, rels, started) -> int:
    """不写数据，只比对目标库规模与 dump 记录。"""
    actual = _counts(session)
    counts = meta.get("counts") or {}
    expect_nodes = int(counts.get("nodes") or len(nodes))
    expect_rels = int(counts.get("relationships") or len(rels))
    gd.log(f"dump 记录：节点 {expect_nodes} / 关系 {expect_rels}")
    gd.log(f"目标库：  节点 {actual['nodes']} / 关系 {actual['rels']}")
    ok = True
    expected: Counter[str] = Counter()
    for node in nodes:
        for label in node.get("labels") or []:
            expected[str(label)] += 1
    for label, cnt in sorted(expected.items()):
        got = session.run(f"MATCH (n:{gd.quote(label)}) RETURN count(*) AS c").single()["c"]
        mark = "✓" if got == cnt else "✗"
        if got != cnt:
            ok = False
        gd.log(f"  {mark} :{label} {got}/{cnt}")
    gd.log(f"用时 {time.time() - started:.1f}s")
    if not ok:
        gd.log("存在差异（目标库可能另有数据，或上次导入未完成）")
        return 3
    gd.log("规模一致")
    return 0


def _dry_report(meta, nodes, rels, keys_meta) -> None:
    labels: Counter[str] = Counter()
    for node in nodes:
        for label in node.get("labels") or []:
            labels[str(label)] += 1
    types: Counter[str] = Counter(str(r.get("type")) for r in rels)
    gd.log("── dump 概况 ──")
    src = meta.get("source") or {}
    gd.log(f"来源 {src.get('uri')} db={src.get('database')} env={src.get('env')} "
           f"导出时间 {meta.get('exported_at')}")
    gd.log(f"节点 {len(nodes)}，关系 {len(rels)}")
    for name, cnt in labels.most_common():
        key = keys_meta.get(name)
        gd.log(f"    (:{name}) {cnt}  主键={key or '无（将 CREATE）'}")
    for name, cnt in types.most_common():
        gd.log(f"    [:{name}] {cnt}")
    nokey = [lab for lab in labels if lab not in keys_meta]
    if nokey:
        gd.warn(f"{len(nokey)} 个标签没有业务键：{nokey}（重复导入会产生重复节点）")


def _chunks(rows: list[dict[str, Any]], size: int):
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="graph_import.py",
        description="把 graph_export.py 的 dump 导入 Neo4j（幂等，按业务键 MERGE）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python tools/graph_import.py out/graph_dump/graph-test-xxx.jsonl.gz --dry-run\n"
            "  python tools/graph_import.py out/graph_dump/graph-test-xxx.jsonl.gz\n"
            "  python tools/graph_import.py dump.jsonl.gz --wipe --yes\n"
            "  python tools/graph_import.py dump.jsonl.gz --verify-only\n"
        ),
    )
    p.add_argument("file", help="导出得到的 .jsonl.gz / .jsonl 文件")
    p.add_argument("--batch", type=int, default=DEFAULT_BATCH,
                   help=f"每批节点/关系数（默认 {DEFAULT_BATCH}）")
    p.add_argument("--wipe", action="store_true", help="导入前清空目标库（需 --yes）")
    p.add_argument("--yes", action="store_true", help="确认执行 --wipe")
    p.add_argument("--wipe-labels", action="append", default=[],
                   help="--wipe 时只清这些标签（可重复；缺省清全库）")
    p.add_argument("--dry-run", action="store_true", help="只解析文件做体检，不连库")
    p.add_argument("--verify-only", action="store_true", help="只比对目标库规模，不写数据")
    p.add_argument("--no-create-constraints", dest="create_constraints",
                   action="store_false", help="不建唯一约束（MERGE 会慢很多）")
    p.add_argument("--label", action="append", default=[], help="只导入这些标签（可重复）")
    p.add_argument("--label-prefix", default=None, help="只导入该前缀的标签，如 Paint")
    p.add_argument("--exclude-label", action="append", default=[], help="排除这些标签")
    p.add_argument("--on-no-key", choices=("create", "skip", "error"), default="create",
                   help="没有业务键的标签怎么处理（默认 create）")
    p.add_argument("--strict", action="store_true",
                   help="有端点解析失败时返回非零退出码（供流水线判断）")
    p.add_argument("--no-verify", action="store_true",
                   help="跳过同目录清单的 sha256 完整性校验")
    p.add_argument("--uri", default=None, help="覆盖 JAC_NEO4J_URI")
    p.add_argument("--user", default=None, help="覆盖 JAC_NEO4J_USER")
    p.add_argument("--password", default=None, help="覆盖 JAC_NEO4J_PASSWORD")
    p.add_argument("--database", default=None, help="覆盖 JAC_NEO4J_DATABASE")
    p.add_argument("--allow-loopback", action="store_true",
                   help="允许连 127.0.0.1/localhost（生产环境默认禁止）")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.batch <= 0:
        gd.log("--batch 必须大于 0")
        return 2
    if args.wipe and not args.yes:
        gd.log("--wipe 会删除目标库全部数据，必须同时加 --yes 确认。已终止。")
        return 2
    try:
        return cmd_import(args)
    except ValueError as exc:
        gd.log(f"文件/参数错误：{exc}")
        return 2
    except KeyboardInterrupt:
        gd.log("已中断（已提交的批次保留，可重跑同一文件继续）")
        return 130
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if "neo4j" in (type(exc).__module__ or ""):
            gd.log(f"连接/认证 Neo4j 失败：{name}: {exc}")
            gd.log("排查：端口是否放通、JAC_NEO4J_USER/PASSWORD 是否正确、库是否已启动。")
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())

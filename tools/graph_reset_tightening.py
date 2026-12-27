#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清理 Neo4j 非车门拧紧图谱，并从知识图谱快照重建 Tightening* 图。

安全约定：
* 默认 ``--dry-run`` 只读；写入必须显式 ``--execute --yes``；
* 执行前默认全量导出一份可回滚备份（``tools/graph_export.py``）；
* 只保留/重建 ``Tightening`` 前缀标签，其他业务标签（Paint* / 旧无前缀域）全部删除；
* 重建数据源与 ``/api/v1/knowledge/package`` 完全一致，保证页面与 Neo4j 同源。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config_manager import get_neo4j_config  # noqa: E402
from tools import graph_export  # noqa: E402

DEFAULT_BACKUP_DIR = ROOT / "out" / "graph_dump"
KEEP_PREFIX = "Tightening"

CATEGORY_LABELS: dict[str, str] = {
    "工序": "TighteningProcess",
    "工位": "TighteningStation",
    "拧紧点": "TighteningPoint",
    "拧紧枪": "TighteningTool",
    "拧紧程序": "TighteningProgram",
    "工艺参数": "TighteningParameter",
    "失效模式": "TighteningFailureMode",
    "控制措施": "TighteningControl",
}

ALLOWED_RELS = frozenset({
    "HAS_STATION", "OWNS_PROGRAM", "CONTROLS_PARAM", "HAS_POINT",
    "USES_TOOL", "USES_PROGRAM", "EQUIPPED_WITH", "AFFECTS",
    "OCCURS_IN", "MITIGATED_BY",
})

ALLOWED_LABELS = frozenset(CATEGORY_LABELS.values())

PROPS_WHITELIST = frozenset({
    "id", "logicalId", "key", "category", "name", "code", "process", "tool",
    "serial", "model", "maxTorque", "strategy", "unit", "dim", "rpn", "origin",
    "symbolSize", "updated_at",
})


def _log(msg: str) -> None:
    print(f"[graph-reset] {msg}", flush=True)


def _warn(msg: str) -> None:
    print(f"[graph-reset][WARN] {msg}", flush=True)


def _quote_ident(name: str) -> str:
    return "`" + str(name).replace("`", "``") + "`"


def _safe_prop(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        cleaned = [_safe_prop(v) for v in value]
        cleaned = [v for v in cleaned if v is not None]
        return cleaned or None
    return None


def _mask_uri(uri: str) -> str:
    text = str(uri or "")
    if "@" in text:
        return "bolt://***@" + text.rsplit("@", 1)[-1]
    return text


def _open_driver():
    cfg = get_neo4j_config()
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(
        cfg.uri, auth=(cfg.user, cfg.password),
        max_connection_pool_size=cfg.max_connection_pool_size,
    )
    return driver, cfg


def _label_counts(session) -> dict[str, int]:
    labels = sorted(r["label"] for r in session.run(
        "CALL db.labels() YIELD label RETURN label"
    ))
    out: dict[str, int] = {}
    for label in labels:
        row = session.run(
            f"MATCH (n:{_quote_ident(label)}) RETURN count(n) AS c"
        ).single()
        out[label] = int(row["c"]) if row else 0
    return out


def _rel_counts(session) -> dict[str, int]:
    names = sorted(r["t"] for r in session.run(
        "CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t"
    ))
    out: dict[str, int] = {}
    for name in names:
        row = session.run(
            f"MATCH ()-[r:{_quote_ident(name)}]->() RETURN count(r) AS c"
        ).single()
        out[name] = int(row["c"]) if row else 0
    return out


def _totals(session) -> dict[str, int]:
    row = session.run(
        "MATCH (n) WITH count(n) AS nodes "
        "OPTIONAL MATCH ()-[r]->() RETURN nodes, count(r) AS rels"
    ).single()
    return {"nodes": int(row["nodes"] or 0), "rels": int(row["rels"] or 0)}


def _mixed_label_nodes(session, prefix: str) -> int:
    row = session.run(
        "MATCH (n) WHERE any(l IN labels(n) WHERE l STARTS WITH $p) "
        "AND any(l IN labels(n) WHERE NOT l STARTS WITH $p) RETURN count(n) AS c",
        p=prefix,
    ).single()
    return int(row["c"] or 0) if row else 0


def _show_constraints(session) -> list[dict[str, Any]]:
    try:
        return [dict(r) for r in session.run(
            "SHOW CONSTRAINTS YIELD name, labelsOrTypes, type, properties "
            "RETURN name, labelsOrTypes, type, properties"
        )]
    except Exception as exc:  # noqa: BLE001 - 老版本/权限差异
        _warn(f"读取约束失败（跳过约束清理）：{type(exc).__name__}: {exc}")
        return []


def _show_indexes(session) -> list[dict[str, Any]]:
    try:
        return [dict(r) for r in session.run(
            "SHOW INDEXES YIELD name, labelsOrTypes, type, owningConstraint "
            "RETURN name, labelsOrTypes, type, owningConstraint"
        )]
    except Exception as exc:  # noqa: BLE001
        _warn(f"读取索引失败（跳过索引清理）：{type(exc).__name__}: {exc}")
        return []


def _is_keep_only(labels: Iterable[Any] | None, prefix: str) -> bool:
    items = [str(x) for x in (labels or []) if str(x)]
    return bool(items) and all(x.startswith(prefix) for x in items)


def _drop_foreign_schema(session, prefix: str) -> dict[str, list[str]]:
    dropped_constraints: list[str] = []
    dropped_indexes: list[str] = []
    for row in _show_constraints(session):
        labels = row.get("labelsOrTypes") or []
        name = str(row.get("name") or "").strip()
        if not name or not labels:
            continue
        if not _is_keep_only(labels, prefix):
            session.run(f"DROP CONSTRAINT {_quote_ident(name)} IF EXISTS").consume()
            dropped_constraints.append(name)
    for row in _show_indexes(session):
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        if str(row.get("type") or "").upper() == "LOOKUP":
            continue
        if row.get("owningConstraint"):
            continue  # 约束删除会一并删除其索引
        labels = row.get("labelsOrTypes") or []
        if labels and _is_keep_only(labels, prefix):
            continue
        session.run(f"DROP INDEX {_quote_ident(name)} IF EXISTS").consume()
        dropped_indexes.append(name)
    return {"constraints": dropped_constraints, "indexes": dropped_indexes}


def _delete_nodes_where(session, where: str, params: Mapping[str, Any] | None = None) -> None:
    session.run(
        f"MATCH (n) WHERE {where} "
        "CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 1000 ROWS",
        dict(params or {}),
    ).consume()


def _ensure_tightening_schema(session) -> None:
    for label in sorted(ALLOWED_LABELS):
        cname = f"tightening_{label.lower()}_id"
        try:
            session.run(
                f"CREATE CONSTRAINT {_quote_ident(cname)} IF NOT EXISTS "
                f"FOR (n:{label}) REQUIRE n.id IS UNIQUE"
            ).consume()
        except Exception as exc:  # noqa: BLE001
            _warn(f"创建约束 {cname} 失败：{type(exc).__name__}: {exc}")
    try:
        session.run(
            "CREATE INDEX tightening_tool_serial IF NOT EXISTS "
            "FOR (n:TighteningTool) ON (n.serial)"
        ).consume()
    except Exception as exc:  # noqa: BLE001
        _warn(f"创建 TighteningTool.serial 索引失败：{type(exc).__name__}: {exc}")


def _build_snapshot() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从页面同源的 knowledge.package() + FMEA 记录构建 Neo4j 写入计划。"""
    from core.cache import clear_all  # noqa: PLC0415
    from services import fmea as fmea_service  # noqa: PLC0415
    from services import knowledge  # noqa: PLC0415

    clear_all()
    pkg = knowledge.package(include_fmea=1, limit_nodes=knowledge.MAX_NODES)
    fmea_rows = fmea_service.list_records()

    fmea_by_id: dict[str, dict[str, Any]] = {}
    for row in fmea_rows:
        key = str(row.get("id") or row.get("fmId") or "").strip()
        if key:
            fmea_by_id[key] = dict(row)

    node_records: list[dict[str, Any]] = []
    logical_map: dict[str, tuple[str, str]] = {}
    for node in pkg.get("nodes") or []:
        cat = str(node.get("category") or "").strip()
        label = CATEGORY_LABELS.get(cat)
        if not label:
            raise ValueError(f"未知车门拧紧图谱分类：{cat!r}")
        logical_id = str(node.get("id") or "").strip()
        key = str(node.get("key") or "").strip()
        if not key and ":" in logical_id:
            key = logical_id.split(":", 1)[1]
        if not key:
            raise ValueError(f"节点缺少 key：{logical_id!r}")
        id_value = key
        if cat == "拧紧枪":
            id_value = str(node.get("serial") or key).strip()
        elif cat == "失效模式":
            id_value = key  # 与 services.graph_sync 的 FM-xxx 对齐

        props: dict[str, Any] = {}
        for k, v in node.items():
            if k in PROPS_WHITELIST:
                safe = _safe_prop(v)
                if safe is not None:
                    props[k] = safe
        props["id"] = id_value
        props["logicalId"] = logical_id
        props["key"] = key
        props["category"] = cat
        props["name"] = str(node.get("name") or key)
        if label == "TighteningTool":
            props["serial"] = id_value
        if label == "TighteningFailureMode":
            fm = fmea_by_id.get(key) or {}
            if fm:
                props["origin"] = str(fm.get("origin") or props.get("origin") or "base")
                props["process"] = str(fm.get("process") or props.get("process") or "")
                if fm.get("rpn") is not None:
                    props["rpn"] = int(fm.get("rpn") or 0)
                if fm.get("dim"):
                    props["dim"] = str(fm.get("dim"))
            else:
                props.setdefault("origin", "base")
        if label == "TighteningControl":
            fm = fmea_by_id.get(key) or {}
            if fm:
                props["failureModeId"] = key

        node_records.append({"label": label, "id": id_value, "props": props})
        logical_map[logical_id] = (label, id_value)

    link_records: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for link in pkg.get("links") or []:
        typ = str(link.get("type") or "").strip()
        if typ not in ALLOWED_RELS:
            raise ValueError(f"不允许的关系类型：{typ!r}")
        src = logical_map.get(str(link.get("source") or ""))
        dst = logical_map.get(str(link.get("target") or ""))
        if not src or not dst:
            raise ValueError(f"关系端点不在节点快照中：{link}")
        sig = (src[0], typ, dst[0], src[1], dst[1])
        if sig in seen:
            continue
        seen.add(sig)
        link_records.append({
            "fromLabel": src[0], "fromId": src[1],
            "toLabel": dst[0], "toId": dst[1], "type": typ,
        })
    return node_records, link_records


def _load_snapshot(session, node_records: Sequence[dict[str, Any]],
                   link_records: Sequence[dict[str, Any]]) -> None:
    grouped_nodes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in node_records:
        grouped_nodes[row["label"]].append(row)
    for label, rows in grouped_nodes.items():
        if label not in ALLOWED_LABELS:
            raise ValueError(f"非法标签：{label}")
        session.run(
            f"UNWIND $rows AS row MERGE (n:{label} {{id: row.id}}) SET n += row.props",
            rows=[{"id": r["id"], "props": r["props"]} for r in rows],
        ).consume()

    grouped_rels: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in link_records:
        grouped_rels[(row["fromLabel"], row["type"], row["toLabel"])].append(row)
    for (from_label, typ, to_label), rows in grouped_rels.items():
        if typ not in ALLOWED_RELS:
            raise ValueError(f"非法关系：{typ}")
        cy = (
            f"UNWIND $rows AS row "
            f"MATCH (a:{from_label} {{id: row.fromId}}) "
            f"MATCH (b:{to_label} {{id: row.toId}}) "
            f"MERGE (a)-[:{typ}]->(b)"
        )
        session.run(cy, rows=[{"fromId": r["fromId"], "toId": r["toId"]} for r in rows]).consume()


def _expected_counts(node_records: Sequence[Mapping[str, Any]],
                     link_records: Sequence[Sequence[Any]]) -> tuple[dict[str, int], dict[str, int]]:
    labels = Counter(str(r["label"]) for r in node_records)
    rels = Counter(str(r["type"]) for r in link_records)
    return dict(labels), dict(rels)


def _backup(cfg: Any, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    before = set(backup_dir.glob("*.manifest.json"))
    args = argparse.Namespace(
        out=str(backup_dir),
        label=[],
        label_prefix=None,
        exclude_label=[],
        no_gzip=False,
        page_size=1000,
        dry_run=False,
        uri=cfg.uri,
        user=cfg.user,
        password=cfg.password,
        database=cfg.database,
        allow_loopback=True,
    )
    _log(f"备份当前 Neo4j 全量数据 → {backup_dir}")
    rc = graph_export.export(args)
    if rc != 0:
        raise RuntimeError(f"Neo4j 备份失败（graph_export 返回 {rc}）")
    after = set(backup_dir.glob("*.manifest.json"))
    created = sorted(after - before)
    if not created:
        raise RuntimeError("备份命令成功但没有生成 manifest.json")
    manifest = created[-1]
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        counts = data.get("counts") or {}
        _log(
            "备份完成 | manifest=%s nodes=%s relationships=%s"
            % (manifest.name, counts.get("nodes", "?"), counts.get("relationships", "?"))
        )
    except Exception as exc:  # noqa: BLE001
        _warn(f"备份 manifest 读取失败：{exc}")
    return manifest


def _drift(session, expected_nodes: Mapping[str, int],
           expected_rels: Mapping[str, int], prefix: str) -> list[str]:
    actual_labels = _label_counts(session)
    actual_rels = _rel_counts(session)
    problems: list[str] = []
    foreign_labels = [k for k in actual_labels if not k.startswith(prefix)]
    foreign_rels = [k for k in actual_rels if k not in ALLOWED_RELS]
    if foreign_labels:
        problems.append(f"仍有非车门拧紧标签：{foreign_labels}")
    if foreign_rels:
        problems.append(f"仍有非允许关系类型：{foreign_rels}")
    for label, want in sorted(expected_nodes.items()):
        if actual_labels.get(label) != int(want):
            problems.append(
                f"标签 {label} 节点数 {actual_labels.get(label)} ≠ 快照 {want}"
            )
    for rel, want in sorted(expected_rels.items()):
        if actual_rels.get(rel) != int(want):
            problems.append(
                f"关系 {rel} 数量 {actual_rels.get(rel)} ≠ 快照 {want}"
            )
    return problems


def _print_plan(session, node_records, link_records, prefix: str) -> None:
    labels = _label_counts(session)
    rels = _rel_counts(session)
    totals = _totals(session)
    delete_labels = sorted(k for k in labels if not k.startswith(prefix))
    keep_labels = sorted(k for k in labels if k.startswith(prefix))
    exp_nodes, exp_rels = _expected_counts(node_records, link_records)
    _log(
        f"当前 Neo4j：节点 {totals['nodes']} / 关系 {totals['rels']} / "
        f"标签 {len(labels)} / 关系类型 {len(rels)}"
    )
    _log(f"待删除标签（{len(delete_labels)}）：{delete_labels}")
    _log(f"保留标签（{len(keep_labels)}）：{keep_labels}")
    _log(
        "重建快照：节点 %d / 关系 %d | 标签=%s | 关系=%s"
        % (len(node_records), len(link_records),
           dict(sorted(exp_nodes.items())), dict(sorted(exp_rels.items())))
    )
    mixed = _mixed_label_nodes(session, prefix)
    if mixed:
        _warn(f"发现 {mixed} 个同时带 Tightening 与非 Tightening 标签的节点，执行会中止")


def _verify(session, node_records, link_records, prefix: str) -> list[str]:
    exp_nodes, exp_rels = _expected_counts(node_records, link_records)
    problems = _drift(session, exp_nodes, exp_rels, prefix)
    constraints = _show_constraints(session)
    bad_constraints = []
    for row in constraints:
        labels = row.get("labelsOrTypes") or []
        if labels and not _is_keep_only(labels, prefix):
            bad_constraints.append(row.get("name"))
    if bad_constraints:
        problems.append(f"仍有非车门拧紧约束：{bad_constraints}")
    return problems


def _print_verify_result(problems: Sequence[str], totals: Mapping[str, int]) -> int:
    if problems:
        for item in problems:
            _warn(item)
        _log(
            f"校验失败：节点 {totals['nodes']} / 关系 {totals['rels']}，"
            f"问题 {len(problems)} 项"
        )
        return 1
    _log(f"校验通过：节点 {totals['nodes']} / 关系 {totals['rels']}，仅含车门拧紧图谱")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="graph_reset_tightening.py",
        description="清理 Neo4j 涂装/旧业务域图谱，并重建车门拧紧 Tightening* 图谱",
    )
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只读演练（默认）")
    mode.add_argument("--execute", action="store_true", help="执行清理与重建（需 --yes）")
    mode.add_argument("--verify-only", action="store_true", help="只读校验当前图是否与快照一致")
    p.add_argument("--yes", action="store_true", help="确认执行 --execute")
    p.add_argument("--backup", action="store_true", default=True, help="执行前全量备份（默认开启）")
    p.add_argument("--no-backup", dest="backup", action="store_false", help="跳过备份（不推荐）")
    p.add_argument("--backup-dir", default=str(DEFAULT_BACKUP_DIR), help="备份输出目录")
    p.add_argument("--keep-prefix", default=KEEP_PREFIX, help="保留的标签前缀，默认 Tightening")
    p.add_argument("--allow-prod", action="store_true", help="允许在 JAC_ENV=prod 下执行")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    prefix = str(args.keep_prefix or KEEP_PREFIX).strip()
    if not prefix:
        _log("--keep-prefix 不能为空")
        return 2
    env = (os.environ.get("JAC_ENV") or "dev").lower()
    if args.execute and env in ("prod", "production") and not args.allow_prod:
        _log("检测到生产环境，未加 --allow-prod，中止。")
        return 2
    try:
        driver, cfg = _open_driver()
    except Exception as exc:  # noqa: BLE001
        _log(f"连接 Neo4j 配置失败：{type(exc).__name__}: {exc}")
        return 2
    started = time.time()
    try:
        _log(
            f"目标 uri={_mask_uri(cfg.uri)} db={cfg.database} env={env} "
            f"prefix={prefix}"
        )
        with driver.session(database=cfg.database) as session:
            # 快照在删除前构建；FMEA 不可用时不执行任何破坏性操作。
            node_records, link_records = _build_snapshot()
            if args.verify_only:
                problems = _verify(session, node_records, link_records, prefix)
                return _print_verify_result(problems, _totals(session))

            _print_plan(session, node_records, link_records, prefix)
            if not args.execute:
                _log("干跑完成：未写入任何数据。执行请加 --execute --yes")
                return 0
            if not args.yes:
                _log("--execute 会删除非车门拧紧图谱并重建，必须同时加 --yes。已中止。")
                return 2
            if _mixed_label_nodes(session, prefix):
                _log("存在混合标签节点，中止以避免误删。")
                return 2
            backup_path = None
            if args.backup:
                backup_path = _backup(cfg, Path(args.backup_dir).expanduser().resolve())
            else:
                _warn("已跳过备份（--no-backup）")
            _log("清理非车门拧紧 schema/节点…")
            dropped = _drop_foreign_schema(session, prefix)
            _log(f"已删除 schema：constraints={dropped['constraints']} indexes={dropped['indexes']}")
            _delete_nodes_where(
                session, "NOT any(l IN labels(n) WHERE l STARTS WITH $prefix)",
                {"prefix": prefix},
            )
            _log("清理旧 Tightening 节点，准备按快照重建…")
            _delete_nodes_where(
                session, "any(l IN labels(n) WHERE l STARTS WITH $prefix)",
                {"prefix": prefix},
            )
            _ensure_tightening_schema(session)
            _load_snapshot(session, node_records, link_records)
            problems = _verify(session, node_records, link_records, prefix)
            rc = _print_verify_result(problems, _totals(session))
            if backup_path:
                _log(f"回滚备份：{backup_path.parent}")
                _log("回滚命令：python tools/graph_import.py <备份manifest同目录dump文件> --wipe --yes")
            if rc == 0:
                _log(f"完成，用时 {time.time() - started:.1f}s")
            return rc
    except Exception as exc:  # noqa: BLE001
        _log(f"执行失败：{type(exc).__name__}: {exc}")
        return 1
    finally:
        driver.close()


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 Neo4j 知识图谱**全量导出**成一个可移植的 dump 文件。

产出一个 ``.jsonl.gz``（格式见 :mod:`tools.graph_dump`）+ 同名
``.manifest.json``（元数据、计数、主键规则、校验和）。

为什么不用 ``neo4j-admin dump``
-------------------------------
1. ``neo4j-admin dump`` 是**整库物理备份**，只能在同版本、同 edition 上恢复，
   且必须停库；本项目要的是「拷到另一台机器 / 另一个环境」的逻辑数据。
2. 它导不出「节点用业务键、关系用端点」这种可读结构，线上核对时没法看。
3. 社区版 5.x 起 ``dump`` 已限制为只能恢复进同版本库，且容器里执行还要额外
   挂卷；本脚本只要 ``bolt://`` 可达就能跑。

用法
----
::

    # 1) 全量导出（默认写到 out/graph_dump/）
    python tools/graph_export.py

    # 2) 只导涂装域，并显式指定输出位置
    python tools/graph_export.py --label-prefix Paint -o /tmp/dump

    # 3) 只导两个标签（写错标签名会直接报错，不会静默少导）
    python tools/graph_export.py --label PaintVehicle --label PaintArea

    # 4) 先看看有多少数据、文件多大，不落盘
    python tools/graph_export.py --dry-run

    # 5) 现场从容器/机器连生产库导出
    JAC_NEO4J_URI=bolt://10.120.35.182:7687 JAC_NEO4J_USER=neo4j \\
    JAC_NEO4J_PASSWORD=*** python tools/graph_export.py -o /data/dump

设计要点
--------
* **分页按 ``elementId`` 做 keyset**，不用 ``SKIP n``：9099 个节点无所谓，
  但上了百万级 ``SKIP`` 是 O(n) 的，keyset 每页都是常数开销。
* **节点先写、关系后写**：关系行只带 ``nid``，导入端才有机会先建映射表。
* **``--label`` 过滤后，跨出过滤集的关系会被丢弃并计数**，日志里明确写出来，
  避免「导了一半关系还以为是全的」。
* **不碰 ``skills/_shared/jac_graph.validate()``**：那个是给 *查询* 用的
  跳数/规模护栏，全量导出本来就要扫全表，用裸 driver。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import graph_dump as gd  # noqa: E402

DEFAULT_OUT_DIR = gd.ROOT / "out" / "graph_dump"
DEFAULT_PAGE = 1000


# ─────────────────────────────────────────────────────────────
# 导出核心
# ─────────────────────────────────────────────────────────────
def export(args: argparse.Namespace) -> int:
    started = time.time()
    target = gd.resolve_target(
        uri=args.uri, user=args.user, password=args.password,
        database=args.database, allow_loopback=args.allow_loopback,
    )
    gd.log(f"目标 {gd.mask_uri(target['uri'])} db={target['database']} "
           f"env={target['env']} (来源 {target['source']})")

    driver = gd.open_driver(target)
    try:
        with gd.open_session(driver, target) as session:
            return _export_session(session, args, target, started)
    finally:
        driver.close()


def _export_session(session, args, target, started) -> int:
    info = gd.server_info(session)
    gd.log(f"Neo4j {info.get('version') or '?'} ({info.get('edition') or '?'})")

    all_labels = sorted(r["label"] for r in session.run("CALL db.labels() YIELD label RETURN label"))
    try:
        labels = gd.resolve_labels(
            all_labels, include=args.label, exclude=args.exclude_label, prefix=args.label_prefix
        )
    except ValueError as exc:
        gd.log(str(exc))
        return 2
    if not labels:
        gd.log("没有匹配的标签（检查 --label / --label-prefix / --exclude-label）")
        return 2
    if args.label_prefix or args.label:
        gd.log(f"按标签过滤：{len(labels)}/{len(all_labels)} 个标签 -> {labels}")
    else:
        gd.log(f"全量模式：{len(all_labels)} 个标签")

    # 主键规则（先目标库约束，再索引，再字典）——写进 manifest 给导入端复用
    keys = gd.merge_keys(
        gd.detect_keys(session),
        gd.indexed_first_columns(session),
        gd.dictionary_keys(),
    )
    missing_keys = [lab for lab in labels if lab not in keys]
    if missing_keys:
        gd.warn(f"以下标签没有可用的唯一键，导入端只能 CREATE（重跑会重复）：{missing_keys}")

    # ── 1) 节点 ────────────────────────────────────────────────
    node_count = 0
    label_counts: Counter[str] = Counter()
    label_sets: Counter[str] = Counter()
    nid_of: dict[str, str] = {}        # elementId -> nid（仅本次导出内有效）
    seen_eids: set[str] = set()        # 多标签节点会在每个标签下各命中一次，需去重
    nodes: list[dict[str, Any]] = []    # 攒够一页统一写，减少 IO 次数

    out_dir = Path(args.out).expanduser().resolve()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    stem = f"graph-{target['env']}-{stamp}"
    data_path = out_dir / f"{stem}.jsonl.gz"
    manifest_path = out_dir / f"{stem}.manifest.json"

    if args.dry_run:
        gd.log("干跑模式：只统计，不写文件")
        for label in labels:
            cnt = session.run(
                f"MATCH (n:{gd.quote(label)}) RETURN count(*) AS c"
            ).single()["c"]
            label_counts[label] = cnt
            node_count += cnt
        rel_total = 0
        rel_counts: Counter[str] = Counter()
        for label in labels:
            rows = session.run(
                f"MATCH (:{gd.quote(label)})-[r]->() RETURN type(r) AS t, count(*) AS c"
            )
            for rec in rows:
                rel_counts[rec["t"]] += rec["c"]
                rel_total += rec["c"]
        _report(node_count, label_counts, rel_total, rel_counts)
        gd.log(f"干跑完成，用时 {time.time() - started:.1f}s")
        return 0

    handle = gd.open_writer(data_path, compress=not args.no_gzip)
    try:
        gd.write_line(handle, {
            "t": "meta",
            "format": gd.FORMAT,
            "version": gd.VERSION,
            "exported_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "tool": "tools/graph_export.py",
            "source": {
                "uri": gd.mask_uri(target["uri"]),
                "database": target["database"],
                "env": target["env"],
                "neo4j": info,
            },
            "label_names": labels,
            "keys": {lab: keys[lab] for lab in labels if lab in keys},
            "page_size": args.page_size,
        })

        for label in labels:
            for rec in _iter_nodes(session, label, args.page_size):
                if rec["eid"] in seen_eids:
                    continue
                seen_eids.add(rec["eid"])
                nid = str(node_count)
                nid_of[rec["eid"]] = nid
                props = gd.encode_props(rec["props"])
                nodes.append({
                    "t": "node",
                    "nid": nid,
                    "labels": rec["labels"] or [label],
                    "props": props,
                })
                node_count += 1
                label_counts[label] += 1
                label_sets[":".join(rec["labels"] or [label])] += 1
                if len(nodes) >= args.page_size:
                    _flush(handle, nodes)
            gd.log(f"  节点 {label}: {label_counts[label]}（累计 {node_count}）")

        _flush(handle, nodes)
        gd.log(f"节点合计 {node_count}")

        # ── 2) 关系 ────────────────────────────────────────────
        rel_count = 0
        rel_counts: Counter[str] = Counter()
        skipped_filtered = 0
        skipped_dangling = 0
        rels: list[dict[str, Any]] = []
        for rec in _iter_rels(session, args.page_size):
            src = nid_of.get(rec["sid"])
            dst = nid_of.get(rec["eid"])
            if src is None or dst is None:
                if rec["sid"] in nid_of or rec["eid"] in nid_of:
                    skipped_filtered += 1   # 一端在过滤集里、另一端被排除
                else:
                    skipped_dangling += 1
                continue
            rels.append({
                "t": "rel",
                "type": rec["type"],
                "from": src,
                "to": dst,
                "props": gd.encode_props(rec["props"]),
            })
            rel_count += 1
            rel_counts[rec["type"]] += 1
            if len(rels) >= args.page_size:
                _flush(handle, rels)
        _flush(handle, rels)
    finally:
        handle.close()

    if skipped_filtered or skipped_dangling:
        gd.warn(f"关系被丢弃：跨过滤边界 {skipped_filtered} 条，端点缺失 {skipped_dangling} 条")

    # ── 3) manifest ────────────────────────────────────────────
    digest = gd.sha256_file(data_path)
    manifest = {
        "format": gd.FORMAT,
        "version": gd.VERSION,
        "exported_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "tool": "tools/graph_export.py",
        "source": {
            "uri": gd.mask_uri(target["uri"]),
            "database": target["database"],
            "env": target["env"],
            "neo4j": info,
        },
        "data_file": data_path.name,
        "data_bytes": data_path.stat().st_size,
        "sha256": digest,
        "counts": {
            "nodes": node_count,
            "relationships": rel_count,
            "relationships_skipped": skipped_filtered + skipped_dangling,
        },
        "labels": dict(sorted(label_counts.items())),
        "label_sets": dict(sorted(label_sets.items())),
        "keys": {lab: keys[lab] for lab in labels if lab in keys},
        "labels_without_key": missing_keys,
        "relationships": dict(sorted(rel_counts.items())),
        "elapsed_seconds": round(time.time() - started, 1),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / f"{data_path.name}.sha256").write_text(
        f"{digest}  {data_path.name}\n", encoding="utf-8"
    )

    _report(node_count, label_counts, rel_count, rel_counts)
    gd.log(f"数据文件 {data_path}  {gd.human_size(data_path.stat().st_size)}")
    gd.log(f"清单文件 {manifest_path}")
    gd.log(f"sha256   {digest}")
    gd.log(f"用时 {time.time() - started:.1f}s")
    gd.log(f"导入：python tools/graph_import.py {data_path}")
    return 0


def _report(node_count: int, label_counts: Counter, rel_count: int, rel_counts: Counter) -> None:
    gd.log(f"节点 {node_count} / 关系 {rel_count}")
    for name, cnt in label_counts.most_common():
        gd.log(f"    (:{name}) {cnt}")
    gd.log("  -- 关系 --")
    for name, cnt in rel_counts.most_common():
        gd.log(f"    [:{name}] {cnt}")


def _iter_nodes(session, label: str, page: int):
    """按 ``elementId`` keyset 分页拉某个标签下**所有标签集**的节点。"""
    cypher = (
        f"MATCH (n:{gd.quote(label)}) "
        "WHERE $last IS NULL OR elementId(n) > $last "
        "RETURN elementId(n) AS eid, labels(n) AS labels, properties(n) AS props "
        "ORDER BY eid LIMIT $limit"
    )
    last: str | None = None
    while True:
        batch = list(session.run(cypher, last=last, limit=page))
        if not batch:
            return
        for rec in batch:
            yield {"eid": rec["eid"], "labels": list(rec["labels"] or []), "props": dict(rec["props"] or {})}
        last = batch[-1]["eid"]
        if len(batch) < page:
            return


def _iter_rels(session, page: int):
    """全库关系按 ``elementId(r)`` keyset 分页。"""
    cypher = (
        "MATCH (a)-[r]->(b) "
        "WHERE $last IS NULL OR elementId(r) > $last "
        "RETURN elementId(r) AS rid, type(r) AS type, properties(r) AS props, "
        "       elementId(a) AS sid, elementId(b) AS eid "
        "ORDER BY rid LIMIT $limit"
    )
    last: str | None = None
    while True:
        batch = list(session.run(cypher, last=last, limit=page))
        if not batch:
            return
        for rec in batch:
            yield {
                "type": rec["type"], "props": dict(rec["props"] or {}),
                "sid": rec["sid"], "eid": rec["eid"],
            }
        last = batch[-1]["rid"]
        if len(batch) < page:
            return


def _flush(handle, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        gd.write_line(handle, row)
    rows.clear()


# ─────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="graph_export.py",
        description="导出 Neo4j 知识图谱全部数据（JSONL + manifest）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python tools/graph_export.py\n"
            "  python tools/graph_export.py --label-prefix Paint -o /data/dump\n"
            "  JAC_NEO4J_URI=bolt://10.120.35.182:7687 python tools/graph_export.py --dry-run\n"
        ),
    )
    p.add_argument("-o", "--out", default=str(DEFAULT_OUT_DIR),
                   help=f"输出目录（默认 {DEFAULT_OUT_DIR}）")
    p.add_argument("--label", action="append", default=[],
                   help="只导这些标签（可重复；写错会报错）")
    p.add_argument("--label-prefix", default=None,
                   help="只导以该前缀开头的标签，如 Paint")
    p.add_argument("--exclude-label", action="append", default=[],
                   help="排除这些标签（可重复）")
    p.add_argument("--no-gzip", action="store_true", help="不压缩，输出 .jsonl")
    p.add_argument("--page-size", type=int, default=DEFAULT_PAGE,
                   help=f"每页行数（默认 {DEFAULT_PAGE}）")
    p.add_argument("--dry-run", action="store_true", help="只统计，不写文件")
    p.add_argument("--uri", default=None, help="覆盖 JAC_NEO4J_URI")
    p.add_argument("--user", default=None, help="覆盖 JAC_NEO4J_USER")
    p.add_argument("--password", default=None, help="覆盖 JAC_NEO4J_PASSWORD")
    p.add_argument("--database", default=None, help="覆盖 JAC_NEO4J_DATABASE")
    p.add_argument("--allow-loopback", action="store_true",
                   help="允许连 127.0.0.1/localhost（生产环境默认禁止）")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.page_size <= 0:
        gd.log("--page-size 必须大于 0")
        return 2
    try:
        return export(args)
    except KeyboardInterrupt:
        gd.log("已中断（未完成的文件请删除）")
        return 130
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        module = type(exc).__module__ or ""
        if name in {"ServiceUnavailable", "AuthError", "ConfigurationError"} or "neo4j" in module:
            gd.log(f"连接/认证 Neo4j 失败：{name}: {exc}")
            gd.log("排查：端口是否放通、JAC_NEO4J_USER/PASSWORD 是否正确、库是否已启动。")
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())

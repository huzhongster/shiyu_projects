#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 ``schema/changcheng_diecast.json`` 生成人类可读的数据字典参考文档。

产物（默认写到 ``references/``）：

* ``schema-changcheng_diecast.md``          —— 参考文档本身
* ``schema-changcheng_diecast.md.sha256``   —— 新鲜度标记（记录源 schema 的 sha256）

**为什么要 sha256 标记**：schema JSON 是 ``dict/`` 的派生投影，随时可能被
``export_skill_schema.py`` 重新导出。参考文档一旦不同步，Agent 就会拿着过期的
字段说明做判断。``--check`` 用一条命令就能判定是否过期，适合放进 CI / 定时任务。

示例
----
    python3 gen_schema_doc.py                 # 生成（只在内容变化时才改动文件）
    python3 gen_schema_doc.py --check         # 只校验新鲜度，过期则退出码 1
    python3 gen_schema_doc.py --stdout        # 打到标准输出，不落盘
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

from cc_report import fmt_table                                   # noqa: E402

TZ_UTC8 = timezone(timedelta(hours=8))
SKILL_DIR = _HERE.parent
SCHEMA_FILE = SKILL_DIR / "schema" / "changcheng_diecast.json"
REF_DIR = SKILL_DIR / "references"
DOC_NAME = "schema-changcheng_diecast.md"
HASH_NAME = DOC_NAME + ".sha256"


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_schema() -> Dict[str, Any]:
    if not SCHEMA_FILE.exists():
        raise SystemExit(f"[ERROR] 找不到 schema 文件：{SCHEMA_FILE}\n"
                         f"        请先在 mqtt_project 下运行：\n"
                         f"        python3 export_skill_schema.py --install-to <本项目根>")
    return json.loads(SCHEMA_FILE.read_text(encoding="utf-8"))


def _md_table(rows: Iterable[Sequence[Any]], headers: Sequence[str]) -> str:
    return fmt_table([list(r) for r in rows], list(headers))


def _join(items: Any) -> str:
    if not items:
        return "—"
    if isinstance(items, (list, tuple)):
        return " / ".join(str(x) for x in items)
    return str(items)


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------
def render(schema: Dict[str, Any], schema_hash: str) -> str:
    meta = schema.get("_meta") or {}
    meas = schema.get("measurements") or {}
    main_name = "equipment_ts"
    main = meas.get(main_name) or {}
    out: List[str] = []
    w = out.append

    now = datetime.now(TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")

    w(f"# 长城压铸时序数据字典（参考文档）\n")
    w(f"> **本文件由脚本生成，请勿手工编辑。**  ")
    w(f"> 生成时间：{now}（UTC+8）  ")
    w(f"> 生成脚本：`skills/cc-influxdb-skill/scripts/gen_schema_doc.py`  ")
    w(f"> 源文件：`skills/cc-influxdb-skill/schema/changcheng_diecast.json`  ")
    w(f"> 源 sha256：`{schema_hash}`\n")
    w(f"真相源是长城项目 `dict/` 下的三个 JSON "
      f"（`{meta.get('sourceOfTruth', 'dict/{device_dictionary,point_dictionary,ts_mapping}.json')}`），"
      f"schema JSON 与本文档都只是**派生投影**。改口径请改 `dict/`，然后重新导出。\n")

    # 1. 概览
    counts = meta.get("counts") or {}
    w("## 1. 概览\n")
    w(_md_table([
        ["产线标识 line", schema.get("line")],
        ["bucket", schema.get("bucket")],
        ["保留天数", schema.get("retention_days")],
        ["设备数", counts.get("devices")],
        ["点位数", counts.get("points")],
        ["measurement 数", len(meas)],
    ], ["项目", "取值"]))
    w("")
    if schema.get("description"):
        w(f"{schema['description']}\n")
    if meta.get("measurementNote"):
        w(f"> ⚠️ {meta['measurementNote']}\n")
    if meta.get("timezoneNote"):
        w(f"> ⏱️ {meta['timezoneNote']}\n")

    # 2. 主表结构
    w(f"## 2. 主表 `{main_name}`\n")
    if main.get("name"):
        w(f"{main['name']}\n")
    w(f"- type：`{main.get('type')}`")
    if main.get("mqtt_topic"):
        w(f"- MQTT 主题：`{main['mqtt_topic']}`")
    w(f"- 序列数量：{main.get('series_count')}；设备数量：{main.get('device_count')}")
    w(f"- series key：`{_join(main.get('series_key'))}`")
    w("")

    w("### 2.1 Tags\n")
    w(_md_table(
        [[t.get("name"), t.get("type"), t.get("meaning") or "—", t.get("example") or "—"]
         for t in (main.get("tags") or [])],
        ["tag", "type", "含义", "示例"]))
    w("")

    w("### 2.2 Fields\n")
    w(_md_table(
        [[f.get("name"), f.get("type"), f.get("unit") or "—", f.get("meaning") or "—"]
         for f in (main.get("fields") or [])],
        ["field", "type", "单位", "含义"]))
    w("")
    if main.get("optional_fields"):
        w("**可选 field**（不是每个点都写）\n")
        w(_md_table(
            [[f.get("name"), f.get("type"), f.get("meaning") or "—"]
             for f in main["optional_fields"]],
            ["field", "type", "含义"]))
        w("")
    if main.get("join_dimensions"):
        w("### 2.3 Join 维度（不是 tag，需要时自己拼）\n")
        w(_md_table(
            [[d.get("name"), d.get("type"), d.get("source") or "—", d.get("meaning") or "—"]
             for d in main["join_dimensions"]],
            ["维度", "type", "来源", "含义"]))
        w("")
        w("> 这些维度**没有**写进时序库（写进去会让 tag 爆炸且不可修改）。"
          "需要时从 `dict/device_dictionary.json` 按 `deviceId` join。\n")

    if main.get("series_key_note"):
        w(f"> 📌 **series key 说明**：{main['series_key_note']}\n")
    if main.get("shift_note"):
        w(f"> 📌 **shift 为什么是 field**：{main['shift_note']}\n")
    if main.get("tag_immutability"):
        w(f"> 🚫 **tag 不可变**：{main['tag_immutability']}\n")

    if main.get("query_hint"):
        w("### 2.4 最小可用查询\n")
        w("```flux")
        w(str(main["query_hint"]).strip())
        w("```\n")
    if main.get("flux_shift_expr"):
        w("### 2.5 查询期现算班次\n")
        w("```flux")
        w(f'|> {main["flux_shift_expr"]}')
        w("```\n")

    # 3. 其它 measurement
    w("## 3. 其余 measurement\n")
    for name, spec in meas.items():
        if name == main_name:
            continue
        w(f"### 3.{list(meas).index(name)} `{name}`\n")
        w(f"- type：`{spec.get('type')}`")
        if spec.get("status"):
            w(f"- status：`{spec['status']}`")
        if spec.get("name"):
            w(f"- 用途：{spec['name']}")
        if spec.get("blocker"):
            w(f"- 阻塞原因：**{spec['blocker']}**")
        if spec.get("note"):
            w(f"- 补充：{spec['note']}")
        if spec.get("reserved_note"):
            w(f"- 注意：{spec['reserved_note']}")
        w("")
        if spec.get("tags"):
            w(_md_table([[t.get("name"), t.get("type"), t.get("meaning") or "—"]
                         for t in spec["tags"]], ["tag", "type", "含义"]))
            w("")
        if spec.get("fields"):
            w(_md_table([[f.get("name"), f.get("type"), f.get("meaning") or "—"]
                         for f in spec["fields"]], ["field", "type", "含义"]))
            w("")
        if spec.get("type") == "reserved":
            w("> ⏭️ 该表**当前 0 行**。任何依赖它的分析（OEE 可用率、报警 Top-N、MTBF）"
              "都必须显式声明「缺少设备状态/报警信号」，不得用其它指标替代后仍称其为该指标。\n")

    # 4. 点位清单
    catalog = main.get("series_catalog") or {}
    w("## 4. 点位清单\n")
    for dev_id, dev in catalog.items():
        pts: Dict[str, Any] = dev.get("points") or {}
        w(f"### 4.x `{dev_id}` —— {dev.get('device_name') or '—'}（{len(pts)} 个点位）\n")
        rows = []
        for code, p in pts.items():
            rows.append([
                code,
                p.get("property_name") or "—",
                p.get("data_type") or "—",
                p.get("value_mode") or "—",
                p.get("unit") or p.get("unit_candidate") or "—",
                p.get("sample_count"),
                "是" if p.get("usable_for_statistics") else "**否**",
            ])
        w(_md_table(rows, ["paramCode", "属性名（推测）", "dataType", "valueMode",
                           "单位/候选", "样本数", "可用于统计"]))
        w("")
        bad = [c for c, p in pts.items() if not p.get("usable_for_statistics")]
        if bad:
            w(f"> ⏭️ 不可用于统计的点位：`{bad}`。"
              f"它们要么全天恒定、要么全为无效哨兵，"
              f"**不能**参与波动/异常/趋势判定，也不能因为「没检出异常」就说设备正常。\n")

    # 5. 降采样
    ds = meta.get("downsample") or {}
    if ds:
        w("## 5. 降采样（1 分钟汇总）\n")
        w(_md_table([
            ["任务名", ds.get("task_name")],
            ["源", f"{ds.get('source_measurement')}（bucket `{schema.get('bucket')}`）"],
            ["目标", f"{ds.get('target_measurement')}（bucket `{ds.get('target_bucket')}`）"],
            ["字段", _join(ds.get("fields"))],
            ["窗口 / 偏移", f"{ds.get('window')} / {ds.get('offset')}"],
            ["筛选策略", ds.get("policy")],
        ], ["项目", "取值"]))
        w("")
        if ds.get("timeNote"):
            w(f"> ⏱️ {ds['timeNote']}\n")
        if ds.get("alignNote"):
            w(f"> ⏱️ {ds['alignNote']}\n")
        w("> ⚠️ 降采样表**只覆盖高频点位**（采样间隔 ≤ 30s 的那 8 个 series）。"
          "慢采样点（如 `PW_T_CYC` 1 分钟一点）根本不在里面，"
          "查它们要直接对原始表用 `aggregateWindow`。\n")

    # 6. 诚实声明
    honesty = meta.get("honesty") or {}
    if honesty:
        w("## 6. 诚实声明（不得越过的红线）\n")
        for k, v in honesty.items():
            w(f"- **{k}**：{v}")
        w("")
        w("> 这三条意味着：**不要给数值擅自加单位**、**不要判定超标**、"
          "**引用含义时注明「按属性名推测」**。\n")

    w("---\n")
    w(f"*本文档由 `gen_schema_doc.py` 从 schema JSON 生成；"
      f"源 sha256 见 `references/{HASH_NAME}`。*")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# 落盘 / 校验
# ---------------------------------------------------------------------------
def write_outputs(schema_hash: str, text: str, *, force: bool = False) -> Dict[str, Any]:
    REF_DIR.mkdir(parents=True, exist_ok=True)
    doc_path = REF_DIR / DOC_NAME
    hash_path = REF_DIR / HASH_NAME

    doc_changed = force or not doc_path.exists() or doc_path.read_text(encoding="utf-8") != text
    if doc_changed:
        doc_path.write_text(text, encoding="utf-8")
    doc_hash = sha256_of(doc_path)

    marker = (f"schema_sha256: {schema_hash}\n"
              f"schema_file: schema/changcheng_diecast.json\n"
              f"generated_at: {datetime.now(TZ_UTC8).strftime('%Y-%m-%d %H:%M:%S')}\n"
              f"doc_sha256: {doc_hash}\n")
    marker_changed = force or not hash_path.exists() or hash_path.read_text(encoding="utf-8") != marker
    if marker_changed:
        hash_path.write_text(marker, encoding="utf-8")

    return {"doc": doc_path, "marker": hash_path, "docChanged": doc_changed,
            "markerChanged": marker_changed, "docSha256": doc_hash,
            "schemaSha256": schema_hash}


def read_marker(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def check() -> int:
    if not SCHEMA_FILE.exists():
        print(f"[FAIL] 缺少 schema 文件：{SCHEMA_FILE}", file=sys.stderr)
        return 2
    cur = sha256_of(SCHEMA_FILE)
    marker = read_marker(REF_DIR / HASH_NAME)
    doc_path = REF_DIR / DOC_NAME
    if not marker or not doc_path.exists():
        print("[FAIL] 参考文档或其 sha256 标记缺失，请运行：python3 gen_schema_doc.py",
              file=sys.stderr)
        return 1
    recorded = marker.get("schema_sha256")
    if recorded != cur:
        print("[STALE] 参考文档已过期：",
              file=sys.stderr)
        print(f"  记录：{recorded}", file=sys.stderr)
        print(f"  当前：{cur}", file=sys.stderr)
        print("  请重新运行：python3 gen_schema_doc.py", file=sys.stderr)
        return 1
    print(f"[OK] 参考文档与 schema 一致（sha256 {cur[:16]}…，"
          f"生成于 {marker.get('generated_at', '?')}）")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="gen_schema_doc.py",
        description="从 schema JSON 生成数据字典参考文档 + 新鲜度标记",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--check", action="store_true", help="只校验是否过期（过期退出码 1）")
    ap.add_argument("--stdout", action="store_true", help="打到标准输出，不落盘")
    ap.add_argument("--force", action="store_true", help="强制重写文件")
    args = ap.parse_args(argv)

    if args.check:
        return check()

    schema = load_schema()
    h = sha256_of(SCHEMA_FILE)
    text = render(schema, h)

    if args.stdout:
        print(text)
        return 0

    info = write_outputs(h, text, force=args.force)
    print(f"参考文档：{info['doc']}"
          f"{'（已更新）' if info['docChanged'] else '（内容未变，保持原文件）'}")
    print(f"新鲜度标记：{info['marker']}"
          f"{'（已更新）' if info['markerChanged'] else '（未变）'}")
    print(f"源 sha256：{info['schemaSha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

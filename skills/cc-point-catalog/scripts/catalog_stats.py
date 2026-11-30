#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据字典全景统计 + 离线点位总表生成（不连数据库）。

用法
----
    python3 catalog_stats.py                 # 全景统计（md）
    python3 catalog_stats.py --fmt table     # 终端友好
    python3 catalog_stats.py --emit-doc      # 生成 references/point_catalog.md
    python3 catalog_stats.py --check-doc     # 校验总表是否与 dict/ 一致（过期退出 1）

产物 ``references/point_catalog.md`` 是**离线可读的完整点位总表**，
不依赖数据库，也不依赖 schema JSON —— 现场断网时就用它核对点位。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_dict as cd                                              # noqa: E402
from cc_cli import (add_format_args, cell, emit, fmt_num,         # noqa: E402
                    fmt_pct, note, warn)

SKILL_DIR = _HERE.parent
DOC_PATH = SKILL_DIR / "references" / "point_catalog.md"
HASH_PATH = SKILL_DIR / "references" / "point_catalog.md.sha256"


# ---------------------------------------------------------------------------
# 指纹：用 dict/ 三个文件的 sha256 判断总表是否过期
# ---------------------------------------------------------------------------
def dict_fingerprint() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for name in ("device_dictionary", "point_dictionary", "ts_mapping"):
        p = cd.paths().dict / f"{name}.json"
        if p.exists():
            h = hashlib.sha256()
            h.update(p.read_bytes())
            out[name] = h.hexdigest()
    return out


def fingerprint_text(fp: Dict[str, str]) -> str:
    return " ".join(f"{k}={v}" for k, v in sorted(fp.items()))


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------
def compute_stats() -> Dict[str, Any]:
    pts = list(cd.iter_points())
    devs = cd.all_devices()
    guards = {p["deviceId"] + "|" + p["paramCode"]: cd.guard(p) for p in pts}
    skip = {k: v for k, v in guards.items() if v["skip"]}

    units_pending = [p["paramCode"] for p in pts if not cd.effective_unit(p)["confirmed"]]
    units_candidate = [p["paramCode"] for p in pts
                       if cd.effective_unit(p)["candidate"] and not cd.effective_unit(p)["confirmed"]]
    units_none = [p["paramCode"] for p in pts
                  if not cd.effective_unit(p)["candidate"] and not cd.effective_unit(p)["confirmed"]]
    limits_pending = [p["paramCode"] for p in pts if not cd.effective_limits(p)["has_spec"]]
    meaning_pending = [p["paramCode"] for p in pts if not cd.effective_meaning(p)["confirmed"]]

    return {
        "devices": devs,
        "points": pts,
        "guards": guards,
        "skip": skip,
        "byValueMode": Counter(p.get("valueMode") for p in pts),
        "byDataType": Counter(p.get("dataType") for p in pts),
        "bySemantics": Counter(p.get("semantics") for p in pts),
        "byPhysicalQuantity": Counter(p.get("physicalQuantity") for p in pts),
        "unitsPending": units_pending,
        "unitsCandidate": units_candidate,
        "unitsNone": units_none,
        "limitsPending": limits_pending,
        "meaningPending": meaning_pending,
        "totalRows": sum(int((p.get("stats") or {}).get("count") or 0) for p in pts),
        "invalidRows": sum(int(p.get("invalidRows") or 0) for p in pts),
        "storedRows": sum(int((p.get("stats") or {}).get("count") or 0) for p in pts)
                      - sum(int(p.get("invalidRows") or 0) for p in pts),
    }


def stats_rows(st: Dict[str, Any]) -> List[List[Any]]:
    line = cd.line_info()
    summ = cd.summary()
    tr = summ.get("timeRange") or {}
    rows = [
        ["产线", f"{line.get('lineCode')} / {line.get('lineName')}（{line.get('workshop')}）"],
        ["时区", line.get("timezone")],
        ["设备数", len(st["devices"])],
        ["点位数", len(st["points"])],
        ["CSV 数据行数", st["totalRows"]],
        ["其中无效（已拒收）", st["invalidRows"]],
        ["实际入库点数", st["storedRows"]],
        ["数据时间范围（北京）", f"{tr.get('minLocal')} → {tr.get('maxLocal')}"],
        ["measurement / tags", f"{summ['storage']['measurement']} / {', '.join(summ['storage']['tags'])}"],
        ["fields", ", ".join(summ["storage"]["fields"])],
        ["拒收表", summ["storage"]["reject"]],
        ["可统计点位", len(st["points"]) - len(st["skip"])],
        ["需跳过点位", len(st["skip"])],
        ["单位未确认", f"{len(st['unitsPending'])} / {len(st['points'])}"
                     f"（其中 {len(st['unitsCandidate'])} 个有候选、{len(st['unitsNone'])} 个连候选都没有）"],
        ["规范限缺失", f"{len(st['limitsPending'])} / {len(st['points'])}"],
        ["含义未确认", f"{len(st['meaningPending'])} / {len(st['points'])}"],
        ["dict 完整性", "缺失文件：" + (", ".join(summ["missingFiles"]) or "无")],
    ]
    return rows


def _counter_table(c: Counter, key: str = "取值", val: str = "数量") -> List[List[Any]]:
    tot = sum(c.values()) or 1
    return [[k if k is not None else "（空）", v, fmt_pct(v / tot)]
            for k, v in c.most_common()]


# ---------------------------------------------------------------------------
# 生成 references/point_catalog.md
# ---------------------------------------------------------------------------
def render_doc(st: Dict[str, Any], fp: Dict[str, str]) -> str:
    L: List[str] = []
    w = L.append

    w("# 长城压铸点位总表（离线数据字典）\n")
    w("> **本文件由脚本生成，请勿手工编辑。**  ")
    w("> 生成脚本：`skills/cc-point-catalog/scripts/catalog_stats.py --emit-doc`  ")
    w("> 真相源：`dict/{device_dictionary,point_dictionary,ts_mapping}.json`  ")
    w("> 源指纹：" + "，".join(f"`{k}` = `{v[:16]}…`" for k, v in sorted(fp.items())) + "\n")
    w("本表完全离线生成，用于现场核对点位、判断可用性、确认缺失口径。")
    w("与数据库实际内容的对照请用 `cc-data-quality` 技能。\n")

    # 1 概览
    w("## 1. 概览\n")
    w(_md([[r[0], r[1]] for r in stats_rows(st)], ["项目", "值"]))
    w("")

    # 2 按设备
    w("## 2. 设备一览\n")
    rows = []
    for d in sorted(st["devices"], key=lambda x: str(x.get("workstationCode") or "")):
        dp = [p for p in st["points"] if p.get("deviceId") == d["deviceId"]]
        ok = sum(1 for p in dp if not st["guards"][p["deviceId"] + "|" + p["paramCode"]]["skip"])
        rows.append([d.get("workstationCode"), d["deviceId"], d.get("deviceName"),
                     d.get("deviceKindName"), d.get("vendor"),
                     len(dp), ok, len(dp) - ok, d.get("rowCount"), fmt_pct(d.get("rowShare"))])
    w(_md(rows, ["工位", "deviceId", "设备名", "类型", "厂商",
                 "点位数", "可统计", "需跳过", "CSV行数", "行数占比"]))
    w("")

    # 3 分布
    w("## 3. 采样模式与语义分布\n")
    w("**valueMode**\n")
    w(_md(_counter_table(st["byValueMode"]), ["valueMode", "点位数", "占比"]))
    w("")
    w("**dataType / semantics**\n")
    w(_md(_counter_table(st["byDataType"]), ["dataType", "点位数", "占比"]))
    w("")
    w(_md(_counter_table(st["bySemantics"]), ["semantics", "点位数", "占比"]))
    w("")
    w("`constant_measurement` 与 `all_invalid` 的点位**不得**进入波动类分析；")
    w("跑异常检测必须输出「⏭️ 跳过」，不能输出「0 个异常」。\n")

    # 4 口径缺失清单
    w("## 4. 口径缺失清单（必须保持缺失，不得编造）\n")
    w(f"- **单位未确认**：{len(st['unitsPending'])} 个点位，其中 "
      f"{len(st['unitsCandidate'])} 个有推断候选、{len(st['unitsNone'])} 个连候选都没有；")
    if st["unitsNone"]:
        w(f"  - 连候选都没有的：`{st['unitsNone']}`")
    w(f"- **规范限缺失**：{len(st['limitsPending'])} 个点位（lsl/usl/target 全为 null）"
      f" ⇒ 「超标/合格」判定与 Cpk **一律不可做**；")
    w(f"- **含义未确认**：{len(st['meaningPending'])} 个点位"
      f" ⇒ 引用含义须注明「按属性名推测」。\n")

    # 5 全量点位
    w("## 5. 全量点位总表\n")
    for d in sorted(st["devices"], key=lambda x: str(x.get("workstationCode") or "")):
        dp = sorted([p for p in st["points"] if p.get("deviceId") == d["deviceId"]],
                    key=lambda p: p.get("paramCode") or "")
        w(f"### 5.x `{d['deviceId']}` — {d.get('deviceName')}（{len(dp)} 点）\n")
        rows = []
        for p in dp:
            g = st["guards"][p["deviceId"] + "|" + p["paramCode"]]
            u = cd.effective_unit(p)
            s = p.get("stats") or {}
            rows.append([
                p.get("paramCode"),
                p.get("propertyName") or "—",
                p.get("category"),
                p.get("dataType"),
                p.get("valueMode"),
                (u["candidate"] or "—") if not u["confirmed"] else u["value"],
                s.get("count"),
                s.get("distinct"),
                " / ".join(fmt_num(s.get(k), 4) for k in ("min", "mean", "max")),
                "OK" if not g["skip"] else f"SKIP({g['code']})",
            ])
        w(_md(rows, ["paramCode", "属性名(推测)", "族", "dataType", "valueMode",
                     "单位(候选)", "样本数", "去重", "min / mean / max", "可用性"]))
        w("")

    # 6 已知风险
    w("## 6. 已知风险点位\n")
    w("- `PW_F_LCTR`（锁模力）：观测值上限 2.21e7，与 kN 量级严重不符，量纲待现场确认；"
      "异常检测默认关闭。")
    w("- 真空度族（`PW_P_VACC1/2`、`VI_P_ATM`、`VI_S_VAC_*`、`VI_V_EVAC`、"
      "`VI2_P_VAC_MIN`、`VACU2_V_VAC_I`）：候选单位为空（空↔bar 差 1000 倍），"
      "且多数全天恒定为 0 或全无效。")
    w("- `PW_TMP_M`（熔炉金属温度）：全天恒定为 0，疑似未接信号。")
    w("- 清洗机 `VB400/VW700/VB300/VW600`、拧紧机 `D0004144`：全天恒定，"
      "只能看配置值，不能看波动。\n")

    return "\n".join(L) + "\n"


def _md(rows: List[List[Any]], headers: List[str]) -> str:
    out = ["| " + " | ".join(cell(h) for h in headers) + " |",
           "|" + "|".join(["---"] * len(headers)) + "|"]
    if not rows:
        out.append("| " + " | ".join(["—"] * len(headers)) + " |")
    for r in rows:
        out.append("| " + " | ".join(cell(c) for c in r) + " |")
    return "\n".join(out)


def emit_doc(force: bool = False) -> int:
    st = compute_stats()
    fp = dict_fingerprint()
    text = render_doc(st, fp)
    DOC_PATH.parent.mkdir(parents=True, exist_ok=True)
    changed = force or not DOC_PATH.exists() or DOC_PATH.read_text(encoding="utf-8") != text
    if changed:
        DOC_PATH.write_text(text, encoding="utf-8")
    marker = {"generated_by": "catalog_stats.py --emit-doc",
              "dict_sha256": fp,
              "doc_sha256": hashlib.sha256(DOC_PATH.read_bytes()).hexdigest()}
    mtext = json.dumps(marker, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if force or not HASH_PATH.exists() or HASH_PATH.read_text(encoding="utf-8") != mtext:
        HASH_PATH.write_text(mtext, encoding="utf-8")
    print(f"总表：{DOC_PATH}{'（已更新）' if changed else '（内容未变）'}")
    print(f"指纹：{HASH_PATH}")
    return 0


def check_doc() -> int:
    if not DOC_PATH.exists() or not HASH_PATH.exists():
        print("[FAIL] 总表或指纹文件缺失，请运行：python3 catalog_stats.py --emit-doc",
              file=sys.stderr)
        return 1
    try:
        marker = json.loads(HASH_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        print("[FAIL] 指纹文件损坏，请重新 --emit-doc", file=sys.stderr)
        return 1
    cur_fp = dict_fingerprint()
    if marker.get("dict_sha256") != cur_fp:
        print("[STALE] dict/ 已变更，点位总表过期：", file=sys.stderr)
        for k in sorted(set(cur_fp) | set((marker.get("dict_sha256") or {}).keys())):
            old = (marker.get("dict_sha256") or {}).get(k, "—")
            new = cur_fp.get(k, "—")
            if old != new:
                print(f"  {k}: {old[:16]}… → {new[:16]}…", file=sys.stderr)
        print("  请运行：python3 catalog_stats.py --emit-doc", file=sys.stderr)
        return 1
    print("[OK] 点位总表与 dict/ 一致")
    return 0


# ---------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="catalog_stats.py",
        description="数据字典全景统计 / 离线点位总表生成",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--emit-doc", action="store_true",
                    help="生成 references/point_catalog.md 与指纹")
    ap.add_argument("--check-doc", action="store_true", help="校验总表是否与 dict/ 一致")
    ap.add_argument("--force", action="store_true", help="配合 --emit-doc 强制重写")
    add_format_args(ap)
    args = ap.parse_args(argv)

    if args.check_doc:
        return check_doc()
    if args.emit_doc:
        return emit_doc(force=args.force)

    st = compute_stats()
    headers = ["项目", "值"]
    notes = [
        f"dict 文件：缺失 {', '.join(cd.summary()['missingFiles']) or '无'}",
        "统计口径来自 dict/（离线快照），与库内实际行数的差异请用 cc-data-quality 核对",
    ]
    emit([[r[0], r[1]] for r in stats_rows(st)], headers, fmt=args.fmt, out=args.out,
         title="数据字典全景统计", notes=notes)

    if args.fmt in ("md", "table"):
        print()
        emit([[k, v, fmt_pct(v / len(st['points']))] for k, v in st["byValueMode"].most_common()],
             ["valueMode", "点位数", "占比"], fmt=args.fmt,
             title="采样模式分布")
        print()
        emit([[k, v] for k, v in st["bySemantics"].most_common()],
             ["semantics", "点位数"], fmt=args.fmt, title="语义分布")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

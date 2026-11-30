#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""压铸工艺域查询：阶段 / 点位 / 缺陷假设 / 数据可得性（完全离线）。

只读 ``dict/point_dictionary.json``，不连数据库。

用法示例
--------
    python3 domain_map.py                          # 阶段总览
    python3 domain_map.py --stage 快压射
    python3 domain_map.py --point PW_V_MA_I
    python3 domain_map.py --defect 气孔
    python3 domain_map.py --availability
    python3 domain_map.py --gaps --fmt table

退出码：0 正常；2 参数错误。
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SHARED = _HERE.parents[1] / "_shared"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

import cc_dict as cd          # noqa: E402
import cc_cli as cli          # noqa: E402

# ---------------------------------------------------------------------------
# 知识表：阶段 → 点位
# ---------------------------------------------------------------------------
STAGES = [
    ("慢压射", "低速推进排空气，决定卷气起点",
     ["RE_V_I1", "RE_V_I2", "RE_S_I1", "RE_S_I2", "RE_S_I3", "E_V_I3"]),
    ("快压射", "高速充填型腔，由内浇口速度决定",
     ["PW_V_CF", "PW_V_MA_I", "RE_V_I4", "RE_V_I5", "RE_V_I6",
      "RE_V_I7", "RE_V_I8", "RE_V_I9", "RE_S_I4", "RE_S_I5",
      "RE_S_I6", "RE_S_I7", "RE_S_I8", "RE_S_I9"]),
    ("速度压力切换", "冲头到设定位置时由速度控制切到压力控制",
     ["RE_S_TRVP_I", "RE_TR_VP_I", "RE_S_LIMVP", "RE_V_LIMVP_V",
      "RE_P_LIMVP", "RE_S_I_A"]),
    ("增压建压", "充填结束时瞬时升压补缩",
     ["AT_P_NMUL_A", "PW_P_IMMAX", "PW_P_IMR0", "PW_T_SUM",
      "RE_P_IMI1", "RE_P_IMI2", "RE_P_IMI3", "RE_T_I1", "RE_T_I2", "RE_T_I3"]),
    ("动力源", "蓄能器为压射与增压提供动力",
     ["AT_P_NACC_A1"]),
    ("真空辅助", "型腔抽真空，抑制卷气",
     ["PW_P_VACC1", "PW_P_VACC2", "VI_V_EVAC", "VI2_P_VAC_MIN",
      "VACU2_V_VAC_I", "VI_P_ATM", "VI_S_VAC_BEGIN", "VI_S_VAC_BEGIN1",
      "VI_S_VAC_BEGIN2", "VI_S_VAC_END", "VI_S_VAC_END1", "VI_S_VAC_END2"]),
    ("模具与冷却", "动模 / 定模冷却回路开关",
     ["FK_SW_DFIX", "FK_SW_DMOB"]),
    ("料饼与锁模", "料饼厚度、锁模力、压缩行程",
     ["PW_L_B", "PW_F_LCTR", "PW_S_PRE"]),
    ("熔炉温度", "金属液温度（冷隔与流动性的第一要素）",
     ["PW_TMP_M"]),
    ("节拍", "循环时间",
     ["PW_T_CYC"]),
    ("减速与压射终止", "冲头减速 / 刹车与终止位置（字典未澄清 IBR 含义）",
     ["RE_S_IBR", "RE_V_IBR", "RE_S_I19"]),
]

# ---------------------------------------------------------------------------
# 知识表：缺陷 → 相关点位（行业通用假设，本厂均无缺陷标签）
# ---------------------------------------------------------------------------
DEFECTS = [
    ("气孔", ["气孔", "卷气", "porosity"],
     "充填时卷入气体，排气与真空不足",
     ["VI_V_EVAC", "VI2_P_VAC_MIN", "VACU2_V_VAC_I",
      "RE_V_I1", "RE_V_I2", "PW_V_CF", "PW_V_MA_I"],
     "真空量 3 个全无效、慢压射设定值恒定，只有快压射 2 个速度可用"),
    ("缩孔缩松", ["缩孔", "缩松", "shrinkage"],
     "补缩不足：建压压力低或建压过晚",
     ["AT_P_NMUL_A", "PW_P_IMMAX", "PW_P_IMR0", "PW_T_SUM", "PW_L_B"],
     "5 个相关点位全部可用，是本场景最完整的一组；仍缺缺陷标签"),
    ("冷隔浇不足", ["冷隔", "浇不足", "cold", "cold shut"],
     "金属温度低、内浇口速度低、模温低",
     ["PW_V_MA_I", "PW_V_CF", "PW_TMP_M"],
     "2 个速度可用；熔炉温度一整天恒定、模温无点位"),
    ("飞边毛刺", ["飞边", "毛刺", "flash", "burr"],
     "锁模力不足、增压压力过高、分型面间隙",
     ["PW_F_LCTR", "AT_P_NMUL_A", "PW_P_IMMAX"],
     "锁模力量纲可疑（0 ~ 22097694），不可直接引用"),
    ("粘模拉伤", ["粘模", "拉伤", "粘料"],
     "模温过高、涂料失效、拔模斜度不足",
     ["FK_SW_DFIX", "FK_SW_DMOB"],
     "只有冷却开关且恒定；模温与涂料无点位"),
    ("尺寸超差", ["尺寸", "超差", "dimension"],
     "模温波动、循环时间波动、增压波动",
     ["PW_T_CYC", "AT_P_NMUL_A", "PW_S_PRE"],
     "三者可用，但没有任何尺寸检测数据"),
    ("重量偏差", ["重量", "称重", "weight"],
     "料饼厚度、增压压力、冲头位置",
     ["PW_L_B", "PW_P_IMMAX", "RE_S_I_A"],
     "三者可用，但没有称重记录"),
    ("压射卡滞", ["卡滞", "爬行", "卡"],
     "冲头速度曲线异常、蓄能器压力不足",
     ["PW_V_CF", "AT_P_NACC_A1", "RE_S_I_A"],
     "现象层可观察（唯一不完全依赖缺陷标签的条目）"),
]

GAPS = [
    ("缺陷分类计数", "所有「参数异常 → 缺陷」的因果链", "P0"),
    ("唯一工单 / 批次号", "参数窗口与产出对不上（batchId 每行唯一，只是幂等键）", "P0"),
    ("模具温度 / 冷却水温流量", "冷隔、粘模、尺寸超差的头号嫌疑无法检验", "P0"),
    ("真空度实测值", "3 个真空量为哨兵值 −10000000，气孔类无入口", "P1"),
    ("设备状态流（运行 / 停机 / 换模 / 报警）", "停机只能从循环时间反推，OEE 时间分类不可用", "P1"),
    ("工艺公差 lsl / usl / target", "78 个点位全为 null，Cpk 永不可算", "P1"),
    ("单位确认", "64 个有 unitCandidate、0 个有 unit；PW_F_LCTR 是反面教材", "P1"),
    ("压射曲线原始时基", "只有离散设定值与少量统计量，做不了真曲线分析", "P2"),
    ("涂料 / 喷涂参数", "粘模、拉伤的另一个输入", "P2"),
]

HINT = {
    "可用": "可用于统计（异常检测 / SPC / RCA）",
    "恒定": "无统计价值；一旦变化即重大事件，应由事件流处理",
    "全无效": "全部为哨兵值，任何分析都必须跳过",
    "缺失": "字典里没有这个点位",
    "样本不足": "有波动但样本太少，只做描述",
}


_IDX = None


def _index():
    """paramCode（大写）→ 点位记录，惰性建一次。"""
    global _IDX
    if _IDX is None:
        _IDX = {str(p.get("paramCode", "")).upper(): p for p in cd.iter_points()}
    return _IDX


def get(code: str):
    return _index().get(str(code).upper())


def status_of(code: str) -> str:
    """按字典元数据给点位的可得性定性。"""
    pt = get(code)
    if not pt:
        return "缺失"
    if pt.get("dataQuality") == "all_invalid":
        return "全无效"
    st = pt.get("stats") or {}
    distinct = st.get("distinct")
    count = st.get("count") or 0
    if distinct is not None and distinct <= 1:
        return "恒定"
    if count < 30:
        return "样本不足"
    return "可用"


def rng_of(code: str) -> str:
    st = (get(code) or {}).get("stats") or {}
    if st.get("min") is None:
        return "—"
    return f"{cli.fmt_num(st.get('min'), 6)} ~ {cli.fmt_num(st.get('max'), 6)}"


def count_by_status(params) -> str:
    c = Counter(status_of(p) for p in params)
    return " / ".join(f"{k} {v}" for k, v in c.most_common())


NOTES = [
    "本技能为纯知识层：不含实测结论，缺陷与参数的对应关系是行业通用假设。",
    "点位可得性由 dict/point_dictionary.json 的 dataQuality 与 stats.distinct 判定。",
]


def _stage_of(code: str) -> str:
    for name, _role, pts in STAGES:
        if any(code.upper() == x.upper() for x in pts):
            return name
    return "—"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="压铸工艺域查询（离线，只读 dict/）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="所有「缺陷 ↔ 参数」关系都是行业通用假设，本场景没有缺陷标签，不可当结论用。")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--stage", metavar="NAME", help="按阶段查（如 快压射 / 增压建压）")
    g.add_argument("--point", metavar="CODE", help="按点位查（如 PW_V_MA_I）")
    g.add_argument("--defect", metavar="NAME", help="按缺陷查（如 气孔 / 缩孔）")
    g.add_argument("--availability", action="store_true", help="点位可得性总账")
    g.add_argument("--gaps", action="store_true", help="缺失项与补齐优先级")
    ap.add_argument("--list", action="store_true", help="列出全部阶段与缺陷关键词")
    cli.add_format_args(ap, default="md")
    args = ap.parse_args(argv)

    notes = ["本技能为纯知识层：不含实测结论，缺陷与参数的对应关系是行业通用假设。",
             "点位可得性由 dict/point_dictionary.json 的 dataQuality 与 stats.distinct 判定。"]

    if args.list:
        rows = [[name, role, ", ".join(pts[:3]) + (" …" if len(pts) > 3 else ""),
                 count_by_status(pts)] for name, role, pts in STAGES]
        cli.emit(rows, ["阶段", "工艺作用", "代表点位", "可得性分布"],
                 fmt=args.fmt, out=args.out, title="工艺阶段", notes=notes)
        cli.emit([[d[0], " / ".join(d[1]), d[2]] for d in DEFECTS],
                 ["缺陷", "关键词", "通用机理"],
                 fmt=args.fmt, out=args.out, title="缺陷关键词")
        return 0

    if args.stage:
        key = args.stage.strip()
        hit = None
        for name, role, pts in STAGES:
            if key in name or name in key:
                hit = (name, role, pts)
                break
        if not hit:
            cli.die(f"没有这个阶段：{key}（用 --list 看全部阶段）", 2)
        name, role, pts = hit
        rows = []
        for code in pts:
            pt = get(code) or {}
            rows.append([code,
                         pt.get("propertyName") or "—",
                         pt.get("physicalQuantity") or "—",
                         status_of(code), rng_of(code),
                         str(pt.get("unitCandidate") or "—")])
        cli.emit(rows, ["点位", "含义", "物理量", "状态", "实测范围", "候选单位"],
                 fmt=args.fmt, out=args.out, title=f"{name}：{role}", notes=notes)
        return 0

    if args.point:
        code = args.point.strip()
        pt = get(code)
        if not pt:
            cli.die(f"字典里没有点位 {code}", 2)
        rel = [d[0] for d in DEFECTS
               if any(code.upper() == x.upper() for x in d[3])]
        sp_info = pt.get("setpointEvidence") or {}
        rows = [
            ["点位", code],
            ["含义", pt.get("propertyName") or "—"],
            ["所属设备", f"{pt.get('deviceId')} {pt.get('deviceName')}"],
            ["工艺阶段", _stage_of(code)],
            ["物理量", pt.get("physicalQuantity") or "—"],
            ["数据形态", pt.get("valueMode") or "—"],
            ["可得性", status_of(code)],
            ["统计用途", HINT.get(status_of(code), "—")],
            ["实测范围", rng_of(code)],
            ["单位", f"unit={pt.get('unit')}；候选 {pt.get('unitCandidate')}"
                     f"（{pt.get('unitCandidateBasis') or '无依据'}）"],
            ["规范限", f"lsl={pt.get('lsl')} usl={pt.get('usl')} "
                       f"target={pt.get('target')}（{pt.get('limitSource')}）"],
            ["是否设定值", f"{sp_info.get('isSetpoint')}：{sp_info.get('basis') or '—'}"],
            ["关联缺陷（假设）", " / ".join(rel) if rel else "—"],
        ]
        cli.emit(rows, ["项目", "内容"], fmt=args.fmt, out=args.out,
                 title=f"点位档案 {code}", notes=notes)
        return 0

    if args.defect:
        key = args.defect.strip().lower()
        hit = None
        for d in DEFECTS:
            if any(key == a.lower() or key in a.lower() for a in d[1]) or key in d[0].lower():
                hit = d
                break
        if not hit:
            cli.die(f"没有这个缺陷关键词：{args.defect}（用 --list 看全部关键词）", 2)
        name, _alias, mech, pts, verdict = hit
        cli.emit([["缺陷", name], ["通用机理", mech], ["参数侧结论", verdict],
                  ["本场景可验证性", "否（本场景没有任何缺陷标签）"]],
                 ["项目", "内容"], fmt=args.fmt, out=args.out,
                 title=f"{name}：假设与可得性", notes=notes)
        cli.emit([[c, (get(c) or {}).get("propertyName") or "—",
                   status_of(c), rng_of(c)] for c in pts],
                 ["相关点位", "含义", "状态", "实测范围"],
                 fmt=args.fmt, out=args.out, title="参数侧明细")
        return 0

    if args.availability:
        pts = list(_index().values())
        c = Counter(status_of(str(p.get("paramCode"))) for p in pts)
        rows = []
        for status in ("可用", "恒定", "全无效", "样本不足", "缺失"):
            if not c.get(status):
                continue
            sample = [str(p.get("paramCode")) for p in pts
                      if status_of(str(p.get("paramCode"))) == status][:6]
            rows.append([status, c[status], HINT.get(status, "—"), ", ".join(sample)])
        cli.emit(rows, ["状态", "点位数", "含义", "示例"], fmt=args.fmt, out=args.out,
                 title=f"点位可得性总账（共 {len(pts)} 个）", notes=notes)
        return 0

    if args.gaps:
        cli.emit([[a, b, p] for a, b, p in GAPS],
                 ["缺失项", "影响", "优先级"], fmt=args.fmt, out=args.out,
                 title="数据缺口与补齐优先级", notes=notes)
        return 0

    # 默认：阶段总览
    rows = []
    for name, role, pts in STAGES:
        usable = [c for c in pts if status_of(c) == "可用"]
        rows.append([name, role, len(pts), len(usable), count_by_status(pts)])
    cli.emit(rows, ["阶段", "工艺作用", "点位数", "可用", "可得性分布"],
             fmt=args.fmt, out=args.out,
             title="压铸工序阶段总览（--stage / --point / --defect 下钻）",
             notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""OCV 分档配方校验与回放。

口径来源：``skills/fmg-mes-ocv-recipe/SKILL.md``

* 配方是「按存储天数（day）分段」的区间：`[lower, upper]`，段与段必须**首尾相接且不重叠**；
* 回放公式（线性衰减）：`lower(d) = max(基准下限 - 系数 × (d - 起始天), 物理下限)`，
  `upper(d) = min(基准上限 - 系数 × (d - 起始天), 物理上限)`；
* 常见 6 类矛盾：系数为负、基准越界、下限≥上限、天数区间倒置、物理下限>物理上限、段重叠/断档。
"""
import argparse
import os
import sys

_d = os.path.dirname(os.path.abspath(__file__))
while True:
    _p = os.path.join(_d, "skills", "_shared")
    if os.path.isdir(_p):
        sys.path.insert(0, _p)
        break
    _parent = os.path.dirname(_d)
    if _parent == _d:
        break
    _d = _parent

import skillkit as K  # noqa: E402

SKILL = "fmg-mes-ocv-recipe"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("天数档重叠", "`validate` 报重叠区间（退出码 1）", "阻断", "1) 立即停用该配方版本；2) 修重叠区间后重新校验；3) 已用该配方判定的批次要复算", "工艺", "立即"),
    ("天数档断档", "`validate` 报存在未覆盖的天数", "重要", "补区间；断档期内的包按「无配方」处理，不得默认沿用上一档", "工艺", "24 小时内"),
    ("配方自相矛盾（上下限倒挂）", "`validate` 报 LSL > USL", "阻断", "停用并按工艺卡修正，倒挂配方会把好包判 NG、坏包判 OK", "工艺", "立即"),
    ("实测与复算不一致", "`replay` 偏差超过容差", "重要", "1) 核电压表精度与采集时间；2) 确认配方版本是否与产线一致", "设备 + 工艺", "24 小时内"),
    ("配方版本漂移", "现行版本号 ≠ 字典登记版本", "提示", "同步版本号，并在交接班记录里注明变更", "数据管理员", "记入周报"),
]

SQL_RECIPE = """
SELECT id AS Id, recipe_code AS RecipeCode, recipe_name AS RecipeName,
       decay_start_day AS StartDay, decay_end_day AS EndDay,
       voltage_lower_base_mv AS BaseLower, voltage_upper_mv AS BaseUpper,
       lower_decay_coeff AS DecayCoeff, voltage_lower_min_mv AS PhysicalLower,
       secondary_upper_mv AS PhysicalUpper, enabled AS IsEnabled,
       CreateTime AS EffectiveFrom
FROM Module_OcvRecipe
WHERE IsDeleted = 0
ORDER BY recipe_code, decay_start_day;
"""

SQL_OCV = """
SELECT cell_barcode, voltage, primary_voltage_range, recipe_code,
       DATEDIFF(DAY, CreateTime, calc_time) AS storage_days, CreateTime
FROM Module_CellOcvTestData
WHERE IsDeleted = 0
  AND CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01';
"""


def _band_of(rows, recipe):
    bands = []
    for row in rows:
        day_from = K.as_int(K.field(row, "StartDay", "start_day"))
        day_to = K.as_int(K.field(row, "EndDay", "end_day"))
        bands.append({
            "row": row,
            "from": day_from,
            "to": day_to,
            "base_lower": K.as_float(K.field(row, "BaseLower", "base_lower")),
            "base_upper": K.as_float(K.field(row, "BaseUpper", "base_upper")),
            "coeff": K.as_float(K.field(row, "DecayCoeff", "decay_coeff", "Coefficient")) or 0.0,
            "phys_lower": K.as_float(K.field(row, "PhysicalLower", "physical_lower")),
            "phys_upper": K.as_float(K.field(row, "PhysicalUpper", "physical_upper")),
        })
    bands.sort(key=lambda b: (b["from"] is None, b["from"]))
    return bands


def _lower_at(band, day):
    value = band["base_lower"] - band["coeff"] * max(day - (band["from"] or 0), 0)
    if band["phys_lower"] is not None:
        value = max(value, band["phys_lower"])
    return value


def _upper_at(band, day):
    value = band["base_upper"] - band["coeff"] * max(day - (band["from"] or 0), 0)
    if band["phys_upper"] is not None:
        value = min(value, band["phys_upper"])
    return value


def cmd_validate(args):
    rows = K.read_rows(args.csv)
    recipe_col = K.column(rows, "RecipeCode", "recipe_code")
    groups = {}
    for row in rows:
        groups.setdefault(str(K.field(row, recipe_col, default="(空)")).strip(), []).append(row)
    issues = []
    for recipe, items in groups.items():
        bands = _band_of(items, recipe)
        for index, band in enumerate(bands):
            tag = f"{recipe} #{index + 1}"
            if band["from"] is None or band["to"] is None:
                issues.append([tag, "天数区间缺值", "StartDay/EndDay 为空"])
                continue
            if band["coeff"] < 0:
                issues.append([tag, "系数为负", f"DecayCoeff = {K.fmt(band['coeff'], 4)}"])
            if band["from"] > band["to"]:
                issues.append([tag, "天数区间倒置", f"{band['from']} > {band['to']}"])
            if band["base_lower"] is not None and band["base_upper"] is not None \
                    and band["base_lower"] >= band["base_upper"]:
                issues.append([tag, "基准下限 ≥ 上限",
                               f"{band['base_lower']} ≥ {band['base_upper']}"])
            if band["phys_lower"] is not None and band["phys_upper"] is not None \
                    and band["phys_lower"] > band["phys_upper"]:
                issues.append([tag, "物理下限 > 物理上限",
                               f"{band['phys_lower']} > {band['phys_upper']}"])
            low = _lower_at(band, band["from"])
            high = _upper_at(band, band["from"])
            if low >= high:
                issues.append([tag, "回放区间为空", f"[{K.fmt(low, 4)}, {K.fmt(high, 4)}]"])
        for index in range(len(bands) - 1):
            current, nxt = bands[index], bands[index + 1]
            if current["to"] is None or nxt["from"] is None:
                continue
            if nxt["from"] <= current["to"]:
                issues.append([f"{recipe} #{index + 1}/#{index + 2}", "段重叠",
                               f"[{current['from']},{current['to']}] 与 [{nxt['from']},{nxt['to']}]"])
            elif nxt["from"] > current["to"] + 1:
                issues.append([f"{recipe} #{index + 1}/#{index + 2}", "段断档",
                               f"{current['to']} → {nxt['from']}"])
    print(f"# 配方校验（{len(groups)} 个配方，{len(rows)} 条分段）")
    print()
    if issues:
        print(K.md(issues[:40], ["分段", "问题", "详情"]))
        print()
        print(f"> 共 {len(issues)} 处问题，段重叠与断档会导致某些存储天数**没有可用区间**。")
    else:
        print("全部配方分段连续、无重叠，系数与上下限自洽。")
    return 1 if issues else 0


def cmd_replay(args):
    ocv_rows = K.read_rows(args.csv)
    recipe_rows = K.read_rows(args.csv_recipe)
    recipe_col_r = K.column(recipe_rows, "RecipeCode", "recipe_code")
    bands_by_recipe = {}
    for row in recipe_rows:
        bands_by_recipe.setdefault(str(K.field(row, recipe_col_r, default="")).strip(), []).append(row)
    bands_by_recipe = {k: _band_of(v, k) for k, v in bands_by_recipe.items()}

    recipe_col = K.column(ocv_rows, "recipe_code", "RecipeCode")
    day_col = K.column(ocv_rows, "storage_days", "StorageDays", "Day")
    volt_col = K.column(ocv_rows, "voltage", "Voltage")
    table = []
    no_band = 0
    for row in ocv_rows:
        recipe = str(K.field(row, recipe_col, default="")).strip()
        day = K.as_int(K.field(row, day_col))
        value = K.as_float(K.field(row, volt_col))
        if day is None or value is None:
            continue
        band = None
        for candidate in bands_by_recipe.get(recipe, []):
            if candidate["from"] is not None and candidate["to"] is not None \
                    and candidate["from"] <= day <= candidate["to"]:
                band = candidate
                break
        if band is None:
            no_band += 1
            continue
        low, high = _lower_at(band, day), _upper_at(band, day)
        judge = "OK" if low <= value <= high else ("偏低" if value < low else "偏高")
        table.append([recipe, str(day), K.fmt(value, 4),
                      f"[{K.fmt(low, 4)}, {K.fmt(high, 4)}]", judge])
    ok = sum(1 for r in table if r[4] == "OK")
    print(f"# 配方回放（{len(table)} 个电芯可回放，{no_band} 个找不到对应分段）")
    print()
    if table:
        print(K.md(table[:30], ["配方", "存储天数", "实测电压", "配方区间", "判定"]))
        print()
        print(f"* 符合配方：{ok} / {len(table)}（{K.pct(ok, len(table))}）")
    else:
        print("没有可回放的记录（检查 `recipe_code` 与 `storage_days` 列）。")
    print()
    print("> 判定为「偏高/偏低」的记录，优先核对实际存储天数是否被手工改过。")
    return 0


def cmd_sql(args):
    if args.pack in ("all", "recipe"):
        K.sql_block("配方明细取数", SQL_RECIPE,
                    ["现网配方表是 `Module_OcvRecipe`（蛇形命名单表，不存在 `Module_OcvRecipeDetail`），"
                     "字段已别名对齐；存储天数用 `DATEDIFF(DAY, CreateTime, calc_time)` 现算。"])
    if args.pack in ("all", "ocv"):
        K.sql_block("OCV 实测取数", SQL_OCV)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ocv-recipe", description="OCV 分档配方校验与回放")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("validate", help="配方分段连续性/系数/上下限校验")
    p.add_argument("--csv", required=True, help="配方分段 CSV")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("replay", help="按配方回放电芯实测电压")
    p.add_argument("--csv", required=True, help="OCV 实测 CSV")
    p.add_argument("--csv-recipe", dest="csv_recipe", required=True, help="配方分段 CSV")
    p.set_defaults(func=cmd_replay)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "校验 OCV 分档配方的分段连续性与系数自洽性，并按「按天线性衰减」公式回放实测电压，"
            "定位配方缺口与实测越界。",
            [
                ("validate --csv recipe.csv", "配方分段校验", "离线"),
                ("replay --csv ocv.csv --csv-recipe recipe.csv", "配方回放", "离线"),
                ("sql [--pack recipe|ocv]", "打印取数 SQL", "需取数"),
            ],
            tables=["Module_OcvRecipeDetail", "Module_CellOcvTestData"],
            notes=["段重叠或断档时，落在缺口里的电芯没有可用区间，回放会被跳过。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

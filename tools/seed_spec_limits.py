"""把「关键特性规格限」灌进质量模块的规格限账本，并顺手算一遍过程能力。

重灌数据之后，``conf/spec_limits.json`` 的 ``items`` 可能是空的，质量页会显示
「0 条规格 / 覆盖率 0% / 无能力快照」。这个脚本按**当前真实库**的工艺主数据
（``Pack_StationParamInfo``）与实测分布，补一套可用的规格限：

* 走 ``PUT /api/v1/quality/specifications/{table}/{column}``，让服务端自己写账本 +
  追加 ``conf/spec_limits_history.jsonl`` 留痕（revision 逐条递增），不手改 JSON。
* 幂等：重复执行只是再覆盖一次同样的值，revision 会继续涨。
* 随后对每条规格 ``POST /api/v1/quality/capability``（``persist=true``）写入能力快照，
  质量总览/能力看板/SPC 立刻有数。

规格值的来源：

1. ``Pack_StationParamInfo`` 的工位级 UCL/LCL（A/B 胶比例、焊接功率/离焦/速度、
   清洗速度等）；
2. 实测分布兜底（如极柱 Z 向偏差、水洗线速、物料消耗数），并在 note 里写清。

**已停用的旧限值不会出现在本脚本里**：`Pack_BatteryScrew.Torque/Angle`、
`Pack_GlueData.GlueWidth/Volume`、`Pack_Welding.WeldPressure`、
`Pack_PoleCleaning.CleanPower`、`Pack_WaterCleaningData.CleanDistance` 等旧 mock
全局限值无法用 ``Table.Column`` 表达工位差异/真实量纲，账本中保留为
``enabled=false`` 供追溯，不应通过本脚本恢复。

只挑「质量模块认得的数值列」：``/quality/specifications/coverage`` 的
``numeric_columns`` 来自 ``INFORMATION_SCHEMA`` 的数值类型，``Pack_BlockIntoBoxData``
的 ``BBlockForce/BBlockStroke/InBoxSpeed`` 在源库里是 ``varchar``（老 MES 常见写法），
配了规格限也不会进覆盖率统计，所以放进了 ``RETIRED`` 由脚本自动删掉。

用法::

    /root/anaconda3/envs/shiyu/bin/python tools/seed_spec_limits.py            # 灌规格 + 算能力
    /root/anaconda3/envs/shiyu/bin/python tools/seed_spec_limits.py --dry-run  # 只打印
    /root/anaconda3/envs/shiyu/bin/python tools/seed_spec_limits.py --no-capability
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE_URL = "http://127.0.0.1:8021"

#: (table, column, lsl, usl, target, unit, note)
#:
#: 全部为双侧规格；``note`` 写清出处，方便在质量页「限值出处」列直接展示。
SPECS: list[tuple[str, str, float, float, float | None, str, str]] = [
    (
        "Pack_GlueData",
        "GlueRatio",
        0.85,
        1.17,
        None,
        "体积比",
        "Pack_StationParamInfo BG013/SG012：A/B 胶比例 0.85~1.17（体积比）；旧 mock 0.24~0.46 已废弃",
    ),
    (
        "Pack_Welding",
        "WeldDefocus",
        606.8,
        607.2,
        607.0,
        "mm",
        "Pack_StationParamInfo BW003：焊接离焦量 606.8~607.2 mm；旧 mock 0.74~1.26 为换算口径",
    ),
    (
        "Pack_Welding",
        "WeldSpeed",
        95.0,
        105.0,
        None,
        "mm/s",
        "实测 95~105 mm/s；主数据按层有 100~110 / 90~100 两段，先用覆盖两段的 95~105",
    ),
    (
        "Pack_Welding",
        "WeldOuterPower",
        1500.0,
        1700.0,
        None,
        "W",
        "Pack_StationParamInfo BW004/BW005：外环激光功率 1500~1700 W",
    ),
    (
        "Pack_Welding",
        "WeldInnerPower",
        3500.0,
        3900.0,
        None,
        "W",
        "Pack_StationParamInfo BW004/BW015：内环激光功率 3500~3700（2层）/3700~3900（3层）",
    ),
    (
        "Pack_Welding",
        "WeldShieldGasFlow",
        1.0,
        5.0,
        None,
        "L/min",
        "Pack_StationParamInfo BW001：焊接保护气流量 1~5；原表 UOM 标 mm/s，使用前需现场确认单位",
    ),
    (
        "Pack_PoleAddressing",
        "TermZDev",
        -3.5,
        3.5,
        0.0,
        "mm",
        "实测极柱 Z 向偏差 -1.29~1.33 mm；沿用工程限 ±3.5 mm",
    ),
    (
        "Pack_WaterCleaningData",
        "CleanSpeed",
        175.0,
        255.0,
        200.0,
        "mm/s",
        "实测恒为 200 mm/s；沿用工程限 175~255 mm/s",
    ),
    (
        "Pack_PoleCleaning",
        "CleanSpeed",
        12900.0,
        13100.0,
        13000.0,
        "mm/s",
        "Pack_StationParamInfo P0150A-SC002：清洗速度 12900~13100 mm/s；实测恒为 13000",
    ),
    (
        "Pack_BatteryMaterial",
        "ConsumeNum",
        1.0,
        2.0,
        None,
        "PCS",
        "真实物料消耗数恒为 1 PCS；保留 1~2 作为物料计数参考",
    ),
]

#: 需要从账本里清掉的规格（列不是数值类型，配了也不进覆盖率）。
#: ``Pack_BlockIntoBoxData`` 的 BBlockForce 在源库是 varchar。
RETIRED: list[tuple[str, str]] = [("Pack_BlockIntoBoxData", "BBlockForce")]


def _request(
    base_url: str, method: str, path: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:  # 把服务端的错误体打出来，便于定位
        body = exc.read().decode("utf-8", "replace")
        raise SystemExit(f"{method} {path} -> HTTP {exc.code}: {body}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="灌入关键特性规格限并计算过程能力")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="后端地址")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写服务端")
    parser.add_argument(
        "--no-capability", action="store_true", help="只灌规格限，不算过程能力"
    )
    args = parser.parse_args(argv)

    print(f"规格限 {len(SPECS)} 条 -> {args.base_url}", flush=True)
    for table, column, lsl, usl, target, unit, note in SPECS:
        print(f"  {table}.{column}: [{lsl}, {usl}] target={target} {unit}", flush=True)
    if RETIRED:
        print("待清理:", ", ".join(f"{t}.{c}" for t, c in RETIRED), flush=True)

    if args.dry_run:
        return 0

    for table, column in RETIRED:
        try:
            _request(
                args.base_url,
                "DELETE",
                f"/api/v1/quality/specifications/{table}/{column}",
            )
            print(f"  清理 {table}.{column}", flush=True)
        except SystemExit:
            print(f"  清理 {table}.{column}（本来就没有）", flush=True)

    for table, column, lsl, usl, target, unit, note in SPECS:
        payload = {
            "lsl": lsl,
            "usl": usl,
            "target": target,
            "unit": unit,
            "note": note,
            "source": "seed",
        }
        result = _request(
            args.base_url,
            "PUT",
            f"/api/v1/quality/specifications/{table}/{column}",
            payload,
        )
        data = result.get("data") or {}
        print(
            f"  {table}.{column} -> {data.get('action')} revision={data.get('revision')}",
            flush=True,
        )

    if args.no_capability:
        print("跳过过程能力计算", flush=True)
        return 0

    for table, column, *_ in SPECS:
        result = _request(
            args.base_url,
            "POST",
            "/api/v1/quality/capability",
            {"table": table, "column": column, "persist": True},
        )
        data = result.get("data") or {}
        # 返回体是 {table, column, status, spec, overall:{n, cp, cpk, pp, ppk, ...}, ...}
        stats = data.get("overall") or {}
        print(
            f"  能力 {table}.{column}: n={stats.get('n')} cpk={stats.get('cpk')} "
            f"cp={stats.get('cp')} ppk={stats.get('ppk')}",
            flush=True,
        )

    overview = _request(args.base_url, "GET", "/api/v1/quality/overview")
    print("质量总览:", json.dumps(overview.get("data"), ensure_ascii=False)[:600], flush=True)
    dashboard = _request(args.base_url, "GET", "/api/v1/quality/capability/dashboard")
    print(
        "能力看板条数:",
        len(dashboard.get("data") or []),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""paint-anomaly-scan —— 涂装设备时序异常检测（只读）。

子命令：
    scan   单系列任意区间检测
    device 单设备全部可用六测点检测
    check  数据口径/样本量自检

算法与阈值由 ``skills/_shared/jac_ts_anomaly.py`` + ``conf/ts_anomaly_rules.json``
提供；取数与 payload 由 ``services.ts_anomaly`` 编排。本脚本不写库。
"""
from __future__ import annotations

import argparse
import pathlib
import sys

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import jac_cli  # noqa: E402


def _svc():
    from services import ts_anomaly
    return ts_anomaly


def _methods(value: str | None) -> list[str] | None:
    out = [x.strip() for x in (value or "").split(",") if x.strip()]
    return out or None


def run(args) -> dict:
    svc = _svc()
    try:
        if args.cmd == "scan":
            data = svc.detect_point(
                args.entity, args.param,
                start=args.start, end=args.end, days=getattr(args, "days", 0) or 1,
                run_state=None if args.run_state < 0 else args.run_state,
                methods=_methods(args.methods),
                baseline_days=args.baseline_days,
                include_samples=bool(args.include_samples),
                anchor=args.anchor,
            )
            return jac_cli.ok(data)
        if args.cmd == "device":
            data = svc.detect_device(
                args.code, start=args.start, end=args.end, days=getattr(args, "days", 0) or 1,
                metrics=_methods(args.metrics),
                run_state=None if args.run_state < 0 else args.run_state,
                methods=_methods(args.methods),
                include_samples=bool(args.include_samples),
                anchor=args.anchor,
            )
            return jac_cli.ok(data)
        if args.cmd == "check":
            data = svc.detect_point(
                args.entity, args.param,
                start=args.start, end=args.end, days=getattr(args, "days", 0) or 1,
                run_state=None if args.run_state < 0 else args.run_state,
                methods=["limit", "outlier"],
                baseline_days=args.baseline_days,
                anchor=args.anchor,
            )
            return jac_cli.ok({
                "entity": data.get("entity"),
                "param": data.get("param"),
                "metric": data.get("metric"),
                "label": data.get("label"),
                "unit": data.get("unit"),
                "window": data.get("window"),
                "dataWindow": data.get("dataWindow"),
                "baselineWindow": data.get("baselineWindow"),
                "n": (data.get("summary") or {}).get("n"),
                "insufficient": (data.get("summary") or {}).get("insufficient"),
                "verdict": (data.get("summary") or {}).get("verdict"),
                "notes": data.get("notes"),
            })
    except Exception as exc:  # noqa: BLE001 - 统一给模型可读错误
        return jac_cli.fail(f"{type(exc).__name__}: {exc}", kind="scan_error",
                            hint="确认 entity 是子表名、param 是列名；可用 ts_profile/ts_query 先列点位")
    return jac_cli.fail(f"未知子命令 {args.cmd}")


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("涂装设备时序异常检测（只读）", with_common=False)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="单系列任意区间检测", parents=[jac_cli.common_parent()])
    p_scan.add_argument("--entity", required=True, help="子表名，如 d_spmt02_eau103fan061_ma1")
    p_scan.add_argument("--param", required=True, help="测点列，如 vib_mm_s")
    p_scan.add_argument("--start", default="", help="起始时间 YYYY-MM-DD[ HH:MM:SS]")
    p_scan.add_argument("--end", default="", help="结束时间 YYYY-MM-DD[ HH:MM:SS]")
    p_scan.add_argument("--baseline-days", type=int, default=1, help="基线回看天数")
    p_scan.add_argument("--methods", default="", help="limit,jitter,ajit,outlier,drift,stuck")
    p_scan.add_argument("--run-state", type=int, default=1, help="1=运行样本；-1=不过滤")
    p_scan.add_argument("--include-samples", action="store_true", help="附带绘制点")
    p_scan.add_argument("--anchor", choices=["data_end", "now"], default="data_end")

    p_dev = sub.add_parser("device", help="单设备全部六测点", parents=[jac_cli.common_parent()])
    p_dev.add_argument("--code", required=True, help="子表名 / 区域/系统/设备 uid / device_code")
    p_dev.add_argument("--metrics", default="", help="TMP,CUR,SPD,VIB,UNB,BRG")
    p_dev.add_argument("--start", default="")
    p_dev.add_argument("--end", default="")
    p_dev.add_argument("--methods", default="")
    p_dev.add_argument("--run-state", type=int, default=1)
    p_dev.add_argument("--include-samples", action="store_true")
    p_dev.add_argument("--anchor", choices=["data_end", "now"], default="data_end")

    p_chk = sub.add_parser("check", help="数据口径/样本量自检", parents=[jac_cli.common_parent()])
    p_chk.add_argument("--entity", required=True)
    p_chk.add_argument("--param", required=True)
    p_chk.add_argument("--start", default="")
    p_chk.add_argument("--end", default="")
    p_chk.add_argument("--baseline-days", type=int, default=1)
    p_chk.add_argument("--run-state", type=int, default=1)
    p_chk.add_argument("--anchor", choices=["data_end", "now"], default="data_end")
    return ap


if __name__ == "__main__":
    raise SystemExit(jac_cli.main(run, parser=build_parser()))

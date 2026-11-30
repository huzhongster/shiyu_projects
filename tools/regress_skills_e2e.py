# -*- coding: utf-8 -*-
"""技能全链路回归：SQL 取数 → CSV 落盘 → 技能分析处理。

用法::

    python tools/regress_skills_e2e.py            # 全量
    python tools/regress_skills_e2e.py --only fmg-mes-spc-cpk
    python tools/regress_skills_e2e.py --keep     # 保留 tmp/regress/ 下的 CSV
    python tools/regress_skills_e2e.py --skip-db  # 只跑离线分析（用合成 CSV）

链路（每一步失败都单独记录，便于定位是取数、导出还是分析的问题）：

1. ``run_skill(name, ["sql", ...])`` 拿到技能给出的只读 SQL；
2. 用 ``subagents.core.sql_guard`` 校验 + 在真实库上执行，结果导出 CSV；
3. 用技能自己的 CSV 分析子命令处理该 CSV（每技能一条已知用例）；
4. 校验输出非空、无 ``Traceback``、含期望关键字。

脚本默认自清理（``tmp/regress/`` 下的产物会删除），``--keep`` 可保留。
"""
from __future__ import annotations

import argparse
import csv
import re
import shutil
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from core.skill_bridge import discover_skills, run_skill  # noqa: E402

OUT_DIR = PROJECT_ROOT / "tmp" / "regress"
FAIL_MARKERS = ("Traceback (most recent call last)", "SyntaxError", "ModuleNotFoundError")

SQL_BLOCK = re.compile(r"```sql\s*(.+?)```", re.S | re.I)
SELECT_START = re.compile(r"(?is)\b(with|select)\b")


# ---------------------------------------------------------------- 用例表

#: 每个技能的「取数子命令」与「CSV 分析用例」。
#: ``fetch``: 产出 SQL 的 argv；``analysis``: 消费 CSV 的 argv，
#: ``{csv}`` 会被替换成导出的 CSV 绝对路径。
CASES: dict[str, dict[str, Any]] = {
    "fmg-mes-dict": {
        "fetch": ["sql", "Pack_BatteryScrew", "--cols", "BatteryPackCode,Torque,ScrewBoltNo,FinishTime", "--top", "100"],
        "analysis": ["spc", "--csv", "{csv}", "--col", "Torque", "--lsl", "30", "--usl", "40"],
        "expect": "Cpk",
    },
    "fmg-mes-spc-cpk": {
        "fetch": ["sql", "--pack", "torque"],
        "analysis": ["analyze", "--csv", "{csv}", "--col", "Torque", "--lsl", "30", "--usl", "40", "--by", "ScrewBoltNo"],
        "expect": "",
    },
    "fmg-mes-tightening": {
        "fetch": ["sql"],
        "analysis": ["points", "--csv", "{csv}"],
        "expect": "",
    },
    "fmg-mes-welding": {
        "fetch": ["sql"],
        "analysis": ["trend", "--csv", "{csv}"],
        "expect": "",
    },
    "fmg-mes-gluing": {
        "fetch": ["sql"],
        "analysis": ["analyze", "--csv", "{csv}", "--col", "GlueWidth", "--lsl", "8", "--usl", "12"],
        "expect": "",
    },
    "fmg-mes-ocv-recipe": {
        "fetch": ["sql", "--pack", "recipe"],
        "analysis": ["validate", "--csv", "{csv}"],
        "expect": "",
    },
    "fmg-mes-oee": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-equipment": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-barcode-rule": {
        "fetch": ["sql", "--pack", "packs"],
        "analysis": ["check", "--csv", "{csv}", "--col", "BatteryPackCode"],
        "expect": "",
    },
    "fmg-mes-data-audit": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-ddl-impact": {
        "fetch": ["sql", "--table", "Pack_TestEOL"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-integration": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-lifecycle": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-material-bind": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-module-cell": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-ng-rootcause": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-permission": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-route-config": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-trace": {
        "fetch": ["sql", "--pack", "{sample_pack}"],
        "analysis": ["forward", "--csv", "{csv}"],
        "expect": "",
    },
    "fmg-mes-workorder-bom": {
        "fetch": ["sql"],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-dashboard": {
        "fetch": [],
        "analysis": [],
        "expect": "",
        "note": "看板需求包生成器（不取数）",
    },
    "fmg-mes-sql-review": {
        "fetch": [],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-scaffold": {
        "fetch": [],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-onboarding": {
        "fetch": [],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-print-label": {
        "fetch": [],
        "analysis": [],
        "expect": "",
    },
    "fmg-mes-test-quality": {
        "fetch": [],
        "analysis": [],
        "expect": "",
    },
}


# ---------------------------------------------------------------- 工具

def extract_sql(text: str) -> str:
    """从技能输出里取出第一条可执行 SELECT/CTE（去掉注释和分号尾巴）。"""
    blocks = SQL_BLOCK.findall(text)
    candidates = blocks or [text]
    for block in candidates:
        # 逐个语句切片，取第一条 SELECT/WITH
        for chunk in block.split(";"):
            chunk = chunk.strip()
            if not chunk:
                continue
            if SELECT_START.search(chunk):
                lines = [ln for ln in chunk.splitlines() if not ln.strip().startswith("--")]
                sql = "\n".join(lines).strip()
                if SELECT_START.search(sql).start() == 0 or sql.lstrip().upper().startswith(("SELECT", "WITH")):
                    return sql
    return ""


def sample_pack_code() -> str:
    """取一个真实包码，供需要参数的取数用例使用。"""
    from subagents.core import sql_guard

    data = sql_guard._execute(
        "SELECT TOP 1 BatteryPackCode FROM Pack_BatteryPackInfo WHERE IsDeleted = 0",
        max_rows=1,
        cap=1,
    )
    if data.get("ok") and data.get("rows"):
        return str(data["rows"][0][0])
    return ""


def run_fetch(name: str, argv: list[str]) -> tuple[str, str]:
    """执行取数子命令，返回 (stdout, 错误说明)。"""
    result = run_skill(name, argv, timeout_s=120)
    stdout = result.get("stdout", "")
    if not result.get("ok"):
        return "", f"kind={result.get('kind')} {(result.get('stderr') or '')[-200:]}"
    marker = next((m for m in FAIL_MARKERS if m in stdout), None)
    if marker:
        return "", f"输出含 {marker}"
    return stdout, ""


def export_csv(sql: str, path: Path, max_rows: int = 5000) -> tuple[int, list[str], str]:
    """只读执行 SQL 并导出 CSV，返回 (行数, 列名, 错误)。"""
    from subagents.core import sql_guard

    verdict = sql_guard.validate_sql(sql)
    if not getattr(verdict, "ok", False) and not (
        isinstance(verdict, dict) and verdict.get("ok")
    ):
        return 0, [], f"SQL 未通过只读校验：{verdict}"
    data = sql_guard._execute(sql, max_rows=max_rows, cap=max_rows)
    if not data.get("ok"):
        return 0, [], f"执行失败：{data.get('message')}"
    headers = data.get("headers") or []
    rows = data.get("rows") or []
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])
    return len(rows), headers, ""


# ---------------------------------------------------------------- 主流程

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="技能 SQL→CSV→分析 全链路回归")
    parser.add_argument("--only", nargs="*", default=None, help="只跑指定技能")
    parser.add_argument("--keep", action="store_true", help="保留 CSV 产物")
    parser.add_argument("--skip-db", action="store_true", help="不连库，跳过取数与导出")
    args = parser.parse_args(argv)

    skills = {s.name: s for s in discover_skills()}
    targets = sorted(skills)
    if args.only:
        targets = [n for n in targets if n in args.only]
    if not targets:
        print("没有匹配到技能")
        return 1

    if OUT_DIR.exists() and not args.keep:
        shutil.rmtree(OUT_DIR, ignore_errors=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    rows: list[list[str]] = []
    failures: list[str] = []

    try:
        for name in targets:
            case = CASES.get(name, {})
            fetch_argv = [
                str(p).replace("{sample_pack}", sample_pack_code())
                for p in (case.get("fetch") or [])
            ]
            analysis_argv = list(case.get("analysis") or [])
            expect = case.get("expect", "")

            sql_ok = "—"
            csv_ok = "—"
            rows_n = "—"
            analysis_ok = "—"
            note = ""

            csv_path = OUT_DIR / f"{name}.csv"

            if not args.skip_db and fetch_argv:
                stdout, err = run_fetch(name, fetch_argv)
                if err:
                    note = f"取数: {err}"
                    sql_ok = "✗"
                else:
                    sql = extract_sql(stdout)
                    if not sql:
                        sql_ok = "✗"
                        note = "取数: 输出里没有 SQL 代码块"
                    else:
                        sql_ok = "✓"
                        count, headers, err2 = export_csv(sql, csv_path)
                        if err2:
                            csv_ok = "✗"
                            note = f"导出: {err2}"
                        else:
                            csv_ok = "✓" if count else "空"
                            rows_n = str(count)
            elif not fetch_argv:
                sql_ok = "n/a"
                csv_ok = "n/a"
                rows_n = "n/a"
                note = case.get("note") or "无取数子命令（SOP/校验类技能）"

            if analysis_argv and csv_ok == "✓":
                cmd = [str(p).replace("{csv}", str(csv_path)) for p in analysis_argv]
                result = run_skill(name, cmd, timeout_s=180)
                out = result.get("stdout", "")
                blob = out + (result.get("stderr") or "")
                if not result.get("ok"):
                    if "样本不足" in blob or "没有可用" in blob:
                        # 样本太少的 mock 数据不算技能缺陷
                        analysis_ok = "样本不足"
                        note = "分析: 库内样本不足，未产生统计量"
                    else:
                        analysis_ok = "✗"
                        note = f"分析: kind={result.get('kind')} {(result.get('stderr') or '')[-200:]}"
                elif not out.strip():
                    analysis_ok = "✗"
                    note = "分析: 输出为空"
                elif any(m in out for m in FAIL_MARKERS):
                    analysis_ok = "✗"
                    note = "分析: 输出含 Traceback"
                elif expect and expect not in out:
                    analysis_ok = "✗"
                    note = f"分析: 缺少关键字 {expect!r}"
                else:
                    analysis_ok = "✓"
            elif analysis_argv:
                analysis_ok = "跳过"
            else:
                analysis_ok = "n/a"

            broken = any(v == "✗" for v in (sql_ok, csv_ok, analysis_ok))
            if broken:
                failures.append(f"{name}: {note}")
            rows.append([name, sql_ok, csv_ok, rows_n, analysis_ok, note or "ok"])
    finally:
        if not args.keep:
            for leftover in OUT_DIR.glob("*.csv"):
                leftover.unlink(missing_ok=True)
            try:
                OUT_DIR.rmdir()
            except OSError:
                pass

    width = max(len(r[0]) for r in rows)
    print(f"\n{'技能'.ljust(width)}  SQL  CSV   行数   分析   备注")
    print("-" * (width + 34))
    for r in rows:
        print(f"{r[0].ljust(width)}  {r[1]:<4}{r[2]:<6}{r[3]:<6}{r[4]:<6}{r[5]}")

    total = len(rows)
    bad = len(failures)
    full_chain = sum(1 for r in rows if r[1] == "✓" and r[2] == "✓")
    analyzed = sum(1 for r in rows if r[4] == "✓")
    print(
        f"\n技能 {total} 个｜取数成功 {sum(1 for r in rows if r[1] == '✓')}｜"
        f"导出 CSV 成功 {full_chain}｜分析成功 {analyzed}｜失败 {bad}"
    )
    for item in failures:
        print(f"  - {item}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""业务流程联调门禁（链路六连）。

用法::

    python -m tools.chain_gate                 # 跑全部六条链路
    python -m tools.chain_gate C03 C05         # 只跑指定链路
    python -m tools.chain_gate --json var/chain-gate.json
    python -m tools.chain_gate --keyword cost  # 只跑用例名含关键字的用例

判定口径
--------

* **通过**：用例 PASSED；
* **预期失败**：``xfail``——这些都是台账里登记过的已知缺陷（D-1~D-9），
  不计入失败，但会在汇总里列出编号，避免"标记了就忘"；
* **意外通过**：``xpass``——说明缺陷可能已被修掉，提示删除标记（不判失败，
  但会在输出里置顶提醒，防止台账与代码脱节）；
* **失败/错误**：任一出现即退出码 1。

产物
----

``var/chain-gate.json``：每条链路的用例数、通过数、预期失败编号、耗时，
以及整体结论，供 CI 或人工留档。终端同时打印矩阵。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: 六条链路：code / 业务主线 / 测试文件 / 用例数下限 / 文档锚点
CHAINS: list[dict] = [
    {
        "code": "C01",
        "title": "采购收货 → IQC 不合格 → 让步接收 → 放行入库 → 应付",
        "file": "tests/test_86_chain_iqc_concession.py",
        "minTests": 7,
        "doc": "docs/21_业务流程联调矩阵.md#c01",
    },
    {
        "code": "C02",
        "title": "工单完工 → 不良返工 → 回填报工 → 成本归集 → 工资",
        "file": "tests/test_87_chain_rework_cost.py",
        "minTests": 7,
        "doc": "docs/21_业务流程联调矩阵.md#c02",
    },
    {
        "code": "C03",
        "title": "委外发出 → 收回验收 → 加工费暂估/结算 → 成本入账",
        "file": "tests/test_88_chain_outsource_cost.py",
        "minTests": 6,
        "doc": "docs/21_业务流程联调矩阵.md#c03",
    },
    {
        "code": "C04",
        "title": "ECN 变更 → BOM/工艺版本切换 → 影响面核对 → 工单用料",
        "file": "tests/test_89_chain_ecn_bom_switch.py",
        "minTests": 7,
        "doc": "docs/21_业务流程联调矩阵.md#c04",
    },
    {
        "code": "C05",
        "title": "客诉 → 批次追溯 → 影响面 → 售后退货 → 红字入库",
        "file": "tests/test_90_chain_after_sales_rma.py",
        "minTests": 6,
        "doc": "docs/21_业务流程联调矩阵.md#c05",
    },
    {
        "code": "C06",
        "title": "业务动作 → Webhook 事件登记 → 订阅过滤 → 签名投递",
        "file": "tests/test_91_chain_business_events.py",
        "minTests": 6,
        "doc": "docs/21_业务流程联调矩阵.md#c06",
    },
]

LEDGER_RE = re.compile(r"D-\d+")


def _picked(codes: list[str]) -> list[dict]:
    if not codes:
        return list(CHAINS)
    wanted = {code.upper() for code in codes}
    unknown = wanted - {chain["code"] for chain in CHAINS}
    if unknown:
        raise SystemExit(f"未知链路编号：{','.join(sorted(unknown))}"
                         f"（可选：{','.join(c['code'] for c in CHAINS)}）")
    return [chain for chain in CHAINS if chain["code"] in wanted]


def _run_pytest(chains: list[dict], keyword: str | None) -> tuple[str, int, float]:
    """执行一次 pytest，返回 (junit xml 路径, 退出码, 耗时)。"""
    xml_path = Path(tempfile.mkstemp(prefix="chain-gate-", suffix=".xml")[1])
    command = [
        sys.executable, "-m", "pytest",
        *[chain["file"] for chain in chains],
        "-q", "--tb=short", "-p", "no:cacheprovider",
        f"--junitxml={xml_path}",
    ]
    if keyword:
        command += ["-k", keyword]
    started = time.perf_counter()
    process = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    cost = time.perf_counter() - started
    tail = (process.stdout or "").strip().splitlines()[-6:]
    for line in tail:
        print(f"    {line}")
    if process.returncode not in (0, 1, 5):
        stderr = (process.stderr or "").strip().splitlines()[-8:]
        for line in stderr:
            print(f"    ! {line}")
    return str(xml_path), process.returncode, cost


def _module_of(classname: str) -> str:
    """junit 的 classname 形如 ``tests.test_90_chain_x``（含用例类时再带一层）。"""
    return classname or "?"


def _bucket_for(buckets: dict[str, dict], path: str) -> dict | None:
    """按测试文件找桶：classname 去掉结尾类名后应与模块点分路径一致。"""
    module = path[:-3].replace("/", ".")
    for key, bucket in buckets.items():
        if key == module or key.startswith(module + "."):
            return bucket
    return None


def _parse_junit(xml_path: str) -> dict[str, dict]:
    """把 junit 结果按 ``classname`` 归并。"""
    buckets: dict[str, dict] = {}
    try:
        tree = ET.parse(xml_path)
    except (ET.ParseError, FileNotFoundError):
        return buckets
    for case in tree.getroot().iter("testcase"):
        module = _module_of(case.get("classname") or "")
        bucket = buckets.setdefault(module, {
            "passed": 0, "failed": 0, "xfailed": 0, "xpassed": 0,
            "skipped": 0, "duration": 0.0, "cases": [], "ledger": [],
        })
        name = case.get("name") or "?"
        duration = float(case.get("time") or 0)
        bucket["duration"] += duration
        failure = case.find("failure")
        error = case.find("error")
        skipped = case.find("skipped")
        if failure is not None or error is not None:
            verdict = "failed"
            detail = (failure if failure is not None else error).get("message") or ""
        elif skipped is not None:
            kind = skipped.get("type") or ""
            detail = skipped.get("message") or ""
            verdict = "xfailed" if "xfail" in kind else "skipped"
        else:
            verdict = "passed"
            detail = ""
        bucket[verdict] += 1
        ledger = sorted(set(LEDGER_RE.findall(detail)))
        for code in ledger:
            if code not in bucket["ledger"]:
                bucket["ledger"].append(code)
        bucket["cases"].append({
            "name": name, "verdict": verdict, "duration": round(duration, 2),
            "detail": detail[:300], "ledger": ledger,
        })
    return buckets


def _xpassed(xml_path: str) -> list[str]:
    """意外通过的用例名（strict=False 的 xfail 成功时 junit 里仍是 skipped）。"""
    names: list[str] = []
    try:
        tree = ET.parse(xml_path)
    except (ET.ParseError, FileNotFoundError):
        return names
    for case in tree.getroot().iter("testcase"):
        skipped = case.find("skipped")
        if skipped is None:
            continue
        if (skipped.get("type") or "") == "pytest.xfail" and \
                str(skipped.get("message") or "").startswith("[XPASS"):
            names.append(case.get("name") or "?")
    return names


def _report(chains: list[dict], buckets: dict[str, dict], cost: float,
            exit_code: int, xpassed: list[str]) -> dict:
    rows = []
    totals = {"passed": 0, "failed": 0, "xfailed": 0, "skipped": 0, "cases": 0}
    ledger: list[str] = []
    problems: list[str] = []

    print()
    print(f"{'链路':<5}{'用例':>4}{'通过':>6}{'预期失败':>8}{'失败':>6}"
          f"{'跳过':>6}{'耗时':>8}  主线")
    print("-" * 96)
    for chain in chains:
        bucket = _bucket_for(buckets, chain["file"])
        if bucket is None:
            problems.append(f"{chain['code']} 没有采集到任何用例（文件缺失或被跳过）")
            print(f"{chain['code']:<5}{'0':>4}{'0':>6}{'0':>8}{'0':>6}{'0':>6}"
                  f"{'-':>8}  {chain['title']}  ← 未采集到用例")
            continue
        cases = sum(bucket[key] for key in
                    ("passed", "failed", "xfailed", "xpassed", "skipped"))
        for key in ("passed", "failed", "xfailed", "skipped"):
            totals[key] += bucket[key]
        totals["cases"] += cases
        for code in bucket["ledger"]:
            if code not in ledger:
                ledger.append(code)
        if cases < chain["minTests"]:
            problems.append(f"{chain['code']} 用例数 {cases} < 下限 {chain['minTests']}"
                            "（用例被删或收集异常）")
        if bucket["failed"]:
            problems.append(f"{chain['code']} 有 {bucket['failed']} 条用例失败")
        print(f"{chain['code']:<5}{cases:>4}{bucket['passed']:>6}"
              f"{bucket['xfailed']:>8}{bucket['failed']:>6}"
              f"{bucket['skipped']:>6}{bucket['duration']:>7.1f}s  {chain['title']}")
        rows.append({
            "code": chain["code"],
            "title": chain["title"],
            "file": chain["file"],
            "doc": chain["doc"],
            "cases": cases,
            "passed": bucket["passed"],
            "xfailed": bucket["xfailed"],
            "failed": bucket["failed"],
            "skipped": bucket["skipped"],
            "durationSeconds": round(bucket["duration"], 2),
            "ledger": sorted(bucket["ledger"]),
            "failedCases": [item["name"] for item in bucket["cases"]
                            if item["verdict"] == "failed"],
        })

    if exit_code not in (0, 1):
        problems.append(f"pytest 异常退出（code={exit_code}）")
    if xpassed:
        print()
        print("！以下 xfail 用例本次意外通过，缺陷可能已修复，请复核后删除标记：")
        for name in xpassed:
            print(f"  × {name}")

    ok = not problems
    print("-" * 96)
    print(f"合计 {totals['cases']} 例：通过 {totals['passed']} · "
          f"预期失败 {totals['xfailed']} · 失败 {totals['failed']} · "
          f"跳过 {totals['skipped']}（{cost:.1f}s）")
    if ledger:
        print(f"已知缺陷台账：{', '.join(sorted(ledger))}")
    for item in problems:
        print(f"  ✗ {item}")
    print(f"门禁结果：{'PASS' if ok else 'FAIL'}")

    return {
        "generatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "durationSeconds": round(cost, 2),
        "ok": ok,
        "summary": totals,
        "ledger": sorted(ledger),
        "xpassed": xpassed,
        "problems": problems,
        "chains": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="业务流程联调门禁（链路六连）")
    parser.add_argument("codes", nargs="*", help="只跑指定链路，如 C01 C03")
    parser.add_argument("--json", default="var/chain-gate.json",
                        help="结论输出路径（默认 var/chain-gate.json）")
    parser.add_argument("--no-json", action="store_true", help="不写 JSON 台账")
    parser.add_argument("-k", "--keyword", help="只跑用例名匹配的用例")
    args = parser.parse_args(argv)

    chains = _picked(list(args.codes))
    missing = [chain["file"] for chain in chains if not (ROOT / chain["file"]).exists()]
    if missing:
        for path in missing:
            print(f"✗ 测试文件不存在：{path}")
        return 2

    print(f"业务流程联调门禁 · {len(chains)} 条链路 · {dt.date.today().isoformat()}")
    print(f"根目录：{ROOT}")
    xml_path, exit_code, cost = _run_pytest(chains, args.keyword)
    buckets = _parse_junit(xml_path)
    report = _report(chains, buckets, cost, exit_code, _xpassed(xml_path))

    if not args.no_json:
        target = Path(args.json)
        if not target.is_absolute():
            target = ROOT / target
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                          encoding="utf-8")
        print(f"台账已写入：{target.relative_to(ROOT)}")

    Path(xml_path).unlink(missing_ok=True)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

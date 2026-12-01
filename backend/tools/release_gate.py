"""发版门禁一键执行（后端 + 前端）。

用法::

    python -m tools.release_gate                  # 跑全部门禁
    python -m tools.release_gate --only G01 G06   # 只跑指定几道
    python -m tools.release_gate --skip G04 G05   # 跳过耗时的覆盖率/扫描
    python -m tools.release_gate --no-slow --no-e2e
    python -m tools.release_gate --fail-fast
    python -m tools.release_gate --dry-run        # 只打印将执行什么
    python -m tools.release_gate --json var/release-gate.json

判定口径
--------

* **PASS**：退出码 0；
* **FAIL**：退出码非 0（pytest 的 ``5``「没收集到用例」也算 FAIL——空跑等于没门禁）；
* **SKIP**：环境不具备（如没有 ``node``），**不算通过**，会在汇总里单独列出。

产物
----

``var/release-gate.json``：每道门禁的命令、耗时、状态、输出尾行，以及整体结论，
供 CI 或人工留档。

为什么不写成 shell 脚本：门禁要区分「跑了但失败」和「环境缺失没跑」，还要在
没有 Node 的机器上优雅降级——这些判断用 Python 写比 bash 里堆 ``if`` 清楚。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # backend/
WEB = ROOT.parent / "web"  # 仓库里的前端目录

PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"


@dataclass
class Stage:
    """一道门禁。"""

    code: str
    title: str
    command: list[str]
    cwd: Path
    requires: str | None = None  # "node" 表示没 Node 就 SKIP
    tags: frozenset[str] = field(default_factory=frozenset)  # {"slow", "e2e"}


def _stages() -> list[Stage]:
    python = sys.executable
    return [
        Stage("G01", "全量回归（默认集）", [python, "-m", "pytest", "tests", "-q"], ROOT),
        Stage("G02", "性能与并发", [python, "-m", "pytest", "tests", "-m", "slow", "-q"], ROOT,
              tags=frozenset({"slow"})),
        Stage("G03", "链路六连门禁", [python, "-m", "tools.chain_gate"], ROOT),
        Stage("G04", "语句/路由覆盖率", [python, "tools/cov_report.py"], ROOT),
        Stage("G05", "越权与 5xx 扫描", [python, "tools/api_scan.py"], ROOT),
        Stage("G06", "前端类型检查", ["node", "node_modules/vue-tsc/bin/vue-tsc.js",
                                     "--noEmit", "-p", "tsconfig.json"], WEB, requires="node"),
        Stage("G07", "前端生产构建", ["node", "node_modules/vite/bin/vite.js", "build"], WEB,
              requires="node"),
        Stage("G08", "浏览器 E2E", ["npm", "run", "e2e"], WEB, requires="node",
              tags=frozenset({"e2e"})),
    ]


def _picked(only: list[str], skip: list[str], no_slow: bool, no_e2e: bool) -> list[Stage]:
    stages = _stages()
    known = {stage.code for stage in stages}
    for code in [*only, *skip]:
        if code.upper() not in known:
            raise SystemExit(f"未知门禁编号 {code}（可选：{','.join(sorted(known))}）")
    wanted = {code.upper() for code in only} or known
    dropped = {code.upper() for code in skip}
    result = []
    for stage in stages:
        if stage.code not in wanted or stage.code in dropped:
            continue
        if no_slow and "slow" in stage.tags:
            continue
        if no_e2e and "e2e" in stage.tags:
            continue
        result.append(stage)
    if not result:
        raise SystemExit("筛选后没有任何门禁可跑，检查 --only/--skip")
    return result


def _missing_requirement(stage: Stage) -> str | None:
    if stage.requires and shutil.which(stage.requires) is None:
        return f"未找到可执行文件 {stage.requires}"
    if stage.requires == "node":
        # 依赖装在 web/node_modules；缺失时给出比 ENOENT 更清楚的提示
        if not (WEB / "node_modules").is_dir():
            return f"缺少 {WEB / 'node_modules'}（先在 web/ 里 npm install）"
        script = stage.command[1]
        if script.startswith("node_modules") and not (WEB / script).exists():
            return f"缺少 {WEB / script}（npm install 不完整）"
    return None


def _run(stage: Stage, timeout: int) -> dict:
    missing = _missing_requirement(stage)
    if missing:
        print(f"  - SKIP {missing}")
        return {"code": stage.code, "title": stage.title, "command": stage.command,
                "status": SKIP, "seconds": 0.0, "reason": missing}
    print(f"  $ {' '.join(stage.command)}  (cwd={stage.cwd})")
    started = time.perf_counter()
    try:
        process = subprocess.run(stage.command, cwd=stage.cwd, capture_output=True,
                                 text=True, timeout=timeout)
        code, output = process.returncode, (process.stdout or "") + (process.stderr or "")
    except subprocess.TimeoutExpired:
        code, output = 124, f"超时（>{timeout}s）"
    seconds = round(time.perf_counter() - started, 2)
    # pytest 退出码 5 = 一条用例都没收集到，空跑也要判红
    status = PASS if code == 0 else FAIL
    tail = [line for line in output.strip().splitlines() if line.strip()][-8:]
    for line in tail:
        print(f"    {line}")
    print(f"  → {status}（{seconds}s，exit={code}）")
    return {"code": stage.code, "title": stage.title, "command": stage.command,
            "status": status, "seconds": seconds, "exitCode": code, "tail": tail}


def _summary(results: list[dict]) -> None:
    width = max(len(item["title"]) for item in results) + 2
    print("\n" + "=" * (width + 26))
    print(f"{'#':<5}{'门禁':<{width}}{'状态':<8}{'耗时':>8}")
    print("-" * (width + 26))
    for item in results:
        print(f"{item['code']:<5}{item['title']:<{width}}{item['status']:<8}"
              f"{item['seconds']:>7.1f}s")
    print("=" * (width + 26))
    failed = [item["code"] for item in results if item["status"] == FAIL]
    skipped = [item["code"] for item in results if item["status"] == SKIP]
    verdict = "PASS" if not failed else "FAIL"
    print(f"结论：{verdict}"
          + (f"｜失败 {','.join(failed)}" if failed else "")
          + (f"｜跳过 {','.join(skipped)}（不算通过）" if skipped else ""))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发版门禁一键执行")
    parser.add_argument("--only", nargs="+", default=[], metavar="CODE")
    parser.add_argument("--skip", nargs="+", default=[], metavar="CODE")
    parser.add_argument("--no-slow", action="store_true", help="跳过性能与并发")
    parser.add_argument("--no-e2e", action="store_true", help="跳过浏览器 E2E")
    parser.add_argument("--fail-fast", action="store_true", help="首个失败即停")
    parser.add_argument("--timeout", type=int, default=1800, help="单道门禁超时秒数")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", dest="json_path", default="var/release-gate.json")
    args = parser.parse_args(argv)

    stages = _picked(args.only, args.skip, args.no_slow, args.no_e2e)
    print(f"发版门禁：共 {len(stages)} 道"
          f"（{','.join(stage.code for stage in stages)}）")
    if args.dry_run:
        for stage in stages:
            print(f"  {stage.code} {stage.title}: {' '.join(stage.command)} @ {stage.cwd}")
        return 0

    results: list[dict] = []
    for stage in stages:
        print(f"\n[{stage.code}] {stage.title}")
        result = _run(stage, args.timeout)
        results.append(result)
        if args.fail_fast and result["status"] == FAIL:
            print("  ! --fail-fast：中止后续门禁")
            break

    _summary(results)
    payload = {
        "generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
        "verdict": "PASS" if all(item["status"] != FAIL for item in results) else "FAIL",
        "stages": results,
    }
    path = Path(args.json_path)
    if not path.is_absolute():
        path = ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"台账：{path}")
    return 0 if payload["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

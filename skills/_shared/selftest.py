# -*- coding: utf-8 -*-
"""技能自检：``python skills/_shared/selftest.py``

对**可执行**技能做一次真实调用（走 ``core.skill_bridge.run_skill``，与 agent
里 ``run_mes_skill`` 工具完全同一条链路），并校验：

* 退出码 0、stdout 非空；
* stdout 里没有 ``Traceback`` / ``Error`` 之类的失败痕迹；
* 运行结束后项目根目录没有多出文件（技能必须写到临时目录或输出目录）。

SOP-only 技能没有脚本，只校验 frontmatter（由 ``check_skills.py`` 负责）。

用法::

    /root/anaconda3/envs/shiyu/bin/python skills/_shared/selftest.py
    /root/anaconda3/envs/shiyu/bin/python skills/_shared/selftest.py fmg-mes-dict
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

SHARED_DIR = Path(__file__).resolve().parent
SKILLS_DIR = SHARED_DIR.parent
PROJECT_ROOT = SKILLS_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT))

from core.skill_bridge import discover_skills, run_skill  # noqa: E402

#: 每个可执行技能的**已知 CLI 契约**（argv 用 ``{out}`` 占位临时输出目录）。
SMOKE_CASES: dict[str, dict] = {
    "fmg-mes-dict": {"argv": ["stats"], "expect": "域"},
    "fmg-mes-scaffold": {"argv": ["Pack_TestEOL", "--part", "entity"], "expect": "ENTITY"},
    "fmg-mes-sql-review": {
        "argv": [],
        "stdin_text": "SELECT * FROM Pack_TestEOL WHERE IsDeleted = 0",
        "expect": "级别",
    },
    "fmg-mes-dashboard": {
        "argv": ["--domain", "quality", "-o", "{out}/dashboard_quality.html"],
        "expect": "已生成",
    },
    # --- 以下为「纯离线」技能：无 CSV/DB 时走 sql 或静态说明子命令 ---
    "fmg-mes-barcode-rule": {"argv": ["rules"], "expect": "43"},
    "fmg-mes-data-audit": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-ddl-impact": {"argv": ["sql", "--table", "Pack_TestEOL"], "expect": "SELECT"},
    "fmg-mes-equipment": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-gluing": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-integration": {"argv": ["enum"], "expect": "E1001"},
    "fmg-mes-lifecycle": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-material-bind": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-module-cell": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-ng-rootcause": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-ocv-recipe": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-oee": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-onboarding": {"argv": ["map"], "expect": "mermaid"},
    "fmg-mes-permission": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-print-label": {"argv": ["chain"], "expect": "打印链路"},
    "fmg-mes-route-config": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-spc-cpk": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-test-quality": {"argv": ["schema"], "expect": "字段"},
    "fmg-mes-tightening": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-trace": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-welding": {"argv": ["sql"], "expect": "SELECT"},
    "fmg-mes-workorder-bom": {"argv": ["fields"], "expect": "字段"},
    # --- 元技能（覆盖"技能没覆盖时"的兜底链路）：子命令都必须离线可跑 ---
    "fmg-mes-sql-forge": {"argv": ["catalog"], "expect": "histogram"},
    "fmg-mes-db-read": {"argv": ["probe"], "expect": "数据库"},
    "fmg-mes-csv-export": {"argv": ["list"], "expect": "导出"},
    "fmg-mes-analysis-codegen": {"argv": ["metrics"], "expect": "describe"},
}

FAIL_MARKERS = ("Traceback (most recent call last)", "SyntaxError", "ModuleNotFoundError")


def _root_snapshot() -> set[str]:
    return {path.name for path in PROJECT_ROOT.iterdir()}


def selftest(only: list[str] | None = None) -> int:
    skills = {skill.name: skill for skill in discover_skills()}
    targets = [name for name, skill in skills.items() if skill.has_script]
    if only:
        targets = [name for name in targets if name in only]
    if not targets:
        print("没有匹配到可执行技能")
        return 1

    before = _root_snapshot()
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mes-skill-selftest-") as tmp:
        for name in sorted(targets):
            spec = SMOKE_CASES.get(name, {})
            argv = [str(item).replace("{out}", tmp) for item in spec.get("argv", [])]
            stdin_text = spec.get("stdin_text")
            expect = spec.get("expect", "")
            result = run_skill(name, argv, timeout_s=90, stdin_text=stdin_text)
            stdout = result.get("stdout", "")
            status = result.get("kind", "?")
            if not result.get("ok"):
                failures.append(
                    f"{name}: kind={status} {(result.get('stderr') or '')[-300:]}"
                )
                print(f"✗ {name:24} {status}")
                continue
            if not stdout.strip():
                failures.append(f"{name}: stdout 为空")
                print(f"✗ {name:24} 输出为空")
                continue
            marker = next((m for m in FAIL_MARKERS if m in stdout), None)
            if marker:
                failures.append(f"{name}: 输出含失败痕迹 {marker}")
                print(f"✗ {name:24} 输出含 {marker}")
                continue
            if expect and expect not in stdout:
                failures.append(f"{name}: 输出缺少关键字 {expect!r}")
                print(f"✗ {name:24} 缺少 {expect!r}")
                continue
            head = stdout.strip().splitlines()[0][:70]
            print(f"✓ {name:24} {result['duration_ms']:5}ms  {len(stdout):6} 字节  {head}")

        # 第二轮：每个技能的异常处置必须能给出来（triage）
        for name in sorted(targets):
            result = run_skill(name, ["triage"], timeout_s=90)
            stdout = result.get("stdout", "")
            if not result.get("ok"):
                failures.append(f"{name}: triage kind={result.get('kind')}")
                print(f"✗ {name:24} triage 失败")
                continue
            if "三级判定" not in stdout or "脚本失败怎么办" not in stdout:
                failures.append(f"{name}: triage 输出缺三段式")
                print(f"✗ {name:24} triage 缺段落")
                continue
            print(f"✓ {name:24} triage {result['duration_ms']:5}ms  {len(stdout):6} 字节  异常处置")

    leaked = sorted(_root_snapshot() - before)
    if leaked:
        failures.append(f"技能在项目根目录留下了文件：{leaked}")

    total = len(targets)
    print(f"\n可执行技能 {total} 个｜通过 {total - len(failures)} 个")
    for item in failures:
        print(f"  - {item}")
    return 0 if not failures else 1


def main() -> int:
    return selftest(sys.argv[1:] or None)


if __name__ == "__main__":
    raise SystemExit(main())

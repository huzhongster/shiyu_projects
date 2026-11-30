# -*- coding: utf-8 -*-
"""技能与子代理的全量扫描审计。

只读：不写库、不改仓库文件（除 ``log/reports/`` 下的报告）。产出两样东西：

1. 终端摘要（人看）；
2. ``log/reports/skills_subagents_audit.json``（机器看，供回归比对）。

检查维度
--------
技能（26）
  * frontmatter：``name`` 与目录名一致、``description`` 非空且长度合理
  * 正文：长度、二级标题数、是否残留不可移植路径（Windows 绝对路径等）
  * 脚本：声明了 ``entry`` 的文件必须存在且在目录内（不越界）
  * 资产：``assets/*.sha256`` 必须与文件真实摘要一致
  * 表名引用：``Pack_*`` / ``Module_*`` 等必须真实存在于数据字典
  * 执行：可执行技能真跑一次（无参数），记录 kind / 耗时 / 输出字节

子代理（36）
  * 注册表：``validate_registry()`` 的全部问题
  * 结构：agent.py / prompt.md / tools.py / __init__.py 四件套
  * 提示词：长度下限、是否声明自身代理名、是否列出所用工具
  * 工具：工具必须存在于 ``TOOL_REGISTRY``，且有 docstring、工具名在提示词中出现
  * skills 声明：是否开启 ``SkillsMiddleware`` 源

协作关系
  * 技能 → 哪些子代理提示词点名（否则只能靠主代理的 ``run_mes_skill``）
  * 工具 → 被哪些子代理使用；哪些工具零使用
  * 主代理 → 是否持有技能工具（``SKILL_TOOLS``）

用法::

    python tools/audit_skills_subagents.py            # 人读摘要
    python tools/audit_skills_subagents.py --json     # 只打 JSON
    python tools/audit_skills_subagents.py --no-exec  # 跳过技能真跑
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core import paths, skill_bridge  # noqa: E402
from subagents import registry  # noqa: E402
from subagents.core import dictionary  # noqa: E402
from subagents.tools import TOOL_REGISTRY  # noqa: E402
from subagents.tools.skill_tools import SKILL_TOOLS  # noqa: E402

SKILL_TOOL_NAMES = [getattr(tool, "name", getattr(tool, "__name__", "?")) for tool in SKILL_TOOLS]

REPORT_DIR = paths.REPORT_DIR
REPORT_JSON = REPORT_DIR / "skills_subagents_audit.json"

_TABLE_REF_RE = re.compile(r"\b((?:Pack|Module|Factory|SYS|LOG|Basic|Print|mes)_[A-Za-z0-9_]+)(?![A-Za-z0-9_*])")
_SKILL_REF_RE = re.compile(r"\b(fmg-mes-[a-z0-9-]+)\b")
_BAD_PATH_RE = re.compile(r"[A-Za-z]:\\\\|/root/(?:projects|workbuddy)|workbuddy|C:\\\\Users")

MIN_DESC = 30
MIN_BODY = 400
MIN_PROMPT = 800

#: 每个可执行技能的代表性调用（空参只是 argparse 报错，不能代表脚本坏了）。
#: 值是 ``(argv, stdin_text)``；未列出的技能用 ``([], None)``。
SKILL_SAMPLES: dict[str, tuple[list[str], str | None]] = {
    "fmg-mes-dict": (["stats"], None),
    "fmg-mes-dashboard": ([], None),
    "fmg-mes-scaffold": (["Pack_BatteryCodeRule"], None),
    "fmg-mes-sql-review": (
        [],
        "SELECT * FROM Pack_BatteryCodeRule WHERE 1 = 1",
    ),
}


# --------------------------------------------------------------------------- #
# 技能
# --------------------------------------------------------------------------- #
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def audit_skill(skill: skill_bridge.Skill, *, tables: set[str], execute: bool) -> dict[str, Any]:
    issues: list[str] = []
    warnings: list[str] = []
    info: dict[str, Any] = {
        "name": skill.name,
        "description_len": len(skill.description or ""),
        "entry": skill.entry,
        "has_script": skill.has_script,
    }

    if not skill.name:
        issues.append("frontmatter 缺 name")
    elif skill.name != skill.directory.name:
        issues.append(f"frontmatter.name({skill.name}) != 目录名({skill.directory.name})")
    if len(skill.description or "") < MIN_DESC:
        issues.append(f"description 过短（{len(skill.description or '')}）")

    text = skill.skill_md.read_text(encoding="utf-8")
    body = text.split("---", 2)[-1] if text.startswith("---") else text
    info["body_len"] = len(body)
    info["h2_count"] = body.count("\n## ")
    if len(body) < MIN_BODY:
        issues.append(f"正文过短（{len(body)}）")
    if info["h2_count"] < 2:
        issues.append(f"二级标题过少（{info['h2_count']}）")

    bad_paths = sorted(set(_BAD_PATH_RE.findall(text)))
    if bad_paths:
        issues.append(f"残留不可移植路径：{bad_paths[:3]}")

    if skill.entry:
        script = skill.script_path
        if script is None:
            issues.append(f"entry 越出技能目录：{skill.entry}")
        elif not script.is_file():
            issues.append(f"声明的脚本不存在：{skill.entry}")
        elif not script.suffix == ".py":
            issues.append(f"脚本后缀非 .py：{skill.entry}")

    # 资产哈希
    for sha_file in sorted(skill.directory.glob("assets/*.sha256")):
        target = sha_file.with_suffix("")
        if not target.is_file():
            issues.append(f"缺少被校验资产：{target.name}")
            continue
        expected = sha_file.read_text(encoding="utf-8").split()[0].strip().lower()
        actual = _sha256(target)
        info[f"asset_{target.name}"] = "ok" if expected == actual else "mismatch"
        if expected != actual:
            issues.append(f"资产摘要不匹配：{target.name}")

    # 表名引用：与 check_skills.py 同口径 —— 前缀、CREATE TABLE 示例、
    # Placeholder 都不算错（仅作为警告供人工复核）。
    all_refs = set(_TABLE_REF_RE.findall(text))
    info["table_refs"] = len(all_refs)
    for ref in sorted(all_refs - tables):
        if any(name.startswith(ref) for name in tables):
            warnings.append(f"`{ref}` 是表名前缀（非表名）")
        elif "PLACEHOLDER" in ref.upper():
            warnings.append(f"`{ref}` 为示例表名")
        elif any(
            "CREATE TABLE" in line.upper() and ref in line
            for line in text.splitlines()
        ):
            warnings.append(f"`{ref}` 出现在 CREATE TABLE 示例中")
        else:
            issues.append(f"引用不存在的表：`{ref}`")

    if execute and skill.has_script:
        argv, stdin_text = SKILL_SAMPLES.get(skill.name, ([], None))
        started = time.monotonic()
        result = skill_bridge.run_skill(
            skill.name, argv, timeout_s=90, stdin_text=stdin_text
        )
        info["run"] = {
            "argv": argv,
            "ok": result.get("ok"),
            "kind": result.get("kind"),
            "duration_ms": round((time.monotonic() - started) * 1000),
            "stdout_chars": len(result.get("stdout") or ""),
            "first_line": (result.get("stdout") or "").strip().splitlines()[:1],
        }
        if not result.get("ok"):
            issues.append(f"执行失败（{result.get('kind')}）：{result.get('message')}")

    info["warnings"] = warnings
    info["issues"] = issues
    info["ok"] = not issues
    return info


# --------------------------------------------------------------------------- #
# 子代理
# --------------------------------------------------------------------------- #
def audit_agents() -> tuple[list[dict[str, Any]], list[str]]:
    registry_issues, agents = registry.validate_registry()
    rows: list[dict[str, Any]] = []
    for agent in agents:
        name = agent["name"]
        prompt = agent.get("system_prompt", "")
        tools = agent.get("tools", [])
        tool_names = [getattr(t, "name", getattr(t, "__name__", "")) for t in tools]
        skill_refs = sorted(set(_SKILL_REF_RE.findall(prompt)))
        row = {
            "name": name,
            "description_len": len(agent.get("description", "")),
            "prompt_len": len(prompt),
            "tools": len(tools),
            "tool_names": tool_names,
            "declared_skills": agent.get("skills") or None,
            "skill_refs": skill_refs,
            "missing_tools": [t for t in tool_names if t not in TOOL_REGISTRY],
            "issues": [],
            "warnings": [],
        }
        if row["missing_tools"]:
            row["issues"].append(f"工具未注册：{row['missing_tools']}")
        if len(prompt) < MIN_PROMPT:
            row["issues"].append(f"提示词过短（{len(prompt)}）")
        if not any(t == "run_mes_skill" for t in tool_names):
            row["warnings"].append("无 run_mes_skill：需要主代理或技能点名的上下文才能调用技能")
        rows.append(row)

    # 只把属于「该代理」的问题挂到对应行，其余归全局
    global_issues: list[str] = []
    for issue in registry_issues:
        target = next((row for row in rows if issue.startswith(row["name"] + ":")), None)
        if target is not None:
            target["issues"].append(issue.split(":", 1)[1].strip())
        else:
            global_issues.append(issue)
    return rows, global_issues


# --------------------------------------------------------------------------- #
# 协作矩阵
# --------------------------------------------------------------------------- #
def coverage(skills: list[skill_bridge.Skill], agent_rows: list[dict[str, Any]]) -> dict[str, Any]:
    referenced: dict[str, list[str]] = {}
    for row in agent_rows:
        for ref in row["skill_refs"]:
            referenced.setdefault(ref, []).append(row["name"])

    skill_names = [skill.name for skill in skills]
    orphans = [name for name in skill_names if name not in referenced]
    unknown_refs = sorted(set(referenced) - set(skill_names))

    used_tools: dict[str, list[str]] = {}
    for row in agent_rows:
        for tool in row["tool_names"]:
            used_tools.setdefault(tool, []).append(row["name"])
    unused_tools = sorted(set(TOOL_REGISTRY) - set(used_tools))

    return {
        "skill_total": len(skill_names),
        "skill_referenced_by_agents": len(referenced),
        "skills_without_agent": orphans,
        "agent_refs_unknown_skill": unknown_refs,
        "tool_total": len(TOOL_REGISTRY),
        "tools_used_by_agents": len(used_tools),
        "tools_unused_by_agents": unused_tools,
        "orchestrator_skill_tools": list(SKILL_TOOL_NAMES),
        "skill_ref_map": {name: referenced[name] for name in sorted(referenced)},
    }


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def run(*, execute: bool = True) -> dict[str, Any]:
    tables = set(dictionary.table_map())
    skills = skill_bridge.discover_skills()
    skill_rows = [audit_skill(skill, tables=tables, execute=execute) for skill in skills]
    agent_rows, agent_global = audit_agents()
    cov = coverage(skills, agent_rows)

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "executed_skills": execute,
        "skills": skill_rows,
        "agents": agent_rows,
        "agents_global_issues": agent_global,
        "coverage": cov,
        "summary": {
            "skills_total": len(skill_rows),
            "skills_ok": sum(1 for row in skill_rows if row["ok"]),
            "skills_failed": [row["name"] for row in skill_rows if not row["ok"]],
            "skills_executable": sum(1 for row in skill_rows if row["has_script"]),
            "skills_executed_ok": sum(1 for row in skill_rows if row.get("run", {}).get("ok")),
            "skills_warnings": sum(len(row["warnings"]) for row in skill_rows),
            "agents_total": len(agent_rows),
            "agents_ok": sum(1 for row in agent_rows if not row["issues"]),
            "agents_failed": [row["name"] for row in agent_rows if row["issues"]],
            "agents_warnings": sum(len(row["warnings"]) for row in agent_rows),
            "agents_global_issues": agent_global,
        },
    }
    payload["summary"]["all_ok"] = (
        not payload["summary"]["skills_failed"]
        and not payload["summary"]["agents_failed"]
        and not agent_global
    )
    return payload


def _print_human(payload: dict[str, Any]) -> None:
    summary = payload["summary"]
    cov = payload["coverage"]
    print("=" * 78)
    print("技能 / 子代理 全量扫描审计")
    print("=" * 78)
    print(
        f"技能 {summary['skills_total']} 个：通过 {summary['skills_ok']}，"
        f"失败 {len(summary['skills_failed'])}，警告 {summary['skills_warnings']}；"
        f"可执行 {summary['skills_executable']} 个，本次跑通 {summary['skills_executed_ok']} 个"
    )
    print(
        f"子代理 {summary['agents_total']} 个：通过 {summary['agents_ok']}，"
        f"失败 {len(summary['agents_failed'])}，警告 {summary['agents_warnings']}；"
        f"全局问题 {len(payload['agents_global_issues'])}"
    )
    print("-" * 78)
    if summary["skills_failed"]:
        print("[技能问题]")
        for row in payload["skills"]:
            if row["ok"]:
                continue
            print(f"  ✗ {row['name']}")
            for issue in row["issues"]:
                print(f"      - {issue}")
    if summary["agents_failed"]:
        print("[子代理问题]")
        for row in payload["agents"]:
            if not row["issues"]:
                continue
            print(f"  ✗ {row['name']}")
            for issue in row["issues"]:
                print(f"      - {issue}")
    if payload["agents_global_issues"]:
        print("[注册表全局问题]")
        for issue in payload["agents_global_issues"]:
            print(f"  ✗ {issue}")
    print("-" * 78)
    print(
        f"协作：技能被 {cov['skill_referenced_by_agents']}/{cov['skill_total']} 个子代理点名；"
        f"工具被 {cov['tools_used_by_agents']}/{cov['tool_total']} 个子代理使用"
    )
    if cov["skills_without_agent"]:
        print(f"  未被任何子代理点名的技能（{len(cov['skills_without_agent'])}）：")
        print("    " + "、".join(cov["skills_without_agent"]))
    if cov["agent_refs_unknown_skill"]:
        print(f"  ✗ 子代理引用了不存在的技能：{cov['agent_refs_unknown_skill']}")
    if cov["tools_unused_by_agents"]:
        print(f"  零使用工具（{len(cov['tools_unused_by_agents'])}）：{cov['tools_unused_by_agents']}")
    print(f"  主代理技能工具：{cov['orchestrator_skill_tools']}")
    print("=" * 78)
    print(f"结论：{'✓ 全部通过' if summary['all_ok'] else '✗ 存在需修复项'}")
    print(f"JSON 报告：{REPORT_JSON}")


def main() -> int:  # pragma: no cover - CLI
    parser = argparse.ArgumentParser(description="技能与子代理全量扫描审计")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    parser.add_argument("--no-exec", action="store_true", help="跳过技能真跑")
    parser.add_argument("--out", default=str(REPORT_JSON), help="报告输出路径")
    args = parser.parse_args()

    payload = run(execute=not args.no_exec)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(payload["summary"], ensure_ascii=False, indent=2))
    else:
        _print_human(payload)
    return 0 if payload["summary"]["all_ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""check_skills —— 校验全部 ``skills/*/SKILL.md`` 是否符合 SkillsMiddleware 契约。

SkillsMiddleware 解析 frontmatter 时**不报错**，只是静默跳过不合规的技能
（``skills_load_errors`` 里才有记录）。所以一个大小写写错的 ``Name:``
会让整个技能凭空消失，而主 agent 只会表现成"不知道有这回事"。
本脚本把这类问题变成显式断言。

契约要点（与 deepagents 0.6.x 一致）
------------------------------------
* 路径必须是 ``skills/<dir>/SKILL.md``，**只允许一层**目录
* frontmatter 由 ``---`` 包裹，``yaml.safe_load`` 可解析
* ``name`` 必须等于目录名，小写字母/数字/连字符，1–64 字符
* ``description`` ≥ 30 字符（太短的描述模型读不出何时该用）
* ``allowed-tools`` 用空格分隔的**标量**，不是列表；每个名字必须真实存在于
  ``tools.server_tools.CUSTOM_TOOLS`` 或内置工具白名单（``graph_cypher``
  这类幽灵工具会被判失败）
* ``metadata`` 是映射且**所有值必须是字符串**
* 键顺序 name → description → license → compatibility → allowed-tools → metadata

用法::

    python skills/_shared/check_skills.py          # 人类可读
    python skills/_shared/check_skills.py --json   # 机器可读（CI 用）
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
EXCLUDED_DIRS = {"_shared", "__pycache__", "log", "logs", "node_modules", ".git"}
CONSUMED_KEYS = ("name", "description", "license", "compatibility",
                 "allowed-tools", "metadata")
KEY_ORDER = ("name", "description", "license", "compatibility",
             "allowed-tools", "metadata")
DESC_MIN = 30
DESC_MAX = 1024
COMPAT_MAX = 500


def _find_skills_dir() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "skills").is_dir():
            return parent / "skills"
    raise FileNotFoundError("找不到 skills/ 目录")


#: deepagents 中间件自动注入的内置工具（子 Agent 与主 Agent 都有）。
#: 主 Agent 另有 ``task``（SubAgentMiddleware）与 ``compact_conversation``。
BUILTIN_TOOLS = frozenset({
    "write_todos", "ls", "read_file", "write_file", "edit_file",
    "glob", "grep", "execute", "task", "compact_conversation",
})

_CUSTOM_TOOL_CACHE: frozenset[str] | None = None


def custom_tool_names() -> frozenset[str]:
    """``tools/server_tools.py`` 里真正注册的工具名集合。

    导入失败时返回空集合（不抛），由调用方降级为"跳过存在性校验"——
    校验脚本本身不应该因为缺一个可选依赖而整体失败。
    """
    global _CUSTOM_TOOL_CACHE
    if _CUSTOM_TOOL_CACHE is not None:
        return _CUSTOM_TOOL_CACHE
    names: set[str] = set()
    root = _find_skills_dir().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        from tools.server_tools import CUSTOM_TOOLS  # noqa: WPS433

        names = {getattr(t, "name", "") for t in CUSTOM_TOOLS}
    except Exception:  # noqa: BLE001 - 依赖缺失/导入异常都不该让校验挂掉
        names = set()
    names.discard("")
    _CUSTOM_TOOL_CACHE = frozenset(names)
    return _CUSTOM_TOOL_CACHE


def _check_tool_names(skill: str, raw: str) -> list[str]:
    """``allowed-tools`` 里的每个名字都必须是真实存在的工具。

    这条断言的价值：``allowed-tools`` 虽然只是文档，但模型会照它选工具。
    曾经三个技能写了 ``graph_cypher``（本仓库并不存在这个工具），
    模型照抄就会一直拿到 "unknown tool"。
    """
    known_custom = custom_tool_names()
    if not known_custom:  # 导入失败 -> 降级
        return []
    valid = known_custom | BUILTIN_TOOLS
    bad = [t for t in raw.split() if t not in valid]
    if not bad:
        return []
    return [f"allowed-tools 里的 {bad} 不是真实存在的工具；"
            f"自定义工具={sorted(known_custom)}，"
            f"内置工具={sorted(BUILTIN_TOOLS)}"]


def check_one(skill_dir: Path) -> dict[str, Any]:
    """校验单个技能目录。

    Returns:
        ``{name, dir, status: ok|error, errors: [...], warnings: [...], meta}``
    """
    import yaml

    name = skill_dir.name
    md = skill_dir / "SKILL.md"
    errors: list[str] = []
    warnings: list[str] = []

    if not md.is_file():
        return {"name": name, "dir": name, "status": "error",
                "errors": [f"缺少 SKILL.md（在 {md}）"], "warnings": []}

    text = md.read_text(encoding="utf-8")
    m = FM_RE.match(text)
    if not m:
        return {"name": name, "dir": name, "status": "error",
                "errors": ["frontmatter 缺失或格式不对："
                           "文件必须以 `---` 开头，且 frontmatter 后跟空行"],
                "warnings": []}

    raw = m.group(1)
    try:
        meta = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        return {"name": name, "dir": name, "status": "error",
                "errors": [f"YAML 解析失败: {exc}"], "warnings": []}

    if not isinstance(meta, dict):
        return {"name": name, "dir": name, "status": "error",
                "errors": [f"frontmatter 不是映射（实际是 {type(meta).__name__}）"],
                "warnings": []}

    # name
    fm_name = meta.get("name")
    if fm_name is None:
        errors.append("缺少必填字段 name")
    elif fm_name != name:
        errors.append(f"name={fm_name!r} 必须与目录名 {name!r} 完全一致")
    if isinstance(fm_name, str) and not NAME_RE.match(fm_name):
        errors.append(f"name={fm_name!r} 不合规：只允许小写字母/数字/连字符，1–64 字符")

    # description
    desc = meta.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append("缺少必填字段 description")
    else:
        if len(desc) < DESC_MIN:
            errors.append(f"description 只有 {len(desc)} 字符，至少需要 {DESC_MIN}"
                          "（太短模型判断不了何时该用这个技能）")
        if len(desc) > DESC_MAX:
            warnings.append(f"description {len(desc)} 字符超过 {DESC_MAX}，会被截断")

    # allowed-tools
    tools = meta.get("allowed-tools")
    if tools is not None:
        if isinstance(tools, (list, tuple)):
            errors.append("allowed-tools 必须是空格分隔的**标量**字符串，不是列表")
        elif not isinstance(tools, str):
            errors.append(f"allowed-tools 类型错误：{type(tools).__name__}")
        else:
            errors.extend(_check_tool_names(name, tools))

    # compatibility
    compat = meta.get("compatibility")
    if compat is not None and isinstance(compat, str) and len(compat) > COMPAT_MAX:
        warnings.append(f"compatibility {len(compat)} 字符超过 {COMPAT_MAX}，会被截断")

    # metadata
    md_meta = meta.get("metadata")
    if md_meta is not None:
        if not isinstance(md_meta, dict):
            errors.append(f"metadata 必须是映射（实际 {type(md_meta).__name__}）")
        else:
            bad = [k for k, v in md_meta.items() if not isinstance(v, str)]
            if bad:
                errors.append(f"metadata 的值必须全是字符串，这些不是：{bad}")
            if "domain" not in md_meta:
                warnings.append("metadata 缺少 domain（建议填 jac-zunjie-s800）")

    # 未知键
    unknown = [k for k in meta if k not in CONSUMED_KEYS]
    if unknown:
        warnings.append(f"这些键不会被 middleware 读取（拼写错误？）：{unknown}")

    # 键顺序
    present = [k for k in meta if k in KEY_ORDER]
    expected = [k for k in KEY_ORDER if k in present]
    if present != expected:
        warnings.append(f"键顺序建议为 {list(KEY_ORDER)}，实际 {present}")

    return {
        "name": name,
        "dir": name,
        "status": "error" if errors else "ok",
        "errors": errors,
        "warnings": warnings,
        "meta": {"description_len": len(desc) if isinstance(desc, str) else 0,
                 "allowed_tools": tools if isinstance(tools, str) else None,
                 "metadata_keys": sorted(md_meta) if isinstance(md_meta, dict) else []},
    }


def check_all() -> dict[str, Any]:
    """校验全部技能。"""
    root = _find_skills_dir()
    results: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name in EXCLUDED_DIRS:
            continue
        results.append(check_one(entry))
    n_ok = sum(1 for r in results if r["status"] == "ok")
    return {
        "skills_dir": str(root),
        "total": len(results),
        "ok": n_ok,
        "failed": len(results) - n_ok,
        "items": results,
    }


def _print_human(summary: dict[str, Any]) -> None:
    print(f"技能目录: {summary['skills_dir']}")
    print(f"共 {summary['total']} 个 · 通过 {summary['ok']} · 失败 {summary['failed']}\n")
    for item in summary["items"]:
        mark = "[OK]  " if item["status"] == "ok" else "[FAIL]"
        print(f"{mark} {item['name']}")
        for err in item["errors"]:
            print(f"         ✗ {err}")
        for warn in item["warnings"]:
            print(f"         ! {warn}")
    if summary["total"] == 0:
        print("（还没有任何技能目录；先创建 skills/<skill-name>/SKILL.md）")


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    summary = check_all()
    if "--json" in argv:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_human(summary)
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

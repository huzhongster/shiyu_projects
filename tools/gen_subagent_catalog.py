#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 ``subagents/registry.py`` 生成 ``SUBAGENT_CATALOG.md``。

历史 catalog 是手写的，实际代理数从 36→37→38 后文档没有同步。这里把
「代理数、目录、职责、工具」全部从注册表实时读取，并提供 ``--check`` 给
CI / pytest 校验，避免再出现「标题写 37、页脚写 36、实际 38」。
"""
from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from subagents.registry import agent_directories  # noqa: E402


def _load() -> list[tuple[str, str, dict]]:
    rows: list[tuple[str, str, dict]] = []
    for directory in agent_directories():
        module = importlib.import_module(f"subagents.agents.{directory.name}.agent")
        agent = getattr(module, "AGENT", None)
        if not isinstance(agent, dict):
            raise TypeError(f"{directory.name} 未导出 AGENT")
        rows.append((str(agent["name"]), directory.name, agent))
    return sorted(rows, key=lambda row: row[0])


def render() -> str:
    rows = _load()
    lines = [
        f"# {len(rows)} 个 MES 子代理目录",
        "",
        "> 由 `tools/gen_subagent_catalog.py` 从 `subagents/registry.py` 自动生成。"
        "每个目录均含 `prompt.md`、`agent.py`、`tools.py`、`__init__.py`。",
        "",
        "| 子代理 | 目录 | 职责 | 领域工具 |",
        "|---|---|---|---|",
    ]
    tools: dict[str, str] = {}
    for name, directory, agent in rows:
        tool_list = list(agent.get("tools") or [])
        tool_names = [
            getattr(tool, "name", getattr(tool, "__name__", "")) for tool in tool_list
        ]
        for tool in tool_list:
            tool_name = getattr(tool, "name", getattr(tool, "__name__", ""))
            description = " ".join((getattr(tool, "description", "") or "").split())
            tools.setdefault(tool_name, description)
        lines.append(
            f"| `{name}` | `{directory}/` | {agent.get('description', '')} | "
            + "<br>".join(f"`{tool}`" for tool in tool_names)
            + " |"
        )
    lines += [
        "",
        f"共 **{len(rows)}** 个子代理。",
        "",
        "## 工具总览",
        "",
    ]
    for name in sorted(tools):
        lines.append(f"- `{name}`：{tools[name] or '（无说明）'}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 SUBAGENT_CATALOG.md")
    parser.add_argument("--out", type=Path, default=ROOT / "subagents" / "SUBAGENT_CATALOG.md")
    parser.add_argument("--check", action="store_true", help="只校验，不写文件")
    args = parser.parse_args(argv)

    text = render()
    if args.check:
        if not args.out.exists():
            print(f"✗ 缺失 {args.out}")
            return 1
        if args.out.read_text(encoding="utf-8") != text:
            print(f"✗ {args.out} 与注册表不同步，请运行 python tools/gen_subagent_catalog.py")
            return 1
        print(f"✓ {args.out} 与注册表同步")
        return 0
    args.out.write_text(text, encoding="utf-8")
    print(f"✓ 已写入 {args.out}（{text.splitlines()[0]}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""命令行入口：list / show / validate / ask。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    except ImportError:
        pass


def cmd_list(args: argparse.Namespace) -> int:
    from subagents.registry import load_subagents
    agents = load_subagents()
    if args.json:
        print(json.dumps(
            [{"name": a["name"], "description": a["description"], "tools": [getattr(t, "name", "") for t in a["tools"]]} for a in agents],
            ensure_ascii=False, indent=2,
        ))
        return 0
    print(f"共 {len(agents)} 个子代理\n")
    for agent in sorted(agents, key=lambda a: a["name"]):
        tools = ", ".join(getattr(t, "name", "") for t in agent["tools"])
        print(f"- {agent['name']}\n  {agent['description']}\n  工具：{tools}\n")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from subagents.registry import load_subagents
    agents = {a["name"]: a for a in load_subagents()}
    if args.name not in agents:
        print(f"未知代理：{args.name}。可选：{', '.join(sorted(agents))}", file=sys.stderr)
        return 2
    agent = agents[args.name]
    if args.tools_only:
        for tool in agent["tools"]:
            print(f"{getattr(tool, 'name', '')}\t{(getattr(tool, 'description', '') or '').splitlines()[0]}")
        return 0
    print(agent["system_prompt"])
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    from subagents.registry import validate_registry
    issues, agents = validate_registry()
    print(f"子代理：{len(agents)}；问题：{len(issues)}")
    for issue in issues:
        print(f"  ✗ {issue}")
    return 0 if not issues else 1


def cmd_ask(args: argparse.Namespace) -> int:
    _load_env()
    from subagents.orchestrator import build_orchestrator
    agent = build_orchestrator()
    result = agent.invoke({"messages": [{"role": "user", "content": args.question}]})
    messages = result.get("messages", [])
    if not messages:
        print("没有返回消息。", file=sys.stderr)
        return 1
    content = messages[-1].content
    if isinstance(content, list):
        content = "\n".join(
            block.get("text", "") if isinstance(block, dict) else str(block) for block in content
        )
    print(content)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mes-deepagents", description="峰梅 MES 多子代理数据智能体")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出全部子代理")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="查看某个子代理的提示词或工具")
    p_show.add_argument("name")
    p_show.add_argument("--tools-only", action="store_true")
    p_show.set_defaults(func=cmd_show)

    p_validate = sub.add_parser("validate", help="校验代理、工具和表名一致性")
    p_validate.set_defaults(func=cmd_validate)

    p_ask = sub.add_parser("ask", help="向总协调器提问")
    p_ask.add_argument("question")
    p_ask.set_defaults(func=cmd_ask)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

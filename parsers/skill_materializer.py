# -*- coding: utf-8 -*-
"""
技能固化（Skill Materialization）
==================================
P2 路线的产物阶段。当生成的解析代码通过沙箱验证后，将其固化为一个标准
Skill 目录，结构与现有 skills/root-cause-analysis 同构：

    skills/<skill_name>/
    ├── SKILL.md          ← 动态生成 frontmatter + 调用说明
    └── scripts/
        └── parser.py     ← 验证通过的解析代码（含 CLI 入口）

对结构化资产（DB/API/Mongo），生成的是"查询/分析调用"型 Skill（无 parser.py，
仅 SKILL.md 描述资产 Schema 与触发意图）。
"""

from __future__ import annotations

import datetime
import logging
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("deepagent_plc.parsers.materializer")

# skills 根目录（相对本模块定位到 deepagent_plc/skills）
_SKILLS_ROOT = Path(__file__).resolve().parent.parent / "skills"

# 追加到生成 parser.py 末尾的 CLI 入口，便于命令行/技能直接调用
_CLI_FOOTER = '''

# ============================================================
# CLI 入口（由 skill_materializer 自动追加）
# ============================================================
if __name__ == "__main__":
    import argparse
    import json as _json

    _ap = argparse.ArgumentParser(description="自动生成的日志解析器")
    _g = _ap.add_mutually_exclusive_group(required=True)
    _g.add_argument("--file", help="解析单个日志文件")
    _g.add_argument("--dir", help="解析日志目录")
    _ap.add_argument("--glob", default="*.log", help="目录模式下的文件匹配通配符")
    _ap.add_argument("--output", help="输出 JSON 文件路径（默认打印到 stdout）")
    _args = _ap.parse_args()

    if _args.file:
        _records = parse_file(_args.file)
    else:
        _records = parse_directory(_args.dir, _args.glob)

    _payload = _json.dumps(_records, ensure_ascii=False, indent=2, default=str)
    if _args.output:
        with open(_args.output, "w", encoding="utf-8") as _fh:
            _fh.write(_payload)
        print(f"已写入 {len(_records)} 条记录到 {_args.output}")
    else:
        print(_payload)
'''


@dataclass
class MaterializedSkill:
    """固化结果。"""
    skill_name: str
    skill_dir: str
    skill_md_path: str
    script_path: str | None
    reused: bool = False


def _slugify(text: str) -> str:
    """转为合法 skill 目录名（小写、连字符）。"""
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", text.strip().lower())
    s = re.sub(r"-+", "-", s).strip("-")
    return s or "asset"


def build_skill_name(tenant_id: str, business_domain: str, source_id: str) -> str:
    """构造 skill 名：log-parser-<tenant>-<domain>。"""
    parts = ["log-parser", _slugify(tenant_id), _slugify(business_domain or source_id)]
    return "-".join(p for p in parts if p)


# ============================================================
# SKILL.md 生成
# ============================================================

def render_parser_skill_md(
    *,
    skill_name: str,
    tenant_id: str,
    business_domain: str,
    source_dir: str,
    fingerprint: str,
    sample_fields: list[str],
    file_patterns: list[str],
    encoding: str,
) -> str:
    """渲染 raw 日志解析型 Skill 的 SKILL.md。"""
    today = datetime.date.today().isoformat()
    fields_table = "\n".join(
        f"| {f} | 解析提取字段 |" for f in (sample_fields or ["timestamp", "level", "message"])
    )
    patterns_str = ", ".join(file_patterns) if file_patterns else "未识别"

    return f"""---
name: {skill_name}
description: >
  解析 {tenant_id} / {business_domain or '通用'} 业务日志的专用技能。
  自动遍历日志目录或文件，调用 scripts/parser.py 提取结构化记录，
  供后续根因分析、节拍分析等下游技能消费。
  适用于已注册的日志资产: {source_dir}
license: MIT
allowed_tools:
  - skill_load
metadata:
  skill_kind: log_parser
  tenant_id: {tenant_id}
  business_domain: {business_domain}
  source_path: {source_dir}
  fingerprint: {fingerprint}
  encoding: {encoding}
  generated_at: {today}
  validated: true
---

# {tenant_id} / {business_domain or '通用'} 日志解析技能

## 技能概述

本技能由系统在数据源注册阶段自动生成并经沙箱验证。负责将原始 raw 日志
（{patterns_str}）解析为标准化结构记录。

## 适用场景

- 用户请求分析 `{source_dir}` 下的日志
- 下游根因/节拍/质量分析技能需要结构化日志输入
- 遇到相同格式（指纹 `{fingerprint}`）的新日志目录可直接复用

## 调用方式

```bash
# 解析单个文件
python skills/{skill_name}/scripts/parser.py --file <日志文件路径>

# 解析整个目录
python skills/{skill_name}/scripts/parser.py --dir <日志目录> --glob "*.log" --output records.json
```

解析器暴露两个标准接口（供程序化调用）：

- `parse_file(file_path: str) -> list[dict]`
- `parse_directory(dir_path: str, file_glob: str = "*.log") -> list[dict]`

## 输出字段

| 字段 | 说明 |
|------|------|
{fields_table}

## 元信息

- 编码: `{encoding}`
- 格式指纹: `{fingerprint}`
- 命名规律: {patterns_str}
- 生成日期: {today}
"""


def render_structured_skill_md(
    *,
    skill_name: str,
    tenant_id: str,
    source_type: str,
    source_id: str,
    schema_summary: str,
) -> str:
    """渲染结构化资产（DB/API/Mongo）的调用型 Skill 的 SKILL.md。"""
    today = datetime.date.today().isoformat()
    return f"""---
name: {skill_name}
description: >
  {source_type} 结构化数据资产 {source_id} 的查询/分析技能。
  当对话中识别到针对该资产的查询意图时加载，按资产 Schema 生成查询并分析结果。
license: MIT
allowed_tools:
  - skill_load
metadata:
  skill_kind: structured_query
  tenant_id: {tenant_id}
  source_type: {source_type}
  source_id: {source_id}
  generated_at: {today}
---

# {source_type} 资产查询技能 ({source_id})

## 技能概述

本技能针对已注册的 {source_type} 结构化资产 `{source_id}`。数据本身已结构化，
无需生成解析代码；本技能描述资产 Schema 与典型查询意图，供对话触发时使用。

## 资产 Schema

{schema_summary}

## 触发意图

- 用户询问与该资产相关的统计、明细、趋势
- 由 IntentAgent 识别后加载本技能，结合 text2sql / db_fetch 子 Agent 查询

## 元信息

- 资产类型: `{source_type}`
- 资产 ID: `{source_id}`
- 生成日期: {today}
"""


# ============================================================
# 物化写盘
# ============================================================

def materialize_parser_skill(
    *,
    skill_name: str,
    parser_code: str,
    tenant_id: str,
    business_domain: str,
    source_dir: str,
    fingerprint: str,
    sample_fields: list[str],
    file_patterns: list[str],
    encoding: str,
    overwrite: bool = False,
    skills_root: Path | None = None,
) -> MaterializedSkill:
    """将验证通过的解析代码固化为 Skill 目录。

    Args:
        parser_code: 已通过沙箱验证的解析器源代码（须含 parse_file/parse_directory）
        overwrite: 目标已存在时是否覆盖；False 则视为复用并直接返回
    """
    root = skills_root or _SKILLS_ROOT
    skill_dir = root / skill_name
    scripts_dir = skill_dir / "scripts"
    skill_md = skill_dir / "SKILL.md"
    script_file = scripts_dir / "parser.py"

    if skill_dir.exists() and not overwrite:
        logger.info("Skill 已存在，复用: %s", skill_dir)
        return MaterializedSkill(
            skill_name=skill_name,
            skill_dir=str(skill_dir),
            skill_md_path=str(skill_md),
            script_path=str(script_file) if script_file.exists() else None,
            reused=True,
        )

    scripts_dir.mkdir(parents=True, exist_ok=True)

    # 写解析脚本（追加 CLI footer，若生成代码自带 __main__ 则不重复追加）
    code = parser_code.rstrip()
    if '__name__ == "__main__"' not in code and "__name__ == '__main__'" not in code:
        code = code + "\n" + _CLI_FOOTER
    script_file.write_text(code, encoding="utf-8")

    # 写 SKILL.md
    md = render_parser_skill_md(
        skill_name=skill_name,
        tenant_id=tenant_id,
        business_domain=business_domain,
        source_dir=source_dir,
        fingerprint=fingerprint,
        sample_fields=sample_fields,
        file_patterns=file_patterns,
        encoding=encoding,
    )
    skill_md.write_text(md, encoding="utf-8")

    logger.info("已固化解析技能: %s", skill_dir)
    return MaterializedSkill(
        skill_name=skill_name,
        skill_dir=str(skill_dir),
        skill_md_path=str(skill_md),
        script_path=str(script_file),
        reused=False,
    )


def materialize_structured_skill(
    *,
    skill_name: str,
    tenant_id: str,
    source_type: str,
    source_id: str,
    schema_summary: str,
    overwrite: bool = False,
    skills_root: Path | None = None,
) -> MaterializedSkill:
    """为结构化资产固化调用型 Skill（无 parser.py）。"""
    root = skills_root or _SKILLS_ROOT
    skill_dir = root / skill_name
    skill_md = skill_dir / "SKILL.md"

    if skill_dir.exists() and not overwrite:
        return MaterializedSkill(
            skill_name=skill_name,
            skill_dir=str(skill_dir),
            skill_md_path=str(skill_md),
            script_path=None,
            reused=True,
        )

    skill_dir.mkdir(parents=True, exist_ok=True)
    md = render_structured_skill_md(
        skill_name=skill_name,
        tenant_id=tenant_id,
        source_type=source_type,
        source_id=source_id,
        schema_summary=schema_summary,
    )
    skill_md.write_text(md, encoding="utf-8")
    logger.info("已固化结构化资产技能: %s", skill_dir)
    return MaterializedSkill(
        skill_name=skill_name,
        skill_dir=str(skill_dir),
        skill_md_path=str(skill_md),
        script_path=None,
        reused=False,
    )

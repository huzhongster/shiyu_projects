"""技能目录扫描与导入。

把上一轮生成的 skills/<分类>/<slug>/ 目录树读成数据库记录。
SKILL.md 的 YAML frontmatter 只用来兜底补全，主数据仍以 skill.json 为准。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.core.logging import get_logger

logger = get_logger("skillhub.skill_catalog")

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
_CATEGORY_LABEL_RE = re.compile(r"^\d{2}-(.+)$")


def _parse_frontmatter(text: str) -> dict[str, str]:
    """极简 YAML frontmatter 解析，只处理 key: value 与折叠块。

    不引入 PyYAML 是为了让导入脚本零额外依赖。
    """
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    out: dict[str, str] = {}
    current_key: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        nonlocal current_key, buffer
        if current_key is not None:
            out[current_key] = " ".join(x.strip() for x in buffer if x.strip()).strip()
        current_key, buffer = None, []

    for raw_line in match.group(1).splitlines():
        if not raw_line.strip():
            continue
        if raw_line.startswith((" ", "\t")) and current_key:
            buffer.append(raw_line.strip().lstrip(">|-").strip())
            continue
        flush()
        if ":" in raw_line:
            key, _, value = raw_line.partition(":")
            current_key = key.strip()
            val = value.strip().lstrip(">|-").strip()
            if val:
                buffer.append(val)
    flush()
    return out


def _category_label(raw_dir_name: str) -> str:
    m = _CATEGORY_LABEL_RE.match(raw_dir_name)
    return m.group(1) if m else raw_dir_name


def scan_skills(root: Path) -> list[dict[str, Any]]:
    """返回可直接写入 skills 表的记录列表。"""
    if not root.exists():
        logger.warning("技能根目录不存在，跳过扫描", extra={"extra_fields": {"root": str(root)}})
        return []

    records: list[dict[str, Any]] = []
    for cat_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for skill_dir in sorted(p for p in cat_dir.iterdir() if p.is_dir()):
            manifest = skill_dir / "skill.json"
            if not manifest.exists():
                continue
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning(
                    "skill.json 解析失败，已跳过",
                    extra={"extra_fields": {"path": str(manifest), "reason": str(exc)}},
                )
                continue

            slug = str(data.get("name") or skill_dir.name).strip()
            if not slug:
                continue

            display_name = str(data.get("displayName") or slug)
            scene = str(data.get("scene") or "")
            capability = str(data.get("capability") or "")

            # 兜底：skill.json 字段缺失时，从 SKILL.md frontmatter 补
            skill_md = skill_dir / "SKILL.md"
            if skill_md.exists() and (not scene or not capability):
                fm = _parse_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
                scene = scene or fm.get("name", "")
                capability = capability or fm.get("description", "")
                display_name = display_name or fm.get("name", slug)

            sources = data.get("dataSources") or ["csv"]
            if not isinstance(sources, list):
                sources = ["csv"]

            records.append(
                {
                    "slug": slug,
                    "display_name": display_name[:200],
                    "category": cat_dir.name,
                    "category_label": _category_label(cat_dir.name)[:60],
                    "priority": str(data.get("priority") or "P3")[:4],
                    "sequence": int(data.get("sequence") or 0),
                    "scene": scene[:200],
                    "capability": capability,
                    "value": str(data.get("value") or ""),
                    "acceptance": str(data.get("acceptance") or ""),
                    "default_table": str(data.get("defaultTable") or "")[:120],
                    "metric_count": len(data.get("metrics") or []),
                    "root_cause_count": int(data.get("rootCauseCount") or 0),
                    "data_sources": ",".join(str(s) for s in sources)[:120],
                    "source_path": str(skill_dir),
                }
            )

    logger.info(
        "技能目录扫描完成",
        extra={"extra_fields": {"root": str(root), "found": len(records)}},
    )
    return records

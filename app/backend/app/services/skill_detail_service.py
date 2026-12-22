"""技能详情：把技能目录里的内容读出来给前端展示。

展示哪些东西
-----------
    SKILL.md      说明书全文（怎么用、什么时候用）
    skill.json    指标与工艺窗口（LSL / USL / 权重 / 漂移窗口）
    rules.json    根因规则（判据、置信度、建议动作）
    datasource.json 数据源配置
    文件清单      目录里有什么

路径安全
-------
技能目录来自数据库的 source_path，属"半可信"数据（可能被手工改过）。
因此一律先 resolve，再校验结果仍位于 skills_root 之内；不通过就退回
按 category/slug 拼接的规范路径，全部不可用才报 404。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import SkillNotFoundError
from app.repositories import InstallationRepository, SkillRepository

# SKILL.md 可能很长，但没必要把整个文件塞进响应体
MAX_DOC_CHARS = 120_000
MAX_FILES = 200
SKIP_DIRS = {"__pycache__", "out", ".git", ".idea", ".vscode"}

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{0,119}$")


class SkillDetailService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.skills = SkillRepository(db)
        self.installations = InstallationRepository(db)

    def detail(self, slug: str, *, user_id: int | None) -> dict[str, Any]:
        if not _SLUG_RE.match((slug or "").strip()):
            raise SkillNotFoundError(f"技能 {slug} 不存在")
        skill = self.skills.get_by_slug(slug)
        if skill is None:
            raise SkillNotFoundError(f"技能 {slug} 不存在")

        base = self._resolve_dir(skill)
        manifest = self._read_json(base / "skill.json")
        rules = self._read_json(base / "rules.json")
        datasource = self._read_json(base / "datasource.json")

        installed = bool(user_id) and self.installations.exists(user_id, skill.id)  # type: ignore[arg-type]

        return {
            "slug": skill.slug,
            "display_name": skill.display_name,
            "category": skill.category,
            "category_label": skill.category_label,
            "priority": skill.priority,
            "sequence": skill.sequence,
            "scene": skill.scene,
            "capability": skill.capability,
            "value": skill.value,
            "acceptance": skill.acceptance or str(manifest.get("acceptance") or ""),
            "default_table": skill.default_table or str(manifest.get("defaultTable") or ""),
            "version": str(manifest.get("version") or "1.0.0"),
            "language": str(manifest.get("language") or "zh-CN"),
            "entrypoint": str(manifest.get("entrypoint") or rules.get("entrypoint") or ""),
            "installed": installed,
            "data_sources": skill.datasource_list,
            "metrics": self._metrics(rules, manifest),
            "root_causes": self._root_causes(rules),
            "actions": self._actions(rules),
            "datasource": datasource,
            "files": self._files(base),
            "skill_md": self._read_text(base / "SKILL.md"),
            "source_path": str(base),
        }

    # ── 目录定位 ────────────────────────────────────────────────────────
    def _resolve_dir(self, skill: Any) -> Path:
        """返回可信的技能目录；越界或不存在则退回规范路径"""
        try:
            root = settings.skills_root_path.resolve()
        except OSError as exc:  # pragma: no cover
            raise SkillNotFoundError("技能源目录不可用") from exc

        if not root.is_dir():
            raise SkillNotFoundError("技能源目录不存在")

        candidates: list[Path] = []
        raw = getattr(skill, "source_path", "") or ""
        if raw:
            candidates.append(Path(raw))
        candidates.append(root / str(skill.category) / str(skill.slug))

        for cand in candidates:
            try:
                real = cand.resolve()
            except OSError:
                continue
            # 关键：解析后必须仍在 skills_root 之内，否则整条候选丢弃
            try:
                real.relative_to(root)
            except ValueError:
                continue
            if real.is_dir():
                return real

        raise SkillNotFoundError(f"技能 {skill.slug} 的源目录不可用")

    # ── 内容读取 ────────────────────────────────────────────────────────
    @staticmethod
    def _read_text(path: Path) -> str:
        if not path.is_file():
            return ""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        if len(text) > MAX_DOC_CHARS:
            text = text[:MAX_DOC_CHARS] + "\n\n…（内容过长已截断）"
        return text

    @classmethod
    def _read_json(cls, path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _num(value: Any) -> float | None:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        return None

    @classmethod
    def _metrics(cls, rules: dict[str, Any], manifest: dict[str, Any]) -> list[dict[str, Any]]:
        """优先用 rules.json（字段名是 drift_window），缺失时退回 skill.json。"""
        raw = rules.get("metrics")
        if not isinstance(raw, list) or not raw:
            raw = manifest.get("metrics")
        if not isinstance(raw, list):
            return []

        out: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            out.append(
                {
                    "col": str(item.get("col") or ""),
                    "label": str(item.get("label") or item.get("col") or ""),
                    "unit": str(item.get("unit") or ""),
                    "lsl": cls._num(item.get("lsl")),
                    "usl": cls._num(item.get("usl")),
                    "weight": cls._num(item.get("weight")),
                    # skill.json 用驼峰，rules.json 用下划线，两种都认
                    "drift_window": cls._num(item.get("drift_window", item.get("driftWindow"))),
                    "drift_tol": cls._num(item.get("drift_tol", item.get("driftTol"))),
                }
            )
        return out

    @staticmethod
    def _root_causes(rules: dict[str, Any]) -> list[dict[str, Any]]:
        raw = rules.get("root_causes")
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            when = item.get("when") if isinstance(item.get("when"), dict) else {}
            out.append(
                {
                    "id": str(item.get("id") or ""),
                    "title": str(item.get("title") or ""),
                    "metric": str(when.get("metric") or ""),
                    "op": str(when.get("op") or ""),
                    "threshold": SkillDetailService._num(when.get("value")),
                    "evidence": str(item.get("evidence") or ""),
                    "action": str(item.get("action") or ""),
                    "confidence": SkillDetailService._num(item.get("confidence")),
                }
            )
        return out

    @staticmethod
    def _actions(rules: dict[str, Any]) -> dict[str, list[str]]:
        raw = rules.get("actions")
        if not isinstance(raw, dict):
            return {}
        out: dict[str, list[str]] = {}
        for key, value in raw.items():
            if isinstance(value, list):
                out[str(key)] = [str(v) for v in value]
        return out

    @staticmethod
    def _files(base: Path) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        try:
            entries = sorted(base.rglob("*"))
        except OSError:
            return out

        for path in entries:
            if len(out) >= MAX_FILES:
                break
            try:
                rel = path.relative_to(base)
            except ValueError:
                continue
            if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts):
                continue
            is_dir = path.is_dir()
            try:
                size = path.stat().st_size if not is_dir else 0
            except OSError:
                size = 0
            out.append({"path": rel.as_posix(), "size": size, "kind": "dir" if is_dir else "file"})
        return out

# -*- coding: utf-8 -*-
"""
解析技能注册表（复用判定）
============================
维护"已固化解析 Skill"的索引，避免对相同格式/相同目录重复调用 LLM 生成。

双索引复用判定：
  1. 目录路径索引：同一 (tenant, dir_path) 已注册 → 直接复用
  2. 格式指纹索引：不同目录但格式指纹相同 → 复用同一脚本

持久化：JSON 文件（config/parser_skill_index.json）。注意当前实现为单进程
文件存储，与系统其它 in-memory 注册表一致；多副本部署需替换为数据库。
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, asdict
from pathlib import Path

logger = logging.getLogger("deepagent_plc.parsers.skill_registry")

_DEFAULT_INDEX_PATH = Path(__file__).resolve().parent.parent / "config" / "parser_skill_index.json"


@dataclass
class ParserSkillRecord:
    """一条已固化解析 Skill 的索引记录。"""
    tenant_id: str
    source_id: str
    skill_name: str
    skill_dir: str
    fingerprint: str
    source_path: str
    business_domain: str = ""
    encoding: str = "utf-8"
    created_at: str = ""


class ParserSkillRegistry:
    """解析技能注册表，提供复用查询与登记。"""

    def __init__(self, index_path: Path | None = None) -> None:
        self._index_path = index_path or _DEFAULT_INDEX_PATH
        self._lock = threading.RLock()
        self._records: list[ParserSkillRecord] = []
        self._load()

    # --------------------------------------------------------
    # 持久化
    # --------------------------------------------------------
    def _load(self) -> None:
        if not self._index_path.exists():
            return
        try:
            data = json.loads(self._index_path.read_text(encoding="utf-8"))
            self._records = [ParserSkillRecord(**r) for r in data]
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("解析技能索引损坏，忽略: %s", exc)
            self._records = []

    def _save(self) -> None:
        self._index_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [asdict(r) for r in self._records]
        self._index_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # --------------------------------------------------------
    # 复用查询
    # --------------------------------------------------------
    def find_by_dir(self, tenant_id: str, source_path: str) -> ParserSkillRecord | None:
        """按 (租户, 目录路径) 精确匹配已注册解析技能。"""
        norm = str(Path(source_path))
        with self._lock:
            for r in self._records:
                if r.tenant_id == tenant_id and str(Path(r.source_path)) == norm:
                    return r
        return None

    def find_by_fingerprint(self, tenant_id: str, fingerprint: str) -> ParserSkillRecord | None:
        """按 (租户, 格式指纹) 匹配。不同目录但同格式可复用脚本。"""
        with self._lock:
            for r in self._records:
                if r.tenant_id == tenant_id and r.fingerprint == fingerprint:
                    return r
        return None

    def resolve(
        self,
        tenant_id: str,
        source_path: str,
        fingerprint: str,
    ) -> ParserSkillRecord | None:
        """复用判定主入口：先按目录，再按指纹。命中即复用，未命中触发生成。"""
        hit = self.find_by_dir(tenant_id, source_path)
        if hit:
            logger.info("复用解析技能（目录命中）: %s", hit.skill_name)
            return hit
        hit = self.find_by_fingerprint(tenant_id, fingerprint)
        if hit:
            logger.info("复用解析技能（指纹命中）: %s", hit.skill_name)
            return hit
        return None

    # --------------------------------------------------------
    # 登记
    # --------------------------------------------------------
    def register(self, record: ParserSkillRecord) -> None:
        """登记一条新固化的解析技能（同 source_id 覆盖）。"""
        with self._lock:
            self._records = [
                r for r in self._records
                if not (r.tenant_id == record.tenant_id and r.source_id == record.source_id)
            ]
            self._records.append(record)
            self._save()
        logger.info("已登记解析技能: %s (%s)", record.skill_name, record.fingerprint)

    def all_records(self) -> list[ParserSkillRecord]:
        with self._lock:
            return list(self._records)


# 单例
_default_registry: ParserSkillRegistry | None = None


def get_parser_skill_registry() -> ParserSkillRegistry:
    """获取默认解析技能注册表单例。"""
    global _default_registry
    if _default_registry is None:
        _default_registry = ParserSkillRegistry()
    return _default_registry

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序数据技能集 —— 集中式路径解析与 ETL 模块复用。

与 ``mqtt_project/paths.py`` **同语义**（同样的三级覆盖优先级），但基线不同：
本文件位于 ``changcheng_project/skills/_shared/``，因此默认根是
``skills/`` 的父目录。

覆盖优先级（高 → 低）：

1. 显式入参 ``root=``
2. 环境变量 ``CC_PROJECT_ROOT``
3. 默认值：``skills/_shared`` 的上两级

!!! 本目录没有 ``SKILL.md``，因此不会被 SkillsMiddleware 当成技能 !!!

用法::

    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "_shared"))

    from cc_paths import paths
    p = paths()
    p.point_dict          # .../dict/point_dictionary.json
    p.thresholds          # .../conf/cc_thresholds.json
    p.mqtt                # .../mqtt_project

    tsdb = p.import_ingest_module("tsdb_schema")   # 复用 TAG_KEYS 等常量
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# 目录常量
# ---------------------------------------------------------------------------
#: ``.../skills/_shared``
SHARED_DIR: Path = Path(__file__).resolve().parent
#: ``.../skills``
SKILLS_DIR: Path = SHARED_DIR.parent
#: ``.../changcheng_project``
DEFAULT_PROJECT_ROOT: Path = SKILLS_DIR.parent

#: 环境变量名（与 mqtt_project/paths.py 保持一致）
ENV_PROJECT_ROOT = "CC_PROJECT_ROOT"


def resolve_root(override: Optional[Any] = None) -> Path:
    """解析工程根目录。"""
    if override not in (None, ""):
        return Path(override).expanduser().resolve()
    env = os.getenv(ENV_PROJECT_ROOT, "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return DEFAULT_PROJECT_ROOT


class SkillPaths:
    """技能集使用的路径集合。所有属性均为 :class:`pathlib.Path`。"""

    def __init__(self, root: Optional[Any] = None) -> None:
        self.root: Path = resolve_root(root)

    # ---- 目录 -------------------------------------------------------------
    @property
    def skills(self) -> Path:
        return self.root / "skills"

    @property
    def shared(self) -> Path:
        return self.skills / "_shared"

    @property
    def mqtt(self) -> Path:
        """ETL / 灌库 / 校验脚本目录（**只读复用，技能不往这里写脚本**）。"""
        return self.root / "mqtt_project"

    @property
    def conf(self) -> Path:
        return self.root / "conf"

    @property
    def dict(self) -> Path:
        return self.root / "dict"

    @property
    def docs(self) -> Path:
        return self.root / "docs"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def dict_exports(self) -> Path:
        return self.dict / "exports"

    @property
    def report_dir(self) -> Path:
        """技能产物统一落这里（不污染 docs/）。"""
        return self.tmp / "skills_report"

    # ---- 文件 -------------------------------------------------------------
    @property
    def sink_conf(self) -> Path:
        return self.conf / "ts_sink.json"

    @property
    def device_conf(self) -> Path:
        return self.conf / "device_line_config.json"

    @property
    def thresholds(self) -> Path:
        return self.conf / "cc_thresholds.json"

    @property
    def collection_manifest(self) -> Path:
        """``conf/cc_collection_manifest.json`` —— 83 项数据采集清单的机器可读版。"""
        return self.conf / "cc_collection_manifest.json"

    @property
    def data_availability(self) -> Path:
        """``conf/cc_data_availability.json`` —— 实测层快照（只由 availability_probe 刷新）。"""
        return self.conf / "cc_data_availability.json"

    @property
    def spec_limits(self) -> Path:
        return self.conf / "cc_spec_limits.json"

    @property
    def doc_distribution(self) -> Path:
        """``conf/cc_doc_distribution.json`` —— 原始工艺文档的分发矩阵（真源 → 技能）。"""
        return self.conf / "cc_doc_distribution.json"

    @property
    def doc_source_root(self) -> Path:
        """``md_docs/md`` —— 原始工艺文档**唯一真源**（只读，任何工具都不写它）。"""
        return self.root / "md_docs" / "md"

    @property
    def process_specs(self) -> Path:
        """``conf/cc_process_specs.json`` —— 由 cc-process-spec 解析出的机器可读规格库。"""
        return self.conf / "cc_process_specs.json"

    @property
    def doc_map(self) -> Path:
        """``conf/cc_doc_map.json`` —— 文档参数名 → paramCode 的**候选**映射（需人工复核）。"""
        return self.conf / "cc_doc_map.json"

    @property
    def device_dict(self) -> Path:
        return self.dict / "device_dictionary.json"

    @property
    def point_dict(self) -> Path:
        return self.dict / "point_dictionary.json"

    @property
    def ts_mapping(self) -> Path:
        return self.dict / "ts_mapping.json"

    @property
    def point_override(self) -> Path:
        return self.dict / "point_override.json"

    @property
    def schema_export(self) -> Path:
        return self.dict_exports / "changcheng_diecast.schema.json"

    @property
    def default_csv(self) -> Path:
        return self.data / "changcheng_data.csv"

    # ---- 工具 -------------------------------------------------------------
    def skill_dir(self, name: str) -> Path:
        """返回某个技能目录（不校验存在性）。"""
        return self.skills / name

    def skill_script(self, skill: str, script: str) -> Path:
        """返回 ``skills/<skill>/scripts/<script>``。"""
        return self.skill_dir(skill) / "scripts" / script

    def schema_file(self) -> Path:
        """``influxdb-skill`` 契约下的 schema 文件位置（本工程内）。"""
        return self.skill_dir("cc-influxdb-skill") / "schema" / "changcheng_diecast.json"

    def ensure(self) -> "SkillPaths":
        """创建技能产物目录（幂等）。"""
        for d in (self.tmp, self.report_dir, self.dict_exports):
            d.mkdir(parents=True, exist_ok=True)
        return self

    def missing(self) -> List[str]:
        """列出缺失的关键输入文件（供技能自检用）。"""
        keys = {
            "conf/ts_sink.json": self.sink_conf,
            "conf/device_line_config.json": self.device_conf,
            "conf/cc_thresholds.json": self.thresholds,
            "conf/cc_collection_manifest.json": self.collection_manifest,
            "conf/cc_data_availability.json": self.data_availability,
            "conf/cc_spec_limits.json": self.spec_limits,
            "dict/device_dictionary.json": self.device_dict,
            "dict/point_dictionary.json": self.point_dict,
            "dict/ts_mapping.json": self.ts_mapping,
        }
        return [k for k, v in keys.items() if not v.exists()]

    def as_dict(self) -> Dict[str, str]:
        return {
            "root": str(self.root),
            "skills": str(self.skills),
            "shared": str(self.shared),
            "mqtt": str(self.mqtt),
            "conf": str(self.conf),
            "dict": str(self.dict),
            "docs": str(self.docs),
            "tmp": str(self.tmp),
            "report_dir": str(self.report_dir),
        }

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"SkillPaths(root={self.root})"


# ---------------------------------------------------------------------------
# 单例 + ETL 模块复用
# ---------------------------------------------------------------------------
_CACHED: Optional[SkillPaths] = None


def paths(root: Optional[Any] = None) -> SkillPaths:
    """返回进程内共享的 :class:`SkillPaths`（传 ``root`` 时新建）。"""
    global _CACHED
    if root not in (None, ""):
        return SkillPaths(root)
    if _CACHED is None:
        _CACHED = SkillPaths()
    return _CACHED


def import_ingest_module(name: str, root: Optional[Any] = None):
    """从 ``mqtt_project/`` 导入同工程的 ETL 模块。

    技能**不复制** ``TAG_KEYS`` / ``FIELD_KEYS`` / ``RESERVED_MEASUREMENTS``
    这些常量，一律从这里取，保证"存储模型只有一个真相源"。

    可用模块：``paths`` / ``ts_common`` / ``tsdb_schema`` /
    ``sinks`` / ``build_dictionary`` / ...

    注意：``tsdb_schema`` / ``sinks`` 会 ``import influxdb_client``，
    纯离线场景（仅读 ``dict/``）不要调用本函数。
    """
    d = str(paths(root).mqtt)
    if d not in sys.path:
        sys.path.insert(0, d)
    return importlib.import_module(name)


if __name__ == "__main__":  # pragma: no cover - 自检
    p = paths()
    print("SkillPaths:", p)
    for k, v in p.as_dict().items():
        print(f"  {k:12} {v}")
    miss = p.missing()
    print("缺失输入文件：", miss or "无 ✓")

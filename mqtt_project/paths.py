#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序接入工程 —— 集中式路径解析。

本工程的 Python 脚本统一放在 ``changcheng_project/mqtt_project/``，而
``conf/ dict/ docs/ data/ tmp/`` 仍留在 ``changcheng_project/`` 根下。
为避免每个脚本各自拼 ``../conf`` 之类的相对路径（换个工作目录就崩），
所有路径解析集中在这里，且支持三种覆盖方式（优先级从高到低）：

1. 命令行 ``--project-root``
2. 环境变量 ``CC_PROJECT_ROOT``
3. 默认值：``mqtt_project`` 的父目录

用法::

    from paths import Paths

    p = Paths()                      # 默认
    p = Paths("/data/cc")            # 显式指定
    p.conf / "ts_sink.json"
    p.ensure()                       # 建好 tmp/ dict/exports/ 等输出目录
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional

#: 脚本所在目录（``.../changcheng_project/mqtt_project``）
SCRIPT_DIR: Path = Path(__file__).resolve().parent

#: 默认工程根（``.../changcheng_project``）
DEFAULT_PROJECT_ROOT: Path = SCRIPT_DIR.parent


def resolve_root(override: Optional[Any] = None) -> Path:
    """解析工程根目录，优先级：显式入参 > 环境变量 > 默认值。"""
    if override not in (None, ""):
        return Path(override).expanduser().resolve()
    env = os.getenv("CC_PROJECT_ROOT", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return DEFAULT_PROJECT_ROOT


class Paths:
    """工程路径集合。属性均为 :class:`pathlib.Path`。"""

    #: CSV 默认文件名（放在 ``data/`` 下）
    DEFAULT_CSV_NAME = "changcheng_data.csv"

    def __init__(self, root: Optional[Any] = None) -> None:
        self.root: Path = resolve_root(root)
        self.scripts: Path = SCRIPT_DIR

    # ---- 目录 -------------------------------------------------------------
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

    # ---- 默认文件 ---------------------------------------------------------
    @property
    def default_csv(self) -> Path:
        return self.data / self.DEFAULT_CSV_NAME

    @property
    def sink_conf(self) -> Path:
        return self.conf / "ts_sink.json"

    @property
    def device_conf(self) -> Path:
        return self.conf / "device_line_config.json"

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
    def profile_report(self) -> Path:
        return self.tmp / "profile_report.json"

    @property
    def schema_export(self) -> Path:
        return self.dict_exports / "changcheng_diecast.schema.json"

    # ---- 工具 -------------------------------------------------------------
    def ensure(self) -> "Paths":
        """创建所有输出目录（幂等）。"""
        for d in (self.conf, self.dict, self.dict_exports, self.docs, self.data, self.tmp):
            d.mkdir(parents=True, exist_ok=True)
        return self

    def as_dict(self) -> Dict[str, str]:
        return {
            "root": str(self.root),
            "scripts": str(self.scripts),
            "conf": str(self.conf),
            "dict": str(self.dict),
            "docs": str(self.docs),
            "data": str(self.data),
            "tmp": str(self.tmp),
        }

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"Paths(root={self.root})"


if __name__ == "__main__":  # pragma: no cover - 自检
    import json

    print(json.dumps(Paths().as_dict(), ensure_ascii=False, indent=2))

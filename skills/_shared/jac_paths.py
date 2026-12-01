# -*- coding: utf-8 -*-
"""jac_paths —— 技能侧路径定位（技能脚本的第一块砖）。

技能脚本位于 ``skills/<skill-name>/`` 下，运行时 cwd 不确定，
因此**不能**用相对路径找 ``dict/`` 或 ``conf/``。本模块唯一职责就是
给出稳定的绝对路径。

技能脚本的标准开头（复制粘贴即可）::

    import sys, pathlib
    _p = pathlib.Path(__file__).resolve()
    for _up in _p.parents:
        if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
            sys.path.insert(0, str(_up / "skills" / "_shared"))
            sys.path.insert(0, str(_up))
            break
    import jac_paths, jac_cli

为什么不用 ``pip install -e .``
    技能是**被 agent 在对话中现场调用**的，不能假设环境已安装本包。
    sys.path 注入是零依赖且与 ``LocalShellBackend`` 的 cwd 无关唯一可靠做法。
"""
from __future__ import annotations

import os
from pathlib import Path

__all__ = [
    "PROJECT_ROOT", "DICT_DIR", "CONF_DIR", "SKILLS_DIR", "SHARED_DIR",
    "REPORT_DIR", "OUTPUT_DIR", "resolve", "dict_path", "conf_path",
    "output_dir", "bootstrap",
]


def _find_root() -> Path:
    """按优先级定位项目根：环境变量 → 从本文件向上找特征目录。"""
    env = os.environ.get("JAC_PROJECT_ROOT")
    if env and (Path(env) / "dict").is_dir():
        return Path(env).resolve()
    for p in Path(__file__).resolve().parents:
        if (p / "dict").is_dir() and (p / "conf").is_dir() and (p / "skills").is_dir():
            return p
    # 兜底：skills/_shared/jac_paths.py → 上三级
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT: Path = _find_root()
DICT_DIR: Path = PROJECT_ROOT / "dict"
CONF_DIR: Path = PROJECT_ROOT / "conf"
SKILLS_DIR: Path = PROJECT_ROOT / "skills"
SHARED_DIR: Path = SKILLS_DIR / "_shared"
REPORT_DIR: Path = PROJECT_ROOT / "report"
OUTPUT_DIR: Path = PROJECT_ROOT / "data" / "output"


def resolve(*parts: str) -> Path:
    """拼出项目内绝对路径（不存在不报错，方便先拼后建）。"""
    return PROJECT_ROOT.joinpath(*parts)


def dict_path(name: str) -> Path:
    """取字典文件路径。``name`` 可写 ``point_dictionary`` 或 ``point_dictionary.json``。"""
    if not name.endswith(".json"):
        name += ".json"
    return DICT_DIR / name


def conf_path(name: str) -> Path:
    """取 conf/ 下配置路径（同样允许省略 .json）。"""
    if not name.endswith(".json"):
        name += ".json"
    return CONF_DIR / name


def output_dir(thread_id: str | None = None) -> Path:
    """取输出目录并确保存在。

    ``thread_id`` 会做字符白名单清洗，**防止 ../ 穿越**写坏项目其他目录。
    """
    safe = "".join(c for c in (thread_id or "default") if c.isalnum() or c in "-_")
    path = OUTPUT_DIR / (safe or "default")
    path.mkdir(parents=True, exist_ok=True)
    return path


def bootstrap() -> Path:
    """确保 ``_shared`` 与项目根都在 sys.path 上；返回项目根。

    供已经 import 到 jac_paths 之后还想动态 import 其他模块的场景使用。
    """
    import sys

    for entry in (str(SHARED_DIR), str(PROJECT_ROOT)):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    return PROJECT_ROOT

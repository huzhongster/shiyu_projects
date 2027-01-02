# -*- coding: utf-8 -*-
"""jac 技能共享库。

技能脚本**不**通过包导入，而是把自己所在目录与 ``skills/_shared``
注入 ``sys.path`` 后平铺 import::

    import sys, pathlib
    _p = pathlib.Path(__file__).resolve()
    for _up in _p.parents:
        if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
            sys.path.insert(0, str(_up / "skills" / "_shared"))
            sys.path.insert(0, str(_up))
            break
    import jac_paths, jac_cli, jac_db

本 ``__init__.py`` 同时支持包式导入（server 侧 ``from skills._shared import ...``），
两种方式都能工作，因为每个模块都写了 ``try: from . import x / except ImportError: import x``。
"""
from __future__ import annotations

__all__ = [
    "jac_paths", "jac_env", "jac_dict", "jac_cli", "jac_db", "jac_ts",
    "jac_graph", "jac_stats", "jac_specs", "jac_prep", "jac_report",
    "jac_archive", "jac_ops", "jac_production_calendar",
]

__version__ = "1.0"

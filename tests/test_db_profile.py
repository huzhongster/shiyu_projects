# -*- coding: utf-8 -*-
"""数据库环境标记位（``MES_DB_PROFILE``）在三处配置读取器里必须一致。

项目里有三个**互相独立**实现的读取器，各自读 ``config/db_config.json``：

* ``core/config_manager.py`` —— HTTP 层 / ``/health`` / 启动日志；
* ``skills/_shared/dbkit.py`` —— 技能脚本（不能反向依赖 core，只能自己实现）；
* ``subagents/core/config.py`` —— 子代理工具（模块级常量，import 时求值）。

任何一处漏了 ``profiles[profile]`` 合并，就会变成「页面连生产、工具连本地库」
这种最难查的错配，所以这里做对拍。

期望值一律从**配置文件本身**推导（不硬编码 IP）：现场可能把 production 的地址
改成别的机器，测试不应该因此变红。
"""
from __future__ import annotations

import importlib
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import pytest

from core import config_manager

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE = PROJECT_ROOT / "config" / "db_config.json"
SHARED_DIR = PROJECT_ROOT / "skills" / "_shared"

if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))
import dbkit  # noqa: E402  （路径注入后才能 import）


# --------------------------------------------------------------------------- #
# 配置读取（都基于运行时真实文件）
# --------------------------------------------------------------------------- #
def _raw_config() -> dict[str, Any]:
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def _profiles() -> dict[str, dict[str, Any]]:
    profiles = _raw_config().get("profiles") or {}
    return {name: block for name, block in profiles.items() if not str(name).startswith("_")}


def _file_profile() -> str | None:
    value = str(_raw_config().get("profile") or "").strip().lower()
    return value or None


needs_profiles = pytest.mark.skipif(
    len(_profiles()) < 2,
    reason="config/db_config.json 没有两个以上 profiles（现场配置可能只保留一套地址）",
)


# --------------------------------------------------------------------------- #
# 环境变量与模块重载（``subagents.core.config`` 是 import 时求值的常量）
# --------------------------------------------------------------------------- #
_ENV_KEYS = ("MES_DB_PROFILE", "MES_DB_SERVER", "MES_DB_PORT")


@contextmanager
def env(**values: Any) -> Iterator[None]:
    """临时设置/清除环境变量，退出时精确还原（``None`` 表示删除）。"""
    saved = {key: os.environ.get(key) for key in _ENV_KEYS}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def agent_config() -> Any:
    """重新加载 ``subagents.core.config``，让常量按当前环境重新求值。"""
    import subagents.core.config as module

    return importlib.reload(module)


@pytest.fixture(autouse=True)
def _restore_agent_config() -> Iterator[None]:
    """用例结束后把模块常量恢复成"真实环境"的值，避免污染其它测试。"""
    yield
    agent_config()


def read_all() -> dict[str, tuple[str, str, bool, str, int]]:
    """一次读出三个读取器的结果：``{读取器: (profile, source, known, server, port)}``。"""
    core = config_manager.get_db_config()
    kit = dbkit.db_config()
    agent = agent_config().describe_db()
    return {
        "core.config_manager": (
            core.profile, core.profile_source, core.profile_known, core.server, core.port,
        ),
        "skills.dbkit": (
            kit["profile"], kit["profile_source"], kit["profile_known"], kit["server"], kit["port"],
        ),
        "subagents.config": (
            agent["profile"], agent["profile_source"], agent["profile_known"],
            agent["server"], agent["port"],
        ),
    }


def assert_all_agree(expected_profile: str, expected_source: str, expected_known: bool,
                     expected_server: str, expected_port: int) -> None:
    for name, got in read_all().items():
        assert got == (expected_profile, expected_source, expected_known, expected_server, expected_port), (
            f"{name} 的标记位解析与其它读取器不一致：{got}"
        )


# --------------------------------------------------------------------------- #
# 用例
# --------------------------------------------------------------------------- #
@needs_profiles
def test_production_profile_applied_everywhere() -> None:
    """``MES_DB_PROFILE=production`` 时三处都指向 profiles.production 的地址。"""
    block = _profiles()["production"]
    with env(MES_DB_PROFILE="production", MES_DB_SERVER=None, MES_DB_PORT=None):
        assert_all_agree(
            "production", "env", True,
            str(block.get("server", _raw_config()["server"])),
            int(block.get("port", _raw_config()["port"])),
        )


@needs_profiles
def test_default_profile_comes_from_file() -> None:
    """不设环境变量时，标记位取文件里的 ``profile`` 字段。"""
    file_profile = _file_profile() or config_manager.DEFAULT_PROFILE
    with env(MES_DB_PROFILE=None, MES_DB_SERVER=None, MES_DB_PORT=None):
        profile, source, known, server, port = read_all()["core.config_manager"]
        assert profile == file_profile
        assert source == ("config" if _file_profile() else "default")
        if file_profile in _profiles():
            assert known is True
            block = _profiles()[file_profile]
            assert server == str(block.get("server", _raw_config()["server"]))
            assert port == int(block.get("port", _raw_config()["port"]))


@needs_profiles
def test_env_overrides_file_profile() -> None:
    """环境变量压住文件里的 ``profile`` 字段。"""
    file_profile = _file_profile()
    other = next(name for name in _profiles() if name != file_profile)
    with env(MES_DB_PROFILE=other, MES_DB_SERVER=None, MES_DB_PORT=None):
        profile, source, known, _, _ = read_all()["core.config_manager"]
        assert (profile, source, known) == (other, "env", True)


@needs_profiles
def test_prod_alias_normalised() -> None:
    """``prod`` / ``prd`` 折算成 ``production``，三处一致。"""
    if "production" not in _profiles():
        pytest.skip("配置里没有 production 标记")
    with env(MES_DB_PROFILE="PROD", MES_DB_SERVER=None, MES_DB_PORT=None):
        assert {name: got[0] for name, got in read_all().items()} == {
            name: "production" for name in read_all()
        }


@needs_profiles
def test_unknown_profile_falls_back_to_top_level() -> None:
    """拼错标记位时回退顶层 ``server``，并标记 ``profile_known=False``（不崩、不误连）。"""
    raw = _raw_config()
    with env(MES_DB_PROFILE="staging-typo", MES_DB_SERVER=None, MES_DB_PORT=None):
        assert_all_agree(
            "staging-typo", "env", False,
            str(raw["server"]), int(raw["port"]),
        )


@needs_profiles
def test_explicit_env_still_beats_profile() -> None:
    """``MES_DB_SERVER`` 的优先级仍然最高（历史行为不能被标记位破坏）。"""
    with env(MES_DB_PROFILE="production", MES_DB_SERVER="10.9.9.9", MES_DB_PORT="1444"):
        assert_all_agree("production", "env", True, "10.9.9.9", 1444)


def test_masked_health_exposes_profile() -> None:
    """``/health`` 的 db 段能看到标记位，且绝不含口令。"""
    with env(MES_DB_PROFILE="local", MES_DB_SERVER=None, MES_DB_PORT=None):
        masked = config_manager.get_db_config().masked()
    assert {"profile", "profile_source", "profile_known"} <= set(masked)
    assert "password" not in masked
    assert masked["profile"] == "local"

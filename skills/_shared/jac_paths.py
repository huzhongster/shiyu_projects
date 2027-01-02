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
    "PROJECT_ROOT", "DICT_DIR", "CONF_DIR", "CONFIG_DIR", "SKILLS_DIR", "SHARED_DIR",
    "REPORT_DIR", "OUTPUT_DIR", "DEFAULT_ENV", "ENV_ALIASES", "resolve", "dict_path",
    "conf_path", "output_dir", "bootstrap", "normalize_env", "resolve_env",
    "env_root", "profile_dir", "profile_config_path", "config_path",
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
CONFIG_DIR: Path = PROJECT_ROOT / "config"
SKILLS_DIR: Path = PROJECT_ROOT / "skills"
SHARED_DIR: Path = SKILLS_DIR / "_shared"
REPORT_DIR: Path = PROJECT_ROOT / "report"
OUTPUT_DIR: Path = PROJECT_ROOT / "data" / "output"

# ============================================================
# 运行环境（test / prod）—— 环境名与配置文件路径的唯一真相源
# ============================================================
#: 未显式指定时使用的环境。默认 **test**：宁可连测试库，也不能因为忘记传参
#: 而连上生产库。
DEFAULT_ENV = "test"

#: 环境名别名 → 规范名。``prod``/``production`` 是同一环境。
ENV_ALIASES: dict[str, str] = {
    "test": "test", "testing": "test", "dev": "test", "develop": "test",
    "development": "test", "local": "test", "poc": "test",
    "prod": "prod", "production": "prod", "prd": "prod", "online": "prod",
}


class UnknownEnvironmentError(ValueError):
    """环境名不在 :data:`ENV_ALIASES` 中。"""


def normalize_env(value: str | None) -> str:
    """把任意写法归一到 ``test`` / ``prod``；空值返回 :data:`DEFAULT_ENV`。

    Raises:
        UnknownEnvironmentError: 传入了未知环境名（如 ``staging``）。
            刻意抛错而不是静默回退到 test —— 拼错环境名却连到别的库，
            是生产事故的常见开端。
    """
    if value is None:
        return DEFAULT_ENV
    key = str(value).strip().lower()
    if not key:
        return DEFAULT_ENV
    try:
        return ENV_ALIASES[key]
    except KeyError:
        raise UnknownEnvironmentError(
            f"未知环境 '{value}'：只能是 test（测试/演示）或 prod（生产），"
            f"也接受别名 {', '.join(sorted(set(ENV_ALIASES) - {'test', 'prod'}))}"
        ) from None


def _peek_dotenv_value(root: Path, key: str) -> str:
    """从 ``<root>/.env`` 读一个键（只读首个匹配，不写 os.environ）。"""
    path = root / ".env"
    if not path.is_file():
        return ""
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if k.strip().removeprefix("export ").strip() == key:
                return v.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


def resolve_env(explicit: str | None = None) -> str:
    """解析当前环境：显式参数 > 进程环境 ``JAC_ENV`` > ``.env`` 里的 ``JAC_ENV`` > 默认。

    进程环境优先于 ``.env``，这样容器/CI 可以不改文件直接注入。
    """
    if explicit not in (None, ""):
        return normalize_env(explicit)
    from_env = os.environ.get("JAC_ENV", "")
    if from_env:
        return normalize_env(from_env)
    return normalize_env(_peek_dotenv_value(PROJECT_ROOT, "JAC_ENV") or DEFAULT_ENV)


def env_root() -> Path:
    """环境配置根目录 ``config/env/``。"""
    return CONFIG_DIR / "env"


def profile_dir(env: str | None = None) -> Path:
    """当前环境的配置目录 ``config/env/{test|prod}/``（存在与否都返回路径）。"""
    return env_root() / resolve_env(env)


def profile_config_path(name: str, env: str | None = None) -> Path:
    """环境覆盖文件路径 ``config/env/{env}/{name}``。"""
    if not name.endswith(".json"):
        name += ".json"
    return profile_dir(env) / name


def config_path(name: str, env: str | None = None) -> Path:
    """运行时配置文件路径：优先环境覆盖文件，其次基础 ``config/{name}``。

    ``JAC_CONFIG_FILE`` 可整体覆盖（多用于单文件临时演练/测试）。

    Note:
        返回值**可能不存在**：调用方负责回退。真正做"基础 + 覆盖"合并的是
        ``jac_env.load_config_json``，本函数只回答"该读哪个文件"。
    """
    if not name.endswith(".json"):
        name += ".json"
    override = os.environ.get("JAC_CONFIG_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    overlay = profile_config_path(name, env)
    if overlay.is_file():
        return overlay
    return CONFIG_DIR / name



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

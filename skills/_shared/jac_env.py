# -*- coding: utf-8 -*-
"""jac_env —— 环境变量加载与缺失检查。

技能脚本可能被 agent 在**任何 cwd** 下调用，也可能在一个没加载过 ``.env``
的干净 shell 里跑。本模块负责把 ``.env`` 灌进 ``os.environ``，并把
「必需变量缺失」变成**明确的一条报错**，而不是后面某次连接超时。

设计取舍：**不覆盖已存在的环境变量**。
CI/生产通过真实环境变量注入时，.env 只是本地开发的兜底，
文件不应覆盖进程环境（否则线上改配置要改文件）。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

try:  # 技能脚本平铺导入 / 包内相对导入
    from . import jac_paths
except ImportError:  # pragma: no cover - 取决于导入方式
    import jac_paths  # type: ignore[no-redef]

logger = logging.getLogger("jac_s800.env")

__all__ = [
    "load_dotenv", "require", "get", "get_int", "get_float", "get_bool",
    "masked", "describe_env", "MYSQL_KEYS", "TDENGINE_KEYS", "NEO4J_KEYS", "LLM_KEYS",
    "current_env", "load_env_profile", "load_config_json", "config_section",
    "deep_merge", "describe_env_sources", "ensure_loaded",
]

_LOADED = False
#: 由 ``.env*`` 文件写入的键。环境覆盖文件（``.env.prod``）只能覆盖这些键，
#: **不能**覆盖 shell / CI 注入的真实环境变量。
_FILE_KEYS: set[str] = set()

#: 允许生产环境回退读取基础 ``.env`` 的开关（默认不读）。
#: 为什么默认不读：``.env`` 是不入库的**本地开发**文件，里面通常填的是
#: 127.0.0.1 / CHANGE_ME 这类测试库信息。它一旦在 prod 里生效，就会通过
#: 「环境变量 > JSON」的优先级把 ``config/env/prod/db_config.json`` 整个盖掉，
#: 表现为「生产环境连上了测试库」——本项目最危险的一种静默故障。
_ALLOW_FALLBACK_ENV = "JAC_ALLOW_ENV_FALLBACK"


def allow_env_fallback() -> bool:
    """生产环境是否允许回退读基础 ``.env``（演练用，真实上线不要开）。"""
    return (os.environ.get(_ALLOW_FALLBACK_ENV) or "").strip().lower() in (
        "1", "true", "yes", "on",
    )

MYSQL_KEYS = ("JAC_DB_HOST", "JAC_DB_PORT", "JAC_DB_USER", "JAC_DB_PASSWORD", "JAC_DB_NAME")
TDENGINE_KEYS = ("JAC_TDENGINE_URL", "JAC_TDENGINE_USER", "JAC_TDENGINE_PASSWORD", "JAC_TDENGINE_DATABASE", "JAC_TDENGINE_TOKEN")
NEO4J_KEYS = ("JAC_NEO4J_URI", "JAC_NEO4J_USER", "JAC_NEO4J_PASSWORD", "JAC_NEO4J_DATABASE")
LLM_KEYS = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL")

_SECRET_HINTS = ("PASSWORD", "TOKEN", "KEY", "SECRET")


def _find_dotenv(start: Path | None = None) -> Path | None:
    """从 ``start``（默认本文件）向上找第一个 ``.env``。"""
    base = Path(start) if start is not None else Path(__file__).resolve()
    for p in (base, *base.parents) if base.is_file() else base.parents:
        candidate = p / ".env"
        if candidate.is_file():
            return candidate
    return None


def _apply_dotenv_file(target: Path, *, override: bool) -> list[str]:
    """解析一个 dotenv 文件并写入 ``os.environ``。

    ``override=False``：只补缺失键（shell 注入永远优先）。
    ``override=True`` ：允许覆盖**之前由 .env 文件写入**的键（用于环境覆盖文件），
    但仍然不会覆盖外部注入的真实环境变量。
    """
    if not target.is_file():
        return []
    written: list[str] = []
    for raw in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        # 支持 `export KEY=VAL`
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, _, val = line.partition("=")
        key = key.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        val = val.strip()
        # 去掉成对引号；保留内部空格
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:  # 行尾注释
            val = val.split(" #", 1)[0].rstrip()
        if key in os.environ and not (override and key in _FILE_KEYS):
            continue
        os.environ[key] = val
        _FILE_KEYS.add(key)
        written.append(key)
    if written:
        logger.debug(
            "dotenv 文件已加载 | file=%s written=%d keys=%s",
            target, len(written), written,
        )
    elif target.is_file():
        logger.debug("dotenv 文件无新增键（shell 已覆盖或全部为空）| file=%s", target)
    return written


def current_env() -> str:
    """当前运行环境（``test`` / ``prod``）。"""
    return jac_paths.resolve_env()


def load_env_profile(env: str | None = None, *, reset: bool = False) -> dict[str, Any]:
    """按「shell > ``.env.{env}`` > ``.env``」的优先级加载环境文件。

    与 :func:`load_dotenv` 的区别：这里在已知环境名的前提下**主动**挑文件，
    而不是被动找第一个 ``.env``。服务启动与所有工具脚本都应走这一条。

    Args:
        env: 环境名（可写别名）；``None`` 时按 :func:`jac_paths.resolve_env`。
        reset: 先清空「由 .env 写入」的标记，让覆盖文件重新生效
            （测试里切换环境时用；生产进程只加载一次）。

    Returns:
        ``{"env": 规范名, "files": [实际读取的文件], "keys": [写入的键名]}``
    """
    global _LOADED
    name = jac_paths.resolve_env(env)
    # resolve_env 优先读 JAC_ENV；显式环境名要写回，后续模块才看得到一致取值。
    if env:
        os.environ["JAC_ENV"] = name
    if reset:
        _FILE_KEYS.clear()

    root = jac_paths.PROJECT_ROOT
    files: list[Path] = []
    keys: list[str] = []

    base = root / ".env"
    # 生产环境默认**不读**基础 ``.env``：它是本地开发文件，里面的测试库口令会
    # 通过环境变量优先级覆盖掉 config/env/prod/db_config.json。
    if base.is_file() and (name != "prod" or allow_env_fallback()):
        files.append(base)
        keys += _apply_dotenv_file(base, override=False)
    elif base.is_file():
        logger.info(
            "生产环境跳过基础 .env（避免测试库口令覆盖生产配置）；"
            "确需回退请设 %s=1", _ALLOW_FALLBACK_ENV,
        )

    profile = root / f".env.{name}"
    if profile.is_file():
        files.append(profile)
        # 覆盖文件允许改掉 .env 的取值，但不改 shell 注入
        keys += _apply_dotenv_file(profile, override=True)

    _LOADED = True
    logger.info(
        "环境变量加载完成 | env=%s files=%s written_keys=%d keys=%s",
        name, [str(p) for p in files], len(keys), keys,
    )
    return {"env": name, "files": [str(p) for p in files], "keys": keys}


def load_dotenv(path: str | Path | None = None, *, override: bool = False) -> list[str]:
    """解析 ``.env`` 并写入 ``os.environ``。

    Args:
        path: 显式路径；``None`` 时按当前环境加载 ``.env`` + ``.env.{env}``。
        override: 是否覆盖已存在变量（默认 False）。

    Returns:
        实际写入的键名列表（不含被跳过的）。
    """
    global _LOADED
    if path is not None:
        target = Path(path)
        written = _apply_dotenv_file(target, override=override)
        _LOADED = True
        return written

    written: list[str] = []
    for name in ("JAC_ENV",):
        if name not in os.environ:
            peek = jac_paths._peek_dotenv_value(jac_paths.PROJECT_ROOT, name)
            if peek:
                os.environ[name] = peek
    info = load_env_profile(None)
    written.extend(info["keys"])
    _LOADED = True
    return written


def _ensure_loaded() -> None:
    if not _LOADED:
        load_dotenv()


def ensure_loaded() -> None:
    """确保 ``.env`` / ``.env.{env}`` 已加载（幂等）。

    幂等很关键：重复调用 ``load_env_profile`` 会用 ``override=True`` 的
    环境覆盖文件把进程里（CI/运维）刚设置的 ``JAC_*`` 再改回去，表现为
    「明明导出了环境变量却还是连测试库」。数据源解析层因此只在这里触发一次。
    """
    _ensure_loaded()


def get(key: str, default: str = "") -> str:
    """读字符串环境变量（自动触发 .env 加载）。"""
    _ensure_loaded()
    return os.environ.get(key, default)


def require(key: str, *, hint: str = "") -> str:
    """读必需变量；缺失时抛 ``RuntimeError``，信息里点明怎么补。

    刻意抛异常而不是返回空串：空 token 会变成「查询返回 0 行」这种
    假阴性，比直接报错难查得多。
    """
    value = get(key)
    if value:
        return value
    msg = f"缺少必需环境变量 {key}"
    if hint:
        msg += f"（{hint}）"
    msg += f"；请在 .env 中配置，或 export {key}=..."
    raise RuntimeError(msg)


def get_int(key: str, default: int) -> int:
    try:
        return int(get(key, "") or default)
    except (TypeError, ValueError):
        return default


def get_float(key: str, default: float) -> float:
    try:
        return float(get(key, "") or default)
    except (TypeError, ValueError):
        return default


def get_bool(key: str, default: bool = False) -> bool:
    raw = get(key, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on", "y")


def masked(value: str, keep: int = 4) -> str:
    """把密钥遮成 ``RINK***`` 形式，用于安全打印。"""
    if not value:
        return "(空)"
    if len(value) <= keep * 2:
        return "*" * len(value)
    return f"{value[:keep]}{'*' * 6}(len={len(value)})"


def describe_env() -> dict[str, dict[str, str]]:
    """按数据源分组返回环境变量摘要（密钥已遮蔽），供 /health 与排查用。"""
    _ensure_loaded()
    out: dict[str, dict[str, str]] = {}
    for group, keys in (
        ("mysql", MYSQL_KEYS),
        ("tdengine", TDENGINE_KEYS), ("neo4j", NEO4J_KEYS), ("llm", LLM_KEYS),
    ):
        section: dict[str, str] = {}
        for k in keys:
            v = os.environ.get(k, "")
            if any(h in k.upper() for h in _SECRET_HINTS):
                section[k] = masked(v)
            else:
                section[k] = v or "(未设置)"
        out[group] = section
    return out


# ============================================================
# JSON 配置：基础文件 + 环境覆盖文件（section 级深合并）
# ============================================================
def deep_merge(base: Any, overlay: Any) -> Any:
    """递归合并两个 JSON 值：dict 逐键合并，其余类型后者覆盖前者。

    合并是**非破坏性**的：入参不被修改，返回值是新建对象。
    """
    if isinstance(base, dict) and isinstance(overlay, dict):
        out = dict(base)
        for key, value in overlay.items():
            out[key] = deep_merge(base[key], value) if key in base else value
        return out
    return overlay if overlay is not None else base


def load_config_json(name: str, env: str | None = None) -> dict[str, Any]:
    """读取配置文件：``config/{name}`` 为底，``config/env/{env}/{name}`` 覆盖。

    * ``JAC_CONFIG_FILE`` 设置时只读该文件（不合并），用于临时演练。
    * 任一文件缺失/损坏都不抛异常 —— 缺少配置应由调用方用内置默认值兜底，
      而不是让服务起不来（与 ``core.config_manager`` 的历史行为一致）。

    Returns:
        合并后的完整配置 dict（含 ``_comment`` 等说明字段）。
    """
    name = name if name.endswith(".json") else f"{name}.json"
    override_file = os.environ.get("JAC_CONFIG_FILE", "").strip()
    if override_file:
        return _read_json(Path(override_file).expanduser())

    base_doc = _read_json(jac_paths.CONFIG_DIR / name)
    profile = jac_paths.profile_config_path(name, env)
    if profile.is_file():
        overlay_doc = _read_json(profile)
        if overlay_doc:
            return deep_merge(base_doc, overlay_doc)
    return base_doc


def _read_json(path: Path) -> dict[str, Any]:
    """读 JSON 对象；不存在/解析失败/不是对象都返回空 dict。"""
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("配置文件解析失败：%s", path, exc_info=True)
        return {}
    return raw if isinstance(raw, dict) else {}


def config_section(name: str, section: str, env: str | None = None) -> dict[str, Any]:
    """取配置文件的某一个段落；段落缺失或不是 dict 时返回空 dict。"""
    seg = load_config_json(name, env).get(section)
    return {k: v for k, v in seg.items() if not k.startswith("_")} if isinstance(seg, dict) else {}


def describe_env_sources(env: str | None = None) -> dict[str, Any]:
    """当前环境与配置文件来源（脱敏，供 /health 与 preflight 展示）。"""
    name = jac_paths.resolve_env(env)
    profile = jac_paths.profile_dir(name)
    root = jac_paths.PROJECT_ROOT
    base_ok = name != "prod" or allow_env_fallback()
    dotenv_files: list[str] = []
    if base_ok and (root / ".env").is_file():
        dotenv_files.append(str(root / ".env"))
    if (root / f".env.{name}").is_file():
        dotenv_files.append(str(root / f".env.{name}"))
    return {
        "env": name,
        "profile_dir": str(profile),
        "profile_active": profile.is_dir(),
        "base_dotenv_allowed": base_ok,
        "dotenv_files": dotenv_files,
        "config_files": {
            stem: {
                "base": str(jac_paths.CONFIG_DIR / f"{stem}.json"),
                "profile": str(jac_paths.profile_config_path(stem, name)),
                "profile_active": jac_paths.profile_config_path(stem, name).is_file(),
            }
            for stem in ("db_config", "llm_config")
        },
    }

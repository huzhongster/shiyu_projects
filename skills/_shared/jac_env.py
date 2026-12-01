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

import os
from pathlib import Path

__all__ = [
    "load_dotenv", "require", "get", "get_int", "get_float", "get_bool",
    "masked", "describe_env", "MYSQL_KEYS", "INFLUX_KEYS", "NEO4J_KEYS", "LLM_KEYS",
]

_LOADED = False

MYSQL_KEYS = ("JAC_DB_HOST", "JAC_DB_PORT", "JAC_DB_USER", "JAC_DB_PASSWORD", "JAC_DB_NAME")
INFLUX_KEYS = ("JAC_INFLUXDB_URL", "JAC_INFLUXDB_ORG", "JAC_INFLUXDB_BUCKET", "JAC_INFLUXDB_TOKEN")
NEO4J_KEYS = ("JAC_NEO4J_URI", "JAC_NEO4J_USER", "JAC_NEO4J_PASSWORD", "JAC_NEO4J_DATABASE")
LLM_KEYS = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL")

_SECRET_HINTS = ("PASSWORD", "TOKEN", "KEY", "SECRET")


def load_dotenv(path: str | Path | None = None, *, override: bool = False) -> list[str]:
    """解析 ``.env`` 并写入 ``os.environ``。

    Args:
        path: 显式路径；``None`` 时从本文件向上找第一个 ``.env``。
        override: 是否覆盖已存在变量（默认 False）。

    Returns:
        实际写入的键名列表（不含被跳过的）。
    """
    global _LOADED
    target: Path | None
    if path is not None:
        target = Path(path)
    else:
        target = None
        for p in Path(__file__).resolve().parents:
            if (p / ".env").exists():
                target = p / ".env"
                break

    written: list[str] = []
    if target is None or not target.exists():
        _LOADED = True
        return written

    for raw in target.read_text(encoding="utf-8").splitlines():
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
        if not override and key in os.environ:
            continue
        os.environ[key] = val
        written.append(key)

    _LOADED = True
    return written


def _ensure_loaded() -> None:
    if not _LOADED:
        load_dotenv()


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
        ("mysql", MYSQL_KEYS), ("influxdb", INFLUX_KEYS),
        ("neo4j", NEO4J_KEYS), ("llm", LLM_KEYS),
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

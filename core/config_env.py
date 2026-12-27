# -*- coding: utf-8 -*-
"""core.config_env —— 运行环境（test / prod）解析与配置校验。

本模块是 ``skills/_shared/jac_paths`` + ``jac_env`` 的 **core 侧适配层**：

* 解析环境名（``--env`` > ``JAC_ENV`` > ``.env`` > 默认 test）；
* 返回「基础配置 + 环境覆盖」合并后的 JSON（供 config_manager / llm_runtime 复用）；
* 生产环境启动前的 fail-fast 校验（占位符 / 空口令 / POC 截止日残留）。

为什么单独一层而不是直接改 ``config_manager``
    ``config_manager`` 只负责「连什么库」，环境解析还要被 LLM、多模态、
    preflight、/health 共用。把环境语义集中在这里，避免每个消费者各写一套
    "读哪个文件"的判断 —— 那正是配置漂移的来源。

优先级（每项独立生效）::

    显式参数 --env
     > 进程环境 JAC_ENV
     > 项目根 .env 中的 JAC_ENV
     > 默认 test

    shell 环境变量 > .env.{env} > .env
    config/{name}.json  <  config/env/{env}/{name}.json（section 级深合并）
"""
from __future__ import annotations

import os
import sys
from typing import Any

import logging

logger = logging.getLogger("jac_s800.config_env")

# core 在本项目里可能先于 skills 被导入：把 _shared 前置，保证 `import jac_env`
# 在任何入口（server / tools / pytest）都能解析。
_SHARED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skills", "_shared")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)

import jac_env          # noqa: E402
import jac_paths        # noqa: E402

__all__ = [
    "PLACEHOLDER", "DEFAULT_ENV", "current_env", "normalize_env", "config_path",
    "profile_dir", "load_config_json", "config_section", "describe_sources",
    "validate_environment", "require_valid_environment", "bootstrap_environment",
]

#: 生产配置模板里的占位符。校验时命中即视为"未填写"，除非显式放行。
PLACEHOLDER = "PROD_CHANGE_ME"

DEFAULT_ENV = jac_paths.DEFAULT_ENV

#: 允许占位符通过的真实环境变量（演练/演示用，生产不要设）
_ALLOW_PLACEHOLDER_ENV = "JAC_ALLOW_PLACEHOLDER"

#: 各数据源必填字段（缺任一项都无法建连）
_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "mysql": ("host", "port", "user", "password", "database"),
    "archive_mysql": ("host", "port", "user", "password", "database"),
    "tdengine": ("url", "user", "password", "database"),
    "neo4j": ("uri", "user", "password", "database"),
}


def current_env() -> str:
    """当前运行环境（``test`` / ``prod``）。"""
    return jac_paths.resolve_env()


def normalize_env(value: str | None) -> str:
    """环境名归一（别名 → ``test``/``prod``）；未知名字抛 ``ValueError``。"""
    return jac_paths.normalize_env(value)


def config_path(name: str) -> str:
    """当前环境实际读取的配置文件路径（已存在的环境覆盖文件优先）。"""
    return str(jac_paths.config_path(name))


def profile_dir(env: str | None = None) -> str:
    """环境配置目录 ``config/env/{env}/``。"""
    return str(jac_paths.profile_dir(env))


def load_config_json(name: str, env: str | None = None) -> dict[str, Any]:
    """读取「基础 + 环境覆盖」合并后的配置（不抛异常）。"""
    return jac_env.load_config_json(name, env)


def config_section(name: str, section: str, env: str | None = None) -> dict[str, Any]:
    """读取合并后配置的某个段落（跳过 ``_`` 开头的说明字段）。"""
    return jac_env.config_section(name, section, env)


def describe_sources(env: str | None = None) -> dict[str, Any]:
    """当前环境、dotenv 文件、配置文件来源（脱敏）。"""
    return jac_env.describe_env_sources(env)


def bootstrap_environment(env: str | None = None, *, reset: bool = False) -> dict[str, Any]:
    """设置并加载环境（服务启动 / 工具脚本入口调用一次）。

    做三件事：
      1. 归一环境名并写回 ``os.environ["JAC_ENV"]`` —— 子进程与技能脚本据此
         继承同一环境；
      2. 按 ``.env.{env}`` → ``.env`` 顺序加载（不覆盖 shell 注入的变量）；
      3. 返回环境与来源摘要，供启动日志打印。
    """
    name = jac_paths.resolve_env(env)
    os.environ["JAC_ENV"] = name
    jac_env.load_env_profile(name, reset=reset)
    sources = describe_sources(name)
    result = {
        "env": name,
        "dotenv": [p for p in (
            os.path.join(str(jac_paths.PROJECT_ROOT), ".env"),
            os.path.join(str(jac_paths.PROJECT_ROOT), f".env.{name}"),
        ) if os.path.isfile(p)],
        "sources": sources,
    }
    logger.info(
        "[config] bootstrap 完成 | env=%s dotenv=%s profile_active=%s",
        name, result["dotenv"], sources.get("profile_active"),
    )
    return result


def _allow_placeholder() -> bool:
    return (os.environ.get(_ALLOW_PLACEHOLDER_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


_GAUSS_ALIASES = {"gauss", "gaussdb", "opengauss", "open-gauss", "postgres", "postgresql", "pg"}

#: 校验时的环境变量覆盖（field → 候选环境变量，按顺序取第一个已设置的）
_FIELD_ENV: dict[str, dict[str, tuple[str, ...]]] = {
    "mysql": {
        "host": ("JAC_DB_HOST",),
        "port": ("JAC_DB_PORT",),
        "user": ("JAC_DB_USER",),
        "password": ("JAC_DB_PASSWORD",),
        "database": ("JAC_DB_NAME",),
        "dialect": ("JAC_DB_DIALECT",),
        "schema": ("JAC_DB_SCHEMA", "JAC_MES_DB_SCHEMA"),
    },
    "archive_mysql": {
        "host": ("JAC_ARCHIVE_DB_HOST", "JAC_DB_HOST"),
        "port": ("JAC_ARCHIVE_DB_PORT", "JAC_DB_PORT"),
        "user": ("JAC_ARCHIVE_DB_USER", "JAC_DB_USER"),
        "password": ("JAC_ARCHIVE_DB_PASSWORD", "JAC_DB_PASSWORD"),
        "database": ("JAC_ARCHIVE_DB_NAME", "JAC_DB_NAME"),
        "dialect": ("JAC_ARCHIVE_DB_DIALECT", "JAC_DB_DIALECT"),
        "schema": ("JAC_ARCHIVE_DB_SCHEMA", "JAC_DB_SCHEMA"),
    },
    "tdengine": {
        "url": ("JAC_TDENGINE_URL",),
        "user": ("JAC_TDENGINE_USER",),
        "password": ("JAC_TDENGINE_PASSWORD",),
        "database": ("JAC_TDENGINE_DATABASE",),
        "token": ("JAC_TDENGINE_TOKEN",),
    },
    "neo4j": {
        "uri": ("JAC_NEO4J_URI",),
        "user": ("JAC_NEO4J_USER",),
        "password": ("JAC_NEO4J_PASSWORD",),
        "database": ("JAC_NEO4J_DATABASE",),
    },
}


def _effective_value(
    section: str,
    field: str,
    segment: dict[str, Any],
    *,
    use_env: bool = True,
) -> Any:
    """校验时取「环境变量 > JSON」的有效值。

    ``config_manager`` 运行时就是按这个优先级合并的；校验若只看 JSON，
    会出现「JSON 是占位符、但 .env.prod 已提供真实值却拒绝启动」的假失败。

    ``use_env=False`` 用于「当前进程加载的不是目标环境」的场景（例如测试进程
    加载的是 .env 测试值，却调用 ``validate_environment("prod")``）：此时
    必须只看 JSON，不能把测试库口令误判成生产配置。
    """
    if not use_env:
        return segment.get(field)
    dialect = str(
        os.environ.get("JAC_DB_DIALECT")
        or segment.get("dialect")
        or "mysql"
    ).strip().lower()
    is_gauss = dialect in _GAUSS_ALIASES

    if section in ("mysql", "archive_mysql"):
        # GaussDB 下两个“库”其实是同一个 M 兼容库；JAC_GAUSS_DB_NAME 优先
        if field == "database" and is_gauss and "JAC_GAUSS_DB_NAME" in os.environ:
            return os.environ["JAC_GAUSS_DB_NAME"]
        if section == "archive_mysql" and field == "schema" and is_gauss:
            if "JAC_ARCHIVE_DB_SCHEMA" in os.environ:
                return os.environ["JAC_ARCHIVE_DB_SCHEMA"]
            # 不要把 MES 的 JAC_DB_SCHEMA 当作归档 schema（见 config_manager 同名逻辑）
            if segment.get("schema"):
                return segment.get("schema")
        if section == "mysql" and field == "schema" and is_gauss:
            if "JAC_MES_DB_SCHEMA" in os.environ:
                return os.environ["JAC_MES_DB_SCHEMA"]

    for env_key in _FIELD_ENV.get(section, {}).get(field, ()):
        if env_key in os.environ:
            return os.environ[env_key]
    return segment.get(field)


def validate_environment(env: str | None = None) -> dict[str, Any]:
    """校验当前环境的配置是否可安全启动。

    Returns:
        ``{"ok": bool, "env": str, "errors": [...], "warnings": [...], "sources": {...}}``

    规则：
      * **prod**：环境覆盖文件必须存在（否则会静默连上测试库）；
        任何字段残留 ``PROD_CHANGE_ME``、必填字段为空、残留 ``JAC_NOW``
        都算 error。``JAC_ALLOW_PLACEHOLDER=1`` 时占位符降级为 warning
        （只用于演练，不用于真正上线）。
      * **test**：只做结构校验 —— 缺字段、配置文件解析失败记为 error。
    """
    name = jac_paths.resolve_env(env)
    errors: list[str] = []
    warnings: list[str] = []
    # 只有当前进程已加载的正是目标环境时，环境变量才参与“有效值”计算；
    # 否则（典型是 pytest 加载了 .env 测试值却校验 prod）只看 JSON。
    use_env = (os.environ.get("JAC_ENV") or "").strip().lower() == name

    db = load_config_json("db_config", name)
    if not db:
        errors.append("config/db_config.json 缺失或解析失败")

    for section, fields in _REQUIRED_FIELDS.items():
        seg = db.get(section)
        if not isinstance(seg, dict):
            warnings.append(f"db_config 缺少 '{section}' 段")
            continue
        for field in fields:
            value = str(_effective_value(section, field, seg, use_env=use_env) or "").strip()
            if not value:
                msg = f"db_config.{section}.{field} 为空"
                (errors if name == "prod" else warnings).append(msg)
                continue
            if PLACEHOLDER in value:
                msg = f"db_config.{section}.{field} 仍是占位符 {PLACEHOLDER}"
                if name == "prod" and not _allow_placeholder():
                    errors.append(msg)
                else:
                    warnings.append(msg)

    llm = load_config_json("llm_config", name).get("llm")
    llm_env_model = os.environ.get("LLM_MODEL") if use_env else None
    llm_model = llm_env_model or (llm.get("model") if isinstance(llm, dict) else "")
    if not isinstance(llm, dict) or not str(llm_model or "").strip():
        errors.append("llm_config.llm.model 缺失")

    if name == "prod":
        # 没有 prod 覆盖文件 = 会继承基础文件（当前填的是测试库），必须先拦下
        if not os.environ.get("JAC_CONFIG_FILE"):
            for stem in ("db_config", "llm_config"):
                p = jac_paths.profile_config_path(stem, name)
                if not p.is_file():
                    errors.append(f"生产环境缺少覆盖文件 {p}")
        # POC 数据截止日只对演示数据有意义，生产设了会让"近 N 天"口径错位
        if os.environ.get("JAC_NOW"):
            errors.append("生产环境不应设置 JAC_NOW（POC 数据截止日）")
        # 演示数据口令出现在生产库同样是事故信号
        for section in ("mysql", "archive_mysql"):
            seg = db.get(section) or {}
            password = str(_effective_value(section, "password", seg, use_env=use_env) or "")
            if password in ("123456", "root", "taosdata"):
                errors.append(f"生产环境 db_config.{section}.password 使用演示口令")
        if not (os.environ.get("LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")):
            warnings.append("未检测到 LLM_API_KEY / DEEPSEEK_API_KEY，对话接口将返回 503")

    # 健康日快照 ETL（kind=health_daily_etl）有**独立**的写库连接串，
    # 只读 JAC_ETL_DB_* / db_config[etl_mysql]，不会复用 mysql 段。漏配时服务
    # 照样能启动，直到巡检调度跑到 INS-HEALTH-DAILY 才报占位符错误 —— 所以在
    # 启动自检里提前暴露：prod 视为 error（拒绝启动），test 只做提示。
    # ``JAC_ALLOW_PLACEHOLDER=1`` 时同样降级为 warning —— 该开关的语义就是
    # "演练放行占位符"，镜像构建期的导入自检正是靠它通过的。
    try:
        from core import etl_config  # 延迟导入：避免与 config_env 循环依赖

        if etl_config.enabled():
            try:
                etl_config.load()
            except etl_config.EtlConfigError as exc:
                as_error = name == "prod" and not _allow_placeholder()
                (errors if as_error else warnings).append(
                    f"ETL 写库配置不可用：{exc}" f"（检查 .env.{name} 的 JAC_ETL_DB_* 段）"
                )
    except Exception as exc:  # noqa: BLE001 - 自检自身出错不应阻断启动判定
        warnings.append(f"ETL 配置无法校验：{exc}")

    logger.info(
        "[config] 校验完成 | env=%s ok=%s errors=%d warnings=%d",
        name, not errors, len(errors), len(warnings),
    )
    for item in errors:
        logger.debug("[config] error | %s", item)
    for item in warnings:
        logger.debug("[config] warning | %s", item)
    return {
        "ok": not errors,
        "env": name,
        "errors": errors,
        "warnings": warnings,
        "sources": describe_sources(name),
    }


def require_valid_environment(env: str | None = None) -> dict[str, Any]:
    """校验失败时抛 ``RuntimeError``（供 ``server.py --check-config`` 与启动期使用）。"""
    report = validate_environment(env)
    if not report["ok"]:
        detail = "\n".join(f"  - {e}" for e in report["errors"])
        raise RuntimeError(f"环境 {report['env']} 配置校验失败：\n{detail}")
    return report

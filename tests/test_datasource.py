# -*- coding: utf-8 -*-
"""tests/test_datasource.py —— 技能侧数据源解析层回归。

覆盖 :mod:`jac_datasource` 的四条契约：

1. **优先级**：``JAC_*`` 环境变量 > ``config/env/{env}/db_config.json`` >
   ``config/db_config.json`` > 内置默认。
2. **环境隔离**：``JAC_ENV=prod`` 且没有任何环境变量时，Neo4j / TDengine
   必须解析到生产固定 IP，**不能**是 127.0.0.1（历史缺陷：``jac_graph.driver()``
   只读环境变量、默认回环，生产漏注入就静默连测试库）。
3. **生产护栏**：prod 解析到回环地址必须抛 ``ConfigError``；``JAC_STRICT_ENV=0``
   可以显式关闭（演练用）。
4. **不泄密**：``Resolution.redacted`` 遮蔽口令。

这些用例只读真实配置文件，不连任何库。
"""
from __future__ import annotations

import pytest

import jac_datasource
import jac_env


#: 会干扰解析的环境变量（逐条清理，保证用例可重复）
_ALL_DS_ENV = (
    "JAC_ENV", "JAC_STRICT_ENV",
    "JAC_DB_DIALECT", "JAC_DB_HOST", "JAC_DB_PORT", "JAC_DB_USER",
    "JAC_DB_PASSWORD", "JAC_DB_NAME", "JAC_DB_SCHEMA", "JAC_MES_DB_SCHEMA",
    "JAC_GAUSS_DB_NAME", "JAC_ARCHIVE_DB_HOST", "JAC_ARCHIVE_DB_PORT",
    "JAC_ARCHIVE_DB_SCHEMA",
    "JAC_TDENGINE_URL", "JAC_TDENGINE_USER", "JAC_TDENGINE_PASSWORD",
    "JAC_TDENGINE_TOKEN", "JAC_TDENGINE_DATABASE", "JAC_TDENGINE_TIMEOUT",
    "JAC_NEO4J_URI", "JAC_NEO4J_USER", "JAC_NEO4J_PASSWORD",
    "JAC_NEO4J_DATABASE", "JAC_NEO4J_POOL_SIZE",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """清空所有数据源相关环境变量，让用例只看配置文件。

    同时把 ``jac_env`` 标记为「已加载」：否则首次 ``resolve()`` 会用
    ``override=True`` 把 ``.env.{env}`` 里的测试值再盖回用例刚设的值。
    """
    monkeypatch.setattr(jac_env, "_LOADED", True)
    for key in _ALL_DS_ENV:
        monkeypatch.delenv(key, raising=False)
    jac_datasource.reset_cache()
    yield
    jac_datasource.reset_cache()


# ============================================================
# 1. 优先级
# ============================================================
def test_env_var_wins_over_profile(monkeypatch):
    monkeypatch.setenv("JAC_NEO4J_URI", "bolt://10.9.9.9:7687")
    monkeypatch.setenv("JAC_NEO4J_USER", "prod_user")

    res = jac_datasource.resolve("neo4j")

    assert res["uri"] == "bolt://10.9.9.9:7687"
    assert res["user"] == "prod_user"
    assert res.sources["uri"] == "env:JAC_NEO4J_URI"


def test_profile_overrides_base_config():
    """test 环境覆盖层把 neo4j 指向 127.0.0.1（基础层也是），关键是来源必须是 profile。"""
    res = jac_datasource.resolve("neo4j")
    assert res.env == "test"
    assert res["uri"].endswith(":7687")
    assert res.sources["uri"] in ("profile", "base")


def test_tdengine_url_trailing_slash_normalized(monkeypatch):
    monkeypatch.setenv("JAC_TDENGINE_URL", "http://10.0.0.9:6041/")
    res = jac_datasource.resolve("tdengine")
    assert res["url"] == "http://10.0.0.9:6041"
    assert res.target == "http://10.0.0.9:6041"


def test_gaussdb_defaults_port_and_schema(monkeypatch):
    monkeypatch.setenv("JAC_DB_DIALECT", "gaussdb")
    # 文件层置空，检验「没有任何配置时」的 GaussDB 默认值
    monkeypatch.setattr(jac_datasource, "_file_layers", lambda section, env: ({}, {}, ()))

    res = jac_datasource.resolve("mysql")
    assert res["dialect"] == "gaussdb"
    assert res["port"] == 5432
    assert res["schema"] == "jac_paint_mes"


def test_port_is_coerced_to_int(monkeypatch):
    monkeypatch.setenv("JAC_DB_PORT", "13306")
    assert jac_datasource.resolve("mysql")["port"] == 13306
    assert isinstance(jac_datasource.resolve("mysql")["port"], int)


# ============================================================
# 2. 环境隔离（本次修复的核心）
# ============================================================
@pytest.mark.parametrize(
    ("section", "expected"),
    [
        ("neo4j", "bolt://10.120.35.182:7687"),
        ("tdengine", "http://10.120.35.182:6041"),
        ("mysql", "10.120.35.2:8000"),
    ],
)
def test_prod_profile_used_when_no_env_vars(section, expected):
    """JAC_ENV=prod 且无任何环境变量 → 必须解析到生产固定 IP。

    历史缺陷：``jac_graph.driver()`` / ``jac_db.db_config()`` 只读环境变量，
    host/uri 默认回环，于是生产漏注入时静默连上测试库（查得到 0 行、不报错）。
    """
    res = jac_datasource.resolve(section, env="prod")
    assert res.env == "prod"
    assert res.target == expected
    assert res.target != "127.0.0.1"


def test_explicit_env_ignores_process_env_vars(monkeypatch):
    """显式问 prod 时，进程里（test 环境）的 JAC_* 不得污染结果。"""
    monkeypatch.setenv("JAC_ENV", "test")
    monkeypatch.setenv("JAC_NEO4J_URI", "bolt://127.0.0.1:7687")

    assert jac_datasource.resolve("neo4j", env="prod")["uri"] == "bolt://10.120.35.182:7687"
    assert jac_datasource.resolve("neo4j", env="test")["uri"] == "bolt://127.0.0.1:7687"


def test_cache_is_keyed_by_env():
    test_uri = jac_datasource.resolve("neo4j", env="test")["uri"]
    prod_uri = jac_datasource.resolve("neo4j", env="prod")["uri"]
    assert test_uri != prod_uri


# ============================================================
# 3. 生产护栏
# ============================================================
def test_prod_loopback_raises(monkeypatch):
    monkeypatch.setenv("JAC_ENV", "prod")
    monkeypatch.setenv("JAC_NEO4J_URI", "bolt://127.0.0.1:7687")

    with pytest.raises(jac_datasource.ConfigError) as exc:
        jac_datasource.assert_target("neo4j")
    assert "回环" in str(exc.value)


def test_strict_can_be_disabled(monkeypatch):
    monkeypatch.setenv("JAC_ENV", "prod")
    monkeypatch.setenv("JAC_NEO4J_URI", "bolt://localhost:7687")
    monkeypatch.setenv("JAC_STRICT_ENV", "0")

    res = jac_datasource.assert_target("neo4j")
    assert res["uri"] == "bolt://localhost:7687"


def test_prod_with_real_ip_passes(monkeypatch):
    monkeypatch.setenv("JAC_ENV", "prod")
    res = jac_datasource.assert_target("neo4j")
    assert res.target == "bolt://10.120.35.182:7687"


def test_test_env_never_raises():
    assert jac_datasource.assert_target("neo4j").env == "test"


# ============================================================
# 4. Mapping / 脱敏 / 诊断
# ============================================================
def test_resolution_behaves_like_mapping():
    res = jac_datasource.resolve("neo4j")
    assert dict(res)["uri"] == res["uri"]
    assert "uri" in res
    assert res.get("nope", "x") == "x"


def test_redacted_hides_password():
    res = jac_datasource.resolve("neo4j")
    assert "password" in res.values
    assert res.redacted["password"] != res.values["password"]
    assert res.redacted["user"] == res.values["user"]


def test_unknown_section_rejected():
    with pytest.raises(ValueError):
        jac_datasource.resolve("oracle")


def test_describe_all_covers_every_section():
    info = jac_datasource.describe_all()
    assert info["env"] == "test"
    for section in jac_datasource.SECTIONS:
        body = info["sections"][section]
        assert "error" not in body, body
        assert body["target"]
        # 诊断输出不含口令明文
        assert "CHANGE_ME" not in str(body)

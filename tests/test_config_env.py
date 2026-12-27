# -*- coding: utf-8 -*-
"""tests/test_config_env.py —— 环境切换（test / prod）配置层回归。

覆盖四类契约：

1. **环境名归一**：别名 → ``test``/``prod``，未知名字必须报错而不是静默回落
   （静默回落会让「上了生产却连测试库」成为可能）。
2. **文件选择与合并**：``config/{name}.json`` 为底，``config/env/{env}/{name}.json``
   section 级深合并；覆盖文件缺失时退回基础文件。
3. **dotenv 优先级**：shell 注入 > ``.env.{env}`` > ``.env``。
4. **prod fail-fast**：占位符 / 空字段 / 演示口令 / 残留 ``JAC_NOW`` 都是 error，
   而 ``JAC_ALLOW_PLACEHOLDER=1`` 只放行占位符，不放行其余项。

这些用例都只读真实配置文件（不写），需要写入的用例一律走 ``tmp_path``。
"""
from __future__ import annotations

import json
import os

import pytest

import jac_env
import jac_paths
from core import config_env


# ============================================================
# 1. 环境名归一与解析优先级
# ============================================================
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("test", "test"),
        ("testing", "test"),
        ("dev", "test"),
        ("LOCAL", "test"),
        ("poc", "test"),
        ("prod", "prod"),
        ("production", "prod"),
        ("PRD", "prod"),
        ("online", "prod"),
        (None, "test"),
        ("", "test"),
    ],
)
def test_normalize_env_aliases(raw, expected):
    assert jac_paths.normalize_env(raw) == expected


@pytest.mark.parametrize("raw", ["staging", "uat", "TEST1", "生产"])
def test_normalize_env_unknown_raises(raw):
    with pytest.raises(ValueError):
        jac_paths.normalize_env(raw)


def test_resolve_env_cli_beats_env_var(monkeypatch):
    monkeypatch.setenv("JAC_ENV", "prod")
    # 显式参数优先级最高
    assert jac_paths.resolve_env("test") == "test"
    # 没有显式参数时读 JAC_ENV
    assert jac_paths.resolve_env(None) == "prod"


def test_resolve_env_unknown_explicit_raises(monkeypatch):
    monkeypatch.setenv("JAC_ENV", "prod")
    with pytest.raises(ValueError):
        jac_paths.resolve_env("staging")
    # 显式值非法时不能"将错就错"退回 JAC_ENV
    with pytest.raises(ValueError):
        jac_paths.resolve_env("uat")
    # 空串按"未指定"处理，才允许退回 JAC_ENV
    assert jac_paths.resolve_env("") == "prod"


def test_profile_dir_layout():
    assert jac_paths.profile_dir("test") == jac_paths.CONFIG_DIR / "env" / "test"
    assert jac_paths.profile_dir("prod") == jac_paths.CONFIG_DIR / "env" / "prod"


# ============================================================
# 2. 配置合并
# ============================================================
def test_deep_merge_is_section_level_and_non_destructive():
    base = {"mysql": {"host": "127.0.0.1", "port": 3306}, "tdengine": {"database": "paint_ts"}}
    overlay = {"mysql": {"host": "10.0.0.9"}}
    merged = jac_env.deep_merge(base, overlay)

    # 覆盖文件只改 host，其余键继承
    assert merged["mysql"] == {"host": "10.0.0.9", "port": 3306}
    assert merged["tdengine"] == {"database": "paint_ts"}
    # 入参未被改写
    assert base["mysql"]["host"] == "127.0.0.1"
    assert "host" not in overlay["mysql"] or overlay["mysql"] == {"host": "10.0.0.9"}


def test_deep_merge_non_dict_overlay_wins():
    assert jac_env.deep_merge({"a": {"b": 1}}, {"a": 2}) == {"a": 2}
    assert jac_env.deep_merge({"a": 1}, None) == {"a": 1}


def test_prod_overlay_overrides_test_db_host():
    test_db = config_env.load_config_json("db_config", "test")
    prod_db = config_env.load_config_json("db_config", "prod")

    assert test_db["mysql"]["host"] != config_env.PLACEHOLDER
    # prod 不能继承测试库：现场已填真实地址（或保留占位符）都可以，但必须与测试库不同
    assert prod_db["mysql"]["host"] != test_db["mysql"]["host"]
    # 覆盖文件没写的段落继承基础文件（结构不丢）
    assert set(prod_db) >= {"mysql", "archive_mysql", "tdengine", "neo4j"}


def test_config_path_prefers_profile_file():
    test_path = config_env.config_path("db_config")
    assert test_path.endswith(os.path.join("config", "env", "test", "db_config.json"))
    assert os.path.isfile(test_path)


def test_load_config_json_bad_name_returns_empty():
    assert jac_env.load_config_json("no_such_config.json") == {}


def test_config_section_strips_underscore_comment():
    seg = config_env.config_section("db_config", "mysql", "test")
    assert seg and not any(k.startswith("_") for k in seg)


# ============================================================
# 3. dotenv 优先级
# ============================================================
def test_dotenv_does_not_override_shell(monkeypatch, tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("JAC_T_SHELL=fromfile\nJAC_T_FRESH=fromfile\n", encoding="utf-8")
    monkeypatch.setenv("JAC_T_SHELL", "fromshell")
    monkeypatch.delenv("JAC_T_FRESH", raising=False)

    written = jac_env._apply_dotenv_file(dotenv, override=False)

    assert os.environ["JAC_T_SHELL"] == "fromshell"
    assert os.environ["JAC_T_FRESH"] == "fromfile"
    assert "JAC_T_FRESH" in written and "JAC_T_SHELL" not in written
    monkeypatch.delenv("JAC_T_FRESH", raising=False)


def test_dotenv_profile_file_may_override_env_file(monkeypatch, tmp_path):
    base = tmp_path / ".env"
    base.write_text("JAC_T_PROFILE=from-base\n", encoding="utf-8")
    profile = tmp_path / ".env.prod"
    profile.write_text("JAC_T_PROFILE=from-profile\n", encoding="utf-8")
    monkeypatch.delenv("JAC_T_PROFILE", raising=False)

    jac_env._apply_dotenv_file(base, override=False)
    try:
        # override=True 只对「由 .env 文件写入」的键生效
        assert jac_env._apply_dotenv_file(profile, override=True) == ["JAC_T_PROFILE"]
        assert os.environ["JAC_T_PROFILE"] == "from-profile"
    finally:
        os.environ.pop("JAC_T_PROFILE", None)
        jac_env._FILE_KEYS.discard("JAC_T_PROFILE")


def test_dotenv_strips_comments_and_quotes(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "\n".join(
            [
                "# 注释行",
                "export JAC_T_QUOTED='has space'",
                "JAC_T_COMMENT=value  # 行尾注释",
                "JAC_T_PLAIN=v1",
                "not a pair",
                "",
            ]
        ),
        encoding="utf-8",
    )
    keys = jac_env._apply_dotenv_file(dotenv, override=False)
    try:
        assert os.environ["JAC_T_QUOTED"] == "has space"
        assert os.environ["JAC_T_COMMENT"] == "value"
        assert os.environ["JAC_T_PLAIN"] == "v1"
        assert "JAC_T_QUOTED" in keys
    finally:
        for k in ("JAC_T_QUOTED", "JAC_T_COMMENT", "JAC_T_PLAIN"):
            os.environ.pop(k, None)
            jac_env._FILE_KEYS.discard(k)


# ============================================================
# 4. 来源描述 / 校验
# ============================================================
def test_describe_sources_exposes_paths_but_no_secrets():
    info = config_env.describe_sources("test")
    assert info["env"] == "test"
    assert info["config_files"]["db_config"]["profile_active"] is True
    # 只允许出现路径/布尔量，不允许携带口令等敏感值
    blob = json.dumps(info, ensure_ascii=False).lower()
    for hint in ("password", "api_key", "token", "sk-"):
        assert hint not in blob


def test_validate_test_environment_ok():
    report = config_env.validate_environment("test")
    assert report["ok"] is True, report["errors"]
    assert report["env"] == "test"


def test_validate_prod_reports_placeholders(monkeypatch):
    monkeypatch.delenv("JAC_NOW", raising=False)
    monkeypatch.delenv("JAC_ALLOW_PLACEHOLDER", raising=False)

    report = config_env.validate_environment("prod")

    assert report["ok"] is False
    joined = "\n".join(report["errors"])
    assert config_env.PLACEHOLDER in joined
    # 现场可能已填部分段落（如 GaussDB），但未填的 TDengine/Neo4j/密码仍必须报告
    assert "db_config." in joined
    assert "llm_config" not in joined or "db_config" in joined


def test_allow_placeholder_relaxes_only_placeholders(monkeypatch):
    monkeypatch.setenv("JAC_ALLOW_PLACEHOLDER", "1")
    # JAC_NOW 只对演示数据有意义，放宽占位符也必须继续拦
    monkeypatch.setenv("JAC_NOW", "2026-11-12T23:59:59")

    report = config_env.validate_environment("prod")
    errors = "\n".join(report["errors"])

    assert config_env.PLACEHOLDER not in errors, errors
    assert "JAC_NOW" in errors, errors
    assert report["ok"] is False
    # 占位符仍然以 warning 的形式提示，避免"看不见"
    assert any(config_env.PLACEHOLDER in w for w in report["warnings"])


def test_prod_flags_demo_password(monkeypatch):
    monkeypatch.delenv("JAC_NOW", raising=False)
    monkeypatch.setenv("JAC_ALLOW_PLACEHOLDER", "1")
    fake_db = {
        "mysql": {"host": "10.0.0.1", "port": 3306, "user": "u", "password": "123456", "database": "d"},
        "archive_mysql": {"host": "10.0.0.1", "port": 3306, "user": "u", "password": "p", "database": "d"},
        "tdengine": {"url": "http://10.0.0.2:6041/rest/sql", "user": "u", "password": "p", "database": "d"},
        "neo4j": {"uri": "bolt://10.0.0.3:7687", "user": "u", "password": "p", "database": "d"},
    }
    real = config_env.load_config_json

    def fake(name, env=None):  # noqa: ANN001, ANN202
        if name.startswith("db_config"):
            return fake_db
        return real(name, env)

    monkeypatch.setattr(config_env, "load_config_json", fake)

    report = config_env.validate_environment("prod")
    assert any("演示口令" in e for e in report["errors"]), report["errors"]


def test_require_valid_environment_raises_on_error(monkeypatch):
    monkeypatch.delenv("JAC_NOW", raising=False)
    monkeypatch.delenv("JAC_ALLOW_PLACEHOLDER", raising=False)
    with pytest.raises(RuntimeError):
        config_env.require_valid_environment("prod")


# ============================================================
# 5. 消费者（LLM 运行期）
# ============================================================
def test_llm_runtime_reload_picks_env_override(monkeypatch):
    from core import llm_runtime

    original = llm_runtime.LLM_MODEL
    try:
        monkeypatch.setenv("LLM_MODEL", "some-other-model")
        cfg = llm_runtime.reload_llm_config()
        assert cfg["model"] == "some-other-model"
        assert llm_runtime.LLM_MODEL == "some-other-model"
    finally:
        monkeypatch.delenv("LLM_MODEL", raising=False)
        llm_runtime.reload_llm_config()
    assert llm_runtime.LLM_MODEL == original


def test_llm_runtime_describe_masks_key():
    from core import llm_runtime

    info = llm_runtime.describe()
    assert info["config_path"].endswith("llm_config.json")
    assert info["env"] in ("test", "prod")
    masked = info["api_key_masked"]
    assert masked == "" or "…" in masked or set(masked) == {"*"}
    assert info["model"]


# ============================================================
# 6. ETL 写库配置（health_daily_etl 的独立连接串）
# ============================================================
def _block_etl_env(monkeypatch, enabled=None):
    """模拟离线包现场：``.env.prod`` 缺 ``JAC_ETL_DB_*``，回落到带占位符的 JSON。

    ETL 的连接串**不会**复用 ``JAC_DB_*``，缺这一段时服务照样能启动，
    只在巡检调度跑 `INS-HEALTH-DAILY` 才报「password 仍是占位符」。
    所以启动自检必须提前拦住它。
    """
    from core import etl_config

    def fake_segment():  # noqa: ANN202
        return {
            "dialect": "gaussdb",
            "host": "10.120.35.2",
            "port": 8000,
            "user": "root",
            "password": "PROD_CHANGE_ME",
            "database": "jac_paint_agent",
            "schema": "jac_paint_mes",
        }

    monkeypatch.setattr(etl_config, "_segment", fake_segment)
    monkeypatch.setattr(etl_config, "_env", lambda key: enabled if key == "JAC_HEALTH_ETL_ENABLED" else None)
    return etl_config


def test_validate_prod_flags_missing_etl_config(monkeypatch):
    monkeypatch.delenv("JAC_NOW", raising=False)
    monkeypatch.delenv("JAC_ALLOW_PLACEHOLDER", raising=False)
    _block_etl_env(monkeypatch)

    report = config_env.validate_environment("prod")
    assert not report["ok"], report
    assert any("ETL 写库配置" in e for e in report["errors"]), report["errors"]


def test_validate_prod_skips_etl_when_disabled(monkeypatch):
    monkeypatch.delenv("JAC_NOW", raising=False)
    monkeypatch.delenv("JAC_ALLOW_PLACEHOLDER", raising=False)
    _block_etl_env(monkeypatch, enabled="0")

    report = config_env.validate_environment("prod")
    assert not any("ETL 写库配置" in e for e in report["errors"]), report["errors"]

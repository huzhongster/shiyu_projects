# -*- coding: utf-8 -*-
"""新增 jac-warning-ops 技能与共享运维查询口径测试（离线）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "skills" / "_shared"
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

import jac_ops  # noqa: E402
from services import warning_domains as wd  # noqa: E402
from services import warning_scope as ws  # noqa: E402


def test_jac_ops_domains_match_service_domain_mapping():
    assert set(jac_ops.DOMAINS) == set(wd.DOMAINS)
    for name, svc in wd.DOMAINS.items():
        local = jac_ops.DOMAINS[name]
        assert local["ticket_table"] == svc["ticket_table"]
        assert local["action_table"] == svc["action_table"]
        assert local["biz_type"] == svc["biz_type"]
        assert tuple(local["kinds"]) == tuple(svc["kinds"])


def test_jac_ops_warning_scope_sql_matches_service():
    sql, params = jac_ops.warning_scope_clause("t")
    svc_sql, svc_params = ws.where_clause("t")
    assert " ".join(sql.split()) == " ".join(svc_sql.split())
    assert params == svc_params


def test_jac_ops_helper_masks_target_and_parses():
    assert jac_ops.mask_target("abc@example.com").endswith("@example.com")
    assert "abc" not in jac_ops.mask_target("abc@example.com").split("@")[0]
    assert jac_ops.mask_target("") == ""
    assert jac_ops.mask_target("123456789") .startswith("123")


def test_warning_ops_skill_help_and_readonly_script():
    script = ROOT / "skills" / "jac-warning-ops" / "scripts" / "main.py"
    body = script.read_text(encoding="utf-8").upper()
    for token in ("INSERT ", "UPDATE ", "DELETE "):
        assert token not in body, f"只读技能脚本不应出现写语句 token: {token}"
    proc = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True, text=True, timeout=60, cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    for sub in ("tickets", "notifications", "silences", "alarms", "calendar", "nonprod", "health-mask", "check"):
        assert sub in proc.stdout

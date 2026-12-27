#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/core_function_audit.py —— 2.1 核心功能测试覆盖率与活体证据审计。

用途
----
1. 读取运行中后端 ``/openapi.json``，核对需求条目对应的路由是否在当前 200 路径 /
   214 操作契约内；
2. 核对每条核心需求是否存在自动化测试文件，并统计实际 ``test_*`` 函数数量；
3. 使用测试账号 Bearer Token 对代表性只读 GET 接口做活体探测（不写库、不造数）；
4. 可选串行运行非慢速 pytest、慢速 pytest、前端 ``npm test``，并把实测结果固化到
   JSON 证据文件；
5. 输出需求/用例覆盖矩阵与覆盖率（仅统计本脚本列出的 2.1 核心功能需求条目）。

用法
----
    python tools/core_function_audit.py \
        --base http://127.0.0.1:8012 \
        --out docs/准入测试/证据/2.1_核心功能测试_结果.json \
        --with-pytest --with-frontend \
        --e2e-json /tmp/e2e_workshop.json \
        --smoke-json /tmp/smoke_reports.json

口径说明
--------
* ``routes_present``：需求映射的端点是否全部出现在当前 OpenAPI 中；
* ``test_files_present``：映射的测试文件是否全部存在；
* ``test_functions``：映射测试文件中 ``def test_*`` 函数数（AST 统计）；
* ``live_probes``：每项至少一个只读探针返回 200（JSON 包络 code=0，或文件下载
  返回 200 原始内容）；
* ``covered``：以上三项同时满足。
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable
BASE_DEFAULT = os.environ.get("JAC_TEST_BASE", "http://127.0.0.1:8012")

#: 2.1 核心功能需求 → 路由 / 测试 / 只读探针映射。
#: 需求编号与 ``docs/20260921 ... 功能点说明V4.md`` 1.2~1.5 对齐，另补报告范围里的
#: 附件/视觉、认证权限、系统总览、巡检、拧紧、报告导出、时序异常、多数据库兼容。
MATRIX: list[dict[str, Any]] = [
    {
        "id": "1.2.2",
        "name": "多源数据接入（主数据/业务事件/时序/批量导入）",
        "routes": [
            "/api/v1/datahub/ingest",
            "/api/v1/datahub/import",
            "/api/v1/datahub/catalog",
        ],
        "tests": [
            "tests/test_datasource.py",
            "tests/test_mqtt_ingest.py",
            "tests/test_db_dialect.py",
        ],
        "probes": ["/api/v1/datahub/ingest"],
    },
    {
        "id": "1.2.3",
        "name": "数据治理与质量校验（一致性/BOM/时序连续性）",
        "routes": [
            "/api/v1/datahub/govern",
            "/api/v1/datahub/consistency",
            "/api/v1/datahub/bom-integrity",
            "/api/v1/datahub/ts-continuity",
        ],
        "tests": [
            "tests/test_db_dialect.py",
            "tests/test_compat_dual.py",
            "tests/test_datasource.py",
        ],
        "probes": [
            "/api/v1/datahub/govern",
            "/api/v1/datahub/consistency",
            "/api/v1/datahub/bom-integrity",
            "/api/v1/datahub/ts-continuity",
        ],
    },
    {
        "id": "1.2.4",
        "name": "能力服务输出（标准化数据服务/对外能力接口）",
        "routes": [
            "/api/v1/datahub/service",
            "/api/v1/datahub/catalog",
            "/api/v1/auth/me",
        ],
        "tests": [
            "tests/test_routes_contract.py",
            "tests/test_auth_api.py",
        ],
        "probes": ["/api/v1/datahub/service", "/api/v1/datahub/catalog"],
    },
    {
        "id": "1.4.2",
        "name": "全链路双向追溯（正向/反向/案例回写）",
        "routes": [
            "/api/v1/trace/package",
            "/api/v1/trace/links",
            "/api/v1/trace/impact",
            "/api/v1/trace/bom",
            "/api/v1/trace/lot/{lot}",
            "/api/v1/trace/{vin}",
            "/api/v1/trace/evidence",
            "/api/v1/graph/trace",
        ],
        "tests": [
            "tests/test_trace_metrics.py",
            "tests/test_stores.py",
        ],
        "probes": ["/api/v1/trace/package"],
    },
    {
        "id": "1.4.3",
        "name": "本体知识库溯源与存证上链",
        "routes": [
            "/api/v1/knowledge/package",
            "/api/v1/knowledge/ontology",
            "/api/v1/knowledge/cases",
            "/api/v1/evidence/stats",
            "/api/v1/evidence/list",
            "/api/v1/evidence/submit",
            "/api/v1/evidence/verify",
        ],
        "tests": [
            "tests/test_stores.py",
            "tests/test_routes_contract.py",
        ],
        "probes": [
            "/api/v1/knowledge/package",
            "/api/v1/evidence/stats",
        ],
    },
    {
        "id": "1.4.4",
        "name": "供应商质量画像、评分与风险分级",
        "routes": [
            "/api/v1/supplier/profile",
            "/api/v1/supplier/scorecards",
            "/api/v1/supplier/t1/summary",
            "/api/v1/supplier/t1/profiles",
            "/api/v1/supplier/risk/distribution",
        ],
        "tests": [
            "tests/test_supplier_score.py",
            "tests/test_supplier_t1.py",
            "tests/test_supplier_api.py",
            "tests/test_supplier_spc.py",
            "tests/test_iqc_metrics.py",
        ],
        "probes": [
            "/api/v1/supplier/t1/summary",
            "/api/v1/supplier/alerts",
        ],
    },
    {
        "id": "1.4.5",
        "name": "风险预警推送与整改联动处置",
        "routes": [
            "/api/v1/supplier/alerts",
            "/api/v1/supplier/alerts/{alert_id}/dispatch",
            "/api/v1/alarm/list",
            "/api/v1/alarm/stats",
            "/api/v1/alarm/{alarm_id}/dispatch",
        ],
        "tests": [
            "tests/test_supplier_alert.py",
            "tests/test_alarm_keyword.py",
            "tests/test_rectify_alarm_writes.py",
        ],
        "probes": ["/api/v1/alarm/stats", "/api/v1/supplier/alerts"],
    },
    {
        "id": "1.4.6",
        "name": "产线设备预测性维护、健康度评分与维护窗口",
        "routes": [
            "/api/v1/equipment/list",
            "/api/v1/equipment/health",
            "/api/v1/equipment/health/snapshot",
            "/api/v1/equipment/maintenance/window",
            "/api/v1/equipment/pdm/overview",
            "/api/v1/equipment/pdm/ts-summary",
            "/api/v1/equipment/downtime/summary",
        ],
        "tests": [
            "tests/test_pdm_api.py",
            "tests/test_pdm_overview.py",
            "tests/test_health_api.py",
            "tests/test_health_score.py",
            "tests/test_health_daily_etl.py",
            "tests/test_health_snapshot.py",
            "tests/test_ts_summary.py",
            "tests/test_ts_snapshot.py",
            "tests/test_series_nok.py",
            "tests/test_equipment_resolver.py",
        ],
        "probes": [
            "/api/v1/equipment/pdm/overview",
            "/api/v1/equipment/pdm/ts-summary?hours=24&anchor=data_end&mode=live",
        ],
    },
    {
        "id": "1.4.7",
        "name": "四维根因分析引擎与智能报告建议",
        "routes": [
            "/api/v1/qa/ask",
            "/api/v1/qa/stream",
            "/api/v1/fmea/list",
            "/api/v1/alarm/list",
            "/api/v1/trace/package",
        ],
        "tests": [
            "tests/test_prompt_contract.py",
            "tests/test_skills_contract.py",
            "tests/test_qa_stream_timeline.py",
            "tests/test_alarm_keyword.py",
        ],
        "probes": [
            "/api/v1/qa/health",
            "/api/v1/qa/suggestions",
            "/api/v1/alarm/stats",
        ],
    },
    {
        "id": "1.4.8",
        "name": "SPC/CPK 过程质量智能管理",
        "routes": [
            "/api/v1/spc/package",
            "/api/v1/spc/series",
            "/api/v1/spc/cpk",
            "/api/v1/spc/events",
            "/api/v1/spc/limits",
            "/api/v1/supplier/spc/violations",
            "/api/v1/tightening/spc",
        ],
        "tests": [
            "tests/test_capability.py",
            "tests/test_supplier_spc.py",
            "tests/test_tightening_spc.py",
            "tests/test_tightening_api.py",
            "tests/test_series_nok.py",
        ],
        "probes": ["/api/v1/spc/package"],
    },
    {
        "id": "1.5.1",
        "name": "协同整改闭环管理（自动生成/分派/跟踪/回流）",
        "routes": [
            "/api/v1/rectify",
            "/api/v1/rectify/list",
            "/api/v1/rectify/stats",
            "/api/v1/rectify/{rw_no}",
            "/api/v1/rectify/{rw_no}/close",
            "/api/v1/rectify/{rw_no}/verify",
        ],
        "tests": [
            "tests/test_rectify_alarm_writes.py",
            "tests/test_inspect_api.py",
        ],
        "probes": ["/api/v1/rectify/stats", "/api/v1/rectify/list"],
    },
    {
        "id": "1.5.2",
        "name": "知识库文档上传、解析、分片与检索",
        "routes": [
            "/api/v1/kb/upload",
            "/api/v1/kb/documents",
            "/api/v1/kb/documents/{doc_id}/parse",
            "/api/v1/kb/documents/{doc_id}/chunk",
            "/api/v1/kb/documents/{doc_id}/preview",
            "/api/v1/kb/documents/{doc_id}/download",
            "/api/v1/kb/search",
        ],
        "tests": [
            "tests/test_attachment.py",
            "tests/test_routes_contract.py",
        ],
        "probes": [
            "/api/v1/kb/documents",
            "/api/v1/kb/search?q=%E6%B6%82%E8%A3%85",
        ],
    },
    {
        "id": "1.5.3",
        "name": "本体知识图谱与 PFMEA 失效知识库",
        "routes": [
            "/api/v1/knowledge/package",
            "/api/v1/knowledge/ontology",
            "/api/v1/knowledge/cases",
            "/api/v1/fmea/list",
            "/api/v1/fmea/stats",
            "/api/v1/fmea/extract/jobs",
        ],
        "tests": [
            "tests/test_stores.py",
            "tests/test_routes_contract.py",
        ],
        "probes": [
            "/api/v1/knowledge/package",
            "/api/v1/fmea/stats",
        ],
    },
    {
        "id": "1.5.4",
        "name": "知识问答、智能检索与多轮会话",
        "routes": [
            "/api/v1/qa/ask",
            "/api/v1/qa/stream",
            "/api/v1/qa/suggestions",
            "/api/v1/qa/health",
            "/api/v1/conversations",
            "/api/v1/conversations/{thread_id}",
            "/api/v1/conversations/{thread_id}/export",
            "/api/v1/conversations/{thread_id}/trace",
        ],
        "tests": [
            "tests/test_api_live.py",
            "tests/test_qa_stream_timeline.py",
            "tests/test_sse_streaming.py",
            "tests/test_prompt_contract.py",
            "tests/test_skills_contract.py",
            "tests/test_conversation_store.py",
            "tests/test_conversation_artifacts.py",
        ],
        "probes": [
            "/api/v1/qa/health",
            "/api/v1/qa/suggestions",
            "/api/v1/conversations?page_size=2",
        ],
    },
    {
        "id": "S-1",
        "name": "问答附件与视觉质检样本/任务",
        "routes": [
            "/api/v1/attachments",
            "/api/v1/attachments/{attachment_id}",
            "/api/v1/attachments/{attachment_id}/content",
            "/api/v1/vision/meta",
            "/api/v1/vision/samples",
            "/api/v1/vision/tasks",
        ],
        "tests": [
            "tests/test_attachment.py",
            "tests/test_vision_blob.py",
        ],
        "probes": [
            "/api/v1/attachments?thread_id=audit-none",
            "/api/v1/vision/meta",
        ],
    },
    {
        "id": "S-2",
        "name": "认证、会话令牌与权限控制",
        "routes": [
            "/api/v1/auth/captcha",
            "/api/v1/auth/register",
            "/api/v1/auth/login",
            "/api/v1/auth/logout",
            "/api/v1/auth/me",
        ],
        "tests": [
            "tests/test_auth_api.py",
            "tests/test_envelope.py",
            "tests/test_error_taxonomy.py",
        ],
        "probes": ["/api/v1/auth/me"],
    },
    {
        "id": "S-3",
        "name": "系统总览、配置与运行管理",
        "routes": [
            "/api/v1/overview/kpi",
            "/api/v1/usage/requests",
            "/api/v1/usage/efficiency",
            "/api/v1/release/regression",
        ],
        "tests": [
            "tests/test_build_info.py",
            "tests/test_config_env.py",
            "tests/test_startup_diagnostics.py",
            "tests/test_logging_setup.py",
            "tests/test_locale.py",
            "tests/test_routes_contract.py",
        ],
        "probes": ["/api/v1/overview/kpi"],
    },
    {
        "id": "S-4",
        "name": "巡检计划、告警实例与执行调度",
        "routes": [
            "/api/v1/inspect/overview",
            "/api/v1/inspect/plans",
            "/api/v1/inspect/alarms",
            "/api/v1/inspect/runs",
            "/api/v1/inspect/scheduler",
            "/api/v1/inspect/stats",
        ],
        "tests": [
            "tests/test_inspect_engine.py",
            "tests/test_inspect_api.py",
            "tests/test_inspect_store.py",
            "tests/test_inspect_scanners.py",
            "tests/test_inspect_ts_anomaly.py",
            "tests/test_ts_anomaly.py",
            "tests/test_alarm_keyword.py",
        ],
        "probes": ["/api/v1/inspect/overview"],
    },
    {
        "id": "S-5",
        "name": "拧紧质量分析（SPC/Cpk/曲线/明细）",
        "routes": [
            "/api/v1/tightening/filters",
            "/api/v1/tightening/series",
            "/api/v1/tightening/cpk",
            "/api/v1/tightening/spc",
            "/api/v1/tightening/stats",
            "/api/v1/tightening/detail",
        ],
        "tests": [
            "tests/test_tightening_api.py",
            "tests/test_tightening_spc.py",
            "tests/test_tightening_truncation.py",
            "tests/test_series_nok.py",
        ],
        "probes": ["/api/v1/tightening/filters"],
    },
    {
        "id": "S-6",
        "name": "分析报告生成、查看与文件下载",
        "routes": [
            "/api/v1/reports",
            "/api/v1/reports/{report_id}",
            "/api/v1/reports/{report_id}/download",
        ],
        "tests": [
            "tests/test_conversation_store.py",
            "tests/test_routes_contract.py",
        ],
        "probes": [
            "/api/v1/reports",
            "/api/v1/reports/1/download?fmt=md",
        ],
    },
    {
        "id": "S-7",
        "name": "设备时序异常检测与实时扫描",
        "routes": [
            "/api/v1/ts/anomalies",
            "/api/v1/ts/anomaly-rules",
            "/api/v1/ts/chart",
            "/api/v1/ts/live/scan",
            "/api/v1/ts/points",
            "/api/v1/ts/samples",
            "/api/v1/ts/sources",
        ],
        "tests": [
            "tests/test_ts_anomaly.py",
            "tests/test_ts_live.py",
            "tests/test_ts_foundation.py",
            "tests/test_ts_chart.py",
            "tests/test_inspect_ts_anomaly.py",
        ],
        "probes": ["/api/v1/ts/anomaly-rules"],
    },
    {
        "id": "S-8",
        "name": "多数据库兼容与接口契约回归",
        "routes": [
            "/api/v1/ping",
            "/api/v1/datahub/consistency",
            "/health",
        ],
        "tests": [
            "tests/test_db_dialect.py",
            "tests/test_compat_dual.py",
            "tests/test_sql_params.py",
            "tests/test_sql_no_revert.py",
            "tests/test_toolsnet_sql.py",
            "tests/test_toolsnet_placeholders.py",
            "tests/test_migrate_dump_load.py",
            "tests/test_load_dump_standalone.py",
            "tests/test_stores.py",
            "tests/test_routes_contract.py",
        ],
        "probes": ["/api/v1/ping", "/api/v1/datahub/consistency"],
    },
]


def _json_get(url: str, headers: dict[str, str] | None = None, timeout: float = 30.0):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type") or ""
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        ctype = e.headers.get("Content-Type") or ""
        status = e.code
    except Exception as e:  # noqa: BLE001
        return 0, None, f"{type(e).__name__}: {e}", {}
    if "json" in ctype:
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            body = None
    else:
        body = None
    return status, body, f"{len(raw)} bytes", {
        "content_type": ctype,
        "content_length": len(raw),
        "preview": raw[:120].decode("utf-8", "replace"),
    }


def _get_token(base: str) -> str:
    env_token = os.environ.get("JAC_TEST_TOKEN", "").strip()
    if env_token:
        return env_token
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        from conftest import auth_token_for  # noqa: PLC0415

        return auth_token_for(base)
    except Exception:  # noqa: BLE001
        return ""


def _count_test_functions(path: Path) -> int:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            n += 1
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test_"):
                    n += 1
    return n


def _parse_pytest_summary(output: str) -> dict[str, Any]:
    """从 pytest 最后摘要行提取 passed/failed/skipped/deselected/耗时。"""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    last = lines[-1] if lines else ""
    out: dict[str, Any] = {"summary_line": last}
    for key, pat in (
        ("passed", r"(\d+) passed"),
        ("failed", r"(\d+) failed"),
        ("skipped", r"(\d+) skipped"),
        ("deselected", r"(\d+) deselected"),
        ("warnings", r"(\d+) warnings?"),
    ):
        m = re.search(pat, last)
        if m:
            out[key] = int(m.group(1))
    m = re.search(r"in\s+([\d.]+)s", last)
    if m:
        out["seconds"] = float(m.group(1))
    return out


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 300) -> dict[str, Any]:
    t0 = time.time()
    try:
        p = subprocess.run(
            cmd,
            cwd=str(cwd),
            env={**os.environ, **(env or {})},
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = (p.stdout or "") + ("\n" + p.stderr if p.stderr else "")
        return {
            "cmd": " ".join(cmd),
            "returncode": p.returncode,
            "seconds": round(time.time() - t0, 2),
            "tail": "\n".join(output.strip().splitlines()[-12:]),
            "output": output,
        }
    except Exception as e:  # noqa: BLE001
        return {
            "cmd": " ".join(cmd),
            "returncode": -1,
            "seconds": round(time.time() - t0, 2),
            "tail": f"{type(e).__name__}: {e}",
            "output": "",
        }


def _collect_tests(root: Path) -> dict[str, Any]:
    files = sorted((root / "tests").glob("test_*.py"))
    counts = {f.relative_to(root).as_posix(): _count_test_functions(f) for f in files}
    return {
        "files": len(files),
        "test_functions": sum(counts.values()),
        "by_file": counts,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="2.1 核心功能测试覆盖率与活体证据审计")
    ap.add_argument("--base", default=BASE_DEFAULT, help="后端地址")
    ap.add_argument("--out", default="docs/准入测试/证据/2.1_核心功能测试_结果.json")
    ap.add_argument("--with-pytest", action="store_true", help="串行运行非慢速 + slow pytest")
    ap.add_argument("--with-frontend", action="store_true", help="运行前端 npm test")
    ap.add_argument("--e2e-json", default="", help="附加定向 e2e 结果 JSON")
    ap.add_argument("--smoke-json", default="", help="附加报告冒烟结果 JSON")
    args = ap.parse_args(argv)

    base = args.base.rstrip("/")
    token = _get_token(base)
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    health_status, health, _, _ = _json_get(base + "/health")
    openapi_status, spec, _, _ = _json_get(base + "/openapi.json")
    paths = set((spec or {}).get("paths", {}).keys()) if isinstance(spec, dict) else set()
    v1_ops = 0
    for p, item in ((spec or {}).get("paths") or {}).items():
        if not isinstance(p, str) or not p.startswith("/api/v1"):
            continue
        if isinstance(item, dict):
            v1_ops += sum(1 for m in item if m.lower() in ("get", "post", "put", "patch", "delete"))
    v1_paths = sum(1 for p in paths if isinstance(p, str) and p.startswith("/api/v1"))

    matrix_out: list[dict[str, Any]] = []
    for item in MATRIX:
        missing_routes = [r for r in item["routes"] if r not in paths]
        test_files = item["tests"]
        missing_files = [f for f in test_files if not (ROOT / f).exists()]
        fn_counts = {
            f: _count_test_functions(ROOT / f)
            for f in test_files
            if (ROOT / f).exists()
        }
        total_fns = sum(fn_counts.values())
        probes: list[dict[str, Any]] = []
        for probe_path in item["probes"]:
            status, body, size_note, raw_meta = _json_get(base + probe_path, headers=headers)
            is_file_download = "/download" in probe_path and "reports" in probe_path
            envelope_ok = (
                status == 200
                and (
                    is_file_download
                    or (isinstance(body, dict) and body.get("code") == 0)
                )
            )
            probes.append(
                {
                    "path": probe_path,
                    "status": status,
                    "envelope_ok": bool(envelope_ok),
                    "business_code": body.get("code") if isinstance(body, dict) else None,
                    "size": size_note,
                    "content_type": raw_meta.get("content_type", ""),
                }
            )
        routes_ok = not missing_routes
        tests_ok = bool(test_files) and not missing_files and total_fns > 0
        probes_ok = bool(probes) and all(p["envelope_ok"] for p in probes)
        covered = routes_ok and tests_ok and probes_ok
        matrix_out.append(
            {
                "id": item["id"],
                "name": item["name"],
                "routes": item["routes"],
                "routes_present": len(item["routes"]) - len(missing_routes),
                "routes_missing": missing_routes,
                "test_files": test_files,
                "test_files_present": len(test_files) - len(missing_files),
                "test_files_missing": missing_files,
                "test_functions": total_fns,
                "test_functions_by_file": fn_counts,
                "live_probes": probes,
                "covered": covered,
            }
        )

    covered_count = sum(1 for m in matrix_out if m["covered"])
    total = len(matrix_out)
    coverage_pct = round(covered_count * 100.0 / total, 2) if total else 0.0

    test_catalog = _collect_tests(ROOT)

    pytest_non_slow = None
    pytest_slow = None
    if args.with_pytest:
        cmd = [PYTHON, "-m", "pytest", "-m", "not slow and not llm and not e2e", "--disable-warnings"]
        run1 = _run(cmd, ROOT, env={"JAC_TEST_BASE": base}, timeout=300)
        pytest_non_slow = {
            "cmd": " ".join(cmd),
            "env": {"JAC_TEST_BASE": base},
            "returncode": run1["returncode"],
            "seconds": run1["seconds"],
            **_parse_pytest_summary(run1["output"]),
        }
        cmd2 = [PYTHON, "-m", "pytest", "-m", "slow", "--disable-warnings"]
        run2 = _run(cmd2, ROOT, env={"JAC_TEST_BASE": base}, timeout=300)
        pytest_slow = {
            "cmd": " ".join(cmd2),
            "env": {"JAC_TEST_BASE": base},
            "returncode": run2["returncode"],
            "seconds": run2["seconds"],
            **_parse_pytest_summary(run2["output"]),
        }

    frontend = None
    if args.with_frontend:
        web = ROOT / "fronted" / "jac_poc_web"
        run = _run(["npm", "test"], web, timeout=120)
        output = run["output"]
        frontend = {
            "cmd": "cd fronted/jac_poc_web && npm test",
            "returncode": run["returncode"],
            "seconds": run["seconds"],
            "tests": None,
            "pass": None,
            "fail": None,
            "tail": run["tail"],
        }
        for key, pat in (("tests", r"# tests (\d+)"), ("pass", r"# pass (\d+)"), ("fail", r"# fail (\d+)")):
            m = re.search(pat, output)
            if m:
                frontend[key] = int(m.group(1))

    attached: dict[str, Any] = {}
    if args.e2e_json and Path(args.e2e_json).exists():
        data = json.loads(Path(args.e2e_json).read_text(encoding="utf-8"))
        attached["e2e_targeted"] = {
            "source": args.e2e_json,
            "ok": data.get("ok"),
            "strict": data.get("strict"),
            "finished_at": data.get("finished_at"),
            "totals": data.get("totals"),
            "pages": [
                {
                    "name": p.get("name"),
                    "route": p.get("route"),
                    "status": p.get("status"),
                    "console_errors": p.get("console_errors"),
                    "missing": p.get("missing"),
                    "dom": p.get("dom"),
                    "ms": p.get("ms"),
                    "screenshot": p.get("screenshot"),
                }
                for p in data.get("pages", [])
            ],
        }
    if args.smoke_json and Path(args.smoke_json).exists():
        data = json.loads(Path(args.smoke_json).read_text(encoding="utf-8"))
        attached["smoke_reports"] = data

    api_v1 = ((health or {}).get("checks") or {}).get("api_v1") if isinstance(health, dict) else None
    result = {
        "report": "JAC-AC-05-TR 2.1 核心功能测试",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "base": base,
        "python": PYTHON,
        "health": {
            "status": health_status,
            "service": (health or {}).get("service") if isinstance(health, dict) else None,
            "version": (health or {}).get("version") if isinstance(health, dict) else None,
            "agent_ready": (health or {}).get("agent_ready") if isinstance(health, dict) else None,
            "api_v1": api_v1,
        },
        "route_contract": {
            "openapi_status": openapi_status,
            "v1_paths": v1_paths,
            "v1_operations": v1_ops,
            "contract_baseline_paths": 200,
            "contract_baseline_ops": 214,
        },
        "test_catalog": {
            "files": test_catalog["files"],
            "test_functions": test_catalog["test_functions"],
        },
        "coverage": {
            "definition": "2.1 核心功能需求条目同时满足路由存在、测试文件存在且 test_* 函数>0、只读活体探针 200 的比例",
            "total_requirements": total,
            "covered_requirements": covered_count,
            "coverage_pct": coverage_pct,
            "uncovered": [m["id"] for m in matrix_out if not m["covered"]],
        },
        "matrix": matrix_out,
        "pytest": {
            "non_slow": pytest_non_slow,
            "slow": pytest_slow,
        },
        "frontend": frontend,
        **attached,
    }

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"路由契约：v1 路径 {v1_paths} / 操作 {v1_ops}（基线 200 / 214）")
    print(f"核心需求覆盖：{covered_count}/{total} = {coverage_pct}%")
    if result["coverage"]["uncovered"]:
        print("未覆盖：" + ", ".join(result["coverage"]["uncovered"]))
    if pytest_non_slow:
        print(f"非慢速 pytest：{pytest_non_slow}")
    if pytest_slow:
        print(f"slow pytest：{pytest_slow}")
    if frontend:
        print(f"前端 npm test：tests={frontend['tests']} pass={frontend['pass']} fail={frontend['fail']}")
    print(f"证据写入：{out_path.relative_to(ROOT)}")
    return 0 if covered_count == total else 1


if __name__ == "__main__":
    raise SystemExit(main())

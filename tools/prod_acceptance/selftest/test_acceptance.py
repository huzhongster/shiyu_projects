# -*- coding: utf-8 -*-
"""独立验收工具的自测。不需要外网、数据库或真实 Token。"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "run.py"
sys.path.insert(0, str(ROOT))

from acceptance.cases.write import WRITE_FMEA  # noqa: E402
from acceptance.config import Config, ConfigError  # noqa: E402
from acceptance.errors import SafetyViolation  # noqa: E402
from acceptance.gauss import guarded_sql  # noqa: E402
from acceptance.models import CaseResult, CaseSpec, Check, FAIL  # noqa: E402
from acceptance.report import _markdown, sanitize, summarize  # noqa: E402
from acceptance.safety import SafetyGate  # noqa: E402


def _spc() -> dict[str, Any]:
    values = [10.0, 10.2, 9.8, 10.1, 9.9]
    n = len(values)
    mean = sum(values) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in values) / (n - 1))
    mr_bar = sum(abs(values[i] - values[i - 1]) for i in range(1, n)) / (n - 1)
    sd_w = mr_bar / 1.128
    lsl, usl = 9.0, 11.0
    cpk = min((mean - lsl) / (3 * sd_w), (usl - mean) / (3 * sd_w))
    ppk = min((mean - lsl) / (3 * sd), (usl - mean) / (3 * sd))
    return {
        "values": values,
        "cpk": {
            "point": "MQ-03", "n": n, "mean": round(mean, 4), "sd": round(sd, 4),
            "sdWithin": round(sd_w, 4), "cpk": round(cpk, 3), "ppk": round(ppk, 3),
            "index": round(min(cpk, ppk), 3), "basis": "within" if cpk < ppk else "overall",
            "lsl": lsl, "usl": usl,
            "window": {"start": "2026-12-01", "stop": "2026-12-02", "days": 14},
        },
    }


class State:
    def __init__(self):
        self.alarm_requests = 0
        self.write_requests = 0
        self.fmea: dict[str, dict[str, Any]] = {}
        self.rectify: dict[str, dict[str, Any]] = {}
        self.rw_seq = 9000
        self.health_env = "prod"
        self.spc_bad = False
        self.nyi_delivered = False


STATE = State()


class Handler(BaseHTTPRequestHandler):
    server_version = "acceptance-selftest"

    def log_message(self, fmt, *args):  # noqa: A002
        return

    def _json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Trace-Id", "test-trace")
        if urlparse(self.path).path.startswith("/api/v1/auth/"):
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _envelope(self, data: Any = None, *, code: int = 0, status: int = 200, page: dict | None = None) -> None:
        meta: dict[str, Any] = {"trace_id": "test-trace", "query_ms": 0.1, "timezone": "Asia/Shanghai"}
        if page:
            meta.update(page)
        if code == 0:
            self._json(status, {"code": 0, "data": data, "message": "", "meta": meta})
        else:
            self._json(status, {
                "code": code, "data": None, "message": "error",
                "error": {"code": code, "message": "error"}, "meta": meta,
            })

    def _auth(self) -> str | None:
        auth = self.headers.get("Authorization") or ""
        if auth == "Bearer tok-quality":
            return "quality"
        if auth == "Bearer tok-admin":
            return "admin"
        if auth == "Bearer tok-auditor":
            return "auditor"
        self._envelope(code=40101, status=401)
        return None

    def _body(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception:  # noqa: BLE001
            return {}

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        q = parse_qs(parsed.query)

        if path == "/health":
            self._json(200, {
                "status": "ok", "version": "1.0.0", "env": STATE.health_env,
                "build": {"commit": "selftest"}, "agent_ready": True, "checks": {},
            })
            return

        if path == "/download":
            target = (q.get("path") or [""])[0]
            if ".." in target:
                self._envelope(code=40301, status=403)
            else:
                self._json(200, {"ok": True})
            return

        if path == "/api/v1/auth/captcha":
            png = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
                   "/x8AAusB9Y9ZQmcAAAAASUVORK5CYII=")
            self._envelope({
                "captchaId": "a" * 32,
                "image": "data:image/png;base64," + png,
                "expiresIn": 600,
                "length": 5,
            })
            return

        if path == "/api/v1/auth/password/status":
            if not self._auth():
                return
            self._envelope({
                "mustChangePassword": False,
                "passwordChangeRequired": False,
                "passwordChangeReason": None,
                "passwordExpiresAt": "2027-01-01 00:00:00",
            })
            return

        if path == "/api/v1/admin/users":
            role = self._auth()
            if not role:
                return
            if role != "admin":
                self._envelope(code=40302, status=403)
                return
            self._envelope({"items": [{"id": "usr-1", "username": "u-quality", "role": "quality"}],
                            "total": 1, "page": 1, "pageSize": 5})
            return

        if path == "/api/v1/audit/verify":
            role = self._auth()
            if not role:
                return
            if role != "auditor":
                self._envelope(code=40302, status=403)
                return
            self._envelope({"valid": True, "stream": "primary", "records": 10, "firstSeq": 1,
                            "lastSeq": 10, "errors": [], "keyId": "v1", "anchors": 1})
            return

        if path == "/api/v1/audit/logs":
            role = self._auth()
            if not role:
                return
            if role != "auditor":
                self._envelope(code=40302, status=403)
                return
            self._envelope({"items": [{"seq": 1, "event": "auth.login", "details": {}}],
                            "total": 1, "page": 1, "pageSize": 5})
            return

        if path == "/api/v1/supplier/scorecards":
            if not self._auth():
                return
            self._envelope([
                {"code": "S1", "name": "供应商1", "score": 88.5, "grade": "A", "risk": "低", "veto": False},
                {"code": "S2", "name": "供应商2", "score": 65.0, "grade": "C", "risk": "中", "veto": False},
            ], page={"page": 1, "page_size": 20, "total": 2, "pages": 1})
            return

        if path == "/api/v1/supplier/list":
            if not self._auth():
                return
            self._envelope([{"code": "S1", "name": "供应商1"}])
            return

        if path == "/api/v1/equipment/health":
            if not self._auth():
                return
            self._envelope({
                "latest": [{"equipment": "EQ1", "score": 88.0}],
                "healthTrend": [{"date": "2026-12-01", "score": 88.0, "score14": 89.0}],
                "focus": {},
            })
            return

        if path == "/api/v1/equipment/pdm/overview":
            if not self._auth():
                return
            self._envelope({"kpis": {"avgScore": 88.0}, "matrix": [], "topRisks": []})
            return

        if path == "/api/v1/knowledge/package":
            if not self._auth():
                return
            self._envelope({"stats": {"nodes": 1}, "categories": [{"name": "工艺"}],
                            "nodes": [{"id": "n1"}], "links": []})
            return

        if path == "/api/v1/fmea/stats":
            if not self._auth():
                return
            self._envelope({"total": 10, "highRisk": 2, "avgRpn": 36.5, "byDim": {}, "byOrigin": {}})
            return

        if path == "/api/v1/fmea/list":
            if not self._auth():
                return
            self._envelope([{"id": "FM-1", "mode": "样例", "s": 7, "o": 4, "d": 3}],
                           page={"page": 1, "page_size": 5, "total": 1, "pages": 1})
            return

        if path == "/api/v1/rectify/list":
            if not self._auth():
                return
            self._envelope([{"rw": "RW1", "status": "待处理"}],
                           page={"page": 1, "page_size": 5, "total": 1, "pages": 1})
            return

        if path == "/api/v1/inspect/overview":
            if not self._auth():
                return
            self._envelope({"taskTotal": 3, "taskEnabled": 2, "alarms": 0, "pending": 0})
            return

        if path == "/api/v1/auth/me":
            role = self._auth()
            if role:
                self._envelope({
                    "user": {"id": 1, "username": f"u-{role}", "role": role},
                    "sessionPolicy": {
                        "idleTtlSeconds": 1800, "absoluteTtlSeconds": 28800,
                        "warningSeconds": 60, "activityWindowSeconds": 60,
                        "maxSessionsPerAccount": 1,
                    },
                })
            return

        if path == "/api/v1/admin/resource-status":
            role = self._auth()
            if not role:
                return
            if role != "admin":
                self._envelope(code=40302, status=403)
                return
            self._envelope({
                "globalMaxInflightRequests": 128, "maxTotalSessions": 200,
                "maxSessionsPerAccount": 1, "activeSessions": 1,
                "inflightRequests": 0, "idleTtlSeconds": 1800,
                "absoluteTtlSeconds": 28800,
            })
            return

        if path == "/api/v1/admin/resource-quotas":
            role = self._auth()
            if not role:
                return
            if role != "admin":
                self._envelope(code=40302, status=403)
                return
            self._envelope({
                "defaults": {
                    "minConcurrentRequests": 1, "maxConcurrentRequests": 4,
                    "minRequestsPerMinute": 10, "maxRequestsPerMinute": 120,
                    "minUploadBytesPerDay": 1048576, "maxUploadBytesPerDay": 104857600,
                    "maxSessions": 1, "maxRequestBodyBytes": 33554432,
                },
                "hardLimits": {"maxSessions": 10},
                "items": [{
                    "userUid": "usr-selftest",
                    "quota": {
                        "minConcurrentRequests": 1, "maxConcurrentRequests": 4,
                        "minRequestsPerMinute": 10, "maxRequestsPerMinute": 120,
                        "minUploadBytesPerDay": 1048576, "maxUploadBytesPerDay": 104857600,
                        "maxSessions": 1, "maxRequestBodyBytes": 33554432,
                    },
                }],
                "total": 1, "page": 1, "pageSize": 50,
            })
            return

        if path == "/api/v1/alarm/list":
            role = self._auth()
            if not role:
                return
            STATE.alarm_requests += 1
            try:
                size = int((q.get("page_size") or ["50"])[0])
                page = int((q.get("page") or ["1"])[0])
            except ValueError:
                self._envelope(code=40001, status=400)
                return
            if size < 1 or size > 500 or page < 1:
                self._envelope(code=40001, status=400)
                return
            keyword = (q.get("keyword") or [""])[0]
            if keyword:
                self._envelope([], page={"page": 1, "page_size": size, "total": 0, "pages": 0})
                return
            rows = []
            for i in range(1, 13):
                row = {"alarmId": f"A{i}", "status": "待处理"}
                if (q.get("include_answer") or ["0"])[0] == "1":
                    row["rootCause"] = {"conclusion": None, "conclusionRedacted": True}
                rows.append(row)
            total = len(rows)
            start = (page - 1) * size
            chunk = rows[start:start + size]
            self._envelope(chunk, page={
                "page": page, "page_size": size, "total": total,
                "pages": math.ceil(total / size),
            })
            return

        if path == "/api/v1/spc/cpk":
            if not self._auth():
                return
            payload = dict(_spc()["cpk"])
            if STATE.spc_bad:
                payload["cpk"] = float(payload["cpk"]) + 0.5
            self._envelope(payload)
            return

        if path == "/api/v1/spc/series":
            if not self._auth():
                return
            vals = _spc()["values"]
            rows = [[f"2026-12-01 00:0{i}:00", v, "OK"] for i, v in enumerate(vals)]
            self._envelope({"point": "MQ-03", "series": rows, "n": len(rows)})
            return

        if path == "/api/v1/iqc/stats":
            if not self._auth():
                return
            self._envelope({
                "total": 10, "ok": 6, "ng": 2, "concession": 1, "pending": 1,
                "decided": 8, "passRate": 75.0, "passRateBasis": "decided",
                "groups": [{"key": "S1", "total": 5, "ok": 3, "ng": 1, "concession": 1,
                            "pending": 0, "decided": 4, "passRate": 75.0}],
                "bySupplier": [{"supplier": "S1", "total": 5, "ok": 3, "ng": 1,
                                "concession": 1, "pending": 0, "decided": 4, "passRate": 75.0}],
            })
            return

        if path == "/api/v1/spc/limits":
            if not self._auth():
                return
            if STATE.nyi_delivered:
                self._envelope({"limits": []})
            else:
                self._envelope(code=50101, status=501)
            return

        if path == "/api/v1/overview/kpi":
            if not self._auth():
                return
            self._envelope({"kpi": {}})
            return

        m = re.fullmatch(r"/api/v1/fmea/([^/]+)", path)
        if m:
            if not self._auth():
                return
            rec = STATE.fmea.get(m.group(1))
            if not rec or rec["isDeleted"]:
                self._envelope(code=40401, status=404)
            else:
                self._envelope(rec)
            return

        m = re.fullmatch(r"/api/v1/rectify/([^/]+)", path)
        if m:
            if not self._auth():
                return
            rec = STATE.rectify.get(m.group(1))
            if not rec:
                self._envelope(code=40401, status=404)
                return
            self._envelope({"rw": rec["rw"], "status": rec["status"], "events": []})
            return

        self._envelope(code=40401, status=404)

    def do_POST(self):  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._body()
        if path == "/api/v1/fmea":
            if not self._auth():
                return
            STATE.write_requests += 1
            fm_id = str(body.get("fm_id") or "")
            if not fm_id:
                self._envelope(code=40001, status=400)
                return
            s, o, d = int(body.get("severity_s", 0)), int(body.get("occurrence_o", 0)), int(body.get("detection_d", 0))
            rec = {
                "fmId": fm_id, "id": fm_id, "failureMode": body.get("failure_mode", ""),
                "severityS": s, "occurrenceO": o, "detectionD": d, "rpn": s * o * d,
                "version": 1, "isDeleted": False,
            }
            STATE.fmea[fm_id] = rec
            self._envelope(dict(rec))
            return

        m = re.fullmatch(r"/api/v1/fmea/([^/]+)/restore", path)
        if m:
            if not self._auth():
                return
            STATE.write_requests += 1
            rec = STATE.fmea.get(m.group(1))
            if not rec:
                self._envelope(code=40401, status=404)
                return
            rec["isDeleted"] = False
            self._envelope(dict(rec))
            return

        if path == "/api/v1/rectify":
            if not self._auth():
                return
            STATE.write_requests += 1
            STATE.rw_seq += 1
            rw = f"RW{STATE.rw_seq}"
            rec = {"rw": rw, "status": "待处理", "problem": body.get("problem_desc", "")}
            STATE.rectify[rw] = rec
            self._envelope({"rw": rw, "status": "待处理", "events": []})
            return

        m = re.fullmatch(r"/api/v1/rectify/([^/]+)/(feedback|verify|close)", path)
        if m:
            if not self._auth():
                return
            STATE.write_requests += 1
            rec = STATE.rectify.get(m.group(1))
            if not rec:
                self._envelope(code=40401, status=404)
                return
            action = m.group(2)
            if rec["status"] == "已闭环":
                self._envelope(code=40901, status=409)
                return
            if action == "feedback":
                rec["status"] = "进行中"
            elif action == "verify":
                rec["verify"] = body.get("result")
            elif action == "close":
                rec["status"] = "已闭环"
            self._envelope({"rw": rec["rw"], "status": rec["status"], "events": []})
            return

        self._envelope(code=40401, status=404)

    def do_PATCH(self):  # noqa: N802
        path = urlparse(self.path).path
        body = self._body()
        if not self._auth():
            return
        STATE.write_requests += 1
        m = re.fullmatch(r"/api/v1/fmea/([^/]+)", path)
        if m:
            rec = STATE.fmea.get(m.group(1))
            if not rec:
                self._envelope(code=40401, status=404)
                return
            if "version" in body and int(body["version"]) != rec["version"]:
                self._envelope(code=40901, status=409)
                return
            for src, dst in (("severity_s", "severityS"), ("occurrence_o", "occurrenceO"),
                             ("detection_d", "detectionD")):
                if src in body:
                    rec[dst] = int(body[src])
            rec["rpn"] = rec["severityS"] * rec["occurrenceO"] * rec["detectionD"]
            rec["version"] += 1
            self._envelope(dict(rec))
            return

        m = re.fullmatch(r"/api/v1/rectify/([^/]+)", path)
        if m:
            rec = STATE.rectify.get(m.group(1))
            if not rec:
                self._envelope(code=40401, status=404)
                return
            if rec["status"] == "已闭环" and body.get("status") not in (None, "", "已闭环"):
                self._envelope(code=40901, status=409)
                return
            if body.get("resp_person"):
                rec["status"] = "进行中"
            self._envelope({"rw": rec["rw"], "status": rec["status"], "events": []})
            return
        self._envelope(code=40401, status=404)

    def do_DELETE(self):  # noqa: N802
        path = urlparse(self.path).path
        if not self._auth():
            return
        STATE.write_requests += 1
        m = re.fullmatch(r"/api/v1/fmea/([^/]+)", path)
        if not m:
            self._envelope(code=40401, status=404)
            return
        rec = STATE.fmea.get(m.group(1))
        if not rec:
            self._envelope(code=40401, status=404)
            return
        rec["isDeleted"] = True
        self._envelope({**rec, "deleted": True})


class Server:
    def __enter__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def port(self) -> int:
        return self.httpd.server_address[1]


def _config(port: int, *, kind: str = "preprod", writes: bool = False,
            expected_env: str = "prod", verify_tls: bool = True,
            scheme: str = "http") -> dict[str, Any]:
    return {
        "target": {
            "name": "selftest", "kind": kind, "base_url": f"{scheme}://127.0.0.1:{port}",
            "expected_app_env": expected_env, "verify_tls": verify_tls,
            "timeout_seconds": 5, "allow_insecure_transport": True,
        },
        "auth": {
            "tokens": {"quality": {"env": "ACPT_TEST_TOKEN_QUALITY"},
                       "admin": {"env": "ACPT_TEST_TOKEN_ADMIN"},
                       "auditor": {"env": "ACPT_TEST_TOKEN_AUDITOR"}},
            "default_roles": ["quality", "admin"],
        },
        "gaussdb": {"enabled": False},
        "cases": {"spc_points": ["MQ-03"]},
        "perf": {"enabled": False, "allowed_on_production": False},
        "writes": {"enabled": writes},
        "limits": {"max_total_requests": 200},
        "output": {"dir": "unused"},
    }


def _invoke(config: dict[str, Any], args: list[str], tmp: Path, *, env_extra: dict | None = None) -> tuple[int, str, Path]:
    cfg = tmp / "config.json"
    cfg.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    out = tmp / "reports"
    env = os.environ.copy()
    env.update({"ACPT_TEST_TOKEN_QUALITY": "tok-quality", "ACPT_TEST_TOKEN_ADMIN": "tok-admin",
                "ACPT_TEST_TOKEN_AUDITOR": "tok-auditor"})
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, str(RUN), "--config", str(cfg), "--output-dir", str(out), *args],
        text=True, capture_output=True, env=env, timeout=60,
    )
    return proc.returncode, proc.stdout + proc.stderr, out


class AcceptanceSelftest(unittest.TestCase):
    def setUp(self):
        global STATE
        STATE = State()

    def test_guarded_sql(self):
        self.assertTrue(guarded_sql("SELECT 1").lower().startswith("select"))
        for bad in ("UPDATE t SET x=1", "SELECT 1; DELETE FROM t", "WITH x AS (DELETE FROM t) SELECT 1",
                    "SELECT * INTO new_table FROM t"):
            with self.assertRaises(ValueError):
                guarded_sql(bad)

    def test_config_rejects_unsafe_combinations(self):
        with self.assertRaises(ConfigError):
            Config(_config(1, kind="production", writes=True), Path("x"))
        http_cfg = _config(1, kind="production", scheme="http")
        http_cfg["target"]["allow_insecure_transport"] = False
        with self.assertRaises(ConfigError):
            Config(http_cfg, Path("x"))
        perf = _config(1, kind="production", scheme="https")
        perf["perf"] = {"enabled": True, "allowed_on_production": False}
        with self.assertRaises(ConfigError):
            Config(perf, Path("x"))

    def test_failure_report_has_candidate_defect(self):
        spec = CaseSpec(
            id="T-001", name="失败样例", module="样例", l1="L1", l2="L2", point="P",
            test_content="T", section="6.1", profiles=("readonly",), run=lambda ctx: None,
        )
        case = CaseResult(
            spec=spec, verdict=FAIL,
            checks=[Check("断言", FAIL, expected="1", actual="2", severity=2)],
            evidence={}, metrics={}, notes=[], started_at="2026-01-01T00:00:00+00:00",
            duration_ms=1, defect_id="CAND-T-001", severity=2,
        )
        md = _markdown(
            {"runId": "R1", "target": {}, "app": {}, "gaussdb": {}, "profile": "readonly"},
            [case], summarize([case]),
        )
        self.assertIn("CAND-T-001", md)
        self.assertIn("待分析确认", md)
        self.assertNotIn("整体通过", md)

    def test_readonly_gate_blocks_write_without_network(self):
        cfg = Config(_config(1), Path("x"))
        gate = SafetyGate(cfg, "readonly")
        gate.begin_case(WRITE_FMEA)
        with self.assertRaises(SafetyViolation):
            gate.authorize("POST", "/api/v1/fmea")
        self.assertEqual(gate.total_requests, 0)

    def test_perf_profile(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            cfg = _config(srv.port)
            cfg["perf"] = {
                "enabled": True, "allowed_on_production": False,
                "concurrency": [1], "requests_per_level": 3, "warmup_requests": 1,
                "max_error_rate": 0.0,
                "endpoints": [{"path": "/api/v1/overview/kpi", "query": {}}],
            }
            code, output, out = _invoke(cfg, ["--profile", "perf"], Path(td))
            self.assertEqual(code, 0, output)
            payload = json.loads(next(out.glob("*/result.json")).read_text(encoding="utf-8"))
            perf = payload["cases"][0]["metrics"]["performance"]
            self.assertEqual(perf["levels"][0]["completed"], 3)
            self.assertTrue(perf["levels"][0]["ok"])

    def test_preflight_only_requires_gaussdb_env(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            cfg = _config(srv.port)
            cfg["gaussdb"] = {"enabled": True}
            code, output, _ = _invoke(cfg, ["--preflight-only"], Path(td))
            self.assertEqual(code, 2, output)

    def test_failed_case_sets_exit_code_and_candidate_defect(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            STATE.spc_bad = True
            code, output, out = _invoke(
                _config(srv.port), ["--profile", "readonly", "--case", "FUNC-001"], Path(td)
            )
            self.assertEqual(code, 1, output)
            payload = json.loads(next(out.glob("*/result.json")).read_text(encoding="utf-8"))
            self.assertEqual(payload["cases"][0]["verdict"], "fail")
            self.assertEqual(payload["cases"][0]["defectId"], "CAND-FUNC-001")
            md = next(out.glob("*/report-fragments.md")).read_text(encoding="utf-8")
            self.assertIn("CAND-FUNC-001", md)
            self.assertNotIn("整体通过", md)

    def test_readonly_suite_and_report(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            code, output, out = _invoke(
                _config(srv.port),
                ["--profile", "readonly", "--case", "AUTH-001", "--case", "FUNC-001",
                 "--case", "FUNC-002", "--case", "API-001", "--case", "SEC-001",
                 "--case", "NYI-001"],
                tmp,
            )
            self.assertEqual(code, 0, output)
            result_files = list(out.glob("*/result.json"))
            self.assertEqual(len(result_files), 1)
            payload = json.loads(result_files[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["passed"], 5, payload["summary"])
            self.assertEqual(payload["summary"]["notDelivered"], 1)
            self.assertEqual(payload["summary"]["failed"], 0)
            all_text = "\n".join(p.read_text(encoding="utf-8") for p in result_files[0].parent.iterdir() if p.is_file())
            self.assertNotIn("tok-quality", all_text)
            self.assertNotIn("tok-admin", all_text)
            self.assertIn("不计为通过", (result_files[0].parent / "report-fragments.md").read_text(encoding="utf-8"))

    def test_environment_mismatch_aborts(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            code, output, out = _invoke(
                _config(srv.port, expected_env="test"),
                ["--profile", "readonly", "--case", "AUTH-001"],
                Path(td),
            )
            self.assertEqual(code, 3, output)
            payload = json.loads(next(out.glob("*/result.json")).read_text(encoding="utf-8"))
            self.assertEqual(payload["cases"][0]["verdict"], "blocked")

    def test_write_profile_fmea_and_rectify(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            code, output, out = _invoke(
                _config(srv.port, writes=True),
                ["--profile", "preprod-write", "--case", "WRITE-001", "--case", "WRITE-002"],
                Path(td),
            )
            self.assertEqual(code, 0, output)
            payload = json.loads(next(out.glob("*/result.json")).read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["passed"], 2, payload["summary"])
            self.assertTrue(all(r["isDeleted"] for r in STATE.fmea.values()))
            self.assertTrue(any(r["status"] == "已闭环" for r in STATE.rectify.values()))

    def test_write_profile_blocked_on_production(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            # Config loader itself refuses production + writes, before any request.
            code, output, out = _invoke(
                _config(srv.port, kind="production", writes=True),
                ["--profile", "preprod-write", "--case", "WRITE-002"],
                Path(td),
            )
            self.assertEqual(code, 2, output)
            self.assertEqual(STATE.write_requests, 0)

    def test_extended_readonly_cases_and_t04_report(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            code, output, out = _invoke(
                _config(srv.port),
                ["--profile", "readonly",
                 "--case", "AUTH-001", "--case", "AUTH-002",
                 "--case", "FUNC-001", "--case", "FUNC-002", "--case", "FUNC-003",
                 "--case", "FUNC-004", "--case", "FUNC-005", "--case", "FUNC-006",
                 "--case", "API-001", "--case", "API-002", "--case", "SEC-001",
                 "--case", "SEC-002", "--case", "SEC-003", "--case", "SEC-004",
                 "--case", "SEC-005", "--case", "AUD-001", "--case", "RES-001",
                 "--case", "NYI-001"],
                Path(td),
            )
            self.assertEqual(code, 0, output)
            run_dir = next(out.iterdir())
            payload = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["passed"], 17, payload["summary"])
            self.assertEqual(payload["summary"]["notDelivered"], 1, payload["summary"])
            md = (run_dir / "report-fragments.md").read_text(encoding="utf-8")
            for heading in (
                "### 6.1 功能测试", "#### 6.1.1 用例执行", "#### 6.1.2 缺陷统计",
                "#### 6.1.3 执行统计", "### 6.2 性能测试", "#### 6.2.1 用例执行",
                "#### 6.2.2 缺陷统计", "#### 6.2.3 执行统计", "### 6.3 安全性测试",
                "### 6.4 缺陷与漏洞分析", "#### 6.4.1 缺陷统计",
                "#### 6.4.2 安全漏洞情况", "### 6.5 问题分析",
                "#### 6.5.1 问题情况综述", "#### 6.5.2 按测试阶段统计分析",
                "#### 6.5.3 按问题严重等级统计分析", "#### 6.5.4 按问题优先级统计分析",
                "## 7. 测试结论", "### 7.1 测试结果综述", "### 7.2 功能测试结论",
                "### 7.3 性能测试结论", "### 7.4 安全性测试结论",
            ):
                self.assertIn(heading, md)
            self.assertIn("应用系统模块 | 功能（L1） | 功能（L2） | 功能点 | 用例 ID | 用例名称 | 执行结果 | 缺陷关联", md)
            self.assertIn("测试项 | 标准要求 | 测试结果", md)
            self.assertIn("不计为通过", md)
            draft = (run_dir / "report-draft.md").read_text(encoding="utf-8")
            for heading in ("## 1. 引言", "## 2. 测试环境", "## 4. 测试内容",
                            "## 5. 测试方法", "## 6. 测试结果", "## 7. 测试结论",
                            "## 8. 建议", "## 9. 相关文件", "## 10. 文件拟制/修订记录"):
                self.assertIn(heading, draft)
            self.assertIn("1-致命", draft)
            self.assertIn("4-轻微", draft)
            self.assertNotIn("整体通过", md)
            self.assertNotIn("整体通过", draft)
            csv_text = (run_dir / "cases.csv").read_text(encoding="utf-8-sig")
            self.assertIn("分类,T04章节,缺陷等级,优先级", csv_text)
            self.assertIn("安全性测试", csv_text)

    def test_perf_report_telemetry_and_external_findings(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            tele = tmp / "telemetry.json"
            tele.write_text(json.dumps({"cpuAvgPct": 23.5, "memAvgPct": 51.2}), encoding="utf-8")
            findings = tmp / "findings.json"
            findings.write_text(json.dumps({"findings": [
                {"id": "SEC-001", "type": "TLS", "level": "中危", "status": "已修复", "fix": "升级 TLS 配置"}
            ]}, ensure_ascii=False), encoding="utf-8")
            cfg = _config(srv.port)
            cfg["perf"] = {
                "enabled": True, "allowed_on_production": False,
                "concurrency": [1], "requests_per_level": 3, "warmup_requests": 1,
                "max_error_rate": 0.0,
                "avg_target_ms": 1000, "p95_target_ms": 1000, "tps_target": 1,
                "endpoints": [{"path": "/api/v1/overview/kpi", "query": {}}],
            }
            cfg["telemetry"] = {"path": str(tele)}
            cfg["external_findings"] = {"path": str(findings)}
            code, output, out = _invoke(cfg, ["--profile", "perf"], tmp)
            self.assertEqual(code, 0, output)
            run_dir = next(out.iterdir())
            md = (run_dir / "report-fragments.md").read_text(encoding="utf-8")
            self.assertIn("### 6.2 性能测试", md)
            self.assertIn("用例ID | 用例名称 | 数据量 | 并发用户 | 指标 | 目标值 | 实际值 | 结论", md)
            self.assertIn("CPU 使用率", md)
            self.assertIn("23.5%", md)
            self.assertIn("服务器 CPU 平均使用率", md)
            self.assertIn("SEC-001", md)
            self.assertIn("升级 TLS 配置", md)
            for row in ("测试用例总数", "执行用例数", "通过用例数", "失败用例数",
                        "系统吞吐量", "平均响应时间", "关键缺陷数量", "综合结论"):
                self.assertIn(row, md)
            draft = (run_dir / "report-draft.md").read_text(encoding="utf-8")
            self.assertIn("## 6. 测试结果", draft)

    def test_skip_is_visible_in_t04_report(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            STATE.nyi_delivered = True
            code, output, out = _invoke(
                _config(srv.port), ["--profile", "readonly", "--case", "NYI-001"], Path(td)
            )
            self.assertEqual(code, 0, output)
            run_dir = next(out.iterdir())
            payload = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["cases"][0]["verdict"], "skip")
            self.assertEqual(payload["summary"]["skipped"], 1, payload["summary"])
            md = (run_dir / "report-fragments.md").read_text(encoding="utf-8")
            self.assertIn("不适用用例数", md)
            self.assertIn("不适用 1 个", md)
            self.assertIn("### 不适用项", md)

    def test_duplicate_case_selection_is_deduplicated(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            code, output, out = _invoke(
                _config(srv.port),
                ["--profile", "readonly", "--case", "FUNC-002", "--case", "FUNC-002"],
                Path(td),
            )
            self.assertEqual(code, 0, output)
            run_dir = next(out.iterdir())
            payload = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(len(payload["cases"]), 1, payload["cases"])

    def test_config_validation_extended(self):
        with self.assertRaises(ConfigError):
            Config(_config(1, kind="production", scheme="https", verify_tls=False), Path("x"))
        bad_perf = _config(1)
        bad_perf["perf"] = {"enabled": True, "allowed_on_production": False, "max_error_rate": 2}
        with self.assertRaises(ConfigError):
            Config(bad_perf, Path("x"))
        bad_mode = _config(1)
        bad_mode["auth"]["mode"] = "cookie"
        with self.assertRaises(ConfigError):
            Config(bad_mode, Path("x"))
        bad_port = _config(1)
        bad_port["gaussdb"] = {"enabled": True, "database": "x", "host_env": "H", "user_env": "U",
                               "password_env": "P", "port": 70000}
        with self.assertRaises(ConfigError):
            Config(bad_port, Path("x"))

    def test_sanitize_cookie_signature_jwt_dsn(self):
        data = sanitize({
            "cookie": "__Host-jac_session=abc",
            "headers": {
                "Set-Cookie": "__Host-jac_session=abc; Path=/",
                "X-JAC-Signature": "sig-value",
                "X-JAC-Nonce": "nonce-value",
            },
            "text": "Authorization: Bearer tok-secret; __Host-jac_remember=rem-secret; "
                    "postgresql://user:pass@db:5432/x; eyJabcdefgh.abcdefgh.abcdefgh; sk-CHANGE_ME7890",
            "nested": {"private_key": "key-data", "otp_code": "CHANGE_ME"},
        })
        text = json.dumps(data, ensure_ascii=False)
        for secret in ("tok-secret", "rem-secret", "pass@", "eyJabcdefgh", "sk-CHANGE_ME7890",
                       "sig-value", "nonce-value", "key-data", "CHANGE_ME"):
            self.assertNotIn(secret, text)

    def test_safety_request_budget_atomic_and_preflight_method(self):
        cfg = _config(1)
        cfg["limits"] = {"max_total_requests": 1}
        gate = SafetyGate(Config(cfg, Path("x")), "readonly")
        from acceptance.cases.func import FUNC_IQC
        gate.begin_case(FUNC_IQC)
        gate.authorize_and_consume("GET", "/api/v1/iqc/stats")
        with self.assertRaises(SafetyViolation):
            gate.authorize_and_consume("GET", "/api/v1/iqc/stats")
        gate.end_case()
        gate.begin_preflight()
        with self.assertRaises(SafetyViolation):
            gate.authorize_and_consume("POST", "/health")
        gate.end_preflight()

    def test_list_contains_t04_metadata(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            cfg = _config(srv.port)
            cfg_path = Path(td) / "config.json"
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(RUN), "--config", str(cfg_path), "--list"],
                text=True, capture_output=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            items = json.loads(proc.stdout)
            by_id = {x["id"]: x for x in items}
            self.assertEqual(by_id["SEC-002"]["category"], "security")
            self.assertEqual(by_id["PERF-001"]["t04Section"], "6.2")
            self.assertEqual(by_id["API-002"]["category"], "functional")
            self.assertTrue(all("category" in x and "t04Section" in x for x in items))

    def test_gauss_preflight_mock_readonly_and_writable(self):
        from acceptance.gauss import DEFAULT_TABLES, GaussDBCheck
        env_keys = {
            "ACPT_GAUSS_HOST": "127.0.0.1", "ACPT_GAUSS_USER": "ro",
            "ACPT_GAUSS_PASSWORD": "secret", "ACPT_GAUSS_PORT": "5432",
        }
        old = {k: os.environ.get(k) for k in env_keys}
        os.environ.update(env_keys)
        try:
            cfg = _config(1)
            cfg["gaussdb"] = {
                "enabled": True, "dialect": "gaussdb", "host_env": "ACPT_GAUSS_HOST",
                "user_env": "ACPT_GAUSS_USER", "password_env": "ACPT_GAUSS_PASSWORD",
                "port_env": "ACPT_GAUSS_PORT", "database": "jac_paint_agent",
                "archive_schema": "jac_paint_agent", "mes_schema": "jac_paint_mes",
                "server_marker": "gauss", "statement_timeout_ms": 5000,
            }
            db = GaussDBCheck(Config(cfg, Path("x")))
            writable_flag = {"value": False}

            def fake_query(sql, params=(), *, max_rows=200):
                if "version()" in sql:
                    return [{"v": "GaussDB 5.0 (M-compatible)"}]
                if "current_database" in sql:
                    return [{"db": "jac_paint_agent", "schema": "jac_paint_agent"}]
                if "information_schema.schemata" in sql:
                    return [{"schema_name": "jac_paint_agent"}, {"schema_name": "jac_paint_mes"}]
                if "has_table_privilege" in sql:
                    return [{"p": bool(writable_flag["value"] and params[1] == "DELETE")}]
                return []

            db.query = fake_query
            db._tables = lambda schema: list(DEFAULT_TABLES[:2])
            info = db.preflight()
            self.assertTrue(info["isGaussDB"])
            self.assertEqual(info["database"], "jac_paint_agent")
            self.assertTrue(info["readOnlyAccount"], info)

            db2 = GaussDBCheck(Config(cfg, Path("x")))
            db2.query = fake_query
            db2._tables = lambda schema: list(DEFAULT_TABLES[:2])
            writable_flag["value"] = True
            info2 = db2.preflight()
            self.assertFalse(info2["readOnlyAccount"], info2)
            self.assertTrue(any("DELETE" in x for x in info2["writablePrivileges"]))
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_captcha_endpoint_in_preprod_write(self):
        with Server() as srv, tempfile.TemporaryDirectory() as td:
            cfg = _config(srv.port, writes=True)
            code, output, out = _invoke(
                cfg, ["--profile", "preprod-write", "--case", "AUTH-003"], Path(td)
            )
            self.assertEqual(code, 0, output)
            payload = json.loads(next(out.glob("*/result.json")).read_text(encoding="utf-8"))
            self.assertEqual(payload["cases"][0]["verdict"], "pass", payload)
            md = next(out.glob("*/report-fragments.md")).read_text(encoding="utf-8")
            self.assertIn("AUTH-003", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)

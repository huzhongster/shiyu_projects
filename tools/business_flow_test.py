#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/business_flow_test.py —— 2.2 业务流程完整性（正常 + 异常）实测脚本。

覆盖 9 条核心业务流程的正常链路与异常链路：
1. 质量分析问答（同步 / SSE 流式 / 推荐 / 健康 / 未认证 / 参数异常 / 会话清理）
2. 设备健康度评分与快照（健康度 / PdM 总览 / 过滤 / 参数异常）
3. 质量巡检与整改闭环（巡检总览/计划/台账/告警/统计 + 整改新建→详情→反馈→验证→关闭 + 404）
4. 供应商画像/评分/SPC/告警（画像/列表/评分卡/T1/风险/告警/SPC/详情 + 404/400）
5. 拧紧质量分析（筛选项/曲线/CPK/SPC/汇总/明细 + 未知枪/未知指标/时间窗倒挂/能力未交付 501）
6. 时序异常检测与快照（数据源/点位/异常检测/规则 + 未知实体/未知测点/参数校验）
7. 附件上传/解析/下载（上传/列表/详情/内容/删除 + 非法扩展名/无文件/不存在）
8. 知识库与证据存证（KB 上传→解析→分片→检索→预览→下载→删除；存证类型/列表/统计/本地登记/详情 + 404/未知类型）
9. 认证登录/会话/角色（验证码/注册/me/退出/失效/错误密码/错误验证码/无令牌）

输出 JSON 含每条流程的用例矩阵、正常/异常用例通过数、整体覆盖率与耗时。

用法：
    /root/anaconda3/envs/shiyu/bin/python tools/business_flow_test.py \
        --base http://127.0.0.1:8012 \
        --out docs/准入测试/证据/2.2_业务流程完整性_结果.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
BASE = os.environ.get("JAC_TEST_BASE", "http://127.0.0.1:8012")
UA = "jac-business-flow-test/1.0"


def _db():
    import pymysql  # noqa: PLC0415

    return pymysql.connect(
        host=os.environ.get("JAC_DB_HOST", "127.0.0.1"),
        port=int(os.environ.get("JAC_DB_PORT", "3306")),
        user=os.environ.get("JAC_DB_USER", "root"),
        password=os.environ.get("JAC_DB_PASSWORD", "CHANGE_ME"),
        database="jac_paint_agent",
        charset="utf8mb4",
        autocommit=True,
        cursorclass=pymysql.cursors.DictCursor,
    )


class FlowRunner:
    def __init__(self, base: str, token: str) -> None:
        self.base = base.rstrip("/")
        self.token = token
        self.client = httpx.Client(base_url=self.base, timeout=httpx.Timeout(150.0), headers={
            "Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": UA,
        })
        self.anon = httpx.Client(base_url=self.base, timeout=httpx.Timeout(30.0), headers={"Accept": "application/json", "User-Agent": UA})
        self.flows: list[dict[str, Any]] = []
        self._cur: dict[str, Any] | None = None
        self.cleanup: dict[str, list[str]] = {"conversations": [], "rectify": [], "kb": [], "evidence": [], "attachments": [], "users": []}

    def flow(self, fid: str, name: str, requirement: str) -> None:
        self._cur = {"id": fid, "name": name, "requirement": requirement, "cases": [], "started_at": datetime.now().isoformat(timespec="seconds")}
        self.flows.append(self._cur)

    def case(self, cid: str, title: str, normal: bool, method: str, path: str, fn) -> bool:
        t0 = time.perf_counter()
        rec: dict[str, Any] = {"id": cid, "title": title, "type": "正常" if normal else "异常", "method": method, "path": path}
        try:
            ok, detail = fn()
            rec["ok"] = bool(ok)
            rec["detail"] = detail
        except Exception as e:  # noqa: BLE001
            rec["ok"] = False
            rec["detail"] = f"{type(e).__name__}: {str(e)[:300]}"
        rec["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        self._cur["cases"].append(rec)
        print(f"  {'✓' if rec['ok'] else '✗'} [{rec['type']}] {cid} {title} ({rec['elapsed_ms']}ms) {'' if rec['ok'] else rec['detail']}", flush=True)
        return rec["ok"]

    # ---- HTTP helpers ----
    @staticmethod
    def _env_ok(payload: Any) -> bool:
        return isinstance(payload, dict) and payload.get("code") == 0

    def get(self, path: str, *, params: Any = None, expect: int = 200, anon: bool = False, timeout: float | None = None) -> tuple[int, Any, str]:
        kw = {"params": params}
        if timeout:
            kw["timeout"] = timeout
        r = (self.anon if anon else self.client).get(path, **kw)
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001
            payload = None
        return r.status_code, payload, r.text[:300]

    def post(self, path: str, *, params: Any = None, json_body: Any = None, expect: int = 200, anon: bool = False, timeout: float | None = None) -> tuple[int, Any, str]:
        kw: dict[str, Any] = {"params": params}
        if json_body is not None:
            kw["json"] = json_body
        if timeout:
            kw["timeout"] = timeout
        r = (self.anon if anon else self.client).post(path, **kw)
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001
            payload = None
        return r.status_code, payload, r.text[:300]

    def patch(self, path: str, *, json_body: Any = None) -> tuple[int, Any, str]:
        r = self.client.patch(path, json=json_body)
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001
            payload = None
        return r.status_code, payload, r.text[:300]

    def delete(self, path: str, *, params: Any = None) -> tuple[int, Any, str]:
        r = self.client.delete(path, params=params)
        try:
            payload = r.json()
        except Exception:  # noqa: BLE001
            payload = None
        return r.status_code, payload, r.text[:300]

    def assert_envelope(self, status: int, payload: Any, expect_status: int = 200) -> bool:
        if status != expect_status or not isinstance(payload, dict):
            return False
        if expect_status == 200:
            return payload.get("code") == 0 and isinstance(payload.get("data"), (dict, list))
        return payload.get("code") != 0 and isinstance(payload.get("error"), dict)

    # ============================================================
    # Flow 1 QA
    # ============================================================
    def flow_qa(self) -> None:
        self.flow("F1", "质量分析问答", "1.5.4 知识问答与智能检索（正常 + 异常降级）")
        def _conv_ids(payload: Any) -> set[str]:
            data = (payload or {}).get("data") if isinstance(payload, dict) else None
            rows = data if isinstance(data, list) else ((data or {}).get("items") if isinstance(data, dict) else [])
            return {str(x.get("threadId")) for x in (rows or []) if isinstance(x, dict) and x.get("threadId")}

        before = set()
        try:
            st, p, _ = self.get("/api/v1/conversations", params={"page_size": 200})
            if self._env_ok(p):
                before = _conv_ids(p)
        except Exception:  # noqa: BLE001
            pass
        question = "面漆排风机 EAU102 的轴承温度近期有什么变化？请简要说明。"
        created: set[str] = set()

        def ask():
            r = self.client.post("/api/v1/qa/ask", json={"question": question}, timeout=150)
            st = r.status_code
            p = r.json()
            d = (p.get("data") or {}) if isinstance(p, dict) else {}
            if d.get("threadId"):
                created.add(str(d["threadId"]))
            ok = st == 200 and self._env_ok(p) and bool(str(d.get("answer") or "").strip())
            return ok, {"status": st, "code": p.get("code") if isinstance(p, dict) else None,
                        "engine": d.get("engine"), "answer_chars": len(str(d.get("answer") or ""))}

        self.case("F1-N1", "同步问答 /qa/ask（Agent/兜底回复）", True, "POST", "/api/v1/qa/ask", ask)

        def ask_stream():
            t0 = time.perf_counter()
            frames = []
            first_ms = None
            done = False
            err = ""
            try:
                with self.client.stream("POST", "/api/v1/qa/stream", json={"question": question}, timeout=180) as r:
                    st = r.status_code
                    for line in r.iter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        if first_ms is None:
                            first_ms = round((time.perf_counter() - t0) * 1000, 1)
                        try:
                            obj = json.loads(line[5:].strip())
                        except Exception:  # noqa: BLE001
                            continue
                        frames.append(obj)
                        if obj.get("type") == "start" and obj.get("thread_id"):
                            created.add(str(obj["thread_id"]))
                        if obj.get("type") == "done":
                            done = True
                            if obj.get("thread_id"):
                                created.add(str(obj["thread_id"]))
            except Exception as e:  # noqa: BLE001
                st = 0
                err = f"{type(e).__name__}: {e}"
            total_ms = round((time.perf_counter() - t0) * 1000, 1)
            types = sorted({str(x.get("type")) for x in frames if isinstance(x, dict)})
            ok = st == 200 and len(frames) > 0 and done
            return ok, {"status": st, "frames": len(frames), "done": done, "first_frame_ms": first_ms,
                        "total_ms": total_ms, "types": types, "error": err}

        self.case("F1-N2", "SSE 流式问答 /qa/stream（start/token/done 完整）", True, "POST", "/api/v1/qa/stream", ask_stream)

        def suggests():
            st, p, _ = self.get("/api/v1/qa/suggestions")
            items = ((p or {}).get("data") or {}).get("items") if isinstance(p, dict) else None
            return self.assert_envelope(st, p) and isinstance(items, list) and len(items) >= 1, {"status": st, "items": len(items or [])}

        self.case("F1-N3", "推荐问句 /qa/suggestions", True, "GET", "/api/v1/qa/suggestions", suggests)

        def qa_health():
            st, p, _ = self.get("/api/v1/qa/health")
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and bool(d.get("llm")), {"status": st, "agent": d.get("agent"), "llm": d.get("llm")}

        self.case("F1-N4", "问答链路健康检查 /qa/health", True, "GET", "/api/v1/qa/health", qa_health)

        def no_auth():
            r = self.anon.post("/api/v1/qa/ask", json={"question": "test"}, timeout=30)
            p = r.json()
            return r.status_code == 401 and isinstance(p, dict) and p.get("code") == 40101, {"status": r.status_code, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F1-E1", "未认证访问被 40101 拒绝", False, "POST", "/api/v1/qa/ask", no_auth)

        def bad_body():
            r = self.client.post("/api/v1/qa/ask", json={})
            p = r.json()
            return r.status_code in (400, 422) and isinstance(p, dict) and p.get("code") != 0, {"status": r.status_code, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F1-E2", "缺少 question 参数被参数校验拒绝", False, "POST", "/api/v1/qa/ask", bad_body)

        # cleanup conversations created by this flow
        try:
            st, p, _ = self.get("/api/v1/conversations", params={"page_size": 200})
            if self._env_ok(p):
                after = _conv_ids(p)
                for tid in sorted(after - before):
                    st2, p2, _ = self.delete(f"/api/v1/conversations/{tid}", params={"hard": 1})
                    if st2 == 200:
                        self.cleanup["conversations"].append(tid)
        except Exception:  # noqa: BLE001
            pass

    # ============================================================
    # Flow 2 health
    # ============================================================
    def flow_health(self) -> None:
        self.flow("F2", "设备健康度评分与快照", "1.4.6 产线和设备预测性维护和预警（health-v1 + 日快照）")

        def health():
            st, p, _ = self.get("/api/v1/equipment/health")
            d = (p or {}).get("data") or {}
            latest = d.get("latest")
            return self.assert_envelope(st, p) and isinstance(latest, list) and len(latest) > 0, {"status": st, "latest": len(latest or []), "stats": list(d.keys())[:8]}

        self.case("F2-N1", "设备健康度清单与趋势 /equipment/health", True, "GET", "/api/v1/equipment/health", health)

        def health_filter():
            st, p, _ = self.get("/api/v1/equipment/health", params={"equipment_type": "设备", "min_score": 90})
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and isinstance(d.get("latest"), list), {"status": st, "latest": len(d.get("latest") or [])}

        self.case("F2-N2", "健康度筛选（设备类型/阈值）", True, "GET", "/api/v1/equipment/health", health_filter)

        def pdm():
            st, p, _ = self.get("/api/v1/equipment/pdm/overview")
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and isinstance(d, dict) and len(d) > 0, {"status": st, "keys": list(d.keys())[:10]}

        self.case("F2-N3", "PdM 车间健康总览 /equipment/pdm/overview", True, "GET", "/api/v1/equipment/pdm/overview", pdm)

        def ts_summary():
            st, p, _ = self.get("/api/v1/equipment/pdm/ts-summary", params={"hours": 24, "top": 5})
            return self.assert_envelope(st, p), {"status": st}

        self.case("F2-N4", "PdM 近 24h 测点汇总 /equipment/pdm/ts-summary", True, "GET", "/api/v1/equipment/pdm/ts-summary", ts_summary)

        def bad_param():
            st, p, _ = self.get("/api/v1/equipment/health", params={"min_score": "abc"})
            return st == 400 and isinstance(p, dict) and p.get("code") != 0, {"status": st, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F2-E1", "非法 min_score 参数返回 40001", False, "GET", "/api/v1/equipment/health", bad_param)

        def unimplemented():
            st, p, _ = self.get("/api/v1/equipment/health/snapshot")
            return st == 501 and isinstance(p, dict) and p.get("code") == 50101, {"status": st, "code": p.get("code") if isinstance(p, dict) else None, "phase": "C 未交付（前端已降级为只读当前快照）"}

        self.case("F2-E2", "历史快照序列未交付返回 50101（约定行为）", False, "GET", "/api/v1/equipment/health/snapshot", unimplemented)

    # ============================================================
    # Flow 3 inspect + rectify
    # ============================================================
    def flow_inspect_rectify(self) -> None:
        self.flow("F3", "质量巡检与整改闭环", "1.5.1 / 1.5.2 发现问题→定位原因→协同整改→效果验证")
        plan_id = None

        def inspect_overview():
            out = {}
            for path in ["/api/v1/inspect/overview", "/api/v1/inspect/plans", "/api/v1/inspect/runs?page_size=5",
                         "/api/v1/inspect/alarms?page_size=5", "/api/v1/inspect/stats", "/api/v1/inspect/scheduler"]:
                st, p, _ = self.get(path)
                if not self.assert_envelope(st, p):
                    return False, {"path": path, "status": st}
                out[path] = st
            return True, out

        self.case("F3-N1", "巡检总览/计划/台账/告警/统计/调度器读取", True, "GET", "/api/v1/inspect/*", inspect_overview)

        def plans_has_health():
            nonlocal plan_id
            st, p, _ = self.get("/api/v1/inspect/plans")
            items = [(p or {}).get("data") or {}]
            # data may be dict with items or list
            data = (p or {}).get("data")
            rows = data.get("items") if isinstance(data, dict) else data
            names = [str(x.get("taskId")) for x in (rows or []) if isinstance(x, dict)]
            plan_id = next((n for n in names if n == "INS-HEALTH-DAILY"), names[0] if names else None)
            return self.assert_envelope(st, p) and len(names) >= 8, {"plans": len(names), "sample": names[:6]}

        self.case("F3-N2", "巡检计划清单（含健康日快照/SPC/设备等）", True, "GET", "/api/v1/inspect/plans", plans_has_health)

        created_rw: list[str] = []

        def rectify_flow():
            ts = str(int(time.time() * 1000))
            r = self.client.post("/api/v1/rectify", json={
                "source": "缺陷", "problem_desc": f"FLOW-TEST {ts} 膜厚波动",
                "resp_dept": "质量部", "resp_person": "流程测试员",
                "measure": "检查喷房参数并调整", "plan_finish": "2026-12-31",
                "operator": "flow_test",
            })
            p = r.json(); d = (p or {}).get("data") or {}
            rw = str(d.get("rw") or "")
            if r.status_code != 200 or not self._env_ok(p) or not rw:
                return False, {"status": r.status_code, "body": str(p)[:200]}
            created_rw.append(rw)
            self.cleanup["rectify"].append(rw)
            steps = []
            for method, path, kw in [
                ("GET", f"/api/v1/rectify/{rw}", {}),
                ("POST", f"/api/v1/rectify/{rw}/feedback", {"json": {"measure": "已完成喷房风速与黏度调整", "actual_finish": "2026-12-17", "operator": "flow_test"}}),
                ("POST", f"/api/v1/rectify/{rw}/verify", {"json": {"result": "通过", "metric": "MQ-03.cpk", "before": 1.2, "after": 1.45, "verify_result": "前后对比通过", "operator": "flow_test"}}),
                ("POST", f"/api/v1/rectify/{rw}/close", {"json": {"actual_finish": "2026-12-17", "verify_result": "通过", "feedback_kb": "是", "operator": "flow_test"}}),
            ]:
                rr = self.client.request(method, path, **kw)
                try:
                    pp = rr.json()
                except Exception:  # noqa: BLE001
                    pp = None
                steps.append({"step": f"{method} {path.split('/')[-1]}", "status": rr.status_code, "code": pp.get("code") if isinstance(pp, dict) else None})
                if rr.status_code != 200 or not isinstance(pp, dict) or pp.get("code") != 0:
                    return False, {"rw": rw, "failed_step": steps[-1], "steps": steps}
            # final state
            st, p2, _ = self.get(f"/api/v1/rectify/{rw}")
            d2 = (p2 or {}).get("data") or {}
            ok = self.assert_envelope(st, p2) and str(d2.get("status") or "") == "已闭环"
            return ok, {"rw": rw, "steps": steps, "final_status": d2.get("status"), "kb": d2.get("kb")}

        self.case("F3-N3", "整改工单闭环：新建→详情→反馈→验证→关闭", True, "POST", "/api/v1/rectify/...", rectify_flow)

        def rect_stats():
            st, p, _ = self.get("/api/v1/rectify/stats")
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and "closedRate" in d or (self.assert_envelope(st, p) and len(d) > 0), {"status": st, "keys": list(d.keys())[:10]}

        self.case("F3-N4", "整改闭环统计 /rectify/stats", True, "GET", "/api/v1/rectify/stats", rect_stats)

        def unknown_rw():
            st, p, _ = self.get("/api/v1/rectify/NOPE_NOT_EXIST")
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F3-E1", "未知整改工单返回 40401", False, "GET", "/api/v1/rectify/NOPE_NOT_EXIST", unknown_rw)

        def unknown_plan():
            st, p, _ = self.post("/api/v1/inspect/plans/NOPE/run")
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F3-E2", "未知巡检计划立即执行返回 404", False, "POST", "/api/v1/inspect/plans/NOPE/run", unknown_plan)

        # cleanup temp rectify rows
        if created_rw:
            try:
                conn = _db()
                with conn.cursor() as cur:
                    for rw in created_rw:
                        cur.execute("DELETE FROM jac_rectify_event WHERE rw_no=%s", (rw,))
                        cur.execute("DELETE FROM jac_rectify_ticket WHERE rw_no=%s", (rw,))
                        cur.execute("DELETE FROM jac_evidence WHERE kind='rectify' AND ref_id=%s", (rw,))
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    # ============================================================
    # Flow 4 supplier
    # ============================================================
    def flow_supplier(self) -> None:
        self.flow("F4", "供应商画像/评分/SPC/告警", "1.4.4 / 1.4.5 质量画像、风险预警与 SPC")
        code = None

        def profile():
            nonlocal code
            st, p, _ = self.get("/api/v1/supplier/profile")
            d = (p or {}).get("data") or {}
            snaps = d.get("snapshots") or {}
            items = []
            for v in snaps.values():
                if isinstance(v, list) and v:
                    items = v
                    break
            code = str(items[0].get("code") or items[0].get("supplierCode") or "") if items else None
            return self.assert_envelope(st, p) and bool(snaps), {"status": st, "dates": len(d.get("dates") or []), "sample_code": code}

        self.case("F4-N1", "供应商质量画像全量快照 /supplier/profile", True, "GET", "/api/v1/supplier/profile", profile)

        def lists():
            for path in ["/api/v1/supplier/list?page_size=5", "/api/v1/supplier/scorecards?page_size=5",
                         "/api/v1/supplier/t1/profiles", "/api/v1/supplier/t1/summary",
                         "/api/v1/supplier/risk/distribution", "/api/v1/supplier/alerts?page_size=5",
                         "/api/v1/supplier/spc/violations?page_size=5", "/api/v1/supplier/alert-rules",
                         "/api/v1/supplier/dimensions"]:
                st, p, _ = self.get(path)
                if not self.assert_envelope(st, p):
                    return False, {"path": path, "status": st}
            return True, {"checked": 9}

        self.case("F4-N2", "评分卡/T1/风险分布/告警/SPC 判异/规则/维度读取", True, "GET", "/api/v1/supplier/*", lists)

        def detail():
            c = code or "SUP-T1-001"
            st, p, _ = self.get(f"/api/v1/supplier/{c}")
            return self.assert_envelope(st, p), {"status": st, "code": c}

        self.case("F4-N3", "单供应商详情 /supplier/{code}", True, "GET", "/api/v1/supplier/{code}", detail)

        def t1_detail():
            st, p, _ = self.get("/api/v1/supplier/t1/profiles")
            data = (p or {}).get("data")
            rows = data.get("items") if isinstance(data, dict) else data
            c = rows[0].get("supplierCode") or rows[0].get("code") if rows else "SUP-T1-001"
            st2, p2, _ = self.get(f"/api/v1/supplier/t1/{c}")
            return self.assert_envelope(st2, p2), {"status": st2, "code": c}

        self.case("F4-N4", "T1 质量画像卡 /supplier/t1/{code}", True, "GET", "/api/v1/supplier/t1/{code}", t1_detail)

        def unknown():
            st, p, _ = self.get("/api/v1/supplier/NOPE_NOT_EXIST")
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F4-E1", "未知供应商返回 40401", False, "GET", "/api/v1/supplier/NOPE_NOT_EXIST", unknown)

        def bad_spc_params():
            st, p, _ = self.get("/api/v1/supplier/SUP-T1-001/spc/series")
            return st in (400, 422) and isinstance(p, dict) and p.get("code") != 0, {"status": st, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F4-E2", "SPC 曲线缺少必填参数被拒", False, "GET", "/api/v1/supplier/{code}/spc/series", bad_spc_params)

    # ============================================================
    # Flow 5 tightening
    # ============================================================
    def flow_tightening(self) -> None:
        self.flow("F5", "拧紧质量分析", "1.4.6 / 拧紧质量分析（ToolsNet 只读通道）")

        def filters():
            st, p, _ = self.get("/api/v1/tightening/filters")
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and bool(d), {"status": st, "keys": list(d.keys())[:8]}

        self.case("F5-N1", "拧紧筛选项 /tightening/filters", True, "GET", "/api/v1/tightening/filters", filters)

        def read_all():
            for path in ["/api/v1/tightening/series?hours=24&bucket=raw", "/api/v1/tightening/cpk?hours=24",
                         "/api/v1/tightening/spc?hours=24", "/api/v1/tightening/stats?hours=24&top=5",
                         "/api/v1/tightening/detail?page_size=5"]:
                st, p, _ = self.get(path)
                if not self.assert_envelope(st, p):
                    return False, {"path": path, "status": st}
            return True, {"checked": 5}

        self.case("F5-N2", "实时曲线/CPK/SPC/按枪汇总/结果明细读取", True, "GET", "/api/v1/tightening/*", read_all)

        def rootcause_501():
            st, p, _ = self.get("/api/v1/tightening/rootcause")
            return st == 501 and isinstance(p, dict) and p.get("code") == 50101, {"status": st, "code": p.get("code") if isinstance(p, dict) else None, "phase": "D 未交付（工具/数据物理不支持供应商穿透）"}

        self.case("F5-E1", "根因分析未交付明确返回 50101", False, "GET", "/api/v1/tightening/rootcause", rootcause_501)

        def unknown_serial():
            st, p, _ = self.get("/api/v1/tightening/spc", params={"serial": "NOPE"})
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st}

        self.case("F5-E2", "未知拧紧枪序列号返回 404", False, "GET", "/api/v1/tightening/spc?serial=NOPE", unknown_serial)

        def bad_metric():
            st, p, _ = self.get("/api/v1/tightening/spc", params={"metric": "bad"})
            return st == 400 and isinstance(p, dict) and p.get("code") != 0, {"status": st}

        self.case("F5-E3", "未知拧紧指标返回 400", False, "GET", "/api/v1/tightening/spc?metric=bad", bad_metric)

        def bad_range():
            st, p, _ = self.get("/api/v1/tightening/spc", params={"start": "2026-12-10 00:00:00", "end": "2026-12-01 00:00:00"})
            return st in (400, 404) and isinstance(p, dict) and p.get("code") != 0, {"status": st, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F5-E4", "时间窗倒挂被拒", False, "GET", "/api/v1/tightening/spc", bad_range)

    # ============================================================
    # Flow 6 TS anomaly
    # ============================================================
    def flow_ts(self) -> None:
        self.flow("F6", "时序异常检测与快照", "1.4.6 / 1.4.7 设备时序异常检测（TDengine + 快照）")
        entity = "d_ed01_pe201pp101"
        param = "temp_c"

        def sources():
            st, p, _ = self.get("/api/v1/ts/sources")
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and d.get("available") is True, {"status": st, "available": d.get("available")}

        self.case("F6-N1", "时序数据源清单 /ts/sources", True, "GET", "/api/v1/ts/sources", sources)

        def points():
            st, p, _ = self.get("/api/v1/ts/points", params={"source": "equip", "live": 0})
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and bool(d), {"status": st, "keys": list(d.keys())[:8]}

        self.case("F6-N2", "点位清单 /ts/points?source=equip&live=0", True, "GET", "/api/v1/ts/points", points)

        def anomalies():
            st, p, _ = self.get("/api/v1/ts/anomalies", params={"source": "equip", "entity": entity, "param": param, "days": 7})
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and "summary" in d, {"status": st, "source": d.get("source"), "verdict": (d.get("summary") or {}).get("verdict")}

        self.case("F6-N3", "设备时序异常检测 /ts/anomalies（7 天窗口）", True, "GET", "/api/v1/ts/anomalies", anomalies)

        def rules():
            st, p, _ = self.get("/api/v1/ts/anomaly-rules")
            return self.assert_envelope(st, p), {"status": st}

        self.case("F6-N4", "时序异常规则字典 /ts/anomaly-rules", True, "GET", "/api/v1/ts/anomaly-rules", rules)

        def unknown_entity():
            st, p, _ = self.get("/api/v1/ts/anomalies", params={"entity": "NOPE", "param": param, "days": 7})
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st}

        self.case("F6-E1", "未知设备子表返回 404", False, "GET", "/api/v1/ts/anomalies", unknown_entity)

        def unknown_param():
            st, p, _ = self.get("/api/v1/ts/anomalies", params={"entity": entity, "param": "bad", "days": 7})
            return st == 400 and isinstance(p, dict) and p.get("code") != 0, {"status": st}

        self.case("F6-E2", "未知测点列返回 400", False, "GET", "/api/v1/ts/anomalies", unknown_param)

        def missing_params():
            st, p, _ = self.get("/api/v1/ts/anomalies")
            return st in (400, 422) and isinstance(p, dict) and p.get("code") != 0, {"status": st}

        self.case("F6-E3", "缺少 entity/param 被参数校验拒绝", False, "GET", "/api/v1/ts/anomalies", missing_params)

    # ============================================================
    # Flow 7 attachment
    # ============================================================
    def flow_attachment(self) -> None:
        self.flow("F7", "附件上传/解析/下载", "1.5.4 问答附件（上传 → 解析 → 预览/下载 → 删除）")
        tid = f"flow-att-{uuid.uuid4().hex[:8]}"
        att_id = None
        payload = "FLOW TEST ATTACHMENT\n工位,膜厚\nOP01,40.5\n".encode("utf-8")

        def upload():
            nonlocal att_id
            r = self.client.post("/api/v1/attachments",
                                 files={"files": ("flow-test.txt", payload, "text/plain")},
                                 data={"thread_id": tid})
            p = r.json(); d = (p or {}).get("data") or {}
            items = d.get("items") or []
            if items:
                att_id = str(items[0].get("attachmentId") or "")
                self.cleanup["attachments"].append(att_id)
            return r.status_code == 200 and self._env_ok(p) and len(items) == 1, {"status": r.status_code, "accepted": d.get("accepted"), "id": att_id, "parse_format": (items[0] or {}).get("parseFormat") if items else None}

        self.case("F7-N1", "上传 txt 附件并解析", True, "POST", "/api/v1/attachments", upload)

        def list_get():
            st, p, _ = self.get("/api/v1/attachments", params={"thread_id": tid})
            items = ((p or {}).get("data") or {}).get("items") or []
            st2, p2, _ = self.get(f"/api/v1/attachments/{att_id}") if att_id else (404, None, "")
            ok = self.assert_envelope(st, p) and any(x.get("attachmentId") == att_id for x in items) and self.assert_envelope(st2, p2)
            return ok, {"list_count": len(items), "detail_status": st2}

        self.case("F7-N2", "附件列表与详情查询", True, "GET", "/api/v1/attachments", list_get)

        def content():
            r = self.client.get(f"/api/v1/attachments/{att_id}")
            # content endpoint is /{id}/content; above is detail. call correct path:
            r = self.client.get(f"/api/v1/attachments/{att_id}/content", params={"download": 0})
            return r.status_code == 200 and payload.strip()[:10] in r.content, {"status": r.status_code, "bytes": len(r.content)}

        self.case("F7-N3", "附件原文件内容下载/预览", True, "GET", "/api/v1/attachments/{id}/content", content)

        def delete_att():
            st, p, _ = self.delete(f"/api/v1/attachments/{att_id}") if att_id else (404, None, "")
            st2, p2, _ = self.get(f"/api/v1/attachments/{att_id}") if att_id else (404, None, "")
            return self.assert_envelope(st, p) and st2 == 404, {"delete_status": st, "after_status": st2}

        self.case("F7-N4", "删除附件后详情不可见", True, "DELETE", "/api/v1/attachments/{id}", delete_att)

        def bad_ext():
            r = self.client.post("/api/v1/attachments",
                                 files={"files": ("evil.exe", b"MZ", "application/octet-stream")},
                                 data={"thread_id": tid})
            p = r.json(); d = (p or {}).get("data") or {}
            rej = d.get("rejected") or []
            return r.status_code == 200 and self._env_ok(p) and d.get("accepted") == 0 and bool(rej) and "不支持" in str(rej[0].get("reason") or ""), {"status": r.status_code, "rejected": rej[:1]}

        self.case("F7-E1", "非法扩展名 .exe 被拒绝（部分成功语义）", False, "POST", "/api/v1/attachments", bad_ext)

        def no_file():
            r = self.client.post("/api/v1/attachments", data={"thread_id": tid})
            p = r.json()
            return r.status_code in (400, 422) and isinstance(p, dict), {"status": r.status_code, "code": p.get("code") if isinstance(p, dict) else None}

        self.case("F7-E2", "未携带文件被参数校验拒绝", False, "POST", "/api/v1/attachments", no_file)

        def not_found():
            st, p, _ = self.get("/api/v1/attachments/NOPE_NOT_EXIST")
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st}

        self.case("F7-E3", "未知附件 ID 返回 404", False, "GET", "/api/v1/attachments/NOPE_NOT_EXIST", not_found)

    # ============================================================
    # Flow 8 KB + evidence
    # ============================================================
    def flow_kb_evidence(self) -> None:
        self.flow("F8", "知识库与证据存证溯源", "1.4.2 / 1.4.3 / 1.4.3.2 知识库与区块链存证")
        ts = str(int(time.time() * 1000))
        content = (f"# 流程测试文档 {ts}\n\n## 一、膜厚检查\n" + "涂装膜厚要求 35-45μm，超差需复检。\n" * 15).encode("utf-8")
        doc_id = None

        def kb_upload():
            nonlocal doc_id
            r = self.client.post("/api/v1/kb/upload",
                                 files={"file": (f"flow-test-{ts}.md", content, "text/markdown")},
                                 data={"title": f"FLOWKB-{ts}", "category": "工艺规范", "version": "v1", "operator": "flow_test"})
            p = r.json(); d = (p or {}).get("data") or {}
            doc_id = str(d.get("docId") or "")
            if doc_id:
                self.cleanup["kb"].append(doc_id)
            return r.status_code == 200 and self._env_ok(p) and bool(doc_id), {"status": r.status_code, "docId": doc_id, "duplicated": d.get("duplicated")}

        self.case("F8-N1", "知识库 Markdown 上传 /kb/upload", True, "POST", "/api/v1/kb/upload", kb_upload)

        def kb_parse_chunk():
            st, p, _ = self.post(f"/api/v1/kb/documents/{doc_id}/parse?force=1")
            st2, p2, _ = self.post(f"/api/v1/kb/documents/{doc_id}/chunk?chunk_size=200&overlap=10")
            st3, p3, _ = self.get(f"/api/v1/kb/documents/{doc_id}/chunks")
            total = ((p3 or {}).get("data") or {}).get("total")
            return self.assert_envelope(st, p) and self.assert_envelope(st2, p2) and self.assert_envelope(st3, p3) and int(total or 0) > 0, {"parse": st, "chunk": st2, "chunks": total}

        self.case("F8-N2", "文档解析 + 分片 + 分片明细", True, "POST", "/api/v1/kb/documents/{id}/parse|chunk", kb_parse_chunk)

        def kb_search_preview():
            st, p, _ = self.get("/api/v1/kb/search", params={"q": "涂装膜厚"})
            st2, p2, _ = self.get(f"/api/v1/kb/documents/{doc_id}/preview", params={"fmt": "text"})
            st3, p3, _ = self.get(f"/api/v1/kb/documents/{doc_id}/download")
            hits = ((p or {}).get("data") or {}).get("total")
            return self.assert_envelope(st, p) and self.assert_envelope(st2, p2) and st3 == 200 and int(hits or 0) > 0, {"search_status": st, "hits": hits, "preview_status": st2, "download_status": st3}

        self.case("F8-N3", "知识检索 + 在线预览 + 原文件下载", True, "GET", "/api/v1/kb/search|preview|download", kb_search_preview)

        def kb_delete():
            st, p, _ = self.delete(f"/api/v1/kb/documents/{doc_id}")
            st2, p2, _ = self.get(f"/api/v1/kb/documents/{doc_id}")
            return self.assert_envelope(st, p) and st2 == 404, {"delete_status": st, "after_status": st2}

        self.case("F8-N4", "删除文档后不可访问", True, "DELETE", "/api/v1/kb/documents/{id}", kb_delete)

        def kb_bad_ocr():
            st, p, _ = self.post(f"/api/v1/kb/documents/NOPE/parse?ocr=1")
            return st in (400, 404) and isinstance(p, dict) and p.get("code") != 0, {"status": st}

        # use another temp doc? actually nonexistent doc + ocr=1 validation happens before doc lookup -> 400
        self.case("F8-E1", "OCR 未支持/非法参数被拒", False, "POST", "/api/v1/kb/documents/{id}/parse?ocr=1", kb_bad_ocr)

        def kb_unknown():
            st, p, _ = self.get("/api/v1/kb/documents/NOPE_NOT_EXIST")
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st}

        self.case("F8-E2", "未知知识文档返回 404", False, "GET", "/api/v1/kb/documents/NOPE_NOT_EXIST", kb_unknown)

        def evidence_read():
            st, p, _ = self.get("/api/v1/evidence/types")
            st2, p2, _ = self.get("/api/v1/evidence/list", params={"page_size": 5})
            st3, p3, _ = self.get("/api/v1/evidence/stats")
            d2 = (p2 or {}).get("data")
            items = d2 if isinstance(d2, list) else ((d2 or {}).get("items") or [])
            dt = (p or {}).get("data")
            types_total = dt.get("total") if isinstance(dt, dict) else len(dt or [])
            d3 = (p3 or {}).get("data") or {}
            stats_total = d3.get("total") if isinstance(d3, dict) else None
            ok = self.assert_envelope(st, p) and self.assert_envelope(st2, p2) and self.assert_envelope(st3, p3) and len(items) > 0
            return ok, {"types": types_total, "list": len(items), "stats_total": stats_total}

        self.case("F8-N5", "存证类型/台账/看板读取", True, "GET", "/api/v1/evidence/*", evidence_read)

        def evidence_submit_local():
            ref = f"FLOW-EV-{ts}"
            r = self.client.post("/api/v1/evidence/submit", params={"kind": "trace", "ref_id": ref, "summary": "流程测试存证", "chain": 0}, json={"probe": "flow-test"})
            p = r.json(); d = (p or {}).get("data") or {}
            if r.status_code == 200 and self._env_ok(p):
                self.cleanup["evidence"].append(ref)
            ok = r.status_code == 200 and self._env_ok(p) and isinstance(d.get("item"), dict) and d["item"].get("status") == "local_hash"
            return ok, {"status": r.status_code, "ref": ref, "item_status": (d.get("item") or {}).get("status"), "sha256": (d.get("item") or {}).get("sha256")}

        self.case("F8-N6", "存证本地登记（chain=0，不依赖外部链）", True, "POST", "/api/v1/evidence/submit", evidence_submit_local)

        def evidence_detail():
            st, p, _ = self.get("/api/v1/evidence/detail", params={"kind": "trace", "ref_id": f"FLOW-EV-{ts}"})
            d = (p or {}).get("data") or {}
            return self.assert_envelope(st, p) and bool(d.get("sha256")), {"status": st, "status_field": d.get("status")}

        self.case("F8-N7", "存证详情与哈希复算字段", True, "GET", "/api/v1/evidence/detail", evidence_detail)

        def evidence_unknown():
            st, p, _ = self.get("/api/v1/evidence/detail", params={"kind": "trace", "ref_id": "NOPE-NOT-EXIST"})
            return st == 404 and isinstance(p, dict) and p.get("code") == 40401, {"status": st}

        self.case("F8-E3", "未知存证记录返回 404", False, "GET", "/api/v1/evidence/detail", evidence_unknown)

        # cleanup KB doc + fmea audit rows (doc already deleted); evidence local row
        try:
            conn = _db()
            with conn.cursor() as cur:
                if doc_id:
                    cur.execute("DELETE FROM jac_kb_chunk WHERE doc_id=%s", (doc_id,))
                    cur.execute("DELETE FROM jac_kb_document WHERE doc_id=%s", (doc_id,))
                    cur.execute("DELETE FROM jac_fmea_audit WHERE entity_type='document' AND entity_id=%s", (doc_id,))
                for ref in self.cleanup["evidence"]:
                    cur.execute("DELETE FROM jac_evidence WHERE kind='trace' AND ref_id=%s", (ref,))
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    # ============================================================
    # Flow 9 auth
    # ============================================================
    def flow_auth(self) -> None:
        self.flow("F9", "认证登录/会话/角色", "基础安全 / 登录、验证码、令牌、退出与越权拦截")
        username = f"flowtest_{uuid.uuid4().hex[:8]}"
        password = "FlowTest@123"
        captcha_ids: list[str] = []

        def captcha_pair():
            r = self.anon.get("/api/v1/auth/captcha")
            p = r.json()
            d = (p or {}).get("data") or {}
            cid = str(d.get("captchaId") or "")
            conn = _db()
            with conn.cursor() as cur:
                cur.execute("SELECT code FROM jac_captcha WHERE id=%s", (cid,))
                row = cur.fetchone()
            conn.close()
            captcha_ids.append(cid)
            return r.status_code, p, cid, str((row or {}).get("code") or "")

        token = ""
        user_id = None

        def register_flow():
            nonlocal token, user_id
            st, p, cid, code = captcha_pair()
            r = self.anon.post("/api/v1/auth/register", json={
                "username": username, "password": password, "confirmPassword": password,
                "displayName": "流程测试账号", "captchaId": cid, "captchaCode": code,
            })
            pp = r.json(); d = (pp or {}).get("data") or {}
            token = str(d.get("token") or "")
            user = d.get("user") or {}
            user_id = user.get("id")
            ok = r.status_code == 200 and self._env_ok(pp) and bool(token) and str(user.get("username") or "") == username
            if ok:
                self.cleanup["users"].append(username)
            return ok, {"status": r.status_code, "username": username, "user_id": user_id, "token_chars": len(token)}

        self.case("F9-N1", "验证码 + 注册并自动登录", True, "POST", "/api/v1/auth/register", register_flow)

        authed = httpx.Client(base_url=self.base, timeout=30.0, headers={"Authorization": f"Bearer {token}", "User-Agent": UA})

        def me_flow():
            r = authed.get("/api/v1/auth/me")
            p = r.json(); d = (p or {}).get("data") or {}
            return r.status_code == 200 and self._env_ok(p) and (d.get("user") or {}).get("username") == username, {"status": r.status_code, "username": (d.get("user") or {}).get("username")}

        self.case("F9-N2", "已登录读取 /auth/me", True, "GET", "/api/v1/auth/me", me_flow)

        def logout_flow():
            r = authed.post("/api/v1/auth/logout")
            p = r.json()
            r2 = authed.get("/api/v1/auth/me")
            p2 = r2.json()
            return r.status_code == 200 and self._env_ok(p) and r2.status_code == 401 and isinstance(p2, dict) and p2.get("code") == 40101, {"logout_status": r.status_code, "after_me_status": r2.status_code}

        self.case("F9-N3", "退出登录后旧令牌失效（40101）", True, "POST", "/api/v1/auth/logout", logout_flow)

        def login_again():
            st, p, cid, code = captcha_pair()
            r = self.anon.post("/api/v1/auth/login", json={"username": username, "password": password, "captchaId": cid, "captchaCode": code})
            pp = r.json(); d = (pp or {}).get("data") or {}
            tok = str(d.get("token") or "")
            ok = r.status_code == 200 and self._env_ok(pp) and bool(tok)
            return ok, {"status": r.status_code, "token_chars": len(tok)}

        self.case("F9-N4", "重新登录签发新令牌", True, "POST", "/api/v1/auth/login", login_again)

        def wrong_password():
            st, p, cid, code = captcha_pair()
            r = self.anon.post("/api/v1/auth/login", json={"username": username, "password": "WrongPass@1", "captchaId": cid, "captchaCode": code})
            pp = r.json()
            return r.status_code == 401 and isinstance(pp, dict) and pp.get("code") == 40101, {"status": r.status_code, "code": pp.get("code") if isinstance(pp, dict) else None}

        self.case("F9-E1", "错误口令登录返回 40101", False, "POST", "/api/v1/auth/login", wrong_password)

        def wrong_captcha():
            st, p, cid, code = captcha_pair()
            wrong = "0000" if code != "0000" else "9999"
            r = self.anon.post("/api/v1/auth/login", json={"username": username, "password": password, "captchaId": cid, "captchaCode": wrong})
            pp = r.json()
            return r.status_code in (400, 401) and isinstance(pp, dict) and pp.get("code") != 0, {"status": r.status_code, "code": pp.get("code") if isinstance(pp, dict) else None}

        self.case("F9-E2", "错误验证码被拒", False, "POST", "/api/v1/auth/login", wrong_captcha)

        def no_token():
            r = self.anon.get("/api/v1/auth/me")
            p = r.json()
            return r.status_code == 401 and isinstance(p, dict) and p.get("code") == 40101, {"status": r.status_code}

        self.case("F9-E3", "未携带令牌访问 /auth/me 返回 40101", False, "GET", "/api/v1/auth/me", no_token)

        try:
            authed.close()
        except Exception:  # noqa: BLE001
            pass
        # cleanup temp user/sessions/captcha
        try:
            conn = _db()
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM jac_user WHERE username=%s", (username,))
                row = cur.fetchone()
                if row:
                    uid = int(row["id"])
                    cur.execute("DELETE FROM jac_user_session WHERE user_id=%s", (uid,))
                    cur.execute("DELETE FROM jac_user WHERE id=%s", (uid,))
                for cid in captcha_ids:
                    cur.execute("DELETE FROM jac_captcha WHERE id=%s", (cid,))
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    # ============================================================
    def finish(self) -> dict[str, Any]:
        total_cases = sum(len(f["cases"]) for f in self.flows)
        passed = sum(1 for f in self.flows for c in f["cases"] if c["ok"])
        normal_total = sum(1 for f in self.flows for c in f["cases"] if c["type"] == "正常")
        normal_pass = sum(1 for f in self.flows for c in f["cases"] if c["type"] == "正常" and c["ok"])
        abnormal_total = total_cases - normal_total
        abnormal_pass = sum(1 for f in self.flows for c in f["cases"] if c["type"] == "异常" and c["ok"])
        for f in self.flows:
            f["total"] = len(f["cases"])
            f["passed"] = sum(1 for c in f["cases"] if c["ok"])
            f["failed"] = f["total"] - f["passed"]
            f["ok"] = f["failed"] == 0
            f["normal_total"] = sum(1 for c in f["cases"] if c["type"] == "正常")
            f["normal_passed"] = sum(1 for c in f["cases"] if c["type"] == "正常" and c["ok"])
            f["abnormal_total"] = sum(1 for c in f["cases"] if c["type"] == "异常")
            f["abnormal_passed"] = sum(1 for c in f["cases"] if c["type"] == "异常" and c["ok"])
        # cleanup benchmark user session/user
        try:
            conn = _db()
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM jac_user WHERE username='jac_bench_user'")
                row = cur.fetchone()
                if row:
                    uid = int(row["id"])
                    cur.execute("DELETE FROM jac_user_session WHERE user_id=%s", (uid,))
                    cur.execute("DELETE FROM jac_user WHERE id=%s", (uid,))
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.client.close(); self.anon.close()
        except Exception:  # noqa: BLE001
            pass
        covered_flows = sum(1 for f in self.flows if f["ok"])
        return {
            "flows_total": len(self.flows),
            "flows_covered": covered_flows,
            "flow_coverage_pct": round(100.0 * covered_flows / len(self.flows), 1) if self.flows else 0.0,
            "cases_total": total_cases,
            "cases_passed": passed,
            "cases_failed": total_cases - passed,
            "case_pass_rate_pct": round(100.0 * passed / total_cases, 1) if total_cases else 0.0,
            "normal_total": normal_total,
            "normal_passed": normal_pass,
            "abnormal_total": abnormal_total,
            "abnormal_passed": abnormal_pass,
            "cleanup": self.cleanup,
        }


def main() -> int:
    ap = argparse.ArgumentParser(description="2.2 业务流程完整性测试")
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--out", default=str(ROOT / "docs" / "准入测试" / "证据" / "2.2_业务流程完整性_结果.json"))
    args = ap.parse_args()
    from tools._bench_auth import resolve_bench_token  # noqa: PLC0415

    token = resolve_bench_token(args.base)
    if not token:
        print("无法获取测试令牌", file=sys.stderr)
        return 2
    started = datetime.now().isoformat(timespec="seconds")
    runner = FlowRunner(args.base, token)
    print("业务流程完整性测试 | 9 条业务流程 × 正常/异常用例", flush=True)
    runner.flow_qa()
    runner.flow_health()
    runner.flow_inspect_rectify()
    runner.flow_supplier()
    runner.flow_tightening()
    runner.flow_ts()
    runner.flow_attachment()
    runner.flow_kb_evidence()
    runner.flow_auth()
    summary = runner.finish()
    report = {
        "started_at": started,
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "tool": "tools/business_flow_test.py",
        "base": args.base,
        "summary": summary,
        "flows": runner.flows,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入: {out}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["cases_failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

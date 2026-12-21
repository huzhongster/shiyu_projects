#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/smoke_api.py —— 全端点冒烟 + 负向用例 + 并发稳定性。

判定口径（与回归方案一致，逐字对齐）
------------------------------------
| 实测 | 释义 | 计入 |
|---|---|---|
| 200 且包络合法 | 端点已实现 | **PASS** |
| 501 且 ``code=50101`` | Phase B–D 待实现 | **PENDING(phase)**，不算失败 |
| 400 / 404 / 405 且包络合法 | 端点存活、拒绝了输入 | **WARN**（多为参数填充不完美） |
| 其它 5xx / 非 JSON / 包络缺字段 | 真故障 | **FAIL** |
| 拿不到必填 path 参数的真实值 | 宁可空着 | **BLOCKED** |

为什么 501 不算失败
-------------------
Phase A 交付的是**契约基座**：105 个路径模板、107 个端点全部存在且返回统一包络，
业务实现属于 Phase B–D。若把 501 记 FAIL，回归结果永远是红的，门禁就失去意义。
``--strict`` 会在 Phase D 完成后启用，那时 501 立即变 FAIL。

参数填充只准用库里的真实值
--------------------------
假值会让"端点活着"这个结论失去意义：``VIN="ABC"`` 走到 Phase B 之后必然 404，
而 404 到底该算"端点对"还是"数据错"根本分不清。所以这里每个 path 参数都从库里
取一条真实记录（``mes_vehicle`` / ``mes_spc_event`` / ``jac_dict`` …），取不到就 BLOCKED。

用法
----
    python tools/smoke_api.py                       # 全部 107 v1 + 8 旧端点
    python tools/smoke_api.py --only spc            # 只跑路径含 spc 的
    python tools/smoke_api.py --negative            # 只跑 12 条负向用例
    python tools/smoke_api.py --burst 5             # 追加 5 并发稳定性
    python tools/smoke_api.py --strict              # 501 也算 FAIL（Phase D 后启用）

退出码
------
    0  无 FAIL（BLOCKED / PENDING 不算失败）
    1  有 FAIL，或 --strict 下存在 PENDING / BLOCKED
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "skills" / "_shared"):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

PASS, PENDING, WARN, FAIL, BLOCKED = "PASS", "PENDING", "WARN", "FAIL", "BLOCKED"
V1 = "/api/v1"
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
SLOW_S, TIMEOUT_S = 8.0, 25.0

#: 不做包络校验的旧端点（返回裸 JSON / FileResponse）
_RAW_PATHS = {"/health", "/meta", "/skills", "/dict/{name}", "/download", "/chat", "/chat/stream", "/chat/health",
             "/api/v1/reports/{report_id}/download"}

#: 返回文件流而非 JSON 包络的端点（200 时不按 JSON 解析判失败）
_FILE_PATHS = {"/api/v1/reports/{report_id}/download"}

#: 路径模板 → 正则（``/dict/{name}`` 要能匹配 ``/dict/point``）
_RAW_RES = tuple(
    re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", p) + "$") for p in _RAW_PATHS
)
_FILE_RES = tuple(
    re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", p) + "$") for p in _FILE_PATHS
)

#: 运行时认证头（由 main 获取测试令牌后填充）
_AUTH_HEADERS: dict[str, str] = {}


def is_file_path(path: str) -> bool:
    return any(r.match(path) for r in _FILE_RES)


def is_raw_path(path: str) -> bool:
    """该路径是否属于**故意**不套 v1 包络的旧端点。

    ``/health`` / ``/meta`` / ``/skills`` / ``/dict/{name}`` / ``/chat*`` 是给
    探活脚本与老前端用的裸 JSON，套 ``{code,data,message,meta}`` 反而破坏调用方。
    以前 ``_RAW_PATHS`` 只有定义没有使用，导致这 5 条端点每次冒烟都记 FAIL ——
    真实故障被噪声淹没。
    """
    return any(r.match(path) for r in _RAW_RES)

#: SSE 流式端点：200 + `data:` 帧就是正确行为，不能按 JSON 包络判定
STREAM_PATHS = {"/api/v1/qa/stream", "/chat/stream"}

#: agent/大模型链路：冷启动 ~10s，整段回答 30~60s；25s 会把正常请求判成超时。
#: 流式端点要读完整个 SSE 才算结束，给得更宽。
SLOW_PATHS = {"/api/v1/qa/ask": 90.0, "/api/v1/qa/stream": 150.0}


# ============================================================
# 真实值填充器
# ============================================================
class Filler:
    """从活库取真实业务键；**绝不编造**，取不到就返回 None 让用例 BLOCKED。"""

    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}

    # -- 内部 --
    def _mysql(self, sql: str, params: tuple = ()) -> Any:
        try:
            import jac_db  # noqa: PLC0415

            return jac_db.scalar(sql, params)
        except Exception:  # noqa: BLE001
            return None

    def _archive(self, sql: str) -> Any:
        try:
            from dao.base import query_one  # noqa: PLC0415

            row = query_one(sql)
            return list(row.values())[0] if row else None
        except Exception:  # noqa: BLE001
            return None

    def _once(self, key: str, fn) -> Any:
        if key not in self._cache:
            try:
                self._cache[key] = fn()
            except Exception:  # noqa: BLE001
                self._cache[key] = None
        return self._cache[key]

    # -- 对外：按参数名 + 路径上下文解析 --
    def get(self, name: str, path: str) -> str | None:
        fn = getattr(self, f"_{name}", None)
        if fn is None:
            return None
        try:
            return fn(path)
        except Exception:  # noqa: BLE001
            return None

    # -- 具体参数 --
    def _vin(self, _p: str) -> str | None:
        v = self._once("vin", lambda: self._mysql("SELECT vin FROM mes_vehicle ORDER BY vin DESC LIMIT 1"))
        return str(v) if v else None

    def _lot(self, _p: str) -> str | None:
        # 没有 mes_batch 表；真实批次号落在 mes_trace_link.material_lot
        v = self._once(
            "lot",
            lambda: self._mysql(
                "SELECT material_lot FROM mes_trace_link WHERE material_lot LIKE %s "
                "ORDER BY material_lot LIMIT 1",
                ("LOT-%",),
            ),
        )
        return str(v) if v else None

    def _alarm_id(self, _p: str) -> str | None:
        v = self._once("alarm", lambda: self._mysql("SELECT spc_id FROM mes_spc_event ORDER BY spc_id LIMIT 1"))
        return str(v) if v else None

    def _spc_id(self, _p: str) -> str | None:
        return self._alarm_id(_p)

    def _rw_no(self, _p: str) -> str | None:
        v = self._once("rw", lambda: self._mysql("SELECT rw_no FROM mes_rectify_order ORDER BY rw_no LIMIT 1"))
        return str(v) if v else None

    def _inspect_no(self, _p: str) -> str | None:
        v = self._once("iqc", lambda: self._mysql("SELECT inspect_no FROM mes_iqc_inspection ORDER BY inspect_no LIMIT 1"))
        return str(v) if v else None

    def _fm_id(self, _p: str) -> str | None:
        v = self._once("fmea", lambda: self._mysql("SELECT fm_id FROM mes_fmea_failure_mode ORDER BY fm_id LIMIT 1"))
        return str(v) if v else None

    def _point(self, _p: str) -> str | None:
        def probe():
            import jac_dict  # noqa: PLC0415

            ids = jac_dict.point_ids()
            return ids[0] if ids else None

        return self._once("point", probe)

    def _code(self, path: str) -> str | None:
        if "/supplier/" in path:
            return self._once(
                "supplier",
                lambda: self._mysql("SELECT supplier_code FROM mes_supplier ORDER BY supplier_code LIMIT 1"),
            )
        if "/equipment/" in path:
            # equipment 健康体的主键就是 equipment_id（区域/系统/设备 uid），不是 device_code
            return self._once(
                "equipment",
                lambda: self._mysql(
                    "SELECT equipment_id FROM mes_equipment_health ORDER BY equipment_id LIMIT 1"
                ),
            )
        return None

    def _label(self, _p: str) -> str:
        return "Vehicle"

    def _node_id(self, _p: str) -> str | None:
        return self._vin(_p)

    def _doc_id(self, _p: str) -> str | None:
        v = self._once("doc", lambda: self._archive("SELECT doc_id FROM jac_kb_document ORDER BY id LIMIT 1"))
        return str(v) if v else None

    def _report_id(self, _p: str) -> str | None:
        # jac_report 没有 report_id 列，业务主键是 id
        v = self._once("report", lambda: self._archive("SELECT id FROM jac_report ORDER BY id LIMIT 1"))
        return str(v) if v else None

    def _alert_id(self, _p: str) -> str | None:
        v = self._once("alert", lambda: self._archive("SELECT alert_id FROM jac_supplier_alert ORDER BY id LIMIT 1"))
        return str(v) if v else None

    def _thread_id(self, _p: str) -> str:
        # 会话 ID 允许是不存在的值：负路径正确行为就是 404
        return "smoke-nonexistent-thread"

    def _name(self, _p: str) -> str:
        return "enum"


# ============================================================
# 请求与包络校验
# ============================================================
def http_call(
    base: str, method: str, path: str, query: dict[str, Any] | None, body: Any, timeout: float = TIMEOUT_S
) -> tuple[int, Any, str, float]:
    url = base.rstrip("/") + path
    if query:
        url += "?" + urllib.parse.urlencode(query, doseq=True)
    data = None
    headers = {"Accept": "application/json", **_AUTH_HEADERS}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        status = e.code
    except Exception as e:  # noqa: BLE001
        return 0, None, f"{type(e).__name__}: {e}", (time.time() - t0) * 1000
    elapsed = (time.time() - t0) * 1000
    try:
        payload = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        payload = None
    return status, payload, raw[:300], elapsed


def verify_envelope(payload: Any, status: int) -> list[str]:
    """成功/失败都必须有 ``data`` 键与 ``meta.trace_id/ts/timezone``。"""
    problems: list[str] = []
    if not isinstance(payload, dict):
        return ["响应不是 JSON 对象"]
    if "code" not in payload:
        problems.append("缺 code")
    if "data" not in payload:
        problems.append("缺 data 键")
    meta = payload.get("meta")
    if not isinstance(meta, dict):
        problems.append("缺 meta")
    else:
        if not meta.get("trace_id"):
            problems.append("meta.trace_id 空")
        ts = meta.get("ts")
        if not ts or not TS_RE.match(str(ts)):
            problems.append(f"meta.ts 格式异常：{ts!r}")
        if meta.get("timezone") != "Asia/Shanghai":
            problems.append(f"meta.timezone={meta.get('timezone')!r}")
    code = payload.get("code")
    if status == 200:
        if code != 0:
            problems.append(f"200 但 code={code}")
    else:
        if code == 0:
            problems.append("非 200 但 code=0")
        err = payload.get("error")
        if not isinstance(err, dict):
            problems.append("缺 error 对象")
        else:
            if not err.get("symbol"):
                problems.append("error.symbol 空")
            if err.get("code") is None:
                problems.append("error.code 空")
        if not str(payload.get("message") or "").strip():
            problems.append("message 空")
    return problems


def judge_stream(status: int, raw: str, elapsed: float) -> tuple[str, str]:
    """SSE 端点：200 + 至少一帧 ``data: {...}`` 且能解析出 ``type``。"""
    if status == 0:
        return FAIL, "请求失败（连接层）"
    if status >= 500:
        return FAIL, f"{status} 服务端错误"
    frames = [ln[len("data:") :].strip() for ln in raw.splitlines() if ln.startswith("data:")]
    objs = []
    for f in frames:
        try:
            objs.append(json.loads(f))
        except json.JSONDecodeError:
            continue
    typed = [o for o in objs if isinstance(o, dict) and o.get("type")]
    if status != 200:
        return WARN, f"{status}（端点存活，拒绝了本请求）"
    if not typed:
        return FAIL, f"SSE 无 data 帧（{len(frames)} 行 data）"
    kinds = sorted({str(o["type"]) for o in typed})
    return PASS, f"SSE {len(typed)} 帧 {kinds[:4]}（{elapsed:.0f}ms）"


def classify(status: int, payload: Any, elapsed: float, strict: bool, path: str = "") -> tuple[str, str]:
    if status == 0:
        return FAIL, f"请求失败：{payload}"
    if is_file_path(path):
        # 文件下载端点：成功时返回原始文件内容（非 JSON 包络）
        if status == 200:
            note = "OK（文件下载，不套包络）"
            if elapsed > SLOW_S * 1000:
                note += f"（慢 {elapsed:.0f}ms）"
            return PASS, note
        problems = verify_envelope(payload, status) if status in (400, 404, 405, 409, 422) else []
        if problems:
            return FAIL, "包络异常：" + "; ".join(problems[:3])
        if status in (400, 404, 405, 409, 422):
            code = payload.get("code") if isinstance(payload, dict) else "?"
            return WARN, f"{status}/{code}（端点存活，拒绝了本请求）"
        return FAIL, f"{status}（文件下载异常）"
    if is_raw_path(path):
        # 旧端点：只要 200 且是 JSON 就算 PASS，不查 v1 包络
        if status != 200:
            code = payload.get("code") if isinstance(payload, dict) else status
            return WARN, f"{status}/{code}（旧端点存活，拒绝了本请求）"
        if not isinstance(payload, (dict, list)):
            return FAIL, "旧端点返回非 JSON"
        note = "OK（旧端点，不套包络）"
        if elapsed > SLOW_S * 1000:
            note += f"（慢 {elapsed:.0f}ms）"
        return PASS, note
    problems = verify_envelope(payload, status) if status in (200, 400, 404, 405, 409, 422, 501) else []
    if problems:
        return FAIL, "包络异常：" + "; ".join(problems[:3])
    if status == 200:
        note = "OK"
        if elapsed > SLOW_S * 1000:
            note += f"（慢 {elapsed:.0f}ms）"
        return PASS, note
    if status == 501:
        phase = ""
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            phase = str(data.get("phase") or "")
        return (FAIL if strict else PENDING), f"待实现{(' phase=' + phase) if phase else ''}"
    if status in (400, 404, 405, 409, 422):
        code = payload.get("code") if isinstance(payload, dict) else "?"
        return WARN, f"{status}/{code}（端点存活，拒绝了本请求）"
    if status >= 500:
        return FAIL, f"{status}（服务端错误）"
    return WARN, f"未预期状态 {status}"


# ============================================================
# 用例构造
# ============================================================
def _resolve_ref(spec: dict[str, Any], node: Any, depth: int = 0) -> Any:
    if depth > 6 or not isinstance(node, dict):
        return node
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        cur: Any = spec
        for part in ref[2:].split("/"):
            cur = (cur or {}).get(part) if isinstance(cur, dict) else None
        return _resolve_ref(spec, cur, depth + 1)
    return node


def _guess_value(prop: str, schema: dict[str, Any]) -> Any:
    """按属性名 + 类型猜一个合法值（只用于 requestBody）。"""
    low = prop.lower()
    typ = schema.get("type")
    if typ is None and schema.get("anyOf"):
        for alt in schema["anyOf"]:
            if alt.get("type") not in (None, "null"):
                typ = alt.get("type")
                break
    if "cypher" in low:
        return "MATCH (n) RETURN count(n) AS n LIMIT 1"
    if any(k in low for k in ("question", "query", "prompt", "text", "content", "message")):
        return "面漆最近一次色差异常是什么原因？"
    if "path" in low or "file" in low:
        return "log"
    if typ == "integer":
        return int(schema.get("default") or 1)
    if typ == "number":
        return float(schema.get("default") or 1.0)
    if typ == "boolean":
        return False
    if typ == "array":
        return []
    if typ == "object":
        return {}
    return "smoke"


def build_query(spec: dict[str, Any], op: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    out: dict[str, Any] = {}
    notes: list[str] = []
    for raw in op.get("parameters") or []:
        p = _resolve_ref(spec, raw)
        if p.get("in") != "query":
            continue
        name, schema = p.get("name"), _resolve_ref(spec, p.get("schema") or {})
        if schema.get("default") is not None:
            out[name] = schema["default"]
        elif not p.get("required"):
            continue  # 可选且无默认 → 交给服务端默认值，最能代表真实调用
        else:
            out[name] = _guess_value(name, schema)
            notes.append(f"必填 query {name} 用猜值")
    return out, notes


def build_body(spec: dict[str, Any], op: dict[str, Any]) -> tuple[Any, list[str]]:
    rb = op.get("requestBody")
    if not rb:
        return None, []
    rb = _resolve_ref(spec, rb)
    content = rb.get("content") or {}
    media = content.get("application/json") or next(iter(content.values()), None)
    if not media:
        return None, ["requestBody 无可用 content"]
    if not content.get("application/json"):
        # multipart/form-data（文件上传）没法用 JSON 空壳冒充：
        # 发 `{}` 只会得到 400 校验错，而 400 会被误读成"端点有问题"。
        return None, ["__non_json_body__"]
    schema = _resolve_ref(spec, media.get("schema") or {})
    required = schema.get("required") or []
    props = schema.get("properties") or {}
    if not required:
        return {}, []
    body: dict[str, Any] = {}
    notes: list[str] = []
    for name in required:
        sub = _resolve_ref(spec, props.get(name) or {})
        body[name] = _guess_value(name, sub)
    if not body:
        notes.append("requestBody 必填字段无法构造")
    return body, notes


def fill_path(path: str, filler: Filler) -> tuple[str | None, list[str]]:
    missing: list[str] = []
    out = path

    def sub(m: re.Match[str]) -> str:
        name = m.group(1)
        val = filler.get(name, path)
        if val is None or str(val) == "":
            missing.append(name)
            return "\x00" + name  # 占位，稍后判 BLOCKED
        return urllib.parse.quote(str(val), safe="")

    out = re.sub(r"\{([^{}]+)\}", sub, path)
    return (None if missing else out), missing


def iter_operations(spec: dict[str, Any]) -> list[dict[str, Any]]:
    ops: list[dict[str, Any]] = []
    for path, item in (spec.get("paths") or {}).items():
        for m, op in item.items():
            if m not in ("get", "post", "put", "patch", "delete"):
                continue
            ops.append({"path": path, "method": m.upper(), "op": op})
    ops.sort(key=lambda x: (x["path"], x["method"]))
    return ops


def run_one(base: str, spec: dict[str, Any], entry: dict[str, Any], filler: Filler, strict: bool) -> dict[str, Any]:
    path, method, op = entry["path"], entry["method"], entry["op"]
    filled, missing = fill_path(path, filler)
    rec: dict[str, Any] = {
        "method": method,
        "path": path,
        "summary": (op.get("summary") or "")[:40],
    }
    if missing:
        rec.update(status=0, verdict=BLOCKED, note=f"缺真实值：{missing}", elapsed_ms=0)
        return rec

    query, qnotes = build_query(spec, op)
    body, bnotes = build_body(spec, op)
    notes = qnotes + bnotes
    if "__non_json_body__" in bnotes:
        rec.update(status=0, verdict=BLOCKED, note="非 JSON 请求体（文件上传），需真实文件", elapsed_ms=0)
        return rec

    status, payload, raw, elapsed = http_call(
        base, method, filled, query, body, timeout=SLOW_PATHS.get(filled, TIMEOUT_S)
    )
    if filled in STREAM_PATHS:
        verdict, note = judge_stream(status, raw, elapsed)
    else:
        verdict, note = classify(status, payload, elapsed, strict, filled)
    if notes:
        note += " | " + "; ".join(notes[:2])
    rec.update(
        status=status,
        verdict=verdict,
        note=note,
        elapsed_ms=round(elapsed, 1),
        code=(payload or {}).get("code") if isinstance(payload, dict) else None,
    )
    if verdict == FAIL and status and not isinstance(payload, dict):
        rec["raw"] = raw[:800]
    return rec


# ============================================================
# 负向用例
# ============================================================
def negative_cases(filler: Filler) -> list[dict[str, Any]]:
    """每条：期望状态 + 期望 code + 附带的文本/字段断言。``pending_ok`` 表示今天允许 501。"""
    vin = filler.get("vin", "") or "LJ1S800P26M000001"
    point = filler.get("point", "") or "MQ-03"
    return [
        {
            "name": "query 类型非法 → 400 且定位到参数",
            "method": "GET",
            "path": V1 + "/overview/kpi",
            "query": {"days": "abc"},
            "expect_status": [400],
            "expect_code": 40001,
            "expect_loc": "days",
            "pending_ok": False,
        },
        {
            "name": "时间窗倒挂 → 40002",
            "method": "GET",
            "path": V1 + "/spc/series",
            "query": {"point": point, "start": "2026-11-10", "end": "2026-11-01"},
            "expect_status": [400],
            "expect_code": 40002,
            "pending_ok": True,
        },
        {
            "name": "未知点位 → 40003",
            "method": "GET",
            "path": V1 + "/spc/cpk",
            "query": {"point": "NOT-A-POINT"},
            "expect_status": [400, 404],
            "expect_code": [40003, 40401],
            "pending_ok": True,
        },
        {
            "name": "Cypher 写子句 → 40005",
            "method": "POST",
            "path": V1 + "/graph/query",
            "body": {"cypher": "MERGE (n:Hack {id:1}) RETURN n"},
            "expect_status": [400],
            "expect_code": 40005,
            "pending_ok": True,
        },
        {
            "name": "路径穿越 → 40301",
            "method": "GET",
            "path": "/download",
            "query": {"path": "../../etc/passwd"},
            "expect_status": [403],
            "expect_code": 40301,
            "pending_ok": False,
        },
        {
            "name": "错误方法 → 405 不 500",
            "method": "POST",
            "path": "/health",
            "expect_status": [405],
            "nofail5xx": True,
            "pending_ok": False,
        },
        {
            "name": "字典名非法 → 404 且保留可用清单",
            "method": "GET",
            "path": "/dict/enum_dictionary",
            "expect_status": [404],
            "expect_contains": "未知字典",
            "pending_ok": False,
        },
        {
            "name": "未知 v1 路径 → 404 且通用文案",
            "method": "GET",
            "path": V1 + "/definitely-not-exist",
            "expect_status": [404],
            "expect_code": 40401,
            "expect_contains": "接口不存在",
            "pending_ok": False,
        },
        {
            "name": "缺 request body → 400 不 500",
            "method": "PUT",
            "path": V1 + f"/spc/limits/{point}/lock",
            "expect_status": [400, 422],
            "nofail5xx": True,
            "pending_ok": True,
        },
        {
            "name": "chat 缺必填字段 → 400 不 500",
            "method": "POST",
            "path": "/chat",
            "body": {},
            "expect_status": [400, 422],
            "nofail5xx": True,
            "pending_ok": False,
        },
        {
            "name": "VIN 不存在 → 404 不 500",
            "method": "GET",
            "path": V1 + "/trace/__NO_SUCH_VIN__",
            "expect_status": [200, 404],
            "nofail5xx": True,
            "pending_ok": True,
        },
        {
            "name": "limit 越界 → 400 不 500",
            "method": "GET",
            "path": V1 + "/trace/package",
            "query": {"limit": 999999},
            "expect_status": [200, 400],
            "nofail5xx": True,
            "pending_ok": True,
        },
    ]


def run_negative(base: str, filler: Filler) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for case in negative_cases(filler):
        status, payload, raw, elapsed = http_call(
            base, case["method"], case["path"], case.get("query"), case.get("body")
        )
        verdict, detail = _judge_negative(case, status, payload, raw)
        out.append(
            {
                "name": case["name"],
                "request": f"{case['method']} {case['path']}",
                "status": status,
                "verdict": verdict,
                "note": detail,
                "elapsed_ms": round(elapsed, 1),
            }
        )
    return out


def _judge_negative(case: dict[str, Any], status: int, payload: Any, raw: str) -> tuple[str, str]:
    if status == 0:
        return FAIL, f"请求失败：{payload}"
    if status == 501:
        return (PENDING, "待实现（501）") if case.get("pending_ok") else (FAIL, "不应 501")
    if status >= 500:
        return FAIL, f"{status} 服务端错误"

    if case.get("nofail5xx"):
        return WARN if status not in case.get("expect_status", []) else PASS, f"{status}"

    want = case.get("expect_status") or []
    if status not in want:
        return FAIL, f"状态 {status}，期望 {want}"

    body_text = raw if payload is None else json.dumps(payload, ensure_ascii=False)
    if not isinstance(payload, dict):
        # FileResponse 等非 JSON 响应（/download 命中白名单时）
        if case.get("expect_status") and status in case["expect_status"]:
            return PASS, f"{status}（非 JSON 响应）"
        return FAIL, "响应不是 JSON"

    problems: list[str] = []
    want_code = case.get("expect_code")
    if want_code is not None:
        codes = want_code if isinstance(want_code, list) else [want_code]
        got = payload.get("code")
        if got not in codes:
            problems.append(f"code={got}，期望 {codes}")
    if case.get("expect_contains"):
        if case["expect_contains"] not in body_text:
            problems.append(f"文案缺 {case['expect_contains']!r}")
    if case.get("expect_loc"):
        detail = (payload.get("error") or {}).get("detail")
        if case["expect_loc"] not in json.dumps(detail, ensure_ascii=False):
            problems.append(f"error.detail 未定位到 {case['expect_loc']}")

    if problems:
        return FAIL, "; ".join(problems)
    code = payload.get("code")
    return PASS, f"{status}/code={code}"


# ============================================================
# 并发稳定性
# ============================================================
def run_burst(base: str, n: int, paths: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for path in paths:
        with ThreadPoolExecutor(max_workers=n) as ex:
            results = list(ex.map(lambda _i: http_call(base, "GET", path, None, None), range(n)))
        statuses = {s for s, *_ in results}
        trace_ids = set()
        for _s, p, _r, _e in results:
            if isinstance(p, dict) and isinstance(p.get("meta"), dict):
                trace_ids.add(p["meta"].get("trace_id"))
        elapsed = [e for _s, _p, _r, e in results]
        ok = len(statuses) == 1 and next(iter(statuses)) < 500
        collision = len(trace_ids) < n
        out.append(
            {
                "path": path,
                "n": n,
                "statuses": sorted(statuses),
                "unique_trace_ids": len(trace_ids),
                "trace_collision": collision,
                "max_ms": round(max(elapsed), 1),
                "verdict": PASS if ok and not collision else FAIL,
                "note": "" if ok and not collision else f"状态集合={sorted(statuses)}，trace_id 去重={len(trace_ids)}/{n}",
            }
        )
    return out


# ============================================================
# 主流程
# ============================================================
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="全端点冒烟 + 负向 + 并发")
    ap.add_argument("--base", default="http://127.0.0.1:8012", help="服务地址")
    ap.add_argument("--json", default="", help="结果 JSON 输出路径")
    ap.add_argument("--only", default="", help="只跑路径包含该子串的端点")
    ap.add_argument("--negative", action="store_true", help="只跑负向用例")
    ap.add_argument("--no-skip-legacy", action="store_true", help="也跑 /health /chat 等旧端点")
    ap.add_argument("--burst", type=int, default=0, help="并发稳定性：每路径并发数")
    ap.add_argument("--strict", action="store_true", help="501 也算 FAIL（Phase D 后启用）")
    ap.add_argument("--token", default="", help="Bearer Token；默认读 JAC_TEST_TOKEN 或自动登录测试账号")
    ap.add_argument("--verbose", action="store_true", help="逐条打印")
    args = ap.parse_args(argv)

    base = args.base.rstrip("/")
    # 预热：LLM 冷启动会让首个请求超时，先打一枪 /health
    t0 = time.time()
    status, payload, raw, _ = http_call(base, "GET", "/health", None, None)
    if status != 200:
        print(f"[FAIL] 服务不可用：GET /health → {status} {raw[:200]}")
        return 1
    print(f"服务就绪（{(time.time() - t0) * 1000:.0f}ms，{base}）")

    status, spec, raw, _ = http_call(base, "GET", "/openapi.json", None, None)
    if status != 200 or not isinstance(spec, dict):
        print(f"[FAIL] 取不到 /openapi.json：{status} {raw[:200]}")
        return 1

    token = (args.token or os.environ.get("JAC_TEST_TOKEN", "")).strip()
    if not token:
        try:
            from tests.conftest import auth_token_for  # noqa: PLC0415
            token = auth_token_for(base)
        except Exception:  # noqa: BLE001
            token = ""
    if token:
        _AUTH_HEADERS["Authorization"] = f"Bearer {token}"
        print("认证：已携带 Bearer Token")
    else:
        print("认证：未获取到测试令牌（受保护端点可能返回 401）")

    filler = Filler()
    records: list[dict[str, Any]] = []
    negatives: list[dict[str, Any]] = []
    bursts: list[dict[str, Any]] = []

    if not args.negative:
        ops = [o for o in iter_operations(spec) if o["path"].startswith(V1)]
        extra = [] if args.no_skip_legacy else None
        if extra is None:
            legacy = [o for o in iter_operations(spec) if not o["path"].startswith(V1)]
            legacy = [o for o in legacy if o["path"] not in ("/chat", "/chat/stream")]
            ops = ops + legacy
        if args.only:
            ops = [o for o in ops if args.only in o["path"]]

        print(f"待测端点 {len(ops)} 个 …")
        for i, entry in enumerate(ops, 1):
            rec = run_one(base, spec, entry, filler, args.strict)
            records.append(rec)
            if args.verbose:
                print(f"  [{i:>3d}/{len(ops)}] {rec['verdict']:<8s} {rec['method']:<6s} {rec['path']}  {rec['note']}")

    if not args.only:
        negatives = run_negative(base, filler)

    if args.burst:
        bursts = run_burst(
            base,
            args.burst,
            [V1 + "/overview/kpi", V1 + "/spc/package", "/health"],
        )

    # ---- 汇总 ----
    def tally(items: list[dict[str, Any]]) -> dict[str, int]:
        out = {PASS: 0, PENDING: 0, WARN: 0, FAIL: 0, BLOCKED: 0}
        for it in items:
            out[it["verdict"]] = out.get(it["verdict"], 0) + 1
        return out

    api_counts = tally(records)
    neg_counts = tally(negatives)
    slow = sorted((r for r in records if r.get("elapsed_ms", 0) > SLOW_S * 1000), key=lambda r: -r["elapsed_ms"])[:5]

    print("\n=== 端点冒烟 ===")
    print("  " + "  ".join(f"{k}={v}" for k, v in api_counts.items()))
    if slow:
        print("  慢请求：" + "; ".join(f"{r['method']} {r['path']}={r['elapsed_ms']:.0f}ms" for r in slow))

    if negatives:
        print("\n=== 负向用例 ===")
        for n in negatives:
            print(f"  {n['verdict']:<8s} {n['name']}  →  {n['status']}  {n['note']}")
        print("  " + "  ".join(f"{k}={v}" for k, v in neg_counts.items()))

    if bursts:
        print("\n=== 并发稳定性 ===")
        for b in bursts:
            print(f"  {b['verdict']:<8s} {b['path']} ×{b['n']}  status={b['statuses']}  trace_id={b['unique_trace_ids']}/{b['n']}  max={b['max_ms']}ms")

    fails = [r for r in records + negatives + bursts if r["verdict"] == FAIL]
    blocks = [r for r in records if r["verdict"] == BLOCKED]
    if fails:
        print(f"\n[FAIL] {len(fails)} 条：")
        for f in fails[:20]:
            label = f.get("path") or f.get("name")
            print(f"  - {f.get('method', '')} {label} → {f['status']} {f['note']}")
    if blocks:
        # BLOCKED 与 PENDING 同性质：不是“实现错了”，而是“现在根本没东西可测”。
        # 归档库（jac_kb_document / jac_report / jac_supplier_alert）在 Phase D 之前
        # 是空表，所以这些端点**不存在**真实 ID；编造一个只会把 404 误判成结论。
        print(f"\n[BLOCKED] {len(blocks)} 条（库内尚无真实值，不算失败）：")
        for b in blocks[:20]:
            print(f"  - {b['method']} {b['path']} → {b['note']}")

    # BLOCKED 与 PENDING 同性质：不是“实现错了”，而是“现在根本没东西可测”。
    # 所以默认口径下 BLOCKED 不影响 ok；只有 --strict（Phase D 之后）才计入失败。
    ok = not fails and not (args.strict and blocks)

    payload = {
        "ok": ok,
        "base": base,
        "strict": args.strict,
        "api_counts": api_counts,
        "negative_counts": neg_counts,
        "records": records,
        "negatives": negatives,
        "bursts": bursts,
        "slow": slow,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    out = Path(args.json) if args.json else ROOT / "data" / "log" / "regression" / "api_smoke.json"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入 {out}")
    except Exception as e:  # noqa: BLE001
        print(f"\n[WARN] 写盘失败：{e}")

    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

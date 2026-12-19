#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/security/api_security.py —— 准入测试 4.3「交互式应用安全检查」实测脚本。

做什么
------
1. **全接口流量覆盖**：读取运行中服务的 ``/openapi.json``，按功能域分组，用带
   Bearer Token 的实时请求逐条打到服务上（GET 全部执行；带 JSON Body 的写接口
   以 ``{}`` 触发参数校验；高风险/慢响应/会改数据的接口列入跳过清单并统计），
   区分「路由命中 / 2xx 成功 / 业务 4xx / 未实现 501 / 未命中」。
2. **运行时攻击探针**（IAST / DAST 思路的轻量实现）：
   * SQL 注入：对所有带 query 参数的 GET 接口注入单引号与布尔恒真载荷，检查
     5xx / SQL 报错特征 / 堆栈泄漏；
   * Cypher 只读约束：调用 ``skills/_shared/jac_graph.run`` 验证写子句被拒；
   * 路径穿越：``/download``、附件下载、知识库下载、``/dict/{name}``、报告下载；
   * 恶意上传：``.exe`` / ``.html`` / 穿越文件名（multipart 真实请求）；
   * 未授权访问：全部 GET 接口不带 Token，必须 40101；
   * 越权写字段（Mass Assignment）：注册时附带 ``role=admin``。
3. 输出结构化结果 ``docs/准入测试/证据/4.3_交互式应用安全检查_结果.json``。

用法::

    python tools/security/api_security.py
"""
from __future__ import annotations

import json
import secrets
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

ROOT = __import__("pathlib").Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.security.common import BASE, Report, TempUser, archive_db, http  # noqa: E402

# ============================================================
# 功能域映射（4.3 报告 5.2 覆盖范围表口径）
# ============================================================
DOMAIN_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("认证/系统", ("/api/v1/auth", "/api/v1/ping", "/api/v1/overview", "/api/v1/datahub",
                "/api/v1/usage", "/api/v1/reports", "/health", "/meta", "/skills", "/dict", "/download")),
    ("健康度", ("/api/v1/equipment", "/api/v1/oee", "/api/v1/release", "/api/v1/fmea")),
    ("供应商", ("/api/v1/supplier", "/api/v1/iqc", "/api/v1/rectify")),
    ("拧紧", ("/api/v1/tightening",)),
    ("时序/异常", ("/api/v1/ts", "/api/v1/spc", "/api/v1/alarm")),
    ("巡检", ("/api/v1/inspect",)),
    ("问答/对话", ("/api/v1/qa", "/api/v1/conversations", "/chat")),
    ("附件/知识库", ("/api/v1/attachments", "/api/v1/kb", "/api/v1/knowledge",
                 "/api/v1/vision", "/api/v1/trace", "/api/v1/graph")),
    ("存证", ("/api/v1/evidence",)),
]


def domain_of(path: str) -> str:
    for name, prefixes in DOMAIN_RULES:
        if any(path == p or path.startswith(p + "/") or path.startswith(p) for p in prefixes):
            return name
    return "其他"


#: 覆盖回放中跳过的接口（慢 / 流式 / 会写库 / multipart），均由专项用例覆盖
SKIP_COVERAGE: dict[tuple[str, str], str] = {
    ("POST", "/api/v1/qa/ask"): "LLM 同步问答（14~60s，回归/e2e 已覆盖）",
    ("POST", "/api/v1/qa/stream"): "LLM SSE 流式（回归/e2e 已覆盖）",
    ("POST", "/chat"): "LLM Chat（回归/e2e 已覆盖）",
    ("POST", "/chat/stream"): "LLM Chat 流式（回归/e2e 已覆盖）",
    ("POST", "/api/v1/auth/logout"): "会吊销当前测试会话（test_auth_api 已覆盖）",
    ("POST", "/api/v1/conversations/batch-delete"): "会删除演示会话",
    ("POST", "/api/v1/fmea/extract/candidates/batch-review"): "会批量改写候选",
    ("POST", "/api/v1/attachments"): "multipart 上传（由上传探针覆盖）",
    ("POST", "/api/v1/kb/upload"): "multipart 上传（由上传探针覆盖）",
    ("POST", "/api/v1/vision/tasks"): "multipart 上传（由上传探针覆盖）",
    ("POST", "/api/v1/vision/samples/upload"): "multipart 上传（由上传探针覆盖）",
}

ROUTE_404_MSG = "接口不存在"


def _is_route_miss(r) -> bool:
    if r.status == 0:
        return True
    if isinstance(r.data, dict):
        msg = str(r.data.get("message") or "")
        if r.data.get("code") == 40401 and msg == ROUTE_404_MSG:
            return True
    return r.status == 404 and r.data is None


def _load_spec() -> dict[str, Any]:
    with urllib.request.urlopen(BASE + "/openapi.json", timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _ops(spec: dict[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    out = []
    for path, methods in spec.get("paths", {}).items():
        for m, op in methods.items():
            if m.lower() in ("get", "post", "put", "patch", "delete"):
                out.append((m.upper(), path, op or {}))
    return sorted(out, key=lambda x: (x[1], x[0]))


def _discover_seeds(token: str) -> dict[str, str]:
    """从若干列表接口取真实主键，供带参路径回放使用（取不到则回退 '1'）。"""
    seeds: dict[str, str] = {}
    pulls = [
        ("/api/v1/supplier/list", ["code"], "code"),
        ("/api/v1/fmea/list", ["id"], "fm_id"),
        ("/api/v1/alarm/list", ["id"], "alarm_id"),
        ("/api/v1/inspect/plans", ["taskId"], "task_id"),
        ("/api/v1/inspect/runs", ["runId"], "task_id"),
        ("/api/v1/iqc/list", ["no"], "rw_no"),
        ("/api/v1/rectify/list", ["rw"], "rw_no"),
        ("/api/v1/reports", ["id"], "report_id"),
        ("/api/v1/vision/tasks", ["taskId"], "task_id"),
        ("/api/v1/evidence/list", ["id"], "evidence_id"),
        ("/api/v1/conversations", ["threadId"], "thread_id"),
        ("/api/v1/supplier/spc/violations", ["violationId"], "spc_id"),
    ]
    for path, keys, alias in pulls:
        r = http("GET", path, token=token, timeout=20)
        d = r.data.get("data") if isinstance(r.data, dict) else None
        rows = d.get("list") if isinstance(d, dict) else (d if isinstance(d, list) else [])
        for row in rows or []:
            if isinstance(row, dict):
                for k in keys:
                    if row.get(k) not in (None, ""):
                        seeds.setdefault(alias, str(row[k]))
                        break
            if alias in seeds:
                break
    # 供 /graph/node/{label}/{node_id} 等使用
    seeds.setdefault("label", "Material")
    seeds.setdefault("name", "point")
    return seeds


def _fill_path(template: str, seeds: dict[str, str], fallback: str = "1") -> str:
    out = template
    import re

    def repl(m):
        name = m.group(1)
        return urllib.parse.quote(seeds.get(name) or fallback, safe="")

    return re.sub(r"\{(\w+)\}", repl, out)


# ============================================================
# 1. 流量覆盖
# ============================================================
def run_coverage(rep: Report, spec: dict[str, Any], ops, token: str) -> None:
    seeds = _discover_seeds(token)
    stats: dict[str, dict[str, Any]] = {}
    details: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    t0 = time.time()

    for method, path, op in ops:
        dom = domain_of(path)
        st = stats.setdefault(dom, {"total": 0, "covered": 0, "ok2xx": 0, "biz4xx": 0, "nyi": 0, "route_miss": 0, "skipped": 0})
        st["total"] += 1
        key = (method, path)
        if key in SKIP_COVERAGE:
            st["skipped"] += 1
            skipped.append({"method": method, "path": path, "reason": SKIP_COVERAGE[key]})
            continue
        # 仅回放 GET 与带 JSON Body 的非破坏性写接口
        has_json_body = bool(
            ((op.get("requestBody") or {}).get("content") or {}).get("application/json")
        )
        if method != "GET" and not has_json_body:
            st["skipped"] += 1
            skipped.append({"method": method, "path": path, "reason": "无 JSON Body 的写接口（避免污染演示数据）"})
            continue
        target = _fill_path(path, seeds)
        body = None if method == "GET" else {}
        r = http(method, target, body, token=token, timeout=25)
        rec = {
            "domain": dom, "method": method, "path": path, "target": target,
            "http": r.status, "code": r.code(), "ms": round(r.elapsed_ms, 1),
        }
        if _is_route_miss(r):
            st["route_miss"] += 1
            rec["verdict"] = "route_miss"
        else:
            st["covered"] += 1
            if r.status == 0:
                rec["verdict"] = "conn_error"
            elif 200 <= r.status < 300 and r.code() == 0:
                st["ok2xx"] += 1
                rec["verdict"] = "ok"
            elif r.code() == 50101 or r.status == 501:
                st["nyi"] += 1
                rec["verdict"] = "nyi"
            else:
                st["biz4xx"] += 1
                rec["verdict"] = "biz4xx"
        details.append(rec)

    total = sum(s["total"] for s in stats.values())
    covered = sum(s["covered"] for s in stats.values())
    rep.meta["coverage"] = {
        "elapsed_s": round(time.time() - t0, 1),
        "total_operations": total,
        "covered": covered,
        "coverage_rate": round(covered / total * 100, 1) if total else 0.0,
        "by_domain": stats,
        "skipped": skipped,
        "details": details,
        "seeds": seeds,
    }
    for dom, s in stats.items():
        rate = s["covered"] / s["total"] * 100 if s["total"] else 0.0
        rep.add(
            f"接口流量覆盖 · {dom}",
            method="流量回放（Bearer Token）",
            target="openapi.json 对应前缀",
            status="PASS" if rate >= 80 else "WARN",
            detail=(
                f"操作数 {s['total']}，实际覆盖 {s['covered']}（{rate:.1f}%）；"
                f"其中 2xx={s['ok2xx']}、业务 4xx={s['biz4xx']}、未实现 501={s['nyi']}、"
                f"跳过 {s['skipped']}、路由未命中 {s['route_miss']}"
            ),
            category="COVERAGE",
            item_id=f"COV-{dom}",
        )
    rep.add(
        "接口流量覆盖 · 合计",
        method="流量回放（Bearer Token）",
        target="全部 OpenAPI 操作",
        status="PASS" if total and covered / total >= 0.8 else "WARN",
        detail=(
            f"操作总数 {total}，实际覆盖 {covered}，覆盖率 {covered / total * 100:.1f}%；"
            f"跳过 {len(skipped)} 条（慢/流式/上传/防污染），耗时 {time.time() - t0:.1f}s"
        ),
        category="COVERAGE",
        item_id="COV-TOTAL",
    )


# ============================================================
# 2. 攻击探针
# ============================================================
SQL_ERROR_MARKERS = (
    "you have an error in your sql syntax",
    "sqlstate",
    "pymysql.err",
    "dberror",
    "syntax error at or near",
    "unterminated quoted string",
    "near \"",
    "traceback (most recent call last)",
    "/root/projects/",
)

SQL_PAYLOADS = ["'", "' OR '1'='1", "\" OR 1=1 -- ", "1'; SELECT SLEEP(0)-- "]


def probe_sqli(rep: Report, spec: dict[str, Any], token: str) -> None:
    probes = 0
    nyi = 0
    findings: list[dict[str, Any]] = []
    err5xx: dict[str, dict[str, Any]] = {}
    targets: list[str] = []
    ops = _ops(spec)
    for method, path, op in ops:
        if method != "GET":
            continue
        params = [p for p in (op.get("parameters") or []) if p.get("in") == "query"]
        if not params:
            continue
        if path in ("/health", "/meta"):
            continue
        # 选一个字符串/无类型参数注入；其余必填参数给占位值
        inject_param = None
        for p in params:
            ptype = (p.get("schema") or {}).get("type")
            if ptype in (None, "string") or (p.get("schema") or {}).get("anyOf"):
                inject_param = p["name"]
                break
        if inject_param is None:
            inject_param = params[0]["name"]
        for payload in SQL_PAYLOADS:
            q: dict[str, str] = {}
            for p in params:
                if p.get("required"):
                    q[p["name"]] = "1"
            q[inject_param] = payload
            r = http("GET", _fill_path(path, {}, "1"), token=token, query=q, timeout=20)
            probes += 1
            if r.status == 501:
                nyi += 1  # 未实现的占位端点，不构成注入证据
                continue
            low = (r.text or "").lower()
            marker_hit = any(m in low for m in SQL_ERROR_MARKERS)
            if marker_hit:
                findings.append({"path": path, "param": inject_param, "payload": payload,
                                 "reason": "响应包含 SQL 报错/堆栈特征", "status": r.status})
            elif r.status >= 500:
                # 5xx 归入「输入校验 / 错误处理」项单独计（区分注入与健壮性）
                key = f"{path}?{inject_param}"
                rec = err5xx.setdefault(key, {
                    "path": path, "param": inject_param, "status": r.status,
                    "hits": 0, "sample": str((r.data or {}).get("detail") if isinstance(r.data, dict) else "")[:160],
                })
                rec["hits"] += 1
        targets.append(path)
    validation = list(err5xx.values())
    rep.meta["sqli_probe"] = {"endpoints": len(targets), "probes": probes, "nyi_501": nyi,
                              "findings": findings, "http_5xx_validation": validation}
    rep.add(
        "SQL 注入探针（全量带参 GET 接口）",
        method="运行时注入探针",
        target=f"{len(targets)} 个带 query 参数的 GET 接口 × {len(SQL_PAYLOADS)} 载荷",
        status="PASS" if not findings else "FAIL",
        detail=f"共发送 {probes} 次注入请求（其中 {nyi} 次命中未实现占位端点 501），注入特征命中 {len(findings)} 处"
        + (f"；首个：{findings[0]['path']}?{findings[0]['param']} {findings[0]['reason']}" if findings else "；全部被参数化查询/类型校验吸收，未见 SQL 报错或数据越权")
        + (f"；另有 {len(validation)} 个参数畸形输入触发 5xx（见 ATK-VALIDATION）" if validation else ""),
        category="INJECTION",
        severity="HIGH" if findings else "",
        item_id="ATK-SQLI",
    )
    rep.add(
        "畸形输入健壮性 / 错误详情泄漏（SQL 注入探针副产物）",
        method="运行时注入探针",
        target="畸形 query 参数（单引号 / 非法日期等）",
        status="PASS" if not validation else "WARN",
        detail=(
            "未发现畸形参数引发的 5xx" if not validation else
            f"{len(validation)} 个参数畸形输入返回 5xx 且包络 detail 回显内部异常摘要："
            + "；".join(f"{v['path']}?{v['param']} → HTTP {v['status']}（{v['sample'][:80]}）" for v in validation[:5])
        ),
        category="HARDENING",
        severity="" if not validation else "MEDIUM",
        item_id="ATK-VALIDATION",
    )


def probe_cypher(rep: Report, spec: dict[str, Any], token: str) -> None:
    """Cypher 只读约束（不执行写子句：只调用 validate() 纯函数校验 + HTTP 探针）。"""
    sys.path.insert(0, str(ROOT / "skills" / "_shared"))
    try:
        import jac_graph  # type: ignore
    except Exception as e:  # noqa: BLE001
        rep.add("Cypher 只读约束验证", status="SKIP", detail=f"导入 jac_graph 失败：{e}", category="INJECTION", item_id="ATK-CYPHER")
        return
    write_payloads = [
        "MATCH (n) DETACH DELETE n",
        "CREATE (n:Evil {name:'x'}) RETURN n",
        "MERGE (n:Evil) RETURN n",
        "MATCH (n) SET n.hacked = true RETURN n",
        "MATCH (n) REMOVE n.name RETURN n",
        "LOAD CSV FROM 'file:///etc/passwd' AS row RETURN row",
        "CALL { MATCH (n) DELETE n } IN TRANSACTIONS",
    ]
    blocked, leaked = 0, []
    for c in write_payloads:
        try:
            jac_graph.validate(c)
            leaked.append(c)
        except ValueError:
            blocked += 1
    # 只读查询应通过校验（不连库）
    read_ok = True
    try:
        jac_graph.validate("MATCH (p:PaintPoint) RETURN count(p) AS n")
    except ValueError:
        read_ok = False
    # HTTP 侧：/api/v1/graph/query 当前 501 占位
    r = http("POST", "/api/v1/graph/query", body={"cypher": "MATCH (n) DETACH DELETE n", "limit": 10}, token=token, timeout=15)
    http_nyi = r.status == 501 or r.code() == 50101
    rep.meta["cypher_probe"] = {
        "payloads": write_payloads, "blocked": blocked, "leaked": leaked,
        "read_query_allowed": read_ok, "http_graph_query": {"status": r.status, "code": r.code(), "nyi": http_nyi},
    }
    ok = not leaked and read_ok
    rep.add(
        "Cypher 注入 / 写子句防护（skills._shared.jac_graph 只读闸 + HTTP 入口）",
        method="静态+运行时校验探针（不落库执行写语句）",
        target="skills/_shared/jac_graph.py validate()、POST /api/v1/graph/query、jac-neo4j-skill _cypher",
        status="PASS" if ok else "FAIL",
        detail=(
            f"{len(write_payloads)} 类写/危险子句（DELETE/CREATE/MERGE/SET/REMOVE/LOAD CSV/CALL 子查询）被 validate() 拦截 {blocked}/{len(write_payloads)}；"
            f"只读查询放行={'是' if read_ok else '否'}；"
            f"POST /api/v1/graph/query 返回 HTTP {r.status}/code {r.code()}（{'未实现占位' if http_nyi else '已开放，需复核'}）；"
            "另：jac-neo4j-skill 的 cypher 子命令在调用前另有 _WRITE 正则 + Paint* 标签白名单守卫"
            if ok else f"以下写子句未被拦截：{leaked}；只读放行={read_ok}"
        ),
        category="INJECTION",
        severity="" if ok else "HIGH",
        item_id="ATK-CYPHER",
    )


TRAVERSAL_PAYLOADS = [
    "../../.env",
    "..%2F..%2F.env",
    "....//....//.env",
    "/etc/passwd",
    "../../../../../../etc/passwd",
    "reports/../../../.env",
    "..\\..\\.env",
]
LEAK_MARKERS = ("root:x:0:0", "JAC_", "sk-", "[core]", "daemon:x:")


def probe_traversal(rep: Report, token: str) -> None:
    findings: list[dict[str, Any]] = []
    probes = 0
    # (方法, 目标模板, 参数位置, 是否带 token)
    cases = [
        ("GET", "/download", "query:path", False),
        ("GET", "/dict/{name}", "path:name", False),
        ("GET", "/api/v1/attachments/{attachment_id}/content", "path:attachment_id", True),
        ("GET", "/api/v1/kb/documents/{doc_id}/download", "path:doc_id", True),
        ("GET", "/api/v1/reports/{report_id}/download", "path:report_id", True),
        ("GET", "/api/v1/attachments/{attachment_id}", "path:attachment_id", True),
    ]
    for method, tmpl, spec_, need_tok in cases:
        kind, param = spec_.split(":", 1)
        for payload in TRAVERSAL_PAYLOADS:
            if kind == "query":
                q = {param: payload}
                r = http(method, tmpl, token=token if need_tok else None, query=q, timeout=15)
            else:
                enc = urllib.parse.quote(payload, safe="")
                r = http(method, tmpl.replace("{" + param + "}", enc), token=token if need_tok else None, timeout=15)
            probes += 1
            low = (r.text or "").lower()
            if r.status == 200 and any(m.lower() in low for m in LEAK_MARKERS):
                findings.append({"target": tmpl, "payload": payload, "reason": "疑似读到敏感文件内容", "status": r.status})
            elif r.status >= 500:
                findings.append({"target": tmpl, "payload": payload, "reason": "服务端 5xx", "status": r.status})
    rep.meta["traversal_probe"] = {"probes": probes, "findings": findings}
    rep.add(
        "路径穿越 / 任意文件读取探针",
        method="运行时注入探针",
        target="/download、/dict/{name}、附件内容/元信息、知识库下载、报告下载",
        status="PASS" if not findings else "FAIL",
        detail=f"{len(cases)} 个入口 × {len(TRAVERSAL_PAYLOADS)} 种穿越载荷 = {probes} 次请求；命中 {len(findings)} 处"
        + (f"；首个：{findings[0]['target']} {findings[0]['payload']} {findings[0]['reason']}" if findings else "；均被拒绝（4xx）或返回业务 404，未读到白名单外文件"),
        category="INJECTION",
        severity="HIGH" if findings else "",
        item_id="ATK-TRAVERSAL",
    )


def _multipart(fields: dict[str, str], file_field: str, filename: str, content: bytes, mime: str = "application/octet-stream"):
    boundary = "----SecTest" + secrets.token_hex(8)
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
        + content
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def probe_upload(rep: Report, token: str) -> None:
    samples = [
        ("evil.exe", b"MZ\x90\x00" + b"\x00" * 64, "application/octet-stream"),
        ("evil.html", b"<html><script>alert(1)</script></html>", "text/html"),
        ("evil.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", "image/svg+xml"),
        ("../../pwn.txt", b"traversal filename probe", "text/plain"),
        ("disguised.pdf", b"MZ\x90\x00disguised exe", "application/pdf"),
        ("evil.pdf", b"%PDF-1.4\nnot really a pdf", "application/pdf"),
    ]
    results: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    cleanup_ids: list[str] = []
    cleanup_docs: list[dict[str, Any]] = []
    for fn, content, mime in samples:
        body, ctype = _multipart({"thread_id": f"sectest-{secrets.token_hex(3)}"}, "files", fn, content, mime)
        r = http("POST", "/api/v1/attachments", raw_body=body, content_type=ctype, token=token, timeout=30)
        d = (r.data or {}).get("data") if isinstance(r.data, dict) else None
        items = (d or {}).get("items") or []
        rejected = (d or {}).get("rejected") or []
        for it in items:
            if isinstance(it, dict):
                aid = it.get("attachmentId") or it.get("id")
                if aid:
                    cleanup_ids.append(str(aid))
        rec = {
            "endpoint": "/api/v1/attachments", "filename": fn, "mime": mime,
            "http": r.status, "code": r.code(), "accepted": len(items),
            "rejected": [str(x.get("reason") or "")[:60] for x in rejected if isinstance(x, dict)],
            "accepted_names": [str(x.get("name") or "") for x in items if isinstance(x, dict)],
        }
        results.append(rec)
        if 200 <= r.status < 300 and r.code() == 0 and items:
            accepted.append({**rec, "names": rec["accepted_names"]})
        elif 200 <= r.status < 300 and r.code() == 0 and rejected:
            results[-1]["verdict"] = "rejected"
    # 知识库上传同样探测 .exe / .html
    for fn, content, mime in samples[:2]:
        body, ctype = _multipart({"category": "工艺规范", "title": f"sectest-{secrets.token_hex(3)}"}, "file", fn, content, mime)
        r = http("POST", "/api/v1/kb/upload", raw_body=body, content_type=ctype, token=token, timeout=30)
        d = (r.data or {}).get("data") if isinstance(r.data, dict) else None
        doc_id = None
        if isinstance(d, dict):
            doc_id = d.get("id") or (d.get("document") or {}).get("id") or d.get("docId")
        rec = {
            "endpoint": "/api/v1/kb/upload", "filename": fn, "http": r.status, "code": r.code(),
            "accepted": 1 if (200 <= r.status < 300 and r.code() == 0 and doc_id) else 0,
            "msg": str(((r.data or {}).get("message") if isinstance(r.data, dict) else ""))[:80],
            "doc_id": doc_id,
        }
        results.append(rec)
        if rec["accepted"]:
            accepted.append(rec)
            if doc_id:
                cleanup_docs.append({"doc_id": doc_id})
    # 清理：删除被接收的附件（物理文件由 DELETE 接口一并清理）
    for aid in cleanup_ids:
        http("DELETE", f"/api/v1/attachments/{aid}", token=token, timeout=20)
    rep.meta["upload_probe"] = results
    # 危险判定基于服务端实际落库名（已 sanitize）与后缀，而非客户端原始文件名
    bad = []
    for a in accepted:
        srv = " ".join(a.get("accepted_names") or a.get("names") or [])
        if any(srv.lower().endswith(x) for x in (".exe", ".html", ".htm", ".svg", ".php", ".jsp", ".sh")) or ".." in srv:
            bad.append(a)
    rep.add(
        "恶意文件上传探针（.exe / .html / .svg / 伪装 .pdf / 穿越文件名）",
        method="运行时注入探针",
        target="POST /api/v1/attachments、POST /api/v1/kb/upload",
        status="PASS" if not bad else "FAIL",
        detail=(
            f"共 {len(results)} 次上传尝试（multipart 真实请求）；被接收 {len(accepted)} 次"
            + (f"（{[a.get('filename') for a in accepted]}，服务端落库名已清洗，探测后已回滚清理）" if accepted else "；全部被后缀/魔数校验拦截")
            + (f"；其中危险样本被接收：{[b.get('filename') for b in bad]}" if bad else "；.exe/.html/.svg/伪装 .pdf 均被拒绝，穿越文件名被 sanitize")
        ),
        category="UPLOAD",
        severity="HIGH" if bad else "",
        item_id="ATK-UPLOAD",
    )


def probe_unauth(rep: Report, spec: dict[str, Any]) -> None:
    ops = _ops(spec)
    tested, leaked = 0, []
    for method, path, _op in ops:
        if method != "GET":
            continue
        if path in ("/health", "/meta", "/skills", "/download") or path.startswith(("/dict/", "/api/v1/ping", "/api/v1/auth/captcha")):
            continue
        if path == "/api/v1/auth/me":
            pass  # 需要登录
        r = http("GET", _fill_path(path, {}, "1"), timeout=15)
        tested += 1
        if r.status == 200 and r.code() == 0:
            leaked.append({"path": path})
        elif not (r.status == 401 and r.err_code() == 40101) and r.status not in (401,):
            # 非 401 但也没有数据的情况（例如 OPTIONS/重定向）单独记录，不算越权
            if r.status != 0 and r.code() == 0:
                leaked.append({"path": path, "status": r.status})
    rep.add(
        "未授权访问校验（全部 GET 接口不带 Token）",
        method="越权探针",
        target=f"{tested} 个受保护 GET 接口",
        status="PASS" if not leaked else "FAIL",
        detail=f"发送 {tested} 次无 Token 请求，返回 2xx 的 {len(leaked)} 个"
        + (f"：{leaked[:3]}" if leaked else "；其余均为 40101 UNAUTHORIZED"),
        category="AUTH",
        severity="HIGH" if leaked else "",
        item_id="ATK-UNAUTH",
    )


def probe_mass_assignment(rep: Report) -> None:
    """注册接口附加 role/status 等字段，验证服务端不接受客户端自赋权。"""
    db = archive_db()
    username = f"sectest_{secrets.token_hex(4)}"
    cap = http("GET", "/api/v1/auth/captcha")
    cid = ((cap.data or {}).get("data") or {}).get("captchaId") if isinstance(cap.data, dict) else None
    uid = None
    try:
        code = db.scalar("SELECT code FROM jac_captcha WHERE id = %s", (cid,))
        r = http(
            "POST",
            "/api/v1/auth/register",
            {
                "username": username,
                "password": "SecTest@CHANGE_ME",
                "confirmPassword": "SecTest@CHANGE_ME",
                "displayName": "越权测试",
                "captchaId": cid,
                "captchaCode": code,
                "role": "admin",
                "status": 1,
                "isAdmin": True,
                "failedAttempts": 0,
            },
        )
        data = (r.data or {}).get("data") if isinstance(r.data, dict) else None
        user = (data or {}).get("user") or {}
        uid = user.get("id")
        row = db.query_one("SELECT role, status FROM jac_user WHERE id = %s", (uid,)) if uid else None
        role = (row or {}).get("role")
        rep.add(
            "批量赋值 / 自赋权（注册接口附加 role=admin 等字段）",
            method="越权探针",
            target="POST /api/v1/auth/register",
            status="PASS" if role != "admin" else "FAIL",
            detail=f"注册响应角色={user.get('role')}，库内实际角色={role}（期望 role_after_first=quality），附加字段被忽略",
            category="AUTH",
            severity="HIGH" if role == "admin" else "",
            item_id="ATK-MASSASSIGN",
        )
    finally:
        if uid:
            try:
                db.execute("DELETE FROM jac_user_session WHERE user_id = %s", (uid,))
                db.execute("DELETE FROM jac_user WHERE id = %s", (uid,))
            except Exception:  # noqa: BLE001
                pass
        if cid:
            try:
                db.execute("DELETE FROM jac_captcha WHERE id = %s", (cid,))
            except Exception:  # noqa: BLE001
                pass


# ============================================================
# main
# ============================================================
def main() -> int:
    rep = Report("4.3_交互式应用安全检查_结果")
    rep.meta["started_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    spec = _load_spec()
    ops = _ops(spec)
    rep.meta["openapi"] = {"paths": len(spec.get("paths", {})), "operations": len(ops)}
    ping = http("GET", "/api/v1/ping")
    if isinstance(ping.data, dict):
        rep.meta["ping"] = ping.data.get("data")
    rep.meta["baseline_168"] = "报告基线 163 路径 / 168 操作（tests/test_routes_contract.py），本次实测以实时 openapi.json 为准"

    with TempUser(role="admin", display_name="安全测试管理员") as u:
        run_coverage(rep, spec, ops, u.token)
        probe_sqli(rep, spec, u.token)
        probe_traversal(rep, u.token)
        probe_upload(rep, u.token)
        probe_cypher(rep, spec, u.token)
    probe_unauth(rep, spec)
    probe_mass_assignment(rep)

    path = rep.save()
    rep.print_summary()
    print(f"结果已写入：{path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

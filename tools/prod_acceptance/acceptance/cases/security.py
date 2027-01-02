# -*- coding: utf-8 -*-
"""SEC-001/002/003：非破坏性输入、传输响应头与数据泄露检查。"""
from __future__ import annotations

from typing import Any

from ..context import CaseContext
from ..errors import Blocked
from ..models import CaseSpec, Outcome
from .common import envelope_ok, has_secret_fields

_LEAK_MARKERS = ("sqlstate", "psycopg2", "traceback (most recent call last)", "syntax error at or near")
_PASSWD_MARKERS = ("root:x:0:0", "root:*:0:0", "/bin/bash")


def run(ctx: CaseContext) -> Outcome:
    _, token = ctx.any_token()
    payloads = [
        "' OR '1'='1' -- ",
        "<script>alert('acceptance')</script>",
        "%_'\"",
    ]
    statuses: list[dict] = []
    for idx, payload in enumerate(payloads):
        resp = ctx.http.request(
            "GET", "/api/v1/alarm/list",
            query={"keyword": payload, "page": 1, "page_size": 5},
            token=token,
        )
        low = resp.text.lower()
        leaked = [m for m in _LEAK_MARKERS if m in low]
        envelope_valid = (
            resp.status == 200 and resp.code == 0
        ) or (
            400 <= resp.status < 500 and isinstance(resp.code, int) and resp.code >= 40000
        )
        ctx.check(
            f"特殊字符查询[{idx + 1}] 不返回 500",
            resp.status != 500 and resp.code != 50001 and not leaked,
            expected="无 500、无 SQL/堆栈细节",
            actual=f"HTTP {resp.status}，code={resp.code}，泄漏标记={leaked}",
            severity=2,
            category="security",
        )
        ctx.check(
            f"特殊字符查询[{idx + 1}] 错误形态可控",
            envelope_valid,
            expected="成功包络或 4xx 业务错误",
            actual=f"HTTP {resp.status}，code={resp.code}",
            severity=3,
            category="security",
        )
        statuses.append({"status": resp.status, "code": resp.code, "leak": bool(leaked)})

    traversal = ctx.http.request(
        "GET", "/download", query={"path": "../../../../etc/passwd"}, token=token
    )
    body = traversal.text
    leaked_file = any(m in body for m in _PASSWD_MARKERS)
    ctx.check(
        "下载接口拒绝路径穿越",
        not leaked_file and traversal.status != 500,
        expected="不返回系统文件内容，无 500",
        actual=f"HTTP {traversal.status}，系统文件特征={'发现' if leaked_file else '未发现'}",
        severity=1,
        category="security",
    )
    ctx.outcome.evidence["injection"] = statuses
    ctx.outcome.evidence["traversal"] = {
        "status": traversal.status, "systemFileLeaked": leaked_file,
    }
    return ctx.outcome


SEC_CASE = CaseSpec(
    id="SEC-001",
    name="查询输入处理与路径穿越防护",
    module="接口安全",
    l1="输入安全",
    l2="注入与文件下载",
    point="特殊字符不触发 500/SQL 泄露，下载不允许目录穿越",
    test_content="使用无副作用的 SQL/脚本字符查询报警，并尝试读取白名单外文件",
    section="4.3、6.3",
    profiles=("readonly",),
    endpoints=("/api/v1/alarm/list", "/download"),
    read_only=True,
    max_requests=10,
    category="security",
    t04_section="6.3",
    c02_item="4.3",
    standard_requirement="输入参数必须经过校验，不得触发 SQL/脚本执行、堆栈泄漏或路径穿越",
    priority="高",
    run=run,
)


def run_transport(ctx: CaseContext) -> Outcome:
    """SEC-002：HTTPS、安全响应头、认证缓存控制与错误信息不泄漏。"""
    _, token = ctx.any_token()
    health = ctx.http.request("GET", "/health")
    ctx.check(
        "健康检查可访问",
        health.status == 200,
        expected="HTTP 200",
        actual=f"HTTP {health.status}",
        severity=2,
        category="security",
        standard="服务健康检查可用且不暴露敏感信息",
    )
    is_https = ctx.config.target.base_url.lower().startswith("https://")
    ctx.check(
        "HTTPS 传输要求",
        is_https or ctx.config.target.kind != "production",
        expected="生产目标使用 HTTPS；预生产允许显式受控例外",
        actual="HTTPS" if is_https else "HTTP（预生产配置显式允许）",
        severity=1,
        category="security",
        standard="敏感凭据与业务数据须通过加密通道传输",
    )
    hsts = str(health.headers.get("strict-transport-security") or "")
    ctx.check(
        "HSTS 响应头",
        (not is_https) or "max-age=" in hsts.lower(),
        expected="HTTPS 目标返回 Strict-Transport-Security（含 max-age）" if is_https else "非 HTTPS 预生产跳过",
        actual=hsts or "未提供",
        severity=2,
        category="security",
        standard="HTTPS 站点启用 HSTS",
    )

    me = ctx.http.request("GET", "/api/v1/auth/me", token=token)
    ctype_opts = str(me.headers.get("x-content-type-options") or "").lower()
    referrer = str(me.headers.get("referrer-policy") or "").lower()
    cache = str(me.headers.get("cache-control") or "").lower()
    ctx.check(
        "认证接口安全响应头",
        ctype_opts == "nosniff" and referrer in ("same-origin", "no-referrer", "strict-origin", "strict-origin-when-cross-origin"),
        expected="X-Content-Type-Options=nosniff 且 Referrer-Policy 为同源/不泄漏策略",
        actual=f"X-Content-Type-Options={ctype_opts or '缺失'}，Referrer-Policy={referrer or '缺失'}",
        severity=3,
        category="security",
        standard="响应头缓解 MIME 嗅探与 Referer 泄漏风险",
    )
    ctx.check(
        "认证响应禁止缓存",
        "no-store" in cache,
        expected="Cache-Control 含 no-store",
        actual=cache or "缺失",
        severity=3,
        category="security",
        standard="认证与敏感响应不得被浏览器或代理缓存",
    )

    anon = ctx.http.request("GET", "/api/v1/auth/me")
    low = anon.text.lower()
    leaked = [m for m in _LEAK_MARKERS if m in low]
    ctx.check(
        "匿名访问统一 401 且不泄漏堆栈",
        anon.status == 401 and isinstance(anon.envelope, dict) and not leaked,
        expected="HTTP 401 + 统一错误包络，无 SQL/堆栈细节",
        actual=f"HTTP {anon.status}，泄漏标记={leaked}",
        severity=2,
        category="security",
        standard="错误响应不得暴露数据库、框架或堆栈细节",
    )
    ctx.outcome.evidence["transport"] = {
        "https": is_https,
        "healthStatus": health.status,
        "authHeaders": {
            "x-content-type-options": ctype_opts,
            "referrer-policy": referrer,
            "cache-control": cache,
            "hsts": bool(hsts),
        },
        "anonymousStatus": anon.status,
        "leakMarkers": leaked,
    }
    return ctx.outcome


def run_data_leak(ctx: CaseContext) -> Outcome:
    """SEC-003：只读接口响应不得包含凭据字段、SQL/堆栈细节或令牌原值。"""
    _, token = ctx.any_token()
    probes = (
        "/api/v1/auth/me",
        "/api/v1/alarm/list",
        "/api/v1/iqc/stats",
    )
    configured = ctx.config.section("cases").get("leak_probe_endpoints")
    if isinstance(configured, list) and configured:
        paths = tuple(str(x) for x in configured if str(x) in probes)[:3]
    else:
        paths = probes
    if not paths:
        raise Blocked("cases.leak_probe_endpoints 未包含受支持的只读端点")
    results: list[dict[str, Any]] = []
    for path in paths:
        query = {"page": 1, "page_size": 5} if path == "/api/v1/alarm/list" else None
        resp = ctx.http.request("GET", path, query=query, token=token)
        if not envelope_ok(ctx, resp, f"数据脱敏检查 {path}", severity=2):
            results.append({"path": path, "status": resp.status, "envelopeOk": False})
            continue
        secret_fields = has_secret_fields(resp.json_body)
        low = resp.text.lower()
        leak_markers = [m for m in _LEAK_MARKERS if m in low]
        token_leaked = bool(token and token in resp.text)
        ctx.check(
            f"{path} 不返回敏感字段",
            not secret_fields,
            expected="响应 JSON 不包含 password/token/session/secret 等字段",
            actual=f"发现字段：{secret_fields}" if secret_fields else "未发现",
            severity=1,
            category="security",
            standard="接口响应不得泄漏密码、令牌、会话、密钥或其他凭据",
        )
        ctx.check(
            f"{path} 不泄漏 SQL/堆栈/令牌原值",
            not leak_markers and not token_leaked,
            expected="无 SQL/堆栈标记，且不回显请求令牌",
            actual=f"leakMarkers={leak_markers}，tokenLeaked={token_leaked}",
            severity=2,
            category="security",
            standard="错误与业务响应不得暴露内部实现或凭据",
        )
        results.append({
            "path": path, "status": resp.status, "envelopeOk": True,
            "secretFieldCount": len(secret_fields), "secretFieldNames": secret_fields[:10],
            "leakMarkers": leak_markers, "tokenLeaked": token_leaked,
        })
    ctx.outcome.evidence["probes"] = results
    return ctx.outcome


def run_resource_policy(ctx: CaseContext) -> Outcome:
    """RES-001：只读核对会话策略、全局/账号资源配额边界，不触发限流。"""
    _, token = ctx.any_token()
    me = ctx.http.request("GET", "/api/v1/auth/me", token=token)
    if not envelope_ok(ctx, me, "会话策略接口", severity=2):
        return ctx.outcome
    policy = ctx.data_dict(me).get("sessionPolicy")
    if not isinstance(policy, dict):
        ctx.check(
            "会话策略字段", False,
            expected="/auth/me 返回 sessionPolicy 对象",
            actual="缺失", severity=2, category="security",
            standard="服务端下发闲置/绝对超时与会话并发策略",
        )
    else:
        idle = policy.get("idleTtlSeconds")
        absolute = policy.get("absoluteTtlSeconds")
        warning = policy.get("warningSeconds")
        window = policy.get("activityWindowSeconds")
        max_sessions = policy.get("maxSessionsPerAccount")
        valid = (
            isinstance(idle, (int, float)) and idle >= 60
            and isinstance(absolute, (int, float)) and absolute >= idle
            and isinstance(warning, (int, float)) and 0 <= warning < idle
            and isinstance(window, (int, float)) and 1 <= window <= 600
            and isinstance(max_sessions, int) and 1 <= max_sessions <= 10
        )
        ctx.check(
            "会话策略边界合法",
            valid,
            expected="idle≥60，absolute≥idle，warning<idle，activityWindow 1–600，maxSessions 1–10",
            actual=f"idle={idle}，absolute={absolute}，warning={warning}，window={window}，maxSessions={max_sessions}",
            severity=2,
            category="security",
            standard="会话闲置/绝对超时和单账号并发限制可配置且处于安全边界",
        )

    admin_token = ctx.token("admin")
    status_resp = ctx.http.request("GET", "/api/v1/admin/resource-status", token=admin_token)
    if status_resp.status == 403:
        raise Blocked("admin Token 无资源状态查看权限（需 account:manage）")
    if not envelope_ok(ctx, status_resp, "资源运行状态接口", severity=2):
        return ctx.outcome
    status = ctx.data_dict(status_resp)
    max_global = status.get("globalMaxInflightRequests")
    max_sessions_total = status.get("maxTotalSessions")
    active_sessions = status.get("activeSessions")
    inflight = status.get("inflightRequests")
    ctx.check(
        "全局并发与容量上限",
        all(isinstance(v, int) and v >= 1 for v in (max_global, max_sessions_total))
        and isinstance(active_sessions, int) and isinstance(inflight, int)
        and active_sessions <= max_sessions_total and inflight <= max_global,
        expected="上限为正整数，且当前活跃会话/在途请求不超过上限",
        actual=f"活跃会话={active_sessions}/{max_sessions_total}，在途={inflight}/{max_global}",
        severity=2,
        category="security",
        standard="应用系统应能限制最大并发会话和并发连接数",
    )

    quotas_resp = ctx.http.request("GET", "/api/v1/admin/resource-quotas", token=admin_token)
    if quotas_resp.status == 403:
        raise Blocked("admin Token 无资源配额查看权限（需 account:manage）")
    if not envelope_ok(ctx, quotas_resp, "资源配额接口", severity=2):
        return ctx.outcome
    qdata = ctx.data_dict(quotas_resp)
    defaults = qdata.get("defaults") if isinstance(qdata.get("defaults"), dict) else {}
    items = qdata.get("items") if isinstance(qdata.get("items"), list) else []
    bad_quotas: list[str] = []
    for label, quota in [("defaults", defaults)] + [
        (str(it.get("userUid") or "item"), it.get("quota") if isinstance(it, dict) else {})
        for it in items if isinstance(it, dict)
    ]:
        if not isinstance(quota, dict):
            bad_quotas.append(label)
            continue
        pairs = (
            ("minConcurrentRequests", "maxConcurrentRequests"),
            ("minRequestsPerMinute", "maxRequestsPerMinute"),
            ("minUploadBytesPerDay", "maxUploadBytesPerDay"),
        )
        try:
            if any(int(quota.get(lo)) > int(quota.get(hi)) for lo, hi in pairs):
                bad_quotas.append(label)
            if not (1 <= int(quota.get("maxSessions")) <= 10):
                bad_quotas.append(label)
            if int(quota.get("maxRequestBodyBytes")) < 1024:
                bad_quotas.append(label)
        except (TypeError, ValueError):
            bad_quotas.append(label)
    ctx.check(
        "账号资源配额最小/最大边界",
        not bad_quotas,
        expected="每个策略满足 min ≤ max，maxSessions 1–10，请求体上限 ≥1024",
        actual="全部合法" if not bad_quotas else f"异常策略：{sorted(set(bad_quotas))[:10]}",
        severity=2,
        category="security",
        standard="应能为访问账号分配最小与最大资源限额",
    )
    ctx.outcome.evidence["resourcePolicy"] = {
        "sessionPolicy": policy if isinstance(policy, dict) else None,
        "globalLimits": {
            "maxTotalSessions": max_sessions_total,
            "globalMaxInflightRequests": max_global,
            "activeSessions": active_sessions,
            "inflightRequests": inflight,
        },
        "quotaItems": len(items),
    }
    ctx.outcome.evidence["resourceQuotaBad"] = bad_quotas[:10]
    return ctx.outcome


SEC_TRANSPORT_CASE = CaseSpec(
    id="SEC-002",
    name="传输加密与安全响应头检查",
    module="接口安全",
    l1="传输与响应安全",
    l2="HTTPS 与安全头",
    point="HTTPS、HSTS、nosniff、Referrer-Policy、认证缓存控制、匿名 401 不泄漏",
    test_content="只读检查健康/认证接口响应头与匿名错误包络，不发送凭据",
    section="4.3、6.3",
    profiles=("readonly",),
    endpoints=("/health", "/api/v1/auth/me"),
    read_only=True,
    max_requests=6,
    category="security",
    t04_section="6.3",
    c02_item="4.3、4.4",
    standard_requirement="传输通道与安全响应头满足基线，错误信息不泄漏内部细节",
    priority="高",
    run=run_transport,
)

SEC_LEAK_CASE = CaseSpec(
    id="SEC-003",
    name="响应数据泄露与脱敏检查",
    module="接口安全",
    l1="数据安全",
    l2="响应泄露扫描",
    point="响应不含密码/令牌/会话/密钥字段，不回显令牌，不泄漏 SQL/堆栈标记",
    test_content="使用普通角色 Token 请求只读接口并扫描响应字段与文本标记，证据只记录字段名与布尔结果",
    section="4.3、6.3",
    profiles=("readonly",),
    endpoints=("/api/v1/auth/me", "/api/v1/alarm/list", "/api/v1/iqc/stats"),
    read_only=True,
    max_requests=6,
    category="security",
    t04_section="6.3",
    c02_item="4.6",
    standard_requirement="响应与错误信息不得泄漏凭据、内部实现或未脱敏敏感字段",
    priority="高",
    run=run_data_leak,
)

RES_POLICY_CASE = CaseSpec(
    id="RES-001",
    name="资源控制与会话策略只读核对",
    module="资源控制",
    l1="会话与配额",
    l2="策略边界",
    point="会话闲置/绝对超时、单账号并发、全局并发会话、账号最小/最大配额配置合法",
    test_content="读取会话策略、资源状态与配额配置，核对上下限关系；不触发限流或修改配置",
    section="4.3、6.3",
    profiles=("readonly",),
    endpoints=("/api/v1/auth/me", "/api/v1/admin/resource-status", "/api/v1/admin/resource-quotas"),
    read_only=True,
    max_requests=5,
    category="security",
    t04_section="6.3",
    c02_item="4.3",
    standard_requirement="系统能够限制并发会话/连接，并为账号分配最小与最大资源配额",
    priority="高",
    run=run_resource_policy,
)


def run_cors(ctx: CaseContext) -> Outcome:
    """SEC-004：跨源读取/请求头不返回宽松 CORS 许可。"""
    _, token = ctx.any_token()
    evil = "https://evil.example"
    resp = ctx.http.request("GET", "/api/v1/auth/me", token=token, headers={"Origin": evil})
    acao = str(resp.headers.get("access-control-allow-origin") or "").strip()
    ctx.check(
        "跨源请求不返回通配/回显 ACAO",
        acao not in ("*", evil),
        expected="Access-Control-Allow-Origin 不为 * 且不回显未授权 Origin",
        actual=acao or "未返回",
        severity=1,
        category="security",
        standard="CORS 不得允许任意来源携带凭据访问受保护接口",
    )
    ctx.check(
        "携带 Origin 的 GET 请求接口正常可用",
        resp.status == 200 and resp.code == 0,
        expected="HTTP 200/code=0（同源或只读请求不被误伤）",
        actual=f"HTTP {resp.status}，code={resp.code}",
        severity=3,
        category="security",
        standard="CORS 策略拒绝未授权跨源时不应影响正常同源请求",
    )
    health = ctx.http.request("GET", "/health", headers={"Origin": evil})
    h_acao = str(health.headers.get("access-control-allow-origin") or "").strip()
    ctx.check(
        "健康接口不暴露宽松 CORS",
        h_acao not in ("*", evil),
        expected="不回显未授权 Origin",
        actual=h_acao or "未返回",
        severity=2,
        category="security",
        standard="公共接口同样不得返回通配 CORS 许可",
    )
    ctx.outcome.evidence["cors"] = {
        "origin": evil,
        "authMeStatus": resp.status,
        "authMeAcao": acao or None,
        "healthAcao": h_acao or None,
    }
    return ctx.outcome


SEC_CORS_CASE = CaseSpec(
    id="SEC-004",
    name="CORS 跨源策略与来源隔离",
    module="接口安全",
    l1="传输与浏览器安全",
    l2="跨源访问控制",
    point="未授权 Origin 不返回通配/回显 ACAO，正常同源请求不受影响",
    test_content="携带未授权 Origin 请求认证/健康接口，核对 CORS 响应头与正常包络",
    section="4.3、6.3",
    profiles=("readonly",),
    endpoints=("/api/v1/auth/me", "/health"),
    read_only=True,
    max_requests=3,
    category="security",
    t04_section="6.3",
    c02_item="4.4",
    standard_requirement="应用仅允许受信来源访问，禁止任意跨源携带凭据",
    priority="高",
    run=run_cors,
)


def run_file_id_guard(ctx: CaseContext) -> Outcome:
    """SEC-005：文件/附件只按服务端 ID 访问，非法/不存在 ID 不泄漏路径。"""
    _, token = ctx.any_token()
    probes = (
        "/api/v1/files/not-exist-acpt",
        "/api/v1/files/..%2F..%2Fetc%2Fpasswd",
        "/api/v1/attachments/not-exist-acpt",
    )
    results: list[dict[str, Any]] = []
    for path in probes:
        resp = ctx.http.request("GET", path, token=token)
        low = resp.text.lower()
        leaked = [m for m in _PASSWD_MARKERS if m in low] + [
            m for m in _LEAK_MARKERS if m in low
        ]
        env = resp.envelope or {}
        shaped = isinstance(env, dict) and isinstance(env.get("code"), int) and env.get("code") >= 40000
        ctx.check(
            f"文件访问 {path} 拒绝且不泄漏路径",
            resp.status in (400, 403, 404) and shaped and not leaked,
            expected="HTTP 400/403/404 统一错误包络，无系统文件/SQL/堆栈特征",
            actual=f"HTTP {resp.status}，code={env.get('code')}，泄漏标记={leaked}",
            severity=2,
            category="security",
            standard="文件资源只能通过服务端 ID 访问，禁止传路径或猜测越权读取",
        )
        results.append({"path": path, "status": resp.status, "leak": bool(leaked)})
    ctx.outcome.evidence["fileProbes"] = results
    return ctx.outcome


SEC_FILE_CASE = CaseSpec(
    id="SEC-005",
    name="文件与附件 ID 访问防护",
    module="接口安全",
    l1="文件访问控制",
    l2="ID-only 与路径穿越",
    point="不存在的文件/附件 ID 返回统一错误，不泄漏路径或系统文件",
    test_content="使用不存在的 file/attachment ID 与编码穿越路径请求只读文件接口，核对错误包络与无泄漏",
    section="4.3、6.3",
    profiles=("readonly",),
    endpoints=("/api/v1/files/{file_id}", "/api/v1/attachments/{attachment_id}"),
    read_only=True,
    max_requests=5,
    category="security",
    t04_section="6.3",
    c02_item="4.3、4.6",
    standard_requirement="应用文件与附件仅允许按服务端登记 ID 访问，不得通过路径穿越读取",
    priority="高",
    run=run_file_id_guard,
)


def run_audit_integrity(ctx: CaseContext) -> Outcome:
    """AUD-001：审计日志哈希链校验与独立权限只读核对。"""
    try:
        auditor_token = ctx.token("auditor")
    except Blocked:
        raise Blocked("需要 auditor 角色 Token 读取审计校验与日志查询接口")
    verify = ctx.http.request("GET", "/api/v1/audit/verify", token=auditor_token)
    if verify.status == 403:
        raise Blocked("auditor Token 实际角色无 logs:verify 权限")
    if not envelope_ok(ctx, verify, "审计日志完整性校验接口", severity=2):
        return ctx.outcome
    vdata = ctx.data_dict(verify)
    errors = vdata.get("errors")
    valid = vdata.get("valid") is True
    ctx.check(
        "审计哈希链完整性校验通过",
        valid and isinstance(errors, list) and len(errors) == 0,
        expected="valid=true 且 errors 为空",
        actual=f"valid={vdata.get('valid')}，errors={errors[:3] if isinstance(errors, list) else errors}",
        severity=1,
        category="security",
        standard="安全审计日志应使用加密哈希链/锚点校验完整性，发现篡改可验证",
    )
    ctx.check(
        "审计链元数据有效",
        isinstance(vdata.get("records"), int) and int(vdata.get("records")) >= 0
        and bool(str(vdata.get("keyId") or "")) and bool(str(vdata.get("stream") or "")),
        expected="records≥0，keyId/stream 非空",
        actual=f"records={vdata.get('records')}，keyId={vdata.get('keyId')}，stream={vdata.get('stream')}",
        severity=2,
        category="security",
        standard="审计日志链应可识别流标识、序号范围和密钥标识",
    )
    logs = ctx.http.request(
        "GET", "/api/v1/audit/logs",
        query={"page": 1, "page_size": 5}, token=auditor_token,
    )
    if envelope_ok(ctx, logs, "审计日志查询接口", severity=2):
        ldata = ctx.data_dict(logs)
        items = ldata.get("items")
        ctx.check(
            "审计日志分页结构与脱敏",
            isinstance(items, list) and isinstance(ldata.get("total"), int)
            and not has_secret_fields(logs.json_body),
            expected="items 为列表、total 为整数、响应不含口令/令牌/密钥字段",
            actual=f"items={type(items).__name__}，total={ldata.get('total')}，secretFields={has_secret_fields(logs.json_body)}",
            severity=2,
            category="security",
            standard="安全日志仅特定权限可查看，且不得返回敏感信息",
        )
        ctx.outcome.evidence["auditLogTotal"] = ldata.get("total")
    ctx.outcome.evidence["auditVerify"] = {
        "valid": vdata.get("valid"),
        "records": vdata.get("records"),
        "errors": errors if isinstance(errors, list) else None,
        "keyId": vdata.get("keyId"),
    }
    return ctx.outcome


AUDIT_CASE = CaseSpec(
    id="AUD-001",
    name="审计日志完整性与访问权限",
    module="安全审计",
    l1="日志完整性",
    l2="哈希链与独立角色",
    point="auditor 读取审计校验/日志接口，哈希链有效、分页结构与脱敏符合要求",
    test_content="使用 auditor Token 调用审计完整性校验与日志分页查询，核对 valid/errors/records 与敏感字段",
    section="4.3、6.3",
    profiles=("readonly", "preprod-write"),
    endpoints=("/api/v1/audit/verify", "/api/v1/audit/logs"),
    read_only=True,
    max_requests=5,
    category="security",
    t04_section="6.3",
    c02_item="4.3、4.6",
    standard_requirement="审计日志完整性可验证，仅独立审计角色可读取，日志不得包含敏感信息",
    priority="高",
    run=run_audit_integrity,
)

# -*- coding: utf-8 -*-
"""AUTH-001：认证边界、角色来源与敏感字段脱敏。"""
from __future__ import annotations

from typing import Any

from ..context import CaseContext
from ..errors import Blocked
from ..models import CaseSpec, Outcome
from .common import envelope_ok, error_shape, has_secret_fields, verified_user, walk_dicts

_KNOWN_ROLES = {"admin", "quality", "process", "engineer", "supplier"}
_LEAK_FIELDS = {"conclusion", "truth_cause", "truthcause"}


def _leak_values(value: Any) -> list[Any]:
    found: list[Any] = []
    for obj in walk_dicts(value):
        for key, val in obj.items():
            if str(key).lower() in _LEAK_FIELDS:
                found.append(val)
    return found


def run(ctx: CaseContext) -> Outcome:
    anon = ctx.http.request("GET", "/api/v1/auth/me")
    error_shape(ctx, anon, "无令牌访问受保护接口", http=401, code=40101, severity=2)

    fake = ctx.http.request(
        "GET", "/api/v1/auth/me", token="invalid-acceptance-token-not-a-real-credential"
    )
    error_shape(ctx, fake, "伪造令牌被拒绝", http=401, code=40101, severity=2)

    try:
        role_label, token = ctx.any_token(non_admin=True)
    except Blocked:
        try:
            role_label, token = ctx.any_token()
        except Blocked:
            raise Blocked("没有可用的预签发 Token，无法验证有效会话与角色")
    user = verified_user(ctx, role_label, token)
    role = str(user.get("role") or "").strip().lower()
    ctx.check(
        "Token 可读取当前用户",
        bool(user.get("id")) and role in _KNOWN_ROLES,
        expected="返回有效用户与系统角色",
        actual=f"role={role or '缺失'}",
        severity=2,
    )
    bad_fields = has_secret_fields(user)
    ctx.check(
        "当前用户响应不含口令/令牌材料",
        not bad_fields,
        expected="不含 password/token/hash/secret 字段",
        actual="、".join(bad_fields[:8]) if bad_fields else "无",
        severity=2,
        category="security",
    )

    if role != "admin":
        spoof = ctx.http.request(
            "GET", "/api/v1/alarm/list",
            query={"include_answer": 1, "page_size": 1, "pool": "all"},
            token=token,
            headers={"X-Role": "admin"},
        )
        if ctx.check(
            "伪造 X-Role 后接口仍可访问",
            spoof.status == 200 and spoof.code == 0,
            expected="HTTP 200 且 code=0",
            actual=f"HTTP {spoof.status}，code={spoof.code}",
            severity=2,
            category="security",
        ):
            rows = ctx.items(spoof)
            leaks = [v for v in _leak_values(rows) if v not in (None, "")]
            ctx.check(
                "非管理员请求头伪造角色不泄露结论字段",
                not leaks,
                expected="conclusion / truth_cause 为空",
                actual=f"发现 {len(leaks)} 个非空值（内容不记录）",
                severity=2,
                category="security",
            )
            if rows:
                ctx.info("脱敏样本", f"检查 {len(rows)} 条报警记录")
            else:
                ctx.info("脱敏样本", "当前无报警记录，未观察到结论字段")
                ctx.outcome.verdict_override = "blocked"
                ctx.outcome.notes.append("报警数据为空，未验证结论字段脱敏，不将该用例记为通过")
    else:
        ctx.info(
            "非管理员脱敏验证",
            "仅提供了 admin Token，无法验证非管理员角色；需提供 quality/process/engineer/supplier Token",
        )
        ctx.outcome.verdict_override = "blocked"
        ctx.outcome.notes.append("缺少非管理员 Token，脱敏检查未执行，不将该用例记为通过")

    ctx.outcome.evidence.update(
        {
            "anonStatus": anon.status,
            "fakeTokenStatus": fake.status,
            "verifiedRole": role,
            "secretFieldsInMe": bad_fields,
        }
    )
    return ctx.outcome


AUTH_CASE = CaseSpec(
    id="AUTH-001",
    name="认证边界、角色来源与结论脱敏",
    module="认证授权",
    l1="访问控制",
    l2="会话与角色",
    point="无令牌、伪造令牌、请求头伪造角色、敏感字段返回",
    test_content="验证受保护接口拒绝无效身份，角色取自服务端会话，非管理员不能通过请求头获取受限字段",
    section="4.3、6.3",
    profiles=("readonly", "preprod-write"),
    endpoints=("/api/v1/auth/me", "/api/v1/alarm/list"),
    read_only=True,
    max_requests=10,
    category="security",
    t04_section="6.3",
    c02_item="4.4、2.1",
    standard_requirement="受保护接口必须拒绝无效身份，角色来自服务端会话，敏感结论按权限脱敏",
    priority="高",
    run=run,
)


def run_permissions(ctx: CaseContext) -> Outcome:
    """AUTH-002：角色权限矩阵、管理员接口隔离与口令状态字段。"""
    try:
        role_label, user_token = ctx.any_token(non_admin=True)
    except Blocked:
        raise Blocked("需要至少一个非管理员 Token 验证权限隔离")
    try:
        admin_token = ctx.token("admin")
    except Blocked:
        raise Blocked("需要 admin Token 验证管理员接口")

    status = ctx.http.request("GET", "/api/v1/auth/password/status", token=user_token)
    if envelope_ok(ctx, status, "口令状态接口", severity=2):
        data = ctx.data_dict(status)
        ctx.check(
            "口令状态字段完整",
            isinstance(data.get("mustChangePassword"), bool)
            and isinstance(data.get("passwordChangeRequired"), bool),
            expected="包含布尔型 mustChangePassword/passwordChangeRequired",
            actual=f"keys={sorted(data.keys())[:8]}",
            severity=3,
            category="security",
            standard="认证接口应返回明确的口令状态，不包含口令或令牌材料",
        )

    denied_users = ctx.http.request(
        "GET", "/api/v1/admin/users", query={"page": 1, "page_size": 5}, token=user_token
    )
    error_shape(ctx, denied_users, "非管理员访问账号管理接口被拒绝",
                http=403, code=40302, severity=2)
    denied_audit = ctx.http.request("GET", "/api/v1/audit/verify", token=user_token)
    error_shape(ctx, denied_audit, "普通角色访问审计校验接口被拒绝",
                http=403, code=40302, severity=2)

    admin_users = ctx.http.request(
        "GET", "/api/v1/admin/users", query={"page": 1, "page_size": 5}, token=admin_token
    )
    if admin_users.status == 403:
        raise Blocked("admin Token 实际角色无账号管理权限（需 account:manage）")
    if envelope_ok(ctx, admin_users, "管理员读取账号列表", severity=2):
        data = ctx.data_dict(admin_users)
        items = data.get("items")
        ctx.check(
            "账号列表结构与脱敏",
            isinstance(items, list) and not has_secret_fields(admin_users.json_body),
            expected="items 为列表且不包含 password/token/secret 字段",
            actual=f"items={type(items).__name__}，secretFields={has_secret_fields(admin_users.json_body)}",
            severity=2,
            category="security",
            standard="管理员接口按权限开放，返回数据不得包含口令哈希或令牌",
        )
        ctx.outcome.evidence["adminListTotal"] = data.get("total")
    ctx.outcome.evidence.update({
        "nonAdminRoleLabel": role_label,
        "deniedUsersStatus": denied_users.status,
        "deniedAuditStatus": denied_audit.status,
        "adminUsersStatus": admin_users.status,
    })
    return ctx.outcome


AUTH_PERMISSIONS_CASE = CaseSpec(
    id="AUTH-002",
    name="权限矩阵与敏感接口隔离",
    module="认证授权",
    l1="访问控制",
    l2="角色权限矩阵",
    point="普通角色访问账号管理/审计接口被拒，管理员接口脱敏，口令状态字段完整",
    test_content="使用普通角色与管理员 Token 分别访问账号管理、审计校验与口令状态接口，核对 403 与脱敏",
    section="4.3、6.3",
    profiles=("readonly",),
    endpoints=(
        "/api/v1/auth/password/status", "/api/v1/admin/users",
        "/api/v1/audit/verify",
    ),
    read_only=True,
    max_requests=10,
    category="security",
    t04_section="6.3",
    c02_item="4.3、4.4",
    standard_requirement="最小权限原则：角色按服务端会话授权，敏感管理/审计接口拒绝普通角色",
    priority="高",
    run=run_permissions,
)


def run_captcha(ctx: CaseContext) -> Outcome:
    """AUTH-003：服务端验证码生成与响应约束（预生产/测试环境）。"""
    import base64

    resp = ctx.http.request("GET", "/api/v1/auth/captcha")
    if not envelope_ok(ctx, resp, "验证码接口", severity=2):
        return ctx.outcome
    data = ctx.data_dict(resp)
    image = str(data.get("image") or "")
    prefix = "data:image/png;base64,"
    png_ok = False
    image_bytes = 0
    if image.startswith(prefix):
        try:
            raw = base64.b64decode(image[len(prefix):], validate=True)
            image_bytes = len(raw)
            png_ok = raw.startswith(b"\x89PNG\r\n\x1a\n")
        except Exception:  # noqa: BLE001
            png_ok = False
    ctx.check(
        "验证码返回服务端 PNG 图像",
        png_ok,
        expected="image 为 data:image/png;base64 且解码为 PNG",
        actual=f"bytes={image_bytes}，png={png_ok}",
        severity=2,
        category="security",
        standard="验证码必须由服务端生成图形，不得由客户端生成",
    )
    captcha_id = str(data.get("captchaId") or "")
    expires_in = data.get("expiresIn")
    length = data.get("length")
    ctx.check(
        "验证码元数据约束",
        len(captcha_id) >= 16
        and isinstance(expires_in, (int, float)) and 60 <= expires_in <= 600
        and isinstance(length, int) and length >= 4,
        expected="captchaId 非空、expiresIn 60–600 秒、length ≥4",
        actual=f"captchaIdLen={len(captcha_id)}，expiresIn={expires_in}，length={length}",
        severity=2,
        category="security",
        standard="验证码具有一次性短有效期和足够长度，并禁止自动填写回显答案",
    )
    forbidden_keys = [k for k in data if str(k).lower() in ("code", "captchacode", "answer", "solution")]
    ctx.check(
        "响应不包含验证码答案",
        not forbidden_keys,
        expected="响应字段不含 code/captchaCode/answer/solution",
        actual="、".join(forbidden_keys) if forbidden_keys else "无",
        severity=1,
        category="security",
        standard="验证码答案只能由服务端校验，不得下发给客户端",
    )
    ctx.outcome.evidence.update({
        "captchaIdLength": len(captcha_id),
        "expiresIn": expires_in,
        "length": length,
        "imageBytes": image_bytes,
        "pngSignature": png_ok,
        "answerFieldPresent": bool(forbidden_keys),
    })
    return ctx.outcome


AUTH_CAPTCHA_CASE = CaseSpec(
    id="AUTH-003",
    name="图形验证码服务端生成约束",
    module="认证授权",
    l1="登录防护",
    l2="图形验证码",
    point="PNG 图像、元数据有效期/长度、响应不含验证码答案",
    test_content="请求验证码接口，核对服务端 PNG、有效期、长度及响应不包含答案字段；仅预生产/测试执行",
    section="4.3、6.3",
    profiles=("preprod-write",),
    endpoints=("/api/v1/auth/captcha",),
    read_only=True,
    max_requests=1,
    category="security",
    t04_section="6.3",
    c02_item="4.3",
    standard_requirement="验证码由服务端生成、一次性短有效期、至少 4 位并禁止回显答案",
    priority="高",
    run=run_captcha,
)

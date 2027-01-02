# -*- coding: utf-8 -*-
"""routes.api_v1 —— ``/api/v1`` 业务接口树（19 个域）。

端点总数不写在文档里 —— 它随实现进度变，写死必过期。
现以 ``python tools/openapi_assert.py`` 与 ``GET /api/v1/ping`` 的实测值为准。

## 装配方式

``server.py`` 里两行：

    from routes.api_v1 import register_error_handlers, router as api_v1_router
    register_error_handlers(app)
    app.include_router(api_v1_router)

## 端点状态

Phase A 全部返回 **501 ``NOT_IMPLEMENTED``**（``envelope.nyi()`` 统一出包），
但**契约已完整登记**：参数名/类型/取值范围/默认值/说明都在 OpenAPI 里，
前端可以直接按此联调、生成 mock、写类型。实现分四期：

| 期 | 范围 |
|---|---|
| B | 前端 15 个必备端点（首页/SPC/报警/追溯/供应商/设备/知识/整改/IQC/问答） |
| C | 能力面 33+24 个端点（控制限/图谱/FMEA/OEE/验收/治理） |
| D | 会话 / 报告 / 用量 / 知识库上传解析检索 |
| E | 冒烟与契约测试、接口手册 |

## 统一包络

成功：``{"code":0,"data":<payload>,"message":"","meta":{...}}``
失败：``{"code":<int>,"data":null,"message":"...","error":{code,symbol,message,hint,detail?}}``
—— **成功与失败都必有 ``data`` 键**（前端 ``http.js`` 靠 ``'code' in payload && 'data' in payload`` 拆包）。

## 错误处理

``ApiError`` 由 ``register_error_handlers`` 注册的全局处理器转成上面的失败包络；
``RequestValidationError`` 转成 ``40001 BAD_PARAM`` 并把 ``loc/msg`` 放进 ``error.detail``。
业务代码只需 ``raise registry.bad_param("点位不存在")``，不写 ``JSONResponse``。
"""
from __future__ import annotations

import logging
from typing import Any, Iterable

from fastapi import APIRouter, FastAPI

from routes.api_v1.envelope import ok
from routes.api_v1 import (
    admin_routes,
    alarm_routes,
    attachment_routes,
    audit_routes,
    auth_routes,
    conversation_routes,
    datahub_routes,
    equipment_routes,
    evidence_routes,
    file_routes,
    fmea_routes,
    inspect_routes,
    iqc_routes,
    kb_doc_routes,
    knowledge_routes,
    notify_routes,
    oee_routes,
    overview_routes,
    qa_routes,
    rectify_routes,
    release_routes,
    report_routes,
    spc_routes,
    supplier_routes,
    tightening_routes,
    trace_routes,
    ts_routes,
    usage_routes,
    vision_routes,
    warning_routes,
)

logger = logging.getLogger("jac_s800.api_v1")

__all__ = ["router", "register_error_handlers", "stats", "REQUIRED_ENDPOINTS"]

API_PREFIX = "/api/v1"

#: 子路由（顺序 = 装配顺序；路径匹配与顺序无关，因为各模块前缀互不重叠）
_SUB_ROUTERS = (
    auth_routes,
    admin_routes,
    audit_routes,
    overview_routes,
    spc_routes,
    tightening_routes,
    alarm_routes,
    trace_routes,
    supplier_routes,
    equipment_routes,
    fmea_routes,
    knowledge_routes,
    rectify_routes,
    inspect_routes,
    warning_routes,
    iqc_routes,
    datahub_routes,
    qa_routes,
    attachment_routes,
    file_routes,
    conversation_routes,
    report_routes,
    usage_routes,
    release_routes,
    oee_routes,
    kb_doc_routes,
    ts_routes,
    evidence_routes,
    vision_routes,
    notify_routes,
)

#: 前端 ``src/api/index.js`` 直接依赖的 27 个端点（路径模板，须与注册结果逐字一致）。
#: ``/health`` 用它自查，缺一个就让 ``checks.api_v1.ok=false`` —— 防止重构时误删。
REQUIRED_ENDPOINTS: tuple[str, ...] = (
    f"{API_PREFIX}/overview/kpi",
    f"{API_PREFIX}/spc/package",
    f"{API_PREFIX}/spc/series",
    f"{API_PREFIX}/spc/cpk",
    f"{API_PREFIX}/tightening/filters",
    f"{API_PREFIX}/tightening/series",
    f"{API_PREFIX}/alarm/list",
    f"{API_PREFIX}/alarm/{{alarm_id}}",
    f"{API_PREFIX}/trace/package",
    f"{API_PREFIX}/trace/{{vin}}",
    f"{API_PREFIX}/trace/lot/{{lot}}",
    f"{API_PREFIX}/supplier/profile",
    f"{API_PREFIX}/supplier/full/profiles",
    f"{API_PREFIX}/supplier/full/profiles/{{code}}",
    f"{API_PREFIX}/supplier/t1/profiles",
    f"{API_PREFIX}/equipment/health",
    f"{API_PREFIX}/equipment/pdm/overview",
    f"{API_PREFIX}/equipment/pdm/ts-summary",
    f"{API_PREFIX}/ts/live/scan",
    f"{API_PREFIX}/knowledge/package",
    f"{API_PREFIX}/rectify/list",
    f"{API_PREFIX}/iqc/list",
    f"{API_PREFIX}/qa/ask",
    f"{API_PREFIX}/conversations",
    f"{API_PREFIX}/conversations/{{thread_id}}",
    f"{API_PREFIX}/conversations/{{thread_id}}/trace",
    f"{API_PREFIX}/conversations/{{thread_id}}/stats",
    f"{API_PREFIX}/reports",
    f"{API_PREFIX}/reports/{{report_id}}/download",
)


# ============================================================
# 路由树
# ============================================================
router = APIRouter(prefix=API_PREFIX, tags=["v1"])


@router.get("/ping", tags=["v1 · system"], summary="v1 路由树自检（不返 501）")
def ping() -> dict[str, Any]:
    """返回路由数量与模块清单，供部署后 30 秒内判断"服务与前端契约是否对得上"。"""
    info = stats()
    return ok(
        {
            "pong": True,
            "prefix": API_PREFIX,
            "n_endpoints": info["n_endpoints"],
            "n_modules": info["n_modules"],
            "missing": info["missing"],
        },
        message="pong",
    )


for _mod in _SUB_ROUTERS:
    router.include_router(_mod.router)


# ============================================================
# 自描述
# ============================================================
def _iter_paths() -> Iterable[tuple[str, str, str]]:
    """遍历已注册路由：(path, method, summary)。"""
    from fastapi.routing import APIRoute

    for route in router.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods or () ):
            if method in ("HEAD", "OPTIONS"):
                continue
            yield route.path, method, (route.summary or "")


def stats() -> dict[str, Any]:
    """路由树统计（``/health`` 与 ``/api/v1/ping`` 共用，纯内存无 IO）。"""
    paths = list(_iter_paths())
    registered = {path for path, _m, _s in paths}
    missing = [p for p in REQUIRED_ENDPOINTS if p not in registered]
    by_method: dict[str, int] = {}
    for _path, method, _summary in paths:
        by_method[method] = by_method.get(method, 0) + 1
    return {
        "prefix": API_PREFIX,
        "n_endpoints": len(paths),
        "n_modules": len(_SUB_ROUTERS),
        "n_required": len(REQUIRED_ENDPOINTS),
        "missing": missing,
        "by_method": dict(sorted(by_method.items())),
        "modules": [
            {"name": mod.__name__.rsplit(".", 1)[-1], "n": sum(1 for r in mod.router.routes if hasattr(r, "methods"))}
            for mod in _SUB_ROUTERS
        ],
    }


# ============================================================
# 全局异常处理
# ============================================================
def register_error_handlers(app: FastAPI) -> None:
    """把 ``ApiError`` 与参数校验错误统一出成失败包络。

    只在 ``server.py`` 调一次；重复调用会覆盖同名处理器（幂等）。
    """
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException as StarletteHTTPException

    from core import audit_log
    from core.api_errors import ApiError, agent_unavailable, bad_param, code_for_http_status, not_found
    from routes.api_v1.envelope import error_response

    def _audit_context(request):  # noqa: ANN001
        user = getattr(getattr(request, "state", None), "user", None) or {}
        route_obj = request.scope.get("route")
        route = f"{getattr(request, 'method', '-')} {getattr(route_obj, 'path', getattr(getattr(request, 'url', None), 'path', '-'))}"
        return (str(user.get("userUid") or user.get("id") or ""),
                getattr(request.state, "trace_id", None), route)

    @app.exception_handler(ApiError)
    async def _handle_api_error(request, exc: ApiError):  # noqa: ANN001
        try:
            code = int(exc.code)
        except (TypeError, ValueError):
            code = 50001
        level = logging.ERROR if code >= 50000 else logging.WARNING
        # hint/detail 是排障的第一手信息（例如 50301 里的 reason=连不上 ToolsNet），
        # 只打 message 会让运维只能看到「不可用」三个字。detail 统一转成紧凑 JSON
        # 并截断，避免大 payload 把日志撑爆；口令类字段由 MaskingFormatter 兜底脱敏。
        detail = exc.detail
        if detail is not None:
            try:
                import json as _json

                detail_text = _json.dumps(detail, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001 - 序列化失败不能影响错误响应
                detail_text = str(detail)
            detail_text = detail_text[:1000]
        else:
            detail_text = "-"
        actor, trace_id, route = _audit_context(request)
        if code == 40001:
            request.state.validation_failed = True
            audit_log.emit("validation", "failure", actor=actor, request_id=trace_id,
                           route=route, reason="bad_param",
                           details={"method": getattr(request, "method", "-")})
        elif code == 40302:
            audit_log.emit("authz.denied", "blocked", actor=actor, request_id=trace_id,
                           route=route, reason="permission_denied")
        logger.log(
            level, "ApiError | %s %s code=%s",
            getattr(request, "method", "-"),
            getattr(getattr(request, "url", None), "path", "-"), exc.code,
        )
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request, exc: RequestValidationError):  # noqa: ANN001
        details = [
            {
                "loc": ".".join(str(x) for x in err.get("loc", ())),
                "msg": err.get("msg", ""),
                "type": err.get("type", ""),
            }
            for err in (exc.errors() or [])
        ][:20]
        request.state.validation_failed = True
        actor, trace_id, route = _audit_context(request)
        types = sorted({str(err.get("type") or "invalid") for err in (exc.errors() or [])})
        audit_log.emit(
            "validation", "failure", actor=actor, request_id=trace_id, route=route,
            reason="request_validation", details={"method": getattr(request, "method", "-"),
                                                  "errorType": ",".join(types)[:120],
                                                  "count": len(details)},
        )
        logger.warning(
            "请求参数校验失败 | %s %s fields=%s",
            getattr(request, "method", "-"),
            getattr(getattr(request, "url", None), "path", "-"),
            [d["loc"] for d in details],
        )
        err = bad_param("请求参数校验未通过", detail=details)
        return error_response(err)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http(request, exc: StarletteHTTPException):  # noqa: ANN001
        # 404 走 NOT_FOUND 码，503 走 AGENT_UNAVAILABLE，其余归 BAD_PARAM，
        # 但 HTTP 状态码一律保留原始值（前端按 status 判断是否需要重试）。
        #
        # 注意：Starlette 对「路径不存在」抛的是 detail="Not Found"，
        # 而业务代码（如 /dict/{name} 的未知字典）会抛带**可读 detail** 的 404。
        # 后者必须原样透出，否则把「未知字典 xxx；可用：[...]」这类
        # 最有用的排错信息吃掉了，只剩一句「接口不存在」。
        status = int(exc.status_code or 500)
        raw = exc.detail
        detail = raw if isinstance(raw, str) else ""
        logger.log(
            logging.ERROR if status >= 500 else logging.WARNING,
            "HTTPException | %s %s status=%s",
            getattr(request, "method", "-"),
            getattr(getattr(request, "url", None), "path", "-"),
            status,
        )
        generic = (not detail) or detail in ("Not Found", "Method Not Allowed")
        if status == 404:
            err = not_found("接口不存在" if generic else detail)
        elif status == 503:
            err = agent_unavailable(detail or "Agent 尚未初始化")
        else:
            # 按 HTTP 状态反查业务码：之前一律降级成 BAD_PARAM，导致
            # ``HTTPException(403)`` 出去是「HTTP 403 + code 40001」，
            # 调用方按 error.code 分支时会把权限问题当成参数问题。
            code = code_for_http_status(status)
            err = ApiError(code, detail or f"HTTP {status}")
        if not isinstance(raw, str) and raw is not None:
            err.detail = raw
        return error_response(err, http_status=status)

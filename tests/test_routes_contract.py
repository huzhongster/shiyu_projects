# -*- coding: utf-8 -*-
"""tests/test_routes_contract.py —— 路由/OpenAPI 契约（离线，不连库不联网）。

``tools/openapi_assert.py`` 是给人看的门禁脚本（17 项检查 + JSON 产物）；
这里只钉**回归最易破的几条不变量**，保证 ``pytest`` 一条命令也能拦住：

* 端点数量突减（= 某个 router 忘记 include）；
* 同一 ``(path, method)`` 被注册两次（后注册的静默遮挡先注册的）；
* path 参数漏 ``required``（前端按 OpenAPI 生成客户端时会当成可选）；
* ``operationId`` 重复（OpenAPI 规范要求全局唯一，重复会让代码生成器覆盖同名方法）。
"""
from __future__ import annotations

import pytest

from routes.api_v1 import REQUIRED_ENDPOINTS, API_PREFIX

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

BASELINE_V1_PATHS = 285
# 282 → 285：供应商画像实时钻取 3 个路径（/supplier/full/profiles/{code}/drilldown/{summary,records,export}）
# 280 → 282：全量供应商五维画像 2 个路径（/supplier/full/profiles、/supplier/full/profiles/{code}）
# 275 → 280：生产日历手动覆盖 options / overrides(GET+POST) / preview / revoke / recalculate
# 272 → 275：PF-01 非生产候选窗口 GET/confirm/reject 3 个路径
# 271 → 272：拧紧根因分析缓存查询 GET /tightening/rootcause/analysis
# 270 → 271：拧紧判异根因分析 POST /tightening/rootcause/analyze
# 269 → 270：账号通知渠道测试 1 个路径
# 261 → 269：预警工单责任人推荐、通知记录/重试、规则管理 8 个路径
# 230 → 248：预警工单闭环 18 个路径（与 ops 同步 +18）
# 248 → 261：拧紧场景 13 个路径
# 224 → 230：新增通知能力 6 个路径（/notify/{channels,test,email,sms,alert,reload}）
# 215 → 217：新增安全审计日志查询与完整性校验
# 203 → 215：注册验证、找回密码、改密和 8 个账号管理路径
# 202 → 203：新增 /api/v1/files/{file_id}（服务端登记文件按 ID 下载）
# 200 → 202：Cookie 会话新增 POST /auth/device/activate 与 /auth/auto-login
# 195 → 200：新增账号认证 5 个路径（/auth/{captcha,register,login,logout,me}）
# 148 → 155：拧紧质量分析 7 个路径（`/tightening/{filters,series,cpk,spc,stats,
#            detail,rootcause}`）
# 147 → 148：新增 GET /ts/live/scan（实时时序扫描快照，前端 2s 轮询）
# 132 → 133：`/conversations/{thread_id}` 新增 PATCH（会话重命名，原为 501 桩）
# 133 → 135：问答附件 3 个路径（`/attachments`、`/attachments/{id}`、
#            `/attachments/{id}/content`）
# 144 → 145：新增 GET /ts/chart（AI 问答图表数据）
# 145 → 147：PdM 总览新增 /equipment/pdm/overview 与 /equipment/pdm/ts-summary
# 141 → 142：新增 GET /ts/anomaly-rules（规则字典）
# 140 → 141：新增 GET /ts/anomalies（设备时序异常检测）
# 220 → 223：新增样本统计/筛选选项/批量维护 3 个路径
# 135 → 140：T1 供应商质量画像 5 个路径（`/supplier/t1/profiles`、`/t1/summary`、
#            `/t1/recompute`、`/t1/{code}`、`/t1/{code}/trend`）
# 142 → 144：问答改造补齐 `conversations/{id}/trace` 与 `conversations/{id}/stats`
BASELINE_V1_OPS = 305
# 302 → 305：供应商画像实时钻取 3 个 GET 端点（summary / records / export）
# 300 → 302：全量供应商五维画像 2 个 GET 端点
# 294 → 300：生产日历手动覆盖 options / overrides(GET+POST) / preview / revoke / recalculate
# 291 → 294：PF-01 非生产候选窗口 GET/confirm/reject 3 个端点
# 290 → 291：拧紧根因分析缓存查询 1 个端点
# 289 → 290：拧紧判异根因分析 1 个端点
# 288 → 289：账号通知渠道测试 1 个端点
# 279 → 288：预警工单责任人推荐、通知记录/重试、规则管理 9 个端点
# 247 → 265：预警工单闭环 18 个端点（工单读写/批量/回撤/派单/转派/区域静默/处置回流）
# 265 → 279：拧紧场景 14 个端点（快照/审计/异常/根因关联/飞书健康/通知测试）
# 241 → 247：通知能力 6 个端点（GET channels，POST test/email/sms/alert/reload）
# 239 → 241：账号管理新增删除账号 DELETE /admin/users/{user_uid} 与设置密码 POST /admin/users/{user_uid}/set-password
# 236 → 239：新增样本 stats/facets/batch 3 个端点
# 231 → 233：新增 GET /audit/logs 与 GET /audit/verify
# 217 → 231：新增注册/找回/改密与系统管理员账号管理端点
# 216 → 217：新增 GET /api/v1/files/{file_id}
# 214 → 216：设备激活与自动登录两个 POST
# 209 → 214：新增账号认证 5 个端点（GET captcha、POST register/login/logout、GET me）
# 153 → 160：拧紧质量分析 7 个端点（全部 GET）
# 152 → 153：新增 GET /ts/live/scan（实时时序扫描快照）
# 135 → 140：问答附件 5 个端点（POST/GET `/attachments`、GET/DELETE `/attachments/{id}`、
#            GET `/attachments/{id}/content`）
# 140 → 145：T1 画像 5 个端点（profiles / summary / recompute / {code} / {code}/trend）
# 147 → 149：trace + stats 两个端点
# 150 → 152：PdM 总览 2 个端点（overview / ts-summary）


def _v1_ops(openapi: dict) -> dict[str, set[str]]:
    return {
        path: {m.lower() for m in item if m.lower() in HTTP_METHODS}
        for path, item in openapi.get("paths", {}).items()
        if path.startswith(API_PREFIX)
    }


def test_endpoint_surface_size(openapi: dict) -> None:
    ops = _v1_ops(openapi)
    n_paths = len(ops)
    n_ops = sum(len(m) for m in ops.values())
    assert n_paths == BASELINE_V1_PATHS, f"v1 路径数变了：{n_paths}（基线 {BASELINE_V1_PATHS}）"
    assert n_ops == BASELINE_V1_OPS, f"v1 端点总数变了：{n_ops}（基线 {BASELINE_V1_OPS}）"


def test_required_endpoints_present(openapi: dict) -> None:
    """前端 ``src/api/index.js`` 写死的 15 个路径必须全部存在。"""
    missing = [p for p in REQUIRED_ENDPOINTS if p not in openapi.get("paths", {})]
    assert not missing, f"必备端点缺失：{missing}"


def test_no_trailing_slash(openapi: dict) -> None:
    bad = [p for p in openapi.get("paths", {}) if p.startswith(API_PREFIX) and p != "/" and p.endswith("/")]
    assert not bad, f"路径不得以 / 结尾（会触发 307 重定向，前端 POST 会掉 body）：{bad}"


def test_operation_id_unique(openapi: dict) -> None:
    seen: dict[str, str] = {}
    dup: list[str] = []
    for path, item in openapi.get("paths", {}).items():
        for method, op in item.items():
            if method.lower() not in HTTP_METHODS:
                continue
            op_id = op.get("operationId")
            if not op_id:
                continue
            if op_id in seen:
                dup.append(f"{op_id} @ {seen[op_id]} / {method.upper()} {path}")
            seen[op_id] = f"{method.upper()} {path}"
    assert not dup, f"operationId 重复：{dup[:5]}"


def test_path_params_declared_and_required(openapi: dict) -> None:
    bad: list[str] = []
    for path, item in openapi.get("paths", {}).items():
        params_in_path = {p.strip("{}") for p in path.split("/") if p.startswith("{") and p.endswith("}")}
        for method, op in item.items():
            if method.lower() not in HTTP_METHODS:
                continue
            declared = {p["name"]: p for p in op.get("parameters", []) if p.get("in") == "path"}
            for name in params_in_path:
                param = declared.get(name)
                if param is None:
                    bad.append(f"{method.upper()} {path} 缺 {name}")
                elif not param.get("required"):
                    bad.append(f"{method.upper()} {path} 的 {name} 未标 required")
    assert not bad, f"path 参数声明不合规：{bad[:5]}"


def test_every_operation_documents_success(openapi: dict) -> None:
    bad = [
        f"{m.upper()} {p}"
        for p, item in openapi.get("paths", {}).items()
        for m, op in item.items()
        if m.lower() in HTTP_METHODS and "200" not in (op.get("responses") or {})
    ]
    assert not bad, f"未声明 200 响应：{bad[:5]}"


def test_no_duplicate_route_registration(server_module) -> None:
    """FastAPI 对重复 ``(path, method)`` 不报错，后注册的会静默遮蔽前面的。

    骨架期 17 个子路由 + 旧路由混挂，这类事故一旦发生，症状是"某个端点行为
    忽然变成了另一个函数"，极难定位。
    """
    seen: dict[tuple[str, str], int] = {}
    for route in server_module.app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods:
            continue
        for method in methods:
            key = (path, method)
            seen[key] = seen.get(key, 0) + 1
    dup = [f"{m} {p}" for (p, m), n in seen.items() if n > 1]
    assert not dup, f"路由重复注册：{dup[:5]}"


def test_tags_follow_convention(openapi: dict) -> None:
    bad = [
        f"{p}: {op.get('tags')}"
        for p, item in openapi.get("paths", {}).items()
        if p.startswith(API_PREFIX)
        for m, op in item.items()
        if m.lower() in HTTP_METHODS and (not op.get("tags") or op["tags"][0] != "v1")
    ]
    assert not bad, f"tag 首项必须是 'v1'：{bad[:5]}"


@pytest.mark.parametrize("path", ["/api/v1/ping", "/api/v1/overview/kpi", "/api/v1/spc/package"])
def test_spot_check_paths_exist(openapi: dict, path: str) -> None:
    assert path in openapi.get("paths", {}), f"{path} 不在 OpenAPI 中"

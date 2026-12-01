"""全量 API 黑盒扫描器。

用法::

    python tools/api_scan.py                 # 扫描并输出到 var/api-scan/
    python tools/api_scan.py --limit 50      # 只扫前 50 条路由（调试用）

扫描矩阵：**全部注册路由 × 若干身份 × 3 类请求体**。每个组合记录
HTTP 状态、业务 code、message 与耗时，并汇总四类风险：

* ``5xx``：任何服务端异常；
* ``AUTH_LEAK``：非白名单接口在匿名身份下返回 2xx；
* ``ENVELOPE_MISMATCH``：业务 code 前三位与 HTTP 状态码不一致；
* ``NON_ENVELOPE``：本该统一信封的接口返回了非信封 JSON / 非 JSON。

覆盖范围：``/api/v1``、``/open/v1`` 与 ``/health``。身份：

* ``admin`` / ``worker`` / ``tenantB``：站内三种身份（管理员 / 普通员工 / 跨租户）；
* ``openApp``：开放平台应用令牌（只用于 ``/open/v1``，避免用应用令牌刷站内接口）；
* ``anonymous``：无令牌。

**401 自动重登**：扫描会逐条打真实接口，``/auth/logout`` 这类接口会作废当前令牌，
早期版本因此让后续 97% 的请求变成 401，报告失真。现在每个身份在收到 401 时
会重新登录并重试一次，同时在报告里统计 ``relogins`` 与 ``unauthorizedRate``，
低于阈值才认为扫描结果可信。

扫描使用临时 SQLite 库与标准播种数据，不触碰 ``dev.db``。
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import os
import pathlib
import re
import sys
import tempfile
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OPEN_PATHS = {
    "/health",
    "/api/v1/open/health",
    "/api/v1/open/ping",
    "/api/v1/open/version",
    "/api/v1/auth/login",
    "/api/v1/auth/refresh",
    # 自助开户 / 自助注册：调用方还没有账号，不可能带令牌
    "/api/v1/auth/register",
    "/api/v1/tenants/register",
    "/api/v1/tenants/probe",
    "/api/v1/kiosk/login",
    "/api/v1/mobile/device",
    "/api/v1/kiosk/device",
    "/api/v1/screen/context",
    # 开放平台用 appKey + appSecret 换令牌，此时还没有 Bearer
    "/open/v1/auth/token",
}
#: 文件下载走 FileResponse；支付回调由渠道服务器发起，靠 HMAC 签名鉴权。
OPEN_PREFIXES = ("/api/v1/files/", "/api/v1/billing/callback/")
#: 不要求统一信封的路径（探活 / 文档）
RAW_PATHS = {"/health", "/openapi.json", "/docs", "/redoc"}
TEXT_PARAMS = {"code", "name", "entity", "key", "batch_no", "serial_no", "pk_code"}
PARAM_RE = re.compile(r"\{([^}]+)\}")

#: 三类请求体：空体 / 未知字段 / 类型错乱
BODIES: list[tuple[str, Any]] = [
    ("empty", {}),
    ("unknown", {"__unknown__": "x", "page": "not-a-number"}),
    ("typed", {"id": "abc", "qty": "x", "lines": "not-a-list", "status": 12345}),
]


def fill_path(path: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return "NOPE-999" if match.group(1) in TEXT_PARAMS else "999999"

    return PARAM_RE.sub(repl, path)


def is_open(path: str) -> bool:
    return path in OPEN_PATHS or path.startswith(OPEN_PREFIXES)


async def _token(
    client, account: str, password: str, tenant_code: str | None = None
) -> str | None:
    payload: dict[str, Any] = {"account": account, "password": password}
    if tenant_code:
        payload["tenantCode"] = tenant_code
    resp = await client.post("/api/v1/auth/login", json=payload)
    body = resp.json()
    if body.get("code") != 0:
        # 静默返回 None 会让整个身份变成「无令牌」并污染 401 统计，必须喊出来
        print(
            f"[warn] 登录失败 {account}@{tenant_code or '默认租户'} "
            f"HTTP {resp.status_code} code={body.get('code')} {body.get('message')}"
        )
        return None
    return body["data"]["accessToken"]


async def _open_app_token(client, admin_token: str) -> tuple[str | None, dict | None]:
    """建一个全 scope 的开放平台应用并换令牌，供 ``/open/v1`` 扫描用。"""
    if not admin_token:
        return None, None
    headers = {"Authorization": f"Bearer {admin_token}"}
    created = await client.post(
        "/api/v1/system/open-api/apps",
        json={"appName": "扫描器应用", "scopes": ["*"]},
        headers=headers,
    )
    body = created.json()
    if body.get("code") != 0:
        return None, None
    app = body["data"]
    resp = await client.post("/open/v1/auth/token", json={
        "appKey": app["appKey"], "appSecret": app["appSecret"],
    })
    payload = resp.json()
    if payload.get("code") != 0:
        return None, None
    return payload["data"]["accessToken"], app


def _identities_for(path: str) -> list[str]:
    """按路由前缀选择身份，避免用开放平台令牌去打站内接口（纯 401 噪声）。"""
    if path.startswith("/open/"):
        return ["openApp", "anonymous"]
    if path in RAW_PATHS:
        return ["anonymous"]
    return ["admin", "worker", "tenantB", "anonymous"]


async def scan(limit: int | None) -> dict[str, Any]:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="blacklake-scan-"))
    os.environ["APP_DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp / 'scan.db'}"
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("APP_DEBUG", "false")
    # 开放平台默认关闭；扫描要覆盖 /open/v1，必须显式打开
    os.environ.setdefault("APP_OPEN_API_ENABLED", "true")
    for key in ("APP_RATE_LIMIT_USER", "APP_RATE_LIMIT_LOGIN", "APP_RATE_LIMIT_TENANT",
                "APP_RATE_LIMIT_AI"):
        os.environ.setdefault(key, "0")

    import httpx
    from fastapi.routing import APIRoute

    from app import cli
    from app.main import app

    await cli.cmd_init_db(drop=True)
    await cli.cmd_seed(with_demo=False)

    sys.path.insert(0, str(ROOT / "tests" / ".."))
    from tests.support.seed import (
        SECOND_TENANT_ADMIN,
        SECOND_TENANT_CODE,
        SECOND_TENANT_PASSWORD,
        _ensure_second_tenant,
    )

    await _ensure_second_tenant()

    scanned_prefixes = ("/api/v1", "/open/v1")
    routes = [
        r
        for r in app.routes
        if isinstance(r, APIRoute)
        and (r.path.startswith(scanned_prefixes) or r.path in RAW_PATHS)
    ]
    if limit:
        routes = routes[:limit]

    rows: list[dict[str, Any]] = []
    relogins = 0
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://scanner") as client:
        creds: dict[str, tuple[str, str, str | None]] = {
            "admin": (cli.ADMIN_ACCOUNT, cli.ADMIN_PASSWORD, None),
            "worker": ("worker", "Aa123456", None),
            "tenantB": (SECOND_TENANT_ADMIN, SECOND_TENANT_PASSWORD, SECOND_TENANT_CODE),
        }
        tokens: dict[str, str | None] = {
            identity: await _token(client, *cred) for identity, cred in creds.items()
        }
        tokens["anonymous"] = None
        open_token, _ = await _open_app_token(client, tokens["admin"] or "")
        tokens["openApp"] = open_token
        missing = [k for k, v in tokens.items() if not v and k != "anonymous"]
        if missing:
            print(f"[warn] 以下身份未取得令牌，其请求将全部记为 401：{missing}")

        async def _refresh(identity: str) -> bool:
            if identity == "openApp":
                tokens["openApp"], _ = await _open_app_token(client, tokens["admin"] or "")
            elif identity in creds:
                tokens[identity] = await _token(client, *creds[identity])
            return bool(tokens.get(identity))

        for route in routes:
            methods = sorted(m for m in (route.methods or set())
                             if m not in {"HEAD", "OPTIONS"})
            url = fill_path(route.path)
            for method in methods:
                for identity in _identities_for(route.path):
                    # 匿名身份只需一种请求体即可完成越权判定
                    bodies = BODIES[:1] if identity == "anonymous" else BODIES
                    for body_name, body in bodies:
                        headers = {"Content-Type": "application/json"}
                        if tokens.get(identity):
                            headers["Authorization"] = f"Bearer {tokens[identity]}"
                        started = time.perf_counter()
                        try:
                            resp = await client.request(
                                method, url, json=body, headers=headers
                            )
                            # 令牌被 /auth/logout 之类作废后重登一次再打，避免整份报告失真
                            if resp.status_code == 401 and identity != "anonymous":
                                if await _refresh(identity):
                                    relogins += 1
                                    headers["Authorization"] = f"Bearer {tokens[identity]}"
                                    resp = await client.request(
                                        method, url, json=body, headers=headers
                                    )
                            status = resp.status_code
                            payload = _safe_json(resp)
                            code = payload.get("code") if payload else None
                            message = (payload or {}).get("message")
                        except Exception as exc:  # noqa: BLE001
                            status, code, message = -1, None, f"{type(exc).__name__}: {exc}"
                        rows.append(
                            {
                                "method": method,
                                "path": route.path,
                                "url": url,
                                "identity": identity,
                                "body": body_name,
                                "status": status,
                                "code": code,
                                "message": (message or "")[:200],
                                "ms": round((time.perf_counter() - started) * 1000, 2),
                            }
                        )

    issues = _audit(rows)
    from app.infra.db import dispose_engine

    await dispose_engine()
    by_prefix = {
        "apiV1": sum(1 for r in routes if r.path.startswith("/api/v1")),
        "openV1": sum(1 for r in routes if r.path.startswith("/open/v1")),
        "raw": sum(1 for r in routes if r.path in RAW_PATHS),
    }
    # 401 率只统计「本该有权限」的身份：匿名身份打需要登录的接口，
    # 401 是正确行为而不是扫描失败。早期把匿名 401 算进来，导致
    # 39%~97% 的假告警，报告的可信度结论完全失真。
    privileged = [r for r in rows if r["identity"] != "anonymous"]
    unauthorized = sum(1 for r in privileged if r["status"] == 401)
    unauthorized_all = sum(1 for r in rows if r["status"] == 401)
    by_identity: dict[str, dict[str, int]] = {}
    for row in rows:
        bucket = by_identity.setdefault(row["identity"], {"total": 0, "401": 0})
        bucket["total"] += 1
        if row["status"] == 401:
            bucket["401"] += 1
    return {
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "routeCount": len(routes),
        "routeCountByPrefix": by_prefix,
        "requestCount": len(rows),
        "relogins": relogins,
        "unauthorizedCount": unauthorized,
        "unauthorizedRate": round(unauthorized / len(privileged), 4) if privileged else 0.0,
        "unauthorizedAllCount": unauthorized_all,
        "unauthorizedByRole": by_identity,
        "statusBreakdown": _status_breakdown(rows),
        "issues": issues,
        "rows": rows,
    }


def _status_breakdown(rows: list[dict[str, Any]]) -> dict[str, int]:
    buckets: dict[str, int] = {}
    for row in rows:
        key = str(row["status"])
        buckets[key] = buckets.get(key, 0) + 1
    return dict(sorted(buckets.items(), key=lambda kv: -kv[1]))


def _safe_json(resp) -> dict[str, Any] | None:
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def _audit(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    server_errors = [
        r for r in rows if r["status"] == -1 or (isinstance(r["status"], int) and r["status"] >= 500)
    ]
    auth_leaks = [
        r
        for r in rows
        if r["identity"] == "anonymous"
        and not is_open(r["path"])
        and isinstance(r["status"], int)
        and 200 <= r["status"] < 300
    ]
    mismatches = [
        r
        for r in rows
        if isinstance(r["code"], int)
        and r["code"] != 0
        and r["code"] // 100 != r["status"]
    ]
    # 非信封：本该返回 {code,message,data,traceId} 的接口返回了别的东西
    non_envelope = [
        r
        for r in rows
        if r["path"] not in RAW_PATHS
        and (r["path"].startswith("/api/v1") or r["path"].startswith("/open/v1"))
        and isinstance(r["status"], int)
        and r["status"] != -1
        and r["code"] is None
    ]
    return {
        "serverErrors": _dedupe(server_errors),
        "authLeaks": _dedupe(auth_leaks),
        "envelopeMismatches": _dedupe(mismatches),
        "nonEnvelope": _dedupe(non_envelope),
    }


def _dedupe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        key = (row["method"], row["path"], row.get("code"), row.get("status"))
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def _write_html(report: dict[str, Any], target: pathlib.Path) -> None:
    issues = report["issues"]
    parts = [
        "<!doctype html><meta charset='utf-8'>",
        "<title>API 全量扫描报告</title>",
        "<style>body{font:14px/1.6 system-ui,sans-serif;margin:24px}"
        "table{border-collapse:collapse;width:100%;margin:12px 0}"
        "th,td{border:1px solid #ddd;padding:4px 8px;font-size:12px;text-align:left}"
        "th{background:#f5f5f5}.ok{color:#0a0}.bad{color:#c00;font-weight:600}"
        "code{background:#f6f8fa;padding:1px 4px}</style>",
        "<h1>API 全量扫描报告</h1>",
        f"<p>生成时间 {report['generatedAt']}，路由 {report['routeCount']} 条，"
        f"请求 {report['requestCount']} 次。</p>",
        f"<p>覆盖 <code>/api/v1</code> {report.get('routeCountByPrefix', {}).get('apiV1', '?')} 条、"
        f"<code>/open/v1</code> {report.get('routeCountByPrefix', {}).get('openV1', '?')} 条、"
        f"探活 {report.get('routeCountByPrefix', {}).get('raw', '?')} 条；"
        f"401 占 {report.get('unauthorizedRate', 0):.1%}"
        f"（仅统计有权限身份；含匿名 401 为 {report.get('unauthorizedAllCount', 0)} 次；"
        f"重登 {report.get('relogins', 0)} 次）"
        f"{' <span class=bad>扫描可信度不足</span>' if report.get('unauthorizedRate', 0) > 0.2 else ''}。</p>",
        "<h2>按身份统计</h2><table><tr><th>身份</th><th>请求</th><th>401</th></tr>",
    ]
    for identity, bucket in (report.get("unauthorizedByRole") or {}).items():
        parts.append(
            f"<tr><td>{html.escape(identity)}</td><td>{bucket.get('total', 0)}</td>"
            f"<td class='{'bad' if bucket.get('401') else 'ok'}'>{bucket.get('401', 0)}</td></tr>"
        )
    parts += [
        "</table>",
        "<h2>风险汇总</h2><table><tr><th>类别</th><th>数量</th></tr>",
    ]
    labels = {
        "serverErrors": "5xx / 请求异常",
        "authLeaks": "匿名可访问（越权风险）",
        "envelopeMismatches": "code 与 HTTP 不一致",
        "nonEnvelope": "非统一信封响应",
    }
    for key, label in labels.items():
        count = len(issues[key])
        cls = "ok" if count == 0 else "bad"
        parts.append(f"<tr><td>{label}</td><td class='{cls}'>{count}</td></tr>")
    parts.append("</table>")

    for key, label in labels.items():
        rows = issues[key]
        if not rows:
            continue
        parts.append(f"<h2>{html.escape(label)}</h2><table>")
        parts.append(
            "<tr><th>方法</th><th>路由</th><th>身份</th><th>状态</th>"
            "<th>code</th><th>message</th></tr>"
        )
        for row in rows:
            parts.append(
                "<tr><td>{}</td><td><code>{}</code></td><td>{}</td>"
                "<td class='bad'>{}</td><td>{}</td><td>{}</td></tr>".format(
                    row["method"],
                    html.escape(row["path"]),
                    row["identity"],
                    row["status"],
                    row["code"],
                    html.escape(str(row["message"])),
                )
            )
        parts.append("</table>")

    parts.append("<h2>状态码分布</h2><table><tr><th>状态</th><th>次数</th></tr>")
    buckets: dict[str, int] = {}
    for row in report["rows"]:
        buckets[str(row["status"])] = buckets.get(str(row["status"]), 0) + 1
    for status, count in sorted(buckets.items(), key=lambda kv: -kv[1]):
        parts.append(f"<tr><td>{status}</td><td>{count}</td></tr>")
    parts.append("</table>")

    target.write_text("\n".join(parts), encoding="utf-8")


# --------------------------------------------------------------- 性能模式
#: 延迟基准（P95 预算，毫秒）。SQLite + 单进程，衡量回归而非绝对值。
PERF_BUDGET_MS = 800.0
PERF_TARGETS: list[tuple[str, str, dict[str, Any]]] = [
    ("units", "GET", "/api/v1/units"),
    ("products", "GET", "/api/v1/products"),
    ("work-orders", "GET", "/api/v1/work-orders"),
    ("tasks", "GET", "/api/v1/tasks"),
    ("report-production", "GET", "/api/v1/reports/production_output/query"),
    ("dashboard", "GET", "/api/v1/reports/dashboard"),
    ("me", "GET", "/api/v1/auth/me"),
]


def _pct(samples: list[float], ratio: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    index = min(max(int(round(ratio * (len(ordered) - 1))), 0), len(ordered) - 1)
    return round(ordered[index], 2)


async def perf(rounds: int, budget_ms: float) -> dict[str, Any]:
    """对热点接口做重复压测，输出 p50/p95/max 与是否超预算。"""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="blacklake-perf-"))
    os.environ["APP_DATABASE_URL"] = f"sqlite+aiosqlite:///{tmp / 'perf.db'}"
    os.environ.setdefault("APP_ENV", "test")
    os.environ.setdefault("APP_DEBUG", "false")
    for key in ("APP_RATE_LIMIT_USER", "APP_RATE_LIMIT_LOGIN",
                "APP_RATE_LIMIT_TENANT", "APP_RATE_LIMIT_EXPORT",
                "APP_RATE_LIMIT_IMPORT", "APP_RATE_LIMIT_AI"):
        os.environ.setdefault(key, "0")

    import httpx

    from app import cli
    from app.main import app

    await cli.cmd_init_db(drop=True)
    await cli.cmd_seed(with_demo=False)

    sys.path.insert(0, str(ROOT / "tests" / ".."))
    from tests.support.seed import (  # noqa: F401
        SECOND_TENANT_ADMIN,
        SECOND_TENANT_PASSWORD,
        _ensure_second_tenant,
    )

    await _ensure_second_tenant()

    transport = httpx.ASGITransport(app=app)
    rows: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    async with httpx.AsyncClient(transport=transport, base_url="http://perf") as client:
        token = await _token(client, cli.ADMIN_ACCOUNT, cli.ADMIN_PASSWORD)
        if not token:
            raise RuntimeError("管理员登录失败")
        headers = {"Authorization": f"Bearer {token}"}

        # 先灌一点数据，避免空表压测失去代表性
        unit = (await client.get("/api/v1/units", params={"pageSize": 1},
                                 headers=headers)).json()["data"]["list"][0]
        product = (await client.get("/api/v1/products", params={"pageSize": 1},
                                    headers=headers)).json()["data"]["list"][0]
        for i in range(30):
            await client.post(
                "/api/v1/work-orders",
                headers=headers,
                json={
                    "productId": product["id"],
                    "planQty": 10 + i,
                    "unitId": unit["id"],
                    "planStartAt": "2024-01-01T00:00:00",
                    "planEndAt": "2024-12-31T00:00:00",
                },
            )

        for name, method, path in PERF_TARGETS:
            samples: list[float] = []
            for _ in range(rounds):
                started = time.perf_counter()
                resp = await client.request(method, path, headers=headers)
                samples.append((time.perf_counter() - started) * 1000)
                if resp.status_code >= 500:
                    failures.append({"target": name, "status": resp.status_code,
                                     "body": resp.text[:200]})
            row = {
                "target": name,
                "method": method,
                "path": path,
                "rounds": len(samples),
                "p50": _pct(samples, 0.50),
                "p95": _pct(samples, 0.95),
                "max": round(max(samples), 2) if samples else 0.0,
                "mean": round(sum(samples) / len(samples), 2) if samples else 0.0,
            }
            row["overBudget"] = row["p95"] > budget_ms
            rows.append(row)

    return {
        "budgetMs": budget_ms,
        "roundsPerTarget": rounds,
        "targets": rows,
        "failures": failures,
        "overBudget": [r["target"] for r in rows if r["overBudget"]],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="API 全量黑盒扫描")
    parser.add_argument("--out", default=str(ROOT / "var" / "api-scan"))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--perf", action="store_true",
                        help="只跑性能基准，输出 perf.json")
    parser.add_argument("--rounds", type=int, default=20,
                        help="每个接口的请求次数（默认 20）")
    parser.add_argument("--budget", type=float, default=PERF_BUDGET_MS,
                        help="P95 预算，毫秒")
    args = parser.parse_args()

    if args.perf:
        out_dir = pathlib.Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        result = asyncio.run(perf(args.rounds, args.budget))
        (out_dir / "perf.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        for row in result["targets"]:
            flag = "OVER" if row["overBudget"] else "ok"
            print(f"  {row['target']:<20} p50={row['p50']:>7.1f}ms "
                  f"p95={row['p95']:>7.1f}ms max={row['max']:>7.1f}ms [{flag}]")
        print(f"性能报告已写入 {out_dir / 'perf.json'}")
        return 0 if not result["failures"] and not result["overBudget"] else 1

    report = asyncio.run(scan(args.limit))
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_html(report, out_dir / "report.html")

    issues = report["issues"]
    total = sum(len(v) for v in issues.values())
    by_prefix = report.get("routeCountByPrefix", {})
    print(f"路由 {report['routeCount']} 条"
          f"（/api/v1 {by_prefix.get('apiV1', 0)}、/open/v1 {by_prefix.get('openV1', 0)}、"
          f"raw {by_prefix.get('raw', 0)}），请求 {report['requestCount']} 次")
    print(f"401 占 {report.get('unauthorizedRate', 0):.1%}"
          f"（仅统计有权限身份；含匿名共 {report.get('unauthorizedAllCount', 0)} 次；"
          f"重登 {report.get('relogins', 0)} 次）")
    for identity, bucket in (report.get("unauthorizedByRole") or {}).items():
        print(f"  {identity:<10} 请求 {bucket['total']:>5}  401 {bucket['401']:>5}")
    for key, rows in issues.items():
        print(f"  {key}: {len(rows)}")
    print(f"报告已写入 {out_dir}")
    if report.get("unauthorizedRate", 0) > 0.2:
        print("!! 401 比例过高，扫描结果不可用于判定越权/契约，请先修扫描器")
        return 2
    # 5xx 与匿名放行是硬失败；信封不一致/非信封先作为观察项打印，不阻断
    blocking = len(issues["serverErrors"]) + len(issues["authLeaks"])
    if blocking:
        return 1
    if total:
        print("（信封相关差异不阻断退出码，见报告详情）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

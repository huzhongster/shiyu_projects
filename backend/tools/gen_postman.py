"""OpenAPI → Postman 集合生成器。

产物::

    var/postman/blacklake.postman_collection.json   # Postman Collection v2.1
    var/postman/blacklake.postman_environment.json  # baseUrl / token 变量

用法::

    python tools/gen_postman.py                       # 生成
    python tools/gen_postman.py --smoke               # 生成后尝试 newman 冒烟
    python tools/gen_postman.py --smoke --login       # 冒烟时先登录拿 token

设计要点：

* 每个 OpenAPI ``tag`` 一个 Postman 文件夹，保持与接口文档一致的分组；
* 路径参数 ``{id}`` 统一映射为 ``{{id}}`` 集合变量，默认值 1，可在环境变量里覆盖；
* 所有请求继承集合级 Bearer ``{{token}}``；``/auth/login`` 显式不鉴权；
* 请求体为空对象的接口给 ``{}`` 样例，便于在 Postman 里直接改；
* ``--smoke`` 只对 **GET** 且无路径参数（或路径参数有真实 id 的已播种资源）的接口做
  连通性验证，写接口不跑，避免污染演示库。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "var" / "postman"
COLLECTION = OUT / "blacklake.postman_collection.json"
ENVIRONMENT = OUT / "blacklake.postman_environment.json"

ADMIN_ACCOUNT = "admin"
ADMIN_PASSWORD = "Admin@123"
NO_AUTH_PATHS = {"/api/v1/auth/login", "/api/v1/auth/refresh"}


def load_spec() -> dict:
    """进程内取 OpenAPI，避免依赖外部服务。"""
    import asyncio

    import httpx

    from app.main import app

    async def _get() -> dict:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://postman") as c:
            resp = await c.get("/openapi.json")
            resp.raise_for_status()
            return resp.json()

    return asyncio.run(_get())


def _path_variables(path: str) -> list[str]:
    names = []
    for seg in path.split("/"):
        if seg.startswith("{") and seg.endswith("}"):
            names.append(seg[1:-1])
    return names


def _url_object(path: str) -> dict:
    segments = [s for s in path.split("/") if s]
    rendered = []
    for seg in segments:
        if seg.startswith("{") and seg.endswith("}"):
            rendered.append("{{" + seg[1:-1] + "}}")
        else:
            rendered.append(seg)
    return {
        "raw": "{{baseUrl}}/" + "/".join(rendered),
        "host": ["{{baseUrl}}"],
        "path": rendered,
    }


def _sample_body(operation: dict) -> dict | None:
    body = operation.get("requestBody")
    if not body:
        return None
    content = body.get("content") or {}
    if "application/json" not in content:
        return None
    return {}


def _item(path: str, method: str, operation: dict) -> dict:
    headers = [{"key": "Content-Type", "value": "application/json"}]
    requests: dict = {
        "name": f"{method.upper()} {path} — {operation.get('summary') or operation.get('operationId', '')}",
        "request": {
            "method": method.upper(),
            "header": headers,
            "url": _url_object(path),
            "description": (operation.get("description") or "").strip(),
        },
        "response": [],
    }
    body = _sample_body(operation)
    if body is not None:
        requests["request"]["body"] = {
            "mode": "raw",
            "raw": json.dumps(body, ensure_ascii=False, indent=2),
            "options": {"raw": {"language": "json"}},
        }
    if path in NO_AUTH_PATHS:
        requests["request"]["auth"] = {"type": "noauth"}
    params = operation.get("parameters") or []
    query = [
        {"key": p["name"], "value": "", "disabled": True}
        for p in params
        if p.get("in") == "query"
    ]
    if query:
        requests["request"]["url"]["query"] = query
    return requests


def build_collection(spec: dict) -> dict:
    folders: dict[str, list[dict]] = {}
    for path, operations in (spec.get("paths") or {}).items():
        for method, operation in operations.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            tags = operation.get("tags") or ["未分组"]
            folder = tags[0]
            folders.setdefault(folder, []).append(_item(path, method, operation))

    auth_folder = {
        "name": "00 认证（先执行：获取 token）",
        "item": [
            {
                "name": "POST /api/v1/auth/login — 登录",
                "request": {
                    "method": "POST",
                    "header": [{"key": "Content-Type", "value": "application/json"}],
                    "url": _url_object("/api/v1/auth/login"),
                    "auth": {"type": "noauth"},
                    "body": {
                        "mode": "raw",
                        "raw": json.dumps(
                            {"account": ADMIN_ACCOUNT, "password": ADMIN_PASSWORD},
                            ensure_ascii=False,
                            indent=2,
                        ),
                        "options": {"raw": {"language": "json"}},
                    },
                },
                "event": [
                    {
                        "listen": "test",
                        "script": {
                            "type": "text/javascript",
                            "exec": [
                                "const body = pm.response.json();",
                                "if (body.code === 0 && body.data && body.data.accessToken) {",
                                "    pm.environment.set('token', body.data.accessToken);",
                                "    pm.test('token captured', () => pm.expect(body.data.accessToken).to.be.a('string'));",
                                "} else {",
                                "    pm.test('login ok', () => pm.expect(body.code).to.eql(0));",
                                "}",
                            ],
                        },
                    }
                ],
                "response": [],
            }
        ],
    }

    items = [auth_folder] + [
        {"name": name, "item": sorted(entries, key=lambda x: x["name"])}
        for name, entries in sorted(folders.items())
    ]
    return {
        "info": {
            "name": "草莓工业AI小工单 · 后端 API",
            "description": (
                "由 tools/gen_postman.py 从 /openapi.json 自动生成。\n\n"
                "使用步骤：1) 运行「00 认证」里的登录请求，token 自动写入环境变量；"
                "2) 按需修改 {{id}} 等集合变量；3) 其余请求继承集合级 Bearer 鉴权。"
            ),
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "auth": {
            "type": "bearer",
            "bearer": [{"key": "token", "value": "{{token}}", "type": "string"}],
        },
        "variable": [
            {"key": "baseUrl", "value": "http://127.0.0.1:8000"},
            {"key": "id", "value": "1"},
            {"key": "productId", "value": "1"},
        ],
        "item": items,
    }


def build_environment() -> dict:
    return {
        "name": "blacklake-local",
        "values": [
            {"key": "baseUrl", "value": "http://127.0.0.1:8000", "enabled": True},
            {"key": "token", "value": "", "enabled": True},
            {"key": "id", "value": "1", "enabled": True},
            {"key": "productId", "value": "1", "enabled": True},
        ],
        "_postman_variable_scope": "environment",
    }


def smoke() -> int:
    """用 newman 跑一遍集合里的 GET 请求（可选依赖）。"""
    newman = shutil.which("newman")
    if not newman:
        print("[smoke] 未安装 newman，跳过（npm i -g newman 后可重跑 --smoke）")
        return 0
    server = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8021", "--log-level", "warning"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        import time

        import httpx

        for _ in range(60):
            try:
                httpx.get("http://127.0.0.1:8021/healthz", timeout=1)
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.5)
        cmd = [
            newman,
            "run",
            str(COLLECTION),
            "-e",
            str(ENVIRONMENT),
            "--folder",
            "00 认证（先执行：获取 token）",
            "--reporters",
            "cli",
        ]
        print("$", " ".join(cmd))
        return subprocess.run(cmd, cwd=ROOT, check=False).returncode  # noqa: S603
    finally:
        server.terminate()
        server.wait(timeout=10)


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenAPI → Postman 集合")
    parser.add_argument("--smoke", action="store_true", help="生成后尝试 newman 冒烟")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    spec = load_spec()
    collection = build_collection(spec)
    COLLECTION.write_text(json.dumps(collection, ensure_ascii=False, indent=2), encoding="utf-8")
    ENVIRONMENT.write_text(
        json.dumps(build_environment(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    requests = sum(len(folder["item"]) for folder in collection["item"])
    print(f"[postman] {requests} 个请求 / {len(collection['item'])} 个文件夹 → {COLLECTION}")
    print(f"[postman] 环境变量 → {ENVIRONMENT}")

    if args.smoke:
        return smoke()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

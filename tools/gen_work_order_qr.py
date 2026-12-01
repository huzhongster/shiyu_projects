"""生成工单/员工二维码（供微信小程序「扫一扫」联调）。

完全走真实接口，不本地算码：
  1. ``POST /api/v1/auth/login``                     拿 token
  2. ``GET  /api/v1/work-orders/{id}/qr-payload``    取 ``WO:{tenant}:{woNo}:{checksum}``
     （或 ``GET /api/v1/employees/{id}`` 取工号 → 再 ``build`` 同格式的 EMP 码）
  3. ``GET  /api/v1/labels/barcode?symbology=QR``    取模块矩阵
  4. 渲染成 PNG（给开发者工具「扫码 → 从相册选图」）和自包含 HTML（给真机扫屏幕）

用法::

    python tools/gen_work_order_qr.py                 # 自动挑一张可报工的工单
    python tools/gen_work_order_qr.py --wo-id 68
    python tools/gen_work_order_qr.py --wo-no WO202611020010
    python tools/gen_work_order_qr.py --emp E0001     # 员工工牌码

产出：
    logs/qr/wo-<woNo>.png      纯二维码图片（无文字，最利于识别）
    logs/qr/wo-<woNo>.html     大图页面 + 载荷文本，便于在电脑屏幕上扫
    web/public/wo-qr.html      同一页面的固定入口（Vite 下访问 /wo-qr.html）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "logs" / "qr"
PUBLIC_HTML = ROOT / "web" / "public" / "wo-qr.html"

BASE = os.environ.get("APP_BASE", "http://127.0.0.1:8030/api/v1")
TENANT = os.environ.get("APP_TENANT", "F001")
ACCOUNT = os.environ.get("APP_ACCOUNT", "admin")
PASSWORD = os.environ.get("APP_PASSWORD", "Admin@123")


# --------------------------------------------------------------------------- HTTP
def call(method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Device", "MOBILE")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode()
    except urllib.error.HTTPError as exc:  # 4xx 也可能有信封，先读 body
        raw = exc.read().decode()
    except urllib.error.URLError as exc:
        sys.exit(f"连不上后端 {BASE}：{exc.reason}\n先启动 uvicorn（--host 0.0.0.0 --port 8030）")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        sys.exit(f"响应不是 JSON：{raw[:300]}")


def api(method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
    env = call(method, path, body, token)
    if env.get("code") != 0:
        sys.exit(f"接口失败 code={env.get('code')} {env.get('message')}  path={path}")
    return env["data"]


# --------------------------------------------------------------------------- 业务
def login() -> str:
    data = api("POST", "/auth/login", {"tenantCode": TENANT, "account": ACCOUNT, "password": PASSWORD})
    return data["accessToken"]


def pick_work_order(token: str) -> dict:
    """按「有可报工序」优先挑一张工单。"""
    page = api("GET", "/work-orders?page=1&pageSize=60", token=token)
    rows = page.get("list") or []
    best = None
    for row in rows:
        detail = api("GET", f"/work-orders/{row['id']}", token=token)
        tasks = detail.get("tasks") or []
        if "workOrder" in detail:
            tasks = detail.get("tasks") or tasks
        ready = [t for t in tasks if t.get("status") in ("READY", "DISPATCHED", "RUNNING")]
        if not ready:
            continue
        score = (len(ready), -int(row["id"]))
        if best is None or score > best[0]:
            best = (score, row, detail, ready)
    if best is None:
        sys.exit("没有找到含可报工序（READY/DISPATCHED/RUNNING）的工单，先用 cli seed --demo 造点数据")
    return {"row": best[1], "detail": best[2], "ready": best[3]}


def resolve_wo_id(token: str, wo_id: int | None, wo_no: str | None) -> dict:
    if wo_id:
        return api("GET", f"/work-orders/{wo_id}", token=token)
    if wo_no:
        page = api("GET", f"/work-orders?keyword={urllib.parse.quote(wo_no)}&page=1&pageSize=20", token=token)
        for row in page.get("list") or []:
            if row.get("woNo") == wo_no:
                return api("GET", f"/work-orders/{row['id']}", token=token)
        sys.exit(f"没找到工单 {wo_no}")
    return pick_work_order(token)["detail"]


# --------------------------------------------------------------------------- 渲染
def png_from_cells(cells: list[list[int]], path: Path, *, scale: int = 12, margin_modules: int = 4) -> None:
    from PIL import Image

    n = len(cells)
    total = (n + margin_modules * 2) * scale
    img = Image.new("1", (total, total), 1)  # 1 = 白
    px = img.load()
    for y, row in enumerate(cells):
        for x, cell in enumerate(row):
            if not cell:
                continue
            ox = (x + margin_modules) * scale
            oy = (y + margin_modules) * scale
            for dy in range(scale):
                for dx in range(scale):
                    px[ox + dx, oy + dy] = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    print(f"  PNG  {path}  {total}x{total}")


def svg_from_cells(cells: list[list[int]], *, margin_modules: int = 4) -> str:
    n = len(cells)
    total = n + margin_modules * 2
    parts = [
        f'<rect width="{total}" height="{total}" fill="#fff"/>',
        '<path fill="#000" d="',
    ]
    for y, row in enumerate(cells):
        x = 0
        while x < n:
            if row[x]:
                start = x
                while x < n and row[x]:
                    x += 1
                parts.append(f"M{start + margin_modules} {y + margin_modules}h{x - start}v1h-{x - start}z")
            else:
                x += 1
    parts.append('"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges" width="100%" height="100%">' + "".join(parts) + "</svg>"
    )


def html_page(title: str, payload: str, svg: str, hints: list[str]) -> str:
    hint_html = "".join(f"<li>{h}</li>" for h in hints)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>
  body {{ margin:0; min-height:100vh; display:grid; place-items:center;
         font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
         background:#f5f5f4; color:#1c1917; }}
  .wrap {{ padding:32px 24px; text-align:center; }}
  h1 {{ font-size:18px; margin:0 0 4px; font-weight:600; }}
  .sub {{ color:#78716c; font-size:13px; margin-bottom:20px; }}
  /* 二维码本体：44 个模块 + 8 模块静区，屏显 420px 时单模块 ≈ 8px，手机容易对焦 */
  .qr {{ width:420px; height:420px; background:#fff; padding:0; margin:0 auto;
         border-radius:6px; box-shadow:0 1px 3px rgba(0,0,0,.12); }}
  .payload {{ margin:18px auto 0; max-width:420px; background:#fff; border:1px solid #e7e5e4;
              border-radius:6px; padding:10px 12px; text-align:left; }}
  .payload code {{ display:block; word-break:break-all; font-family:ui-monospace,Menlo,monospace;
                   font-size:13px; user-select:all; }}
  button {{ margin-top:8px; font:inherit; font-size:12px; padding:4px 10px; cursor:pointer;
            border:1px solid #d6d3d1; background:#fafaf9; border-radius:4px; }}
  ul {{ text-align:left; max-width:420px; margin:18px auto 0; padding-left:18px; color:#57534e; font-size:13px; }}
</style></head>
<body><div class="wrap">
  <h1>{title}</h1>
  <div class="sub">用「草莓小工单」小程序 → 首页「扫一扫 · 报工」对准此码</div>
  <div class="qr">{svg}</div>
  <div class="payload">
    <div style="font-size:12px;color:#78716c;margin-bottom:4px">二维码载荷（开发者工具「模拟扫码」可直接粘贴）</div>
    <code id="p">{payload}</code>
    <button onclick="navigator.clipboard.writeText(document.getElementById('p').textContent)">复制载荷</button>
  </div>
  <ul>{hint_html}</ul>
</div></body></html>
"""


# --------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description="生成工单 / 员工二维码")
    ap.add_argument("--wo-id", type=int, help="工单 ID")
    ap.add_argument("--wo-no", help="工单号")
    ap.add_argument("--emp", help="员工工号（生成 EMP: 工牌码）")
    ap.add_argument("--base", help="后端地址，默认 http://127.0.0.1:8030/api/v1")
    args = ap.parse_args()

    global BASE
    if args.base:
        BASE = args.base.rstrip("/")

    print(f"后端 {BASE}")
    token = login()
    print(f"登录 {ACCOUNT} @ {TENANT} → ok")

    if args.emp:
        # 员工工牌码没有现成接口，按后端 build_qr_payload 的同一规则拼：
        # EMP:{tenantCode}:{employeeNo}:{sha1(raw)[:6].upper()}
        import hashlib

        raw = f"EMP:{TENANT}:{args.emp}"
        payload = f"{raw}:{hashlib.sha1(raw.encode()).hexdigest()[:6].upper()}"
        title = f"员工工牌 · {args.emp}"
        stem = f"emp-{args.emp}"
        hints = ["小程序 → 我的 → 绑定工牌 → 扫一扫，扫这个码即可绑定工号"]
    else:
        detail = resolve_wo_id(token, args.wo_id, args.wo_no)
        wo = detail.get("workOrder") or detail
        wo_id = wo.get("id")
        info = api("GET", f"/work-orders/{wo_id}/qr-payload", token=token)
        payload = info["qrCode"]
        title = f"工单 {info['woNo']} · {info.get('productName') or ''}"
        stem = f"wo-{info['woNo']}"
        tasks = detail.get("tasks") or []
        ready = [t for t in tasks if t.get("status") in ("READY", "DISPATCHED", "RUNNING")]
        hints = [
            f"工单状态 {wo.get('statusLabel') or wo.get('status')}，计划 {info.get('planQty')} 件",
            "可报工序：" + ("、".join(f"{t.get('processName') or t.get('processNameSnapshot') or '工序'}({t.get('status')})" for t in ready) or "无"),
            "扫码后 mini-app 会调 GET /mobile/scan/{code} → 列出上面这些工序",
        ]

    matrix = api(
        "GET",
        "/labels/barcode?symbology=QR&errorCorrection=Q&text=" + urllib.parse.quote(payload, safe=""),
        token=token,
    )
    cells = matrix["cells"]
    print(f"二维码 {matrix['size']}x{matrix['size']} 载荷 {len(payload)} 字符")

    png_path = OUT_DIR / f"{stem}.png"
    png_from_cells(cells, png_path)

    page = html_page(title, payload, svg_from_cells(cells), hints)
    html_path = OUT_DIR / f"{stem}.html"
    html_path.write_text(page, encoding="utf-8")
    print(f"  HTML {html_path}")
    try:
        PUBLIC_HTML.parent.mkdir(parents=True, exist_ok=True)
        PUBLIC_HTML.write_text(page, encoding="utf-8")
        print(f"  页面 http://<本机>:5199/wo-qr.html")
    except OSError as exc:
        print(f"  (跳过写 web/public：{exc})")

    print(f"\n载荷：{payload}")


if __name__ == "__main__":
    main()

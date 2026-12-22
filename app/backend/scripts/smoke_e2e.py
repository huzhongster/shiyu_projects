"""前端 ↔ 后端集成冒烟：真实 Chrome + 手写 CDP 客户端，无第三方依赖。

验证「用户点下去会发生什么」：
  匿名浏览 -> 打开登录弹窗 -> 注册 -> 安装 -> 刷新页面会话恢复 -> 卸载 -> 登出
  技能详情弹窗（说明书/指标窗口/根因规则/文件清单四个页签 + 弹窗内直接安装）
  生效目录面板（回填配置、手工改路径、重新同步、清空产物）

    python scripts/smoke_e2e.py
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import httpx

CHROME_CANDIDATES = [
    r"C:/Program Files/Google/Chrome/Application/chrome.exe",
    r"C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
    r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    r"C:/Program Files/Microsoft/Edge/Application/msedge.exe",
]
BASE = "http://127.0.0.1:8090"
PORT = 9334
PROFILE = r"C:/Users/74755/AppData/Local/Temp/skillhub-e2e"
SHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", "..", "shots")
RESULTS: list[tuple[str, bool, str]] = []

# 固定测试账号：注册一次，后续复用；避免每轮都触发注册限流
TEST_EMAIL = "e2e_smoke@example.com"
TEST_PASSWORD = "Passw0rd123"


def chk(name: str, cond: bool, extra: object = "") -> None:
    RESULTS.append((name, bool(cond), str(extra)))
    print(("PASS " if cond else "FAIL ") + name + (f"  -> {extra}" if extra != "" else ""))


class WS:
    def __init__(self, url: str) -> None:
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=40)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        if b"101" not in buf.split(b"\r\n")[0]:
            raise RuntimeError(f"websocket handshake failed: {buf[:200]!r}")
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self._id = 0

    def _exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            d = self.sock.recv(1 << 16)
            if not d:
                raise EOFError("closed")
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, payload: str) -> None:
        data = payload.encode()
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126); hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127); hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.sock.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        while True:
            b0, b1 = self._exact(2)
            op, ln = b0 & 0x0F, b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._exact(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._exact(8))[0]
            payload = self._exact(ln)
            if op == 0x1:
                return payload.decode("utf-8", "replace")
            if op == 0x8:
                raise EOFError("ws closed")

    def call(self, method: str, params: dict | None = None):
        self._id += 1
        mid = self._id
        self.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.recv())
            if msg.get("id") == mid:
                return msg

    def ev(self, expr: str, timeout: int = 40):
        r = self.call("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True,
            "timeout": timeout * 1000,
        })
        res = r.get("result", {})
        if "exceptionDetails" in res:
            raise RuntimeError(json.dumps(res["exceptionDetails"], ensure_ascii=False)[:500])
        return res.get("result", {}).get("value")

    def wait_for(self, expr: str, timeout: float = 15.0, interval: float = 0.25):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.ev(expr)
                if last:
                    return last
            except Exception as e:
                last = f"err:{e}"
            time.sleep(interval)
        return last


def pick_chrome() -> str | None:
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def main() -> int:
    chrome = pick_chrome()
    if not chrome:
        print("FAIL 未找到 Chrome/Edge")
        return 1

    try:
        urllib.request.urlopen(f"{BASE}/health", timeout=5).read()
    except Exception as e:
        print(f"FAIL 后端未就绪：{e}")
        return 1

    # 清空进程内限流计数：本脚本会密集调用注册/登录，不重置会被自己的限流拦住
    try:
        req = urllib.request.Request(f"{BASE}/api/v1/testing/reset-rate-limit", method="POST", data=b"")
        urllib.request.urlopen(req, timeout=5).read()
        print("· 已重置测试用限流计数")
    except Exception as e:
        print(f"· 限流重置不可用（生产环境正常）：{e}")

    # 清空本账号可能残留的安装记录，保证断言基数干净
    # 超时给宽：批量卸载在本机沙箱里要 10s 量级（每次文件删除是一次 IPC 往返）
    try:
        c = httpx.Client(base_url=BASE, timeout=90)
        r = c.post("/api/v1/auth/login", json={"email": TEST_EMAIL, "password": "Passw0rd123"})
        if r.status_code == 200:
            c.headers["Authorization"] = f"Bearer {r.json()['tokens']['access_token']}"
            c.delete("/api/v1/skills/installed")
            # 复位生效目录配置，避免上轮留下的自定义路径影响本轮断言
            c.put("/api/v1/me/activation", json={"root": "", "mode": "copy"})
            c.delete("/api/v1/me/activation")
            print("· 已清理测试账号历史安装记录")
    except Exception as e:
        print(f"· 清理跳过：{e}")

    proc = subprocess.Popen([
        chrome, "--headless=new", f"--remote-debugging-port={PORT}",
        f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check",
        "--disable-gpu", "--window-size=1440,1000", BASE,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    ws_url = None
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=5) as f:
                for t in json.load(f):
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = t["webSocketDebuggerUrl"]
                        break
            if ws_url:
                break
        except Exception:
            pass
        time.sleep(0.5)

    if not ws_url:
        print("FAIL 无法连接 DevTools")
        proc.kill()
        return 1

    ws = WS(ws_url)
    ws.call("Runtime.enable")
    ws.call("Page.enable")
    time.sleep(2.5)

    # 收集页面报错
    ws.ev("window.__errs=[];window.addEventListener('error',e=>window.__errs.push(String(e.message)));"
          "window.addEventListener('unhandledrejection',e=>window.__errs.push('rej:'+String(e.reason&&e.reason.message||e.reason)));'ok'")

    email = TEST_EMAIL
    password = TEST_PASSWORD

    print(f"\n--- 账号 {email} ---")

    # ── 1. 匿名加载 ─────────────────────────────────────────────────────
    chk("页面标题正确", "SkillHub" in (ws.ev("document.title") or ""), ws.ev("document.title"))
    cards = ws.wait_for("document.querySelectorAll('#grid .card').length || 0", timeout=20)
    chk("匿名加载出技能卡片（>=55）", isinstance(cards, int) and cards >= 55, cards)

    feat = ws.ev("document.querySelectorAll('#featGrid .feat').length")
    chk("精选区渲染 6 张", feat == 6, feat)

    chips = ws.ev("document.querySelectorAll('#cats button').length")
    chk("分类 chips = 12 + 全部", chips == 13, chips)

    total_txt = ws.ev("document.getElementById('cAll').textContent")
    chk("总数显示 55", total_txt == "55", total_txt)

    metric_txt = ws.ev("document.getElementById('sMetric').textContent")
    chk("指标数来自后端 239", metric_txt.startswith("239"), metric_txt)

    chk("匿名时显示登录横幅", ws.ev("getComputedStyle(document.getElementById('authBanner')).display") != "none")

    # ── 2. 匿名点安装 -> 弹登录框 ───────────────────────────────────────
    ws.ev("document.querySelector('#grid .inst[data-slug=\"welding-quality\"]').click();'ok'")
    time.sleep(0.6)
    opened = ws.ev("document.getElementById('authModal').classList.contains('show')")
    chk("匿名点安装 -> 弹出登录框", opened is True)
    chk("弹窗给出原因提示", "登录" in (ws.ev("document.getElementById('authHint').textContent") or ""))

    # ── 3. 注册 ─────────────────────────────────────────────────────────
    ws.ev("document.getElementById('tabRegister').click();'ok'")
    time.sleep(0.3)
    chk("切到注册后显示昵称字段",
        ws.ev("getComputedStyle(document.getElementById('nameField')).display") != "none")

    # 先测校验：纯字母密码
    ws.ev(f"""
      document.getElementById('authEmail').value={json.dumps(email)};
      document.getElementById('authPassword').value='onlyletters';
      document.getElementById('authName').value='E2E 测试';
      document.getElementById('authForm').dispatchEvent(new Event('submit',{{cancelable:true,bubbles:true}}));
      'ok'""")
    time.sleep(1.2)
    err = ws.ev("document.getElementById('authError').textContent") or ""
    chk("弱密码被后端拒绝并提示", len(err) > 0, err[:60])

    # 正式提交：账号已存在则改走登录，两者都应关闭弹窗
    ws.ev(f"""
      document.getElementById('authEmail').value={json.dumps(email)};
      document.getElementById('authPassword').value={json.dumps(password)};
      document.getElementById('authName').value='E2E 测试';
      document.getElementById('authForm').dispatchEvent(new Event('submit',{{cancelable:true,bubbles:true}}));
      'ok'""")
    logged = ws.wait_for("document.getElementById('authModal').classList.contains('show') === false", timeout=15)
    if not logged:
        # 已注册过 -> 切成登录再试一次
        ws.ev("document.getElementById('tabLogin').click();'ok'")
        time.sleep(0.3)
        ws.ev(f"""
          document.getElementById('authEmail').value={json.dumps(email)};
          document.getElementById('authPassword').value={json.dumps(password)};
          document.getElementById('authForm').dispatchEvent(new Event('submit',{{cancelable:true,bubbles:true}}));
          'ok'""")
        logged = ws.wait_for("document.getElementById('authModal').classList.contains('show') === false", timeout=15)
    chk("注册/登录成功并关闭弹窗", logged is True)
    ws.wait_for("document.querySelector('.user-chip') !== null", timeout=10)
    uname = ws.ev("document.querySelector('.uname')?.textContent || ''")
    chk("顶栏显示用户名", len(uname) > 0, uname)
    chk("登录后隐藏匿名横幅",
        ws.ev("getComputedStyle(document.getElementById('authBanner')).display") == "none")

    # ── 4. 安装 ─────────────────────────────────────────────────────────
    ws.wait_for("document.getElementById('cOn').textContent", timeout=15)
    ws.ev("document.querySelector('#grid .inst[data-slug=\"welding-quality\"]').click();'ok'")
    ok = ws.wait_for("document.getElementById('cOn').textContent === '1'", timeout=15)
    chk("点击安装 -> 计数变 1", ok is True,
        ws.ev("document.getElementById('cOn').textContent"))
    chk("卡片变为已安装态", ws.ev(
        "document.querySelector('#grid .card[data-slug=\"welding-quality\"]').classList.contains('installed')") is True)
    chk("按钮文案变『卸载』", "卸载" in (ws.ev(
        "document.querySelector('#grid .inst[data-slug=\"welding-quality\"]').textContent") or ""))
    chk("pill 列表出现该技能",
        ws.wait_for("document.querySelectorAll('#pills .pill').length === 1", timeout=12) is True,
        ws.ev("document.querySelectorAll('#pills .pill').length"))
    log_txt = ws.ev("document.getElementById('log').textContent") or ""
    chk("日志记录了 install", "install" in log_txt)

    # ── 5. 服务端已落库（前端之外再验一次） ─────────────────────────────
    # 用页面内 fetch 带 Cookie 拿 refresh，再查 installed
    installed_api = ws.ev("""
      (async () => {
        const r = await fetch('/api/v1/skills/installed', {credentials:'include'});
        if (r.status !== 401) return {status:r.status, body: r.ok ? (await r.json()).length : null};
        return {status:401};
      })()
    """)
    chk("未带 access 令牌查已装 -> 401（证明写操作确实走鉴权）",
        isinstance(installed_api, dict) and installed_api.get("status") == 401, installed_api)

    # ── 6. 过滤 ─────────────────────────────────────────────────────────
    ws.ev("document.querySelector('#scope button[data-scope=\"installed\"]').click();'ok'")
    ok = ws.wait_for("document.querySelectorAll('#grid .card').length === 1", timeout=12)
    chk("『已安装』筛选只剩 1 张", ok is True,
        ws.ev("document.querySelectorAll('#grid .card').length"))

    ws.ev("document.querySelector('#scope button[data-scope=\"all\"]').click();'ok'")
    ws.wait_for("document.querySelectorAll('#grid .card').length === 55", timeout=12)

    ws.ev("document.querySelector('#cats button[data-cat=\"电池集群\"]').click();'ok'")
    ok = ws.wait_for("document.querySelectorAll('#grid .card').length === 6", timeout=12)
    chk("分类筛选『电池集群』= 6", ok is True,
        ws.ev("document.querySelectorAll('#grid .card').length"))

    ws.ev("document.querySelector('#cats button[data-cat=\"\"]').click();'ok'")
    ws.wait_for("document.querySelectorAll('#grid .card').length === 55", timeout=12)

    # 搜索走的是服务端
    ws.ev("var q=document.getElementById('q');q.value='焊接';q.dispatchEvent(new Event('input'));'ok'")
    ok = ws.wait_for("document.querySelectorAll('#grid .card').length > 0 && "
                     "document.querySelectorAll('#grid .card').length < 55", timeout=12)
    chk("搜索『焊接』走服务端收窄", ok is True,
        ws.ev("document.querySelectorAll('#grid .card').length"))
    ws.ev("var q=document.getElementById('q');q.value='';q.dispatchEvent(new Event('input'));'ok'")
    ws.wait_for("document.querySelectorAll('#grid .card').length === 55", timeout=12)

    # ── 7. 刷新页面 -> 会话与安装状态恢复 ───────────────────────────────
    ws.ev("location.reload();'ok'")
    time.sleep(3.0)
    ws.ev("window.__errs=[];'ok'")
    restored = ws.wait_for("document.querySelector('.user-chip') !== null", timeout=20)
    chk("刷新后仍登录（靠 HttpOnly Cookie 静默刷新）", restored is True)
    # 注意不能直接 wait_for("getElementById('cOn').textContent")：
    # '0' 也是非空字符串，wait_for 会立刻当成成功返回，起不到等待作用。
    cnt = ws.wait_for("document.getElementById('cOn').textContent === '1'", timeout=20)
    chk("刷新后安装状态恢复 = 1", cnt is True,
        ws.ev("document.getElementById('cOn').textContent"))
    chk("刷新后卡片仍为已安装", ws.wait_for(
        "document.querySelector('#grid .card[data-slug=\"welding-quality\"]')?.classList.contains('installed') === true",
        timeout=15) is True)
    chk("localStorage 未存令牌",
        ws.ev("Object.keys(localStorage).filter(k=>/token|jwt|auth/i.test(k)).length") == 0)

    # ── 8. 卸载 ─────────────────────────────────────────────────────────
    ws.ev("document.querySelector('#grid .inst[data-slug=\"welding-quality\"]').click();'ok'")
    ok = ws.wait_for("document.getElementById('cOn').textContent === '0'", timeout=15)
    chk("卸载后计数归 0", ok is True, ws.ev("document.getElementById('cOn').textContent"))
    chk("卡片回到未安装态", ws.ev(
        "document.querySelector('#grid .card[data-slug=\"welding-quality\"]')?.classList.contains('installed')") is False)

    # ── 9. 一键全装 / 清空 ──────────────────────────────────────────────
    # 55 个技能的批量操作在本机沙箱里要 10s 量级：沙箱把每次文件删除都转成一次
    # IPC 往返（约 40ms），165 个文件 + 55 个目录≈10s。超时按 90s 给足余量，
    # 避免把「环境慢」误判成「功能坏」。
    BULK_TIMEOUT = 90
    ws.ev("document.getElementById('installAll').click();'ok'")
    ok = ws.wait_for("document.getElementById('cOn').textContent === '55'", timeout=BULK_TIMEOUT)
    chk("一键安装全部 -> 55", ok is True, ws.ev("document.getElementById('cOn').textContent"))
    chk("pill 列表 55 条",
        ws.wait_for("document.querySelectorAll('#pills .pill').length === 55", timeout=30) is True,
        ws.ev("document.querySelectorAll('#pills .pill').length"))

    ws.ev("document.getElementById('clearAll').click();'ok'")
    ok = ws.wait_for("document.getElementById('cOn').textContent === '0'", timeout=BULK_TIMEOUT)
    chk("清空全部 -> 0", ok is True, ws.ev("document.getElementById('cOn').textContent"))

    # ── 10. 技能详情弹窗 ────────────────────────────────────────────────
    ws.ev("document.querySelector('#grid .card[data-slug=\"battery-coating\"] .link-btn').click();'ok'")
    opened = ws.wait_for("document.getElementById('detailModal').classList.contains('show')", timeout=12)
    chk("点『详情』打开弹窗", opened is True)
    # 弹窗是「先开框、后填内容」：详情接口返回前 dSlug 恒为空字符串。
    # 用 dSlug 落值当「异步渲染完成」的哨兵，否则读到的是半成品 DOM。
    ready = ws.wait_for("document.getElementById('dSlug').textContent === 'battery-coating'", timeout=20)
    chk("详情内容异步加载完成", ready is True,
        ws.ev("document.getElementById('dSlug').textContent"))
    chk("弹窗标题为技能名",
        ws.ev("document.getElementById('dName').textContent") == "电池涂布质量Agent",
        ws.ev("document.getElementById('dName').textContent"))
    chk("弹窗显示 slug", ws.ev("document.getElementById('dSlug').textContent") == "battery-coating")
    chk("弹窗显示优先级", ws.ev("document.getElementById('dPrio').textContent") == "P0")

    # 说明书页签：SKILL.md 被渲染成结构化内容
    # 渲染是接口回来之后一次性完成的，这里同样等到内容出现再数。
    md_headings = ws.wait_for(
        "document.querySelectorAll('#dBody .md .md-h').length >= 3"
        " ? document.querySelectorAll('#dBody .md .md-h').length : 0", timeout=12)
    chk("说明书渲染出标题层级", isinstance(md_headings, int) and md_headings >= 3, md_headings)
    md_tables = ws.ev("document.querySelectorAll('#dBody .md .md-t').length")
    chk("说明书渲染出表格", isinstance(md_tables, int) and md_tables >= 1, md_tables)
    chk("说明书正文非空", len((ws.ev("document.getElementById('dBody').textContent") or "").strip()) > 200)

    # front-matter 应被渲染成独立元数据块，而不是散成一串裸文本
    fm_rows = ws.ev("document.querySelectorAll('#dBody .md-fm .md-fm-row').length")
    chk("说明书把 front-matter 渲染成元数据块", isinstance(fm_rows, int) and fm_rows >= 4, fm_rows)
    fm_txt = ws.ev("document.querySelector('#dBody .md-fm')?.textContent || ''") or ""
    chk("元数据块保留 description 正文", "浆料粘度" in fm_txt, fm_txt[:70])
    chk("元数据块未残留裸的 YAML 记号", "description:" not in (
        ws.ev("document.getElementById('dBody').textContent") or ""))

    # 指标窗口页签
    ws.ev("document.querySelector('#dTabs button[data-dtab=\"metrics\"]').click();'ok'")
    time.sleep(0.4)
    chk("指标窗口 5 行", ws.ev("document.querySelectorAll('#dBody .md-t tbody tr').length") == 5,
        ws.ev("document.querySelectorAll('#dBody .md-t tbody tr').length"))
    mtext = ws.ev("document.getElementById('dBody').textContent") or ""
    chk("指标表含 LSL/USL/漂移窗口",
        "LSL" in mtext and "USL" in mtext and "漂移窗口" in mtext)

    # 根因规则页签
    ws.ev("document.querySelector('#dTabs button[data-dtab=\"rules\"]').click();'ok'")
    time.sleep(0.4)
    chk("根因规则 3 张卡", ws.ev("document.querySelectorAll('#dBody .rc').length") == 3,
        ws.ev("document.querySelectorAll('#dBody .rc').length"))
    chk("规则卡显示置信度", "0.88" in (ws.ev("document.getElementById('dBody').textContent") or ""))
    chk("规则卡显示建议动作", "复核浆料搅拌工艺" in (ws.ev("document.getElementById('dBody').textContent") or ""))

    # 文件清单页签
    ws.ev("document.querySelector('#dTabs button[data-dtab=\"files\"]').click();'ok'")
    time.sleep(0.4)
    fls = ws.ev("document.querySelectorAll('#dBody .fl li').length")
    chk("文件清单有条目", isinstance(fls, int) and fls > 3, fls)
    chk("文件清单标出 SKILL.md", "SKILL.md" in (ws.ev("document.getElementById('dBody').textContent") or ""))
    chk("弹窗底部显示源目录",
        (ws.ev("document.getElementById('dPath').textContent") or "").endswith("battery-coating"),
        ws.ev("document.getElementById('dPath').textContent"))

    # 详情弹窗内直接安装
    ws.ev("document.getElementById('dToggle').click();'ok'")
    ok = ws.wait_for("document.getElementById('cOn').textContent === '1'", timeout=15)
    chk("详情弹窗内可直接安装", ok is True, ws.ev("document.getElementById('cOn').textContent"))
    chk("详情按钮翻转为卸载", "卸载" in (ws.ev("document.getElementById('dToggle')?.textContent") or ""),
        ws.ev("document.getElementById('dToggle')?.textContent"))

    ws.ev("document.getElementById('closeDetail').click();'ok'")
    time.sleep(0.3)
    chk("关闭详情弹窗", ws.ev("document.getElementById('detailModal').classList.contains('show')") is False)

    # ── 11. 生效目录面板 ────────────────────────────────────────────────
    ws.ev("document.getElementById('actSection').scrollIntoView();'ok'")
    # 面板数据由 loadActivation() 异步拉取并整体重绘；滚动到位不代表数据已到。
    # 等到「生效数量」这一栏真正渲染出来，再断言，否则会读到上一轮的旧值。
    ws.wait_for("document.querySelectorAll('#actStats .act-stat').length === 4", timeout=15)
    root_val = ws.ev("document.getElementById('actRoot').value") or ""
    chk("生效面板回填根目录", len(root_val) > 3, root_val)
    badge = ws.wait_for("document.getElementById('actBadge').textContent === '1 个生效中'", timeout=15)
    chk("生效数量显示 1", badge is True,
        ws.ev("document.getElementById('actBadge').textContent"))
    chk("生效清单 1 个 pill", ws.ev("document.querySelectorAll('#actList .act-pill').length") == 1,
        ws.ev("document.querySelectorAll('#actList .act-pill').length"))
    chk("生效统计显示 copy 模式",
        "copy" in (ws.ev("document.getElementById('actStats').textContent") or ""))
    chk("生效统计显示来源为 .env 默认值",
        "默认值" in (ws.ev("document.getElementById('actStats').textContent") or ""))

    # 手工改生效目录 -> 保存并同步
    custom_root = tempfile.mkdtemp(prefix="e2e_act_")
    ws.ev(f"document.getElementById('actRoot').value={json.dumps(custom_root)};'ok'")
    ws.ev("document.getElementById('actSave').click();'ok'")
    ok = ws.wait_for("document.getElementById('actStats').textContent.includes('界面修改')", timeout=15)
    chk("保存后配置来源变为界面修改", ok is True,
        ws.ev("document.getElementById('actStats').textContent"))
    chk("改目录后仍为 1 个生效",
        ws.ev("document.getElementById('actBadge').textContent") == "1 个生效中",
        ws.ev("document.getElementById('actBadge').textContent"))
    chk("自定义目录已落盘 SKILL.md", any(Path(custom_root).rglob("SKILL.md")))

    # 重新同步（幂等）
    # actBadge 此刻本来就是「1 个生效中」，直接等它会立刻返回、等于没等，
    # 后面的断言就会跑在同步请求还没回来的时候。改为等日志里出现这条操作记录
    # ——它是在同步响应回来之后才写的，是可靠的完成信号。
    ws.ev("document.getElementById('actSync').click();'ok'")
    synced = ws.wait_for("document.getElementById('log').textContent.includes('重新同步')", timeout=25)
    chk("重新同步后仍 1 个生效", synced is True,
        ws.ev("document.getElementById('actBadge').textContent"))
    idx = sorted(Path(custom_root).rglob("ACTIVE_SKILLS.json"))
    chk("自定义目录生成了索引文件", len(idx) == 1, [str(p) for p in idx])
    if idx:
        data = json.loads(idx[0].read_text(encoding="utf-8"))
        chk("索引里恰好 1 条生效技能", data.get("count") == 1, data.get("count"))
        chk("索引记录的是 battery-coating",
            [s["slug"] for s in data.get("skills", [])] == ["battery-coating"],
            [s.get("slug") for s in data.get("skills", [])])

    # 清空输入 -> 回落默认目录
    ws.ev("document.getElementById('actRoot').value='';'ok'")
    ws.ev("document.getElementById('actSave').click();'ok'")
    ok = ws.wait_for("document.getElementById('actStats').textContent.includes('默认值')", timeout=15)
    chk("清空输入后回落 .env 默认目录", ok is True,
        ws.ev("document.getElementById('actStats').textContent"))

    # 清空本人生效产物
    ws.ev("document.getElementById('actPurge').click();'ok'")
    ok = ws.wait_for("document.getElementById('actBadge').textContent === '已就绪'", timeout=15)
    chk("清空产物后生效数归 0", ok is True,
        ws.ev("document.getElementById('actBadge').textContent"))
    chk("清空产物不影响安装记录（仍 1）",
        ws.ev("document.getElementById('cOn').textContent") == "1",
        ws.ev("document.getElementById('cOn').textContent"))

    # 清场，交给截图步骤重新安装
    ws.ev("document.getElementById('clearAll').click();'ok'")
    ws.wait_for("document.getElementById('cOn').textContent === '0'", timeout=BULK_TIMEOUT)

    # ── 12. 截图 ────────────────────────────────────────────────────────
    os.makedirs(SHOTS, exist_ok=True)
    ws.ev("document.getElementById('installAll').click();'ok'")
    # 必须等批量安装真正落库再截图，否则截到的是「装了一半」的画面
    ws.wait_for("document.getElementById('cOn').textContent === '55'", timeout=BULK_TIMEOUT)
    time.sleep(1.5)
    for name, expr, beyond in [
        ("app-01-hero", "window.scrollTo(0,0);'ok'", False),
        ("app-02-grid", "document.getElementById('grid').scrollIntoView();'ok'", False),
        ("app-03-panel", "document.getElementById('installPanel').scrollIntoView();'ok'", False),
        ("app-04-full", "window.scrollTo(0,0);'ok'", True),
    ]:
        ws.ev(expr)
        time.sleep(1.2)
        shot = ws.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": beyond})
        data = shot.get("result", {}).get("data")
        if data:
            with open(os.path.join(SHOTS, f"{name}.png"), "wb") as f:
                f.write(base64.b64decode(data))
            print("shot", name)

    # 详情弹窗截图（复用当前登录态与已安装列表）
    ws.ev("document.querySelector('#grid .card[data-slug=\"battery-coating\"] .link-btn').click();'ok'")
    time.sleep(2.4)
    shot = ws.call("Page.captureScreenshot", {"format": "png"})
    data = shot.get("result", {}).get("data")
    if data:
        with open(os.path.join(SHOTS, "app-06-detail.png"), "wb") as f:
            f.write(base64.b64decode(data))
        print("shot app-06-detail")

    ws.ev("document.querySelector('#dTabs button[data-dtab=\"metrics\"]').click();'ok'")
    time.sleep(1.0)
    shot = ws.call("Page.captureScreenshot", {"format": "png"})
    data = shot.get("result", {}).get("data")
    if data:
        with open(os.path.join(SHOTS, "app-07-detail-metrics.png"), "wb") as f:
            f.write(base64.b64decode(data))
        print("shot app-07-detail-metrics")

    ws.ev("document.getElementById('closeDetail').click();'ok'")
    time.sleep(0.6)

    # 生效目录面板截图
    ws.ev("document.getElementById('actSection').scrollIntoView();'ok'")
    time.sleep(1.4)
    shot = ws.call("Page.captureScreenshot", {"format": "png"})
    data = shot.get("result", {}).get("data")
    if data:
        with open(os.path.join(SHOTS, "app-08-activation.png"), "wb") as f:
            f.write(base64.b64decode(data))
        print("shot app-08-activation")

    # 弹窗截图
    ws.ev("document.getElementById('clearAll').click();'ok'")
    time.sleep(1.5)
    if ws.ev("document.getElementById('logoutBtn') !== null"):
        ws.ev("document.getElementById('logoutBtn').click();'ok'")
    else:
        ws.ev("document.getElementById('openAuth').click();'ok'")
        time.sleep(0.6)
        ws.ev("document.getElementById('tabLogin').click();'ok'")
        time.sleep(0.4)
    time.sleep(2.0)
    chk("登出后回到匿名态", ws.ev("document.querySelector('.user-chip') === null") is True)
    ws.ev("document.getElementById('openAuth').click();'ok'")
    time.sleep(0.8)
    shot = ws.call("Page.captureScreenshot", {"format": "png"})
    data = shot.get("result", {}).get("data")
    if data:
        with open(os.path.join(SHOTS, "app-05-login.png"), "wb") as f:
            f.write(base64.b64decode(data))
        print("shot app-05-login")

    # ── 11. 控制台错误 ──────────────────────────────────────────────────
    errs = ws.ev("window.__errs || []") or []
    chk("页面无未捕获错误", len(errs) == 0, errs[:3])

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n==== TOTAL {passed}/{len(RESULTS)} PASS ====")
    for n, ok, e in RESULTS:
        if not ok:
            print("  FAILED:", n, "->", e)

    try:
        ws.call("Browser.close")
    except Exception:
        pass
    proc.terminate()
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())

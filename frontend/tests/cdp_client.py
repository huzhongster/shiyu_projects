# -*- coding: utf-8 -*-
"""极简 Chrome DevTools Protocol (CDP) 客户端 —— 纯标准库实现，跨平台。

为什么自带一份
--------------
前端 E2E 需要驱动一个真实浏览器（截图/求值/读控制台），但项目不希望引入 Selenium /
Playwright 之类的重依赖。本模块用 ``socket`` 手写 RFC6455 WebSocket 客户端，
直接与 Chrome 的调试端口对话，零第三方依赖。

对外 API
--------
::

    find_chrome()                       -> str | None        # 定位 Chrome/Chromium 可执行文件
    launch(chrome, port, profile, ...)  -> subprocess.Popen  # 以调试端口启动浏览器
    connect(port, ...)                  -> CDP               # 连接并启用 Page/Runtime/Log
    wait_for(pred, timeout=...)         -> bool              # 轮询直到条件为真

``CDP`` 实例：
::

    cdp.call("Page.navigate", {"url": ...})   # 原始协议调用（返回 result 字典）
    cdp.eval("document.title")                # 求值（returnByValue，返回 Python 值）
    cdp.drain()                               # 清空已收集的错误
    cdp.console_errors()                      # 收集到的 console.error / 未捕获异常
    cdp.ws                                    # 底层 WebSocket（提供 .close()）

环境变量
--------
* ``CDP_CHROME``：显式指定浏览器可执行文件路径。
* ``CDP_HEADLESS``：``0`` 关闭无头模式（默认在无 ``DISPLAY`` 时启用无头）。
"""
from __future__ import annotations

import base64
import glob
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

__all__ = ["WebSocket", "CDP", "find_chrome", "launch", "connect", "wait_for",
           "DEMO_BASE", "service_env", "guard_write_target"]


# ------------------------------------------------------- 写保护（演示库护栏）
DEMO_BASE = "http://127.0.0.1:8710"

WRITE_GUARD_HINT = (
    "该套件会写库（改任务状态 / 新建删除任务 / 确认与恢复告警 …）。\n"
    "  历史上曾发生：后端冒烟测试直连 8710 演示库，把 GR3 投成 6 票 Go 并归档。\n"
    "选一个：\n"
    "  1) 推荐：`cd frontend && python run_e2e.py`（自动起临时库 + 临时服务）；\n"
    "  2) 确实要打真实服务：显式加 --allow-write（或环境变量 SMOKE_ALLOW_WRITE=1）。"
)


def service_env(base: str, *, timeout: int = 5) -> str | None:
    """读取被测服务的 ``APP_ENV``（``/health`` 暴露）；不可达时返回 ``None``。"""
    try:
        with urllib.request.urlopen(base + "/health", timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")).get("env")
    except Exception:  # noqa: BLE001 —— 网络异常一律视为「无法确认」
        return None


def guard_write_target(base: str, *, allow_write: bool = False,
                       script: str = "e2e") -> bool:
    """拦截「写操作测试直连非测试服务」的情形。

    判据是服务自报的 ``APP_ENV``：``harness.TestServer`` 起的临时服务固定为
    ``test``，演示库服务为 ``development``。用环境标识而不是端口号，是为了避免
    「演示库换个端口跑」就绕过保护。

    返回 ``True`` 表示可以继续；``False`` 表示调用方应直接退出（返回码 2）。
    """
    if allow_write or os.environ.get("SMOKE_ALLOW_WRITE") == "1":
        print("[写保护] 已显式放行（--allow-write / SMOKE_ALLOW_WRITE=1），"
              "目标 %s 允许写入。" % base)
        return True

    env = service_env(base)
    if env == "test":
        return True

    label = "不可达（无法确认是否演示库）" if env is None else "APP_ENV=%r" % env
    print("[写保护] 拒绝执行：%s 目标 %s 不是临时测试服务（%s）。"
          % (script, base, label), file=sys.stderr)
    print("  " + WRITE_GUARD_HINT.replace("\n", "\n  "), file=sys.stderr)
    return False


# ---------------------------------------------------------------- WebSocket
class WebSocket:
    """最小可用的 RFC6455 客户端（仅需与 CDP 通信的能力）。

    支持：文本帧收发、分片重组、ping/pong 应答、close 帧。
    """

    def __init__(self, url: str, timeout: float = 30.0) -> None:
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("ws", "wss"):
            raise ValueError(f"不是 WebSocket URL: {url!r}")
        if u.scheme == "wss":
            raise ValueError("暂不支持 wss（本地调试端口无需 TLS）")
        host = u.hostname or "127.0.0.1"
        port = u.port or 80
        path = u.path or "/"
        if u.query:
            path += "?" + u.query

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(handshake.encode())

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket 握手失败：连接被对方关闭")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101" not in status:
            raise ConnectionError(f"WebSocket 握手被拒：{status.decode('latin1')}")
        self._buf = rest
        self._send_lock = threading.Lock()

    # ------------------------------------------------------------ 底层读写
    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("WebSocket 连接已关闭")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def recv(self) -> str | None:
        """读取一条完整文本消息；连接关闭时返回 ``None``。"""
        fragments = b""
        while True:
            b1, b2 = self._read_exact(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            masked = b2 & 0x80
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else b""
            payload = self._read_exact(length) if length else b""
            if masked:
                payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))

            if opcode == 0x8:  # close
                self._close_sock()
                return None
            if opcode == 0x9:  # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # pong
                continue
            fragments += payload
            if fin:
                return fragments.decode("utf-8", "replace")

    def send(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        masked = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
        with self._send_lock:
            self.sock.sendall(bytes(header) + masked)

    def _close_sock(self) -> None:
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        try:
            self._send_frame(0x8, b"")
        except Exception:  # noqa: BLE001
            pass
        self._close_sock()


# ---------------------------------------------------------------------- CDP
class CDP:
    """CDP 会话：后台线程持续读帧，同步方法按 id 等待响应。"""

    def __init__(self, ws_url: str, timeout: float = 30.0) -> None:
        self.ws = WebSocket(ws_url, timeout=timeout)
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict]] = {}
        self._events: list[dict] = []
        self._errors: list[str] = []
        self._id = 0
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    # ------------------------------------------------------------ 读循环
    def _read_loop(self) -> None:
        while not self._closed:
            try:
                raw = self.ws.recv()
            except Exception:  # noqa: BLE001
                break
            if raw is None:
                break
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            mid = msg.get("id")
            if mid is not None:
                with self._lock:
                    item = self._pending.pop(mid, None)
                if item:
                    ev, box = item
                    if "error" in msg:
                        box["error"] = msg["error"]
                    else:
                        box["result"] = msg.get("result")
                    ev.set()
                continue
            self._on_event(msg)
        self._closed = True

    def _on_event(self, msg: dict) -> None:
        with self._lock:
            self._events.append(msg)
            method = msg.get("method")
            params = msg.get("params") or {}
            if method == "Runtime.exceptionThrown":
                d = params.get("exceptionDetails") or {}
                text = (d.get("exception") or {}).get("description") or d.get("text") or ""
                if text:
                    self._errors.append(str(text).splitlines()[0])
            elif method == "Runtime.consoleAPICalled" and params.get("type") in ("error", "assert"):
                parts = []
                for a in params.get("args") or []:
                    v = a.get("value")
                    parts.append(str(v) if v is not None else (a.get("description") or ""))
                self._errors.append(" ".join(p for p in parts if p))
            elif method == "Log.entryAdded":
                e = params.get("entry") or {}
                if e.get("level") == "error":
                    self._errors.append(str(e.get("text") or ""))

    # ------------------------------------------------------------ 同步调用
    def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
        if self._closed:
            raise RuntimeError("CDP 连接已关闭")
        with self._send_lock:
            self._id += 1
            mid = self._id
            ev = threading.Event()
            box: dict = {}
            with self._lock:
                self._pending[mid] = (ev, box)
            self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        if not ev.wait(timeout):
            with self._lock:
                self._pending.pop(mid, None)
            raise TimeoutError(f"CDP 调用超时：{method}")
        if "error" in box:
            raise RuntimeError(f"CDP {method} 返回错误：{box['error']}")
        return box.get("result") or {}

    def eval(self, expression: str, *, await_promise: bool = True,
             timeout: float = 30.0):
        """在页面中求值并返回可序列化结果（returnByValue）。"""
        res = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": await_promise,
            "userGesture": True,
        }, timeout=timeout) or {}
        if res.get("exceptionDetails"):
            det = json.dumps(res["exceptionDetails"], ensure_ascii=False)
            raise RuntimeError("JS 求值异常：" + det[:400])
        return (res.get("result") or {}).get("value")

    def drain(self) -> None:
        """清空已收集的错误列表（保留事件缓冲）。"""
        with self._lock:
            self._errors.clear()
            self._events.clear()

    def console_errors(self) -> list[str]:
        with self._lock:
            return list(self._errors)

    def close(self) -> None:
        self._closed = True
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------- 工具函数
def _candidate_paths() -> list[str]:
    cands: list[str] = []
    for env in ("CDP_CHROME", "CHROME_BIN", "CHROME_PATH", "GOOGLE_CHROME_SHIM"):
        v = os.environ.get(env)
        if v:
            cands.append(v)
    for name in ("google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "chrome", "microsoft-edge", "msedge"):
        p = shutil.which(name)
        if p:
            cands.append(p)
    # Playwright 下载的 Chromium（CI/容器里常见）
    cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or os.path.expanduser("~/.cache/ms-playwright")
    for pat in ("chromium-*/chrome-linux*/chrome",
                "chromium_headless_shell-*/chrome-linux*/headless_shell",
                "chromium-*/chrome-win*/chrome.exe",
                "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium"):
        cands.extend(sorted(glob.glob(os.path.join(cache, pat)), reverse=True))
    # 常见安装路径
    if sys.platform == "darwin":
        cands += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    elif os.name == "nt":
        cands += [
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        ]
    else:
        cands += ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
                  "/snap/bin/chromium"]
    return cands


def find_chrome() -> str | None:
    """返回可用的 Chrome/Chromium 可执行文件路径，找不到返回 ``None``。"""
    for c in _candidate_paths():
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def launch(chrome: str, port: int, profile: str, size: str = "1600,1050",
           *, headless: bool | None = None, url: str = "about:blank") -> subprocess.Popen:
    """以调试端口启动浏览器（默认无头；有 ``DISPLAY`` 或 ``CDP_HEADLESS=0`` 时打开窗口）。"""
    if headless is None:
        headless = not os.environ.get("DISPLAY")
        if os.environ.get("CDP_HEADLESS") == "0":
            headless = False
    args = [
        chrome,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        f"--window-size={size}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--no-sandbox",
        "--remote-allow-origins=*",
    ]
    if headless:
        args.append("--headless=new")
    args.append(url)
    return subprocess.Popen(
        args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=(os.name != "nt"),
    )


def _page_ws_url(port: int, timeout: float) -> str:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/json", timeout=3
            ) as r:
                targets = json.loads(r.read().decode("utf-8"))
            pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if pages:
                return pages[0]["webSocketDebuggerUrl"]
        except Exception as e:  # noqa: BLE001
            last_err = e
        time.sleep(0.3)
    raise TimeoutError(f"连接调试端口 {port} 超时：{last_err}")


def connect(port: int, timeout: float = 20.0) -> CDP:
    """连接调试端口并启用 Page / Runtime / Log 域。"""
    cdp = CDP(_page_ws_url(port, timeout))
    cdp.call("Page.enable")
    cdp.call("Runtime.enable")
    try:
        cdp.call("Log.enable")
    except Exception:  # noqa: BLE001
        pass
    return cdp


def wait_for(pred, timeout: float = 15.0, interval: float = 0.2) -> bool:
    """轮询 ``pred()`` 直到返回真值；期间吞掉异常（导航中上下文销毁等）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if pred():
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(interval)
    try:
        return bool(pred())
    except Exception:  # noqa: BLE001
        return False

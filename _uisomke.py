import json, os, subprocess, sys, time, urllib.request, urllib.error, base64, hashlib, socket, struct, threading

CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"
PAGE = "file:///D:/workbuddy_workplace/agent市场创建任务/skill-market/index.html"
PORT = 9333
PROFILE = r"C:/Users/74755/AppData/Local/Temp/skillhub-cdp"

# --- minimal websocket client (stdlib only) ---
class WS:
    def __init__(self, url):
        from urllib.parse import urlparse
        u = urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        assert b"101" in buf.split(b"\r\n")[0], buf[:200]
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self._id = 0

    def _recv_exact(self, n):
        while len(self.buf) < n:
            d = self.sock.recv(65536)
            if not d:
                raise EOFError("socket closed")
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, payload):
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
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(hdr) + masked)

    def recv(self):
        while True:
            b0, b1 = self._recv_exact(2)
            op = b0 & 0x0F
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._recv_exact(8))[0]
            payload = self._recv_exact(ln)
            if op == 0x1:
                return payload.decode("utf-8", "replace")
            if op == 0x8:
                raise EOFError("ws closed")
            if op == 0x9:
                continue

    def call(self, method, params=None):
        self._id += 1
        mid = self._id
        self.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.recv())
            if msg.get("id") == mid:
                return msg

    def ev(self, expr):
        r = self.call("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": True})
        res = r.get("result", {})
        if "exceptionDetails" in res:
            raise RuntimeError(json.dumps(res["exceptionDetails"], ensure_ascii=False)[:600])
        return res.get("result", {}).get("value")


def http_json(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=10) as f:
        return json.load(f)


def main():
    proc = subprocess.Popen([
        CHROME, "--headless=new", f"--remote-debugging-port={PORT}",
        f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check",
        "--disable-gpu", "--allow-file-access-from-files",
        "--window-size=1440,2600", PAGE,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    ws_url = None
    for _ in range(60):
        try:
            tabs = http_json("/json")
            for t in tabs:
                if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                    ws_url = t["webSocketDebuggerUrl"]; break
            if ws_url: break
        except Exception:
            pass
        time.sleep(0.5)
    if not ws_url:
        print("FAIL: chrome devtools not reachable"); proc.kill(); return 1

    ws = WS(ws_url)
    ws.call("Runtime.enable")
    time.sleep(2.0)

    results = []
    def chk(name, cond, extra=""):
        results.append((name, bool(cond), extra))
        print(("PASS " if cond else "FAIL ") + name + (("  -> " + str(extra)) if extra else ""))

    # reset persisted state for deterministic run
    ws.ev("try{localStorage.clear()}catch(e){}; location.reload(); 'ok'")
    time.sleep(2.5)

    total = ws.ev("document.querySelectorAll('#grid .card').length")
    chk("grid renders 55 cards", total == 55, total)

    feat = ws.ev("document.querySelectorAll('#featGrid .feat').length")
    chk("featured row renders 6 cards", feat == 6, feat)

    cats = ws.ev("document.querySelectorAll('#cats button').length")
    chk("category chips = 12 + 全部", cats == 13, cats)

    chk("initial installed count = 0", ws.ev("document.getElementById('cOn').textContent") == "0")

    # --- install one skill ---
    ws.ev("document.querySelector('#grid .card[data-slug=\"welding-quality\"] .inst').click(); 'ok'")
    time.sleep(0.35)
    chk("after install: count = 1", ws.ev("document.getElementById('cOn').textContent") == "1",
        ws.ev("document.getElementById('cOn').textContent"))
    chk("card marked installed", ws.ev(
        "document.querySelector('#grid .card[data-slug=\"welding-quality\"]').classList.contains('installed')"))
    chk("button label switched to 卸载", "卸载" in (ws.ev(
        "document.querySelector('#grid .card[data-slug=\"welding-quality\"] .inst').textContent") or ""))
    chk("pill added to installed list", ws.ev(
        "document.querySelectorAll('#pills .pill').length") == 1)
    chk("log recorded install", "install" in (ws.ev("document.getElementById('log').textContent") or ""))
    chk("localStorage persisted 1", ws.ev("JSON.parse(localStorage.getItem('skillhub.installed.v1')||'[]').length") == 1)

    # --- filtering: installed only ---
    ws.ev("document.querySelector('#scope button[data-v=\"on\"]').click(); 'ok'")
    time.sleep(0.3)
    chk("scope=on filters to 1 card", ws.ev("document.querySelectorAll('#grid .card').length") == 1,
        ws.ev("document.querySelectorAll('#grid .card').length"))

    ws.ev("document.querySelector('#scope button[data-v=\"off\"]').click(); 'ok'")
    time.sleep(0.3)
    chk("scope=off filters to 54 cards", ws.ev("document.querySelectorAll('#grid .card').length") == 54,
        ws.ev("document.querySelectorAll('#grid .card').length"))

    ws.ev("document.querySelector('#scope button[data-v=\"all\"]').click(); 'ok'")
    time.sleep(0.25)

    # --- search ---
    ws.ev("var q=document.getElementById('q'); q.value='焊接'; q.dispatchEvent(new Event('input')); 'ok'")
    time.sleep(0.3)
    n = ws.ev("document.querySelectorAll('#grid .card').length")
    chk("search 焊接 narrows result", 0 < n < 55, n)
    ws.ev("var q=document.getElementById('q'); q.value=''; q.dispatchEvent(new Event('input')); 'ok'")
    time.sleep(0.25)

    # --- category filter ---
    ws.ev("document.querySelector('#cats button[data-cat=\"电池集群\"]').click(); 'ok'")
    time.sleep(0.3)
    chk("category 电池集群 filters to 6", ws.ev("document.querySelectorAll('#grid .card').length") == 6,
        ws.ev("document.querySelectorAll('#grid .card').length"))
    ws.ev("document.querySelector('#cats button[data-cat=\"全部\"]').click(); 'ok'")
    time.sleep(0.25)

    # --- uninstall ---
    ws.ev("document.querySelector('#grid .card[data-slug=\"welding-quality\"] .inst').click(); 'ok'")
    time.sleep(0.35)
    chk("after uninstall: count = 0", ws.ev("document.getElementById('cOn').textContent") == "0",
        ws.ev("document.getElementById('cOn').textContent"))
    chk("card no longer installed", not ws.ev(
        "document.querySelector('#grid .card[data-slug=\"welding-quality\"]').classList.contains('installed')"))
    chk("log recorded remove", "remove" in (ws.ev("document.getElementById('log').textContent") or ""))

    # --- install all ---
    ws.ev("document.getElementById('installAll').click(); 'ok'")
    time.sleep(0.6)
    chk("install all -> 55", ws.ev("document.getElementById('cOn').textContent") == "55",
        ws.ev("document.getElementById('cOn').textContent"))
    chk("all 55 pills shown", ws.ev("document.querySelectorAll('#pills .pill').length") == 55,
        ws.ev("document.querySelectorAll('#pills .pill').length"))

    # --- pill remove ---
    ws.ev("document.querySelector('#pills .pill button').click(); 'ok'")
    time.sleep(0.4)
    chk("pill × removes -> 54", ws.ev("document.getElementById('cOn').textContent") == "54",
        ws.ev("document.getElementById('cOn').textContent"))

    # --- clear all ---
    ws.ev("document.getElementById('clearAll').click(); 'ok'")
    time.sleep(0.5)
    chk("clear all -> 0", ws.ev("document.getElementById('cOn').textContent") == "0",
        ws.ev("document.getElementById('cOn').textContent"))

    # --- persistence across reload ---
    ws.ev("document.querySelector('#grid .card[data-slug=\"apqp-project\"] .inst').click(); 'ok'")
    time.sleep(0.35)
    ws.ev("location.reload(); 'ok'")
    time.sleep(2.5)
    chk("state survives reload", ws.ev("document.getElementById('cOn').textContent") == "1",
        ws.ev("document.getElementById('cOn').textContent"))
    chk("reloaded card still installed", ws.ev(
        "document.querySelector('#grid .card[data-slug=\"apqp-project\"]').classList.contains('installed')"))

    # --- console errors ---
    errs = ws.ev("(window.__errs||[]).length")
    chk("no captured page errors", errs == 0, errs)

    # screenshots
    os.makedirs("skill-market/shots", exist_ok=True)
    ws.ev("try{localStorage.clear()}catch(e){}; location.reload(); 'ok'")
    time.sleep(2.5)
    for name, expr in [
        ("01-hero", "window.scrollTo(0,0); 'ok'"),
        ("02-grid", "document.getElementById('grid').scrollIntoView(); 'ok'"),
        ("03-panel", "document.getElementById('installPanel').scrollIntoView(); 'ok'"),
    ]:
        ws.ev(expr); time.sleep(1.0)
        shot = ws.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        data = shot.get("result", {}).get("data")
        if data:
            with open(f"skill-market/shots/{name}.png", "wb") as f:
                f.write(base64.b64decode(data))
            print("shot", name, "ok")

    # full page screenshot of marketplace state
    ws.ev("document.getElementById('installAll').click(); 'ok'")
    time.sleep(0.6)
    ws.ev("window.scrollTo(0,0); 'ok'")
    time.sleep(0.6)
    shot = ws.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True})
    data = shot.get("result", {}).get("data")
    if data:
        with open("skill-market/shots/04-full-installed.png", "wb") as f:
            f.write(base64.b64decode(data))
        print("shot 04-full-installed ok")

    ws.ev("try{localStorage.clear()}catch(e){}; 'ok'")

    passed = sum(1 for _, o, _ in results if o)
    print("\n==== TOTAL %d/%d PASS ====" % (passed, len(results)))
    for n, o, e in results:
        if not o:
            print("  FAILED:", n, e)
    try:
        ws.call("Browser.close")
    except Exception:
        pass
    proc.terminate()
    return 0 if passed == len(results) else 1


sys.exit(main())

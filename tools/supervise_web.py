#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/supervise_web.py —— 前端/后端服务的常驻守护进程（自带看门狗）。

做三件事：
  1. 以**后台子进程**方式拉起每个服务（``start_new_session=True`` + 日志重定向，
     等价于 nohup，但不依赖 shell，父子关系清晰便于回收进程组）；
  2. 每 ``POLL_SEC`` 秒巡检：进程存活 **且** HTTP 健康检查通过；
     进程退出 / 端口无响应 → 指数退避重启（2s→4s→…→30s，稳定 60s 后归零）；
  3. 把状态写进 ``log/supervisor_state.json``，供 ``status`` 子命令与人工排障。

受管服务（改端口只改这里）
    api   ``server.py``            → http://127.0.0.1:8012/health        工作目录=项目根
    web   ``vite --port 5174``     → http://127.0.0.1:5174/              工作目录=fronted/jac_poc_web

用法
    python tools/supervise_web.py start     # 后台常驻（nohup 语义，立即返回）
    python tools/supervise_web.py --env prod start   # 以生产环境启动（默认 test）
    python tools/supervise_web.py run       # 前台跑（调试守护逻辑本身）
    python tools/supervise_web.py status    # 看状态 / 最近日志尾巴
    python tools/supervise_web.py stop      # 停服务 + 停守护
    python tools/supervise_web.py restart

环境（test / prod）
    ``--env`` 可写在子命令前后；缺省取 ``JAC_ENV``，再缺省为 ``test``。
    环境会写进 ``log/supervisor_state.json`` 并传给 api 子进程
    （``server.py --env {env}``，子进程再据此选 ``.env.{env}`` 与
    ``config/env/{env}/``）。**重启才生效**：运行中的服务不会自动换环境。

为什么用 ``ss`` 抢端口而不是直接 blame
    上一次崩溃可能留下僵尸监听者，新进程 bind 会 EADDRINUSE 然后无限重启。
    ``start`` 时先把端口上的旧监听者收掉（``--keep-port`` 可关闭），
    保证"守护进程拉起的进程 = 端口真正的 owner"。

单实例保证
    ``log/supervisor.lock`` 上 ``flock``；第二个实例直接退出（不会双份重启打架）。
"""
from __future__ import annotations

import errno
import fcntl
import contextlib
import json
import os
import re
import signal
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "log"
LOG_DIR.mkdir(exist_ok=True)
#: 统一日志目录（按服务+日期命名）；状态/pid/lock 仍留在 log/
LOGS_DIR = ROOT / "logs"
LOGS_DIR.mkdir(exist_ok=True)
PID_FILE = LOG_DIR / "supervisor.pid"
LOCK_FILE = LOG_DIR / "supervisor.lock"
STATE_FILE = LOG_DIR / "supervisor_state.json"
SELF_LOG = LOGS_DIR / "supervisor.log"  # 兼容旧引用；实际按日期写

PY = os.environ.get("JAC_PY") or "/root/anaconda3/envs/shiyu/bin/python"
WEB_DIR = ROOT / "fronted" / "jac_poc_web"
NODE = os.environ.get("JAC_NODE") or "node"
_WEB_TLS_CERT = Path(os.environ.get("VITE_HTTPS_CERT") or "/etc/ssl/jac-auth/fullchain.pem")
_WEB_TLS_KEY = Path(os.environ.get("VITE_HTTPS_KEY") or "/etc/ssl/jac-auth/privkey.pem")
_WEB_HTTPS = _WEB_TLS_CERT.is_file() and _WEB_TLS_KEY.is_file()


# ---------------------------------------------------------------- 运行环境
# 环境必须在构造 SERVICES **之前** 定下来：api 的 argv 要带上 --env，
# 子进程据此选择 .env.{env} 与 config/env/{env}/ 下的配置。
sys.path.insert(0, str(ROOT / "skills" / "_shared"))
import jac_paths  # noqa: E402  —— 路径解析的单一真相源


def _env_from_argv(argv: list[str]) -> str | None:
    """从命令行里挖 ``--env X`` / ``--env=X``（位置无关）。"""
    for i, tok in enumerate(argv):
        if tok == "--env" and i + 1 < len(argv):
            return argv[i + 1]
        if tok.startswith("--env="):
            return tok.split("=", 1)[1]
    return None


_RAW_ENV = _env_from_argv(sys.argv[1:])
try:
    ENV = jac_paths.resolve_env(_RAW_ENV)
except ValueError as _exc:  # 未知环境名
    sys.exit(f"[FATAL] {_exc}")
# 写回环境变量：spawn() 里的 env=os.environ 会把它带给每个子进程（含 vite）。
os.environ["JAC_ENV"] = ENV

POLL_SEC = 5.0
#: 启动宽限：这段时间内健康检查失败不算故障（首次预打包 / 建连都要时间）
GRACE_SEC = float(os.environ.get("JAC_GRACE_SEC", "90"))
#: 连续健康检查失败多少次才判定"假活"
FAIL_THRESHOLD = 3
BACKOFF = [2, 4, 8, 15, 30]
STABLE_SEC = 60.0


def _dated_service_log(name: str) -> Path:
    """子进程输出捕获文件：api 用 api-console-，web 用 web-，按启动日期命名。"""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    date_text = time.strftime("%Y%m%d")
    prefix = "api-console" if name == "api" else name
    return LOGS_DIR / f"{prefix}-{date_text}.log"


@dataclass
class Service:
    name: str
    argv: list[str]
    cwd: Path
    health_url: str
    port: int
    tag: str
    # ── 运行时状态 ──
    proc: subprocess.Popen | None = None
    started_at: float = 0.0
    restarts: int = 0
    fails: int = 0
    last_error: str = ""
    next_start: float = 0.0
    log_path: Path = field(init=False)

    def __post_init__(self) -> None:
        self.log_path = _dated_service_log(self.name)

    # ── 进程 ──
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def spawn(self) -> None:
        # 重新计算日志名：跨日重启会自然滚到新日期的文件
        self.log_path = _dated_service_log(self.name)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.log_path, "ab", buffering=0)
        fh.write(
            f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start "
            f"{self.name} (restart #{self.restarts}) =====\n".encode()
        )
        env = os.environ.copy()
        env.setdefault("PYTHONUNBUFFERED", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        # 受管进程：文件日志为主，控制台只留 WARNING+（减少与 api 文件重复）
        env["JAC_SUPERVISED"] = "1"
        env.setdefault("JAC_LOG_DIR", str(LOGS_DIR))
        env.setdefault("JAC_LOG_CONSOLE_LEVEL", "WARNING")
        log(
            f"[spawn] {self.name} | port={self.port} restart=#{self.restarts}"
        )
        try:
            self.proc = subprocess.Popen(
                self.argv,
                cwd=str(self.cwd),
                stdout=fh,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                start_new_session=True,  # 独立进程组：killpg 能连子进程一起收掉
            )
        except Exception as exc:
            log(f"[error] 启动 {self.name} 失败 | error={type(exc).__name__}")
            raise
        finally:
            with contextlib.suppress(Exception):
                fh.close()
        self.started_at = time.time()
        self.fails = 0
        log(f"[start] {self.name} pid={self.proc.pid} → {self.health_url}")

    def kill(self, why: str) -> None:
        if self.proc is None:
            return
        pid = self.proc.pid
        log(f"[kill ] {self.name} pid={pid}: {why}")
        for sig, wait in ((signal.SIGTERM, 8.0), (signal.SIGKILL, 4.0)):
            if self.proc.poll() is not None:
                break
            try:
                os.killpg(os.getpgid(pid), sig)
            except (ProcessLookupError, PermissionError):
                pass
            deadline = time.time() + wait
            while time.time() < deadline and self.proc.poll() is None:
                time.sleep(0.2)
        try:
            self.proc.wait(timeout=1)
        except Exception:  # noqa: BLE001
            pass

    # ── 健康 ──
    def healthy(self) -> bool:
        try:
            req = urllib.request.Request(self.health_url, method="GET")
            kwargs = {"timeout": 4}
            if self.health_url.startswith("https://"):
                # 本机探活使用部署证书；自签证书不应导致守护进程误判服务已死。
                kwargs["context"] = ssl._create_unverified_context()
            with urllib.request.urlopen(req, **kwargs) as resp:
                return 200 <= resp.status < 400
        except (urllib.error.URLError, OSError, ValueError):
            return False


SERVICES: list[Service] = [
    Service(
        name="api",
        # --env 显式传给 server.py：它自己也会读 JAC_ENV，但显式参数
        # 让「重启后到底跑哪个环境」在 ps 输出里可查，排障时少走一步。
        argv=[PY, "server.py", "--env", ENV],
        cwd=ROOT,
        health_url="http://127.0.0.1:8012/health",
        port=8012,
        tag="后端 API",
    ),
    Service(
        name="web",
        argv=[NODE, "node_modules/vite/bin/vite.js", "--config", "vite.5174.config.mjs"],
        cwd=WEB_DIR,
        health_url=("https://127.0.0.1:5174/" if _WEB_HTTPS else "http://127.0.0.1:5174/"),
        port=5174,
        tag="前端 Vite",
    ),
]


def log(msg: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        path = LOGS_DIR / f"supervisor-{time.strftime('%Y%m%d')}.log"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        with contextlib.suppress(OSError):
            os.chmod(path, 0o640)
        with os.fdopen(fd, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- 端口/进程工具
def listen_pids(port: int) -> set[int]:
    """谁在监听这个端口（``ss`` 优先，``lsof`` 兜底）。"""
    pids: set[int] = set()
    try:
        out = subprocess.run(
            ["ss", "-lptnH", f"sport = :{port}"],
            capture_output=True, text=True, timeout=5,
        ).stdout
        pids |= {int(m) for m in re.findall(r"pid=(\d+)", out)}
    except (FileNotFoundError, subprocess.SubprocessError, ValueError):
        pass
    if not pids:
        try:
            out = subprocess.run(
                ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
                capture_output=True, text=True, timeout=5,
            ).stdout
            pids |= {int(x) for x in out.split() if x.strip().isdigit()}
        except (FileNotFoundError, subprocess.SubprocessError):
            pass
    return pids


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def take_over(port: int, keep: bool) -> None:
    """收掉端口上的旧监听者，避免新进程 EADDRINUSE 无限重启。"""
    pids = listen_pids(port)
    if not pids:
        return
    if keep:
        log(f"[port ] {port} 已被 {sorted(pids)} 占用，--keep-port 指定保留")
        return
    for pid in pids:
        if pid == os.getpid():
            continue
        log(f"[port ] 回收 {port} 上的旧监听者 pid={pid}")
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue
        except PermissionError:
            log(f"[warn ] 无权结束 pid={pid}，将等它自己退出")
            continue
        deadline = time.time() + 8
        while time.time() < deadline and pid in listen_pids(port):
            time.sleep(0.3)
        if pid in listen_pids(port):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            time.sleep(0.5)


# ---------------------------------------------------------------- 状态落盘
def write_state(supervisor_pid: int) -> None:
    payload = {
        "supervisor_pid": supervisor_pid,
        "env": ENV,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "services": [
            {
                "name": s.name,
                "tag": s.tag,
                "port": s.port,
                "pid": s.proc.pid if s.proc else None,
                "alive": s.alive(),
                "healthy": s.healthy(),
                "restarts": s.restarts,
                "uptime_s": round(time.time() - s.started_at, 1) if s.alive() else 0,
                "last_error": s.last_error,
                "log": str(s.log_path),
            }
            for s in SERVICES
        ],
    }
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


# ---------------------------------------------------------------- 主循环
def _tick(svc: Service, now: float) -> None:
    """单个服务一轮巡检：假活检测 → 退出检测 → 按退避重启。"""
    if svc.alive():
        # 1) 假活检测：进程在但 HTTP 不响应
        if now - svc.started_at > GRACE_SEC:
            if svc.healthy():
                if svc.fails:
                    log(f"[health] {svc.name} 恢复 | previous_fails={svc.fails}")
                svc.fails = 0
                if svc.restarts and now - svc.started_at > STABLE_SEC:
                    svc.restarts = 0  # 稳定运行，退避归零
            else:
                svc.fails += 1
                svc.last_error = "健康检查失败"
                if svc.fails == 1 or svc.fails >= FAIL_THRESHOLD:
                    log(
                        f"[health] {svc.name} 健康检查失败 | count={svc.fails}/{FAIL_THRESHOLD} "
                        f"url={svc.health_url} pid={svc.proc.pid if svc.proc else '-'}"
                    )
                if svc.fails >= FAIL_THRESHOLD:
                    svc.restarts += 1
                    svc.kill(f"连续 {svc.fails} 次健康检查失败")
    else:
        # 2) 进程退出（崩溃 / 被 OOM / 端口占用退出）
        if svc.proc is not None:
            code = svc.proc.returncode
            if code is not None and code < 0:
                try:
                    sig_name = signal.Signals(-code).name
                except ValueError:
                    sig_name = f"signal{-code}"
                log(f"[exit ] {svc.name} 退出 code={code} signal={sig_name}")
            else:
                log(f"[exit ] {svc.name} 退出 code={code}")
            svc.last_error = f"进程退出 code={code}"
            svc.proc = None
            svc.restarts += 1

    # 3) 需要重启则按退避拉起来
    if svc.proc is None and now >= svc.next_start:
        delay = BACKOFF[min(max(svc.restarts - 1, 0), len(BACKOFF) - 1)]
        svc.fails = 0
        # 重启时一定要抢回端口（keep_port=False）：崩溃可能留下僵尸监听者
        take_over(svc.port, keep=False)
        svc.spawn()
        svc.next_start = time.time() + delay
        log(f"[retry] {svc.name} 下次故障将等待 {delay}s 再重启")


def supervise(keep_port: bool = False) -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK_FILE, "a+")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN):
            log("[warn ] 已有守护进程持有锁，本次退出")
            return 1
        raise
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    stopping = {"flag": False}

    def _stop(signum, _frame):  # noqa: ANN001
        log(f"[signal] 收到 {signal.Signals(signum).name}，准备停止全部服务")
        stopping["flag"] = True

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, _stop)

    log(f"[boot ] supervisor pid={os.getpid()} env={ENV} poll={POLL_SEC}s")
    for svc in SERVICES:
        log(f"[boot ] service | name={svc.name} tag={svc.tag} port={svc.port}")
        take_over(svc.port, keep_port)
        svc.spawn()

    last_state = 0.0
    try:
        while not stopping["flag"]:
            now = time.time()
            for svc in SERVICES:
                try:
                    _tick(svc, now)
                except Exception as exc:  # noqa: BLE001
                    # 守护进程本身绝不能因为单个服务的奇怪异常而退出
                    log(f"[error] {svc.name} 巡检异常: {type(exc).__name__}")
                    svc.last_error = f"巡检异常: {type(exc).__name__}"

            if now - last_state > 15:
                write_state(os.getpid())
                last_state = now
            time.sleep(POLL_SEC)
    finally:
        log("[stop ] 停止全部服务")
        for svc in SERVICES:
            svc.kill("supervisor 退出")
        write_state(os.getpid())
        try:
            PID_FILE.unlink()
        except OSError:
            pass
    return 0


# ---------------------------------------------------------------- 子命令
def svc_running(name: str) -> tuple[bool, int | None]:
    for svc in SERVICES:
        if svc.name != name:
            continue
        for pid in listen_pids(svc.port):
            return True, pid
    return False, None


def cmd_start(keep_port: bool) -> int:
    if PID_FILE.exists():
        try:
            pid = int(PID_FILE.read_text().strip())
            os.kill(pid, 0)
            log(f"[warn ] supervisor 已在运行 pid={pid}（用 restart 生效）")
            return 0
        except (ValueError, ProcessLookupError, PermissionError):
            PID_FILE.unlink(missing_ok=True)

    args = [sys.executable, str(Path(__file__).resolve()), "run", "--env", ENV]
    if keep_port:
        args.append("--keep-port")
    out = open(LOG_DIR / "supervisor.out", "ab", buffering=0)
    proc = subprocess.Popen(
        args,
        cwd=str(ROOT),
        stdout=out,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,   # nohup 语义：脱离终端，SSH 断开也不死
        env={**os.environ, "PYTHONUNBUFFERED": "1", "JAC_ENV": ENV},
    )
    # 等子进程把 pid 文件写出来（最多 10s）
    for _ in range(50):
        if PID_FILE.exists():
            break
        time.sleep(0.2)
    _self_log = LOGS_DIR / f"supervisor-{time.strftime('%Y%m%d')}.log"
    log(f"[boot ] supervisor 已后台启动 pid={proc.pid} env={ENV}")
    print(f"supervisor pid={proc.pid}  env={ENV}")
    for svc in SERVICES:
        print(f"  {svc.tag:8s} :{svc.port}  {svc.health_url}")
    return 0


def cmd_stop() -> int:
    if not PID_FILE.exists():
        print("supervisor 未运行")
    else:
        try:
            pid = int(PID_FILE.read_text().strip())
            os.kill(pid, signal.SIGTERM)
            for _ in range(50):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.2)
            print(f"supervisor pid={pid} 已停止")
        except (ValueError, ProcessLookupError):
            print("supervisor 未运行（清理残留 pid 文件）")
        PID_FILE.unlink(missing_ok=True)

    # 兜底：端口上还赖着的进程一并收掉
    for svc in SERVICES:
        for pid in listen_pids(svc.port):
            print(f"回收 {svc.name} 残留进程 pid={pid} (: {svc.port})")
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    return 0


def cmd_status() -> int:
    if not STATE_FILE.exists():
        print("暂无状态文件（守护进程没跑过？）：", STATE_FILE)
        return 1
    data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    sup = data.get("supervisor_pid")
    alive = False
    try:
        os.kill(int(sup), 0)
        alive = True
    except (TypeError, ValueError, ProcessLookupError, PermissionError):
        pass
    print(f"supervisor pid={sup} {'运行中' if alive else '未运行'}  env={data.get('env', '?')}  状态时间 {data.get('at')}")
    for s in data["services"]:
        ok = "OK " if (s["alive"] and s["healthy"]) else "BAD"
        print(
            f"  [{ok}] {s['tag']:8s} :{s['port']:<5} pid={s['pid']} "
            f"up={s['uptime_s']}s restarts={s['restarts']} err={s['last_error'] or '-'}"
        )
    return 0


def _parse_argv(argv: list[str]) -> tuple[str, bool]:
    """拆出子命令与开关（``--env X`` 的值不能被误当成子命令）。"""
    cmd = ""
    keep_port = False
    i = 1
    while i < len(argv):
        tok = argv[i]
        if tok == "--env":
            i += 2
            continue
        if tok.startswith("--env="):
            i += 1
            continue
        if tok == "--keep-port":
            keep_port = True
        elif not tok.startswith("-") and not cmd:
            cmd = tok
        i += 1
    return (cmd or "status"), keep_port


def main(argv: list[str]) -> int:
    cmd, keep_port = _parse_argv(argv)
    if cmd == "run":
        return supervise(keep_port=keep_port)
    if cmd == "start":
        return cmd_start(keep_port)
    if cmd == "stop":
        return cmd_stop()
    if cmd == "restart":
        cmd_stop()
        time.sleep(1)
        return cmd_start(keep_port)
    if cmd == "status":
        return cmd_status()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

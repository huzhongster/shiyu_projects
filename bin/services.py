#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸项目 —— 前端 / 后端双服务守护进程。

管理的两个服务：
  * backend  : ``server.py``（FastAPI + uvicorn），监听 ``0.0.0.0:8221``
  * frontend : Vite dev server，监听 ``0.0.0.0:3000``，
               ``/api /chat /conversations /download /health`` 由 vite 代理到 8221

行为：
  1. 子进程退出后按指数退避（2s → 4s → … → 30s）自动重启；
  2. 进程存活但 HTTP 健康检查连续失败时，强制重启（防卡死）；
  3. 只清理 ``cwd`` 为本项目目录、命令行匹配的残留进程，
     **绝不** 按 ``python server.py`` 全局 pkill（本机还有其他项目同名进程）。

由 ``bin/services.sh`` 以 ``setsid nohup`` 拉起；也可直接前台运行调试。
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path

# ── 路径与可调参数 ──────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
LOG_DIR = PROJECT_ROOT / "log"
PID_FILE = LOG_DIR / "supervisor.pid"

BACKEND_PORT = int(os.environ.get("CC_SUP_BACKEND_PORT", "8221"))
FRONTEND_PORT = int(os.environ.get("CC_SUP_FRONTEND_PORT", "3000"))
LOOP_INTERVAL = float(os.environ.get("CC_SUP_LOOP_INTERVAL", "2"))
HEALTH_INTERVAL = float(os.environ.get("CC_SUP_HEALTH_INTERVAL", "15"))
HEALTH_TIMEOUT = float(os.environ.get("CC_SUP_HEALTH_TIMEOUT", "3"))
HEALTH_FAILS = int(os.environ.get("CC_SUP_HEALTH_FAILS", "4"))
# 启动宽限期：后端要建 agent、连库，给足时间；宽限期内只做进程存活检查。
BACKEND_GRACE = float(os.environ.get("CC_SUP_BACKEND_GRACE", "300"))
FRONTEND_GRACE = float(os.environ.get("CC_SUP_FRONTEND_GRACE", "90"))
STABLE_SECONDS = float(os.environ.get("CC_SUP_STABLE_SECONDS", "120"))
STOP_TIMEOUT = float(os.environ.get("CC_SUP_STOP_TIMEOUT", "10"))
MAX_BACKOFF = float(os.environ.get("CC_SUP_MAX_BACKOFF", "30"))

logger = logging.getLogger("services")
_STOP = False


# ── 基础工具 ────────────────────────────────────────────────────
def _setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.chmod(0o755)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-5s | %(message)s")
    file_handler = RotatingFileHandler(
        LOG_DIR / "supervisor.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    stream_handler = logging.StreamHandler(sys.stderr)
    stream_handler.setFormatter(fmt)
    logger.setLevel(logging.INFO)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    logger.propagate = False


def _pick_python() -> str:
    """挑一个装了 deepagents/langgraph 的解释器，优先与 start_monitor.sh 一致。"""
    explicit = os.environ.get("CC_SUP_PYTHON")
    candidates = [
        explicit,
        "/root/anaconda3/envs/shiyu/bin/python",
        str(PROJECT_ROOT / ".venv" / "bin" / "python"),
        shutil.which("python3"),
        shutil.which("python"),
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    raise SystemExit("找不到可执行的 Python 解释器，请设置 CC_SUP_PYTHON")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _port_in_use(port: int) -> bool:
    """对 0.0.0.0 做 bind 探测：能 bind 说明没人监听。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("0.0.0.0", port))
        except OSError:
            return True
    return False


def _find_project_pids(cwd: Path, needle: str) -> list[int]:
    """找出 cwd 恰好是本项目目录、且 cmdline 含 needle 的进程。"""
    cwd_str = str(cwd.resolve())
    found: list[int] = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == os.getpid():
            continue
        try:
            if os.readlink(f"/proc/{pid}/cwd") != cwd_str:
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as fh:
                cmdline = fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if needle in cmdline:
            found.append(pid)
    return found


def _kill_pids(pids: list[int], name: str) -> None:
    for pid in pids:
        try:
            logger.info("清理 %s 残留进程 pid=%s", name, pid)
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + 5
    while time.time() < deadline:
        if not any(_pid_alive(pid) for pid in pids):
            return
        time.sleep(0.2)
    for pid in pids:
        if _pid_alive(pid):
            try:
                logger.warning("残留进程 pid=%s 未响应 SIGTERM，发送 SIGKILL", pid)
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def _probe(url: str) -> bool:
    req = urllib.request.Request(url, headers={"User-Agent": "cc-services-supervisor"})
    try:
        with urllib.request.urlopen(req, timeout=HEALTH_TIMEOUT) as resp:
            return 200 <= resp.status < 400
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ── 服务封装 ────────────────────────────────────────────────────
class Service:
    def __init__(
        self,
        name: str,
        cmd: list[str],
        cwd: Path,
        port: int,
        health_url: str,
        grace: float,
        needle: str,
        env_extra: dict[str, str],
    ) -> None:
        self.name = name
        self.cmd = cmd
        self.cwd = cwd
        self.port = port
        self.health_url = health_url
        self.grace = grace
        self.needle = needle
        self.env_extra = env_extra

        self.proc: subprocess.Popen | None = None
        self.retry_level = 0       # 连续失败次数，用于指数退避
        self.next_attempt = 0.0    # 下次允许启动的时间戳
        self.last_start = 0.0
        self.last_health = 0.0
        self.health_fails = 0
        self.out_log = LOG_DIR / f"{name}.out.log"
        self.err_log = LOG_DIR / f"{name}.err.log"

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _cleanup_stale(self) -> None:
        _kill_pids(_find_project_pids(self.cwd, self.needle), self.name)

    def start(self) -> None:
        if self.alive:
            return
        self._cleanup_stale()
        if _port_in_use(self.port):
            raise RuntimeError(f"端口 {self.port} 仍被其他进程占用（非本项目进程），本次不启动")

        env = os.environ.copy()
        env.update(self.env_extra)
        out_fh = open(self.out_log, "ab", buffering=0)
        err_fh = open(self.err_log, "ab", buffering=0)
        try:
            self.proc = subprocess.Popen(
                self.cmd,
                cwd=str(self.cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=out_fh,
                stderr=err_fh,
                start_new_session=True,  # 独立进程组，便于整棵子进程树一起收掉
            )
        finally:
            out_fh.close()
            err_fh.close()

        self.last_start = time.time()
        self.last_health = self.last_start
        self.health_fails = 0
        logger.info(
            "%s 已启动 | pid=%s port=%s cmd=%s",
            self.name, self.proc.pid, self.port, " ".join(self.cmd),
        )

    def schedule_restart(self, reason: str) -> None:
        delay = min(MAX_BACKOFF, 2 ** self.retry_level) if self.retry_level else 2
        self.retry_level = min(self.retry_level + 1, 5)
        self.next_attempt = time.time() + delay
        logger.warning("%s %s，%.0fs 后重启", self.name, reason, delay)

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None or proc.poll() is not None:
            return
        logger.info("停止 %s | pid=%s", self.name, proc.pid)
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            return
        try:
            proc.wait(timeout=STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            logger.warning("%s 未在 %.0fs 内退出，发送 SIGKILL", self.name, STOP_TIMEOUT)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def check_health(self) -> bool:
        return _probe(self.health_url)


# ── pidfile / 信号 ──────────────────────────────────────────────
def _acquire_pidfile() -> None:
    if PID_FILE.exists():
        try:
            old_pid = int(PID_FILE.read_text(encoding="utf-8").strip() or 0)
        except (ValueError, OSError):
            old_pid = 0
        if old_pid and old_pid != os.getpid() and _pid_alive(old_pid):
            raise SystemExit(f"已有守护进程在运行：pid={old_pid}（{PID_FILE}）")
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    logger.info("守护进程 pid=%s，pidfile=%s", os.getpid(), PID_FILE)


def _release_pidfile() -> None:
    try:
        if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_FILE.unlink()
    except OSError:
        pass


def _handle_signal(signum, _frame) -> None:
    global _STOP
    _STOP = True
    logger.info("收到信号 %s，准备停止全部子服务", signal.Signals(signum).name)


# ── 主循环 ──────────────────────────────────────────────────────
def _build_services() -> list[Service]:
    python_bin = _pick_python()
    npm_bin = shutil.which("npm")
    if not npm_bin:
        raise SystemExit("找不到 npm，无法启动 vite 前端")
    logger.info("Python   : %s", python_bin)
    logger.info("npm      : %s", npm_bin)

    backend = Service(
        name="backend",
        cmd=[python_bin, "server.py"],
        cwd=PROJECT_ROOT,
        port=BACKEND_PORT,
        health_url=f"http://127.0.0.1:{BACKEND_PORT}/health",
        grace=BACKEND_GRACE,
        needle="server.py",
        env_extra={
            # 显式覆盖 .env 里的 CC_PORT=8020，避免与已有服务冲突
            "CC_HOST": "0.0.0.0",
            "CC_PORT": str(BACKEND_PORT),
            "PY_BIN_DIR": str(Path(python_bin).parent),
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
        },
    )
    frontend = Service(
        name="frontend",
        cmd=[npm_bin, "run", "dev", "--", "--port", str(FRONTEND_PORT),
             "--host", "0.0.0.0", "--strictPort"],
        cwd=FRONTEND_DIR,
        port=FRONTEND_PORT,
        health_url=f"http://127.0.0.1:{FRONTEND_PORT}/",
        grace=FRONTEND_GRACE,
        needle="vite",
        env_extra={"VITE_PORT": str(FRONTEND_PORT)},
    )
    return [backend, frontend]


def main() -> int:
    _setup_logging()
    _acquire_pidfile()
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    services = _build_services()
    logger.info(
        "服务守护开始 | backend=:%s frontend=:%s 健康检查间隔=%.0fs 宽限 backend=%.0fs frontend=%.0fs",
        BACKEND_PORT, FRONTEND_PORT, HEALTH_INTERVAL, BACKEND_GRACE, FRONTEND_GRACE,
    )

    try:
        while not _STOP:
            now = time.time()
            for svc in services:
                # 1) 进程退出检测
                if svc.proc is not None and svc.proc.poll() is not None:
                    code = svc.proc.returncode
                    svc.proc = None
                    svc.schedule_restart(f"进程退出 code={code}")
                    continue

                # 2) 到点启动 / 重启
                if svc.proc is None:
                    if now >= svc.next_attempt:
                        try:
                            svc.start()
                        except Exception as exc:  # noqa: BLE001
                            svc.schedule_restart(f"启动失败：{type(exc).__name__}: {exc}")
                    continue

                if not svc.alive:
                    continue

                # 3) 稳定运行后重置退避等级
                uptime = now - svc.last_start
                if uptime > STABLE_SECONDS and svc.retry_level:
                    svc.retry_level = 0

                # 4) 健康检查（宽限期外）
                if uptime > svc.grace and now - svc.last_health >= HEALTH_INTERVAL:
                    svc.last_health = now
                    if svc.check_health():
                        svc.health_fails = 0
                    else:
                        svc.health_fails += 1
                        logger.warning(
                            "%s 健康检查失败 %d/%d | %s",
                            svc.name, svc.health_fails, HEALTH_FAILS, svc.health_url,
                        )
                        if svc.health_fails >= HEALTH_FAILS:
                            logger.error("%s 连续健康检查失败，强制重启", svc.name)
                            svc.stop()
                            svc.schedule_restart("健康检查连续失败")

            time.sleep(LOOP_INTERVAL)
    except Exception:  # noqa: BLE001
        logger.exception("守护主循环异常退出")
        return 1
    finally:
        for svc in services:
            svc.stop()
        _release_pidfile()
        logger.info("守护进程已退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/preflight.py —— 回归测试前置环境自检。

为什么需要它
------------
回归脚本最容易得出**假结论**的方式，不是代码写错，而是环境不对：
  * 服务其实没起来，107 个端点全 0001 超时 → 被误读成"接口全挂"
  * 归档库没建表 → 写接口全 500 → 被误读成"实现有 bug"
  * 字典 sha256 与文件不符 → 规格限是旧的 → Cpk 全错但不报错
  * 没有浏览器 → E2E 静默 SKIP → 报告看起来"全绿"

本脚本在回归开始前把这四类前提逐条验明，**致命项失败直接 exit 2**，
后续步骤一条都不跑，避免用错误前提产出误导性报告。

用法
----
    python tools/preflight.py                # 控制台表格
    python tools/preflight.py --json out.json
    python tools/preflight.py --allow-running  # 8012 已有服务时视为 OK（复用而非报错）

退出码
------
    0  全部通过（warn 不算失败）
    2  有致命项失败
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "skills" / "_shared"):
    sp = str(p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

OK, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"

# 依赖 → 期望最低版本（与 requirements.txt 对齐）
DEPS = {
    "fastapi": "0.115.0",
    "uvicorn": "0.34.0",
    "pydantic": "2.10.0",
    "pymysql": "1.1.0",
    "httpx": "0.28.0",
    "neo4j": "5.0.0",
    "deepagents": "0.6.7",
    "langchain": "1.3.0",
    "langgraph": "1.2.0",
    "numpy": "1.26.0",
    "scipy": "1.11.0",
    "pytest": "7.4.0",
    "markdown2": "2.5.0",
    "multipart": "0.0.20",
}

# 浏览器候选路径（与 fronted/jac_poc_web/scripts/browser.mjs 保持一致）
BROWSER_CANDIDATES = [
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/microsoft-edge",
    "/snap/bin/chromium",
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
]
BROWSER_GLOBS = [
    ".cache/ms-playwright/chromium-*/chrome-linux64/chrome",
    ".cache/ms-playwright/chromium-*/chrome-linux/chrome",
    ".cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
    ".cache/ms-playwright/chromium_headless_shell-*/chrome-linux/headless_shell",
]


class Report:
    """收集检查结果；fatal 项任一 FAIL 即整体失败。"""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, group: str, name: str, status: str, detail: Any = "", *, fatal: bool = False) -> None:
        self.items.append(
            {"group": group, "name": name, "status": status, "detail": detail, "fatal": fatal}
        )

    def ok(self, group: str, name: str, detail: Any = "", *, fatal: bool = False) -> None:
        self.add(group, name, OK, detail, fatal=fatal)

    def warn(self, group: str, name: str, detail: Any = "") -> None:
        self.add(group, name, WARN, detail)

    def fail(self, group: str, name: str, detail: Any = "", *, fatal: bool = True) -> None:
        self.add(group, name, FAIL, detail, fatal=fatal)

    def skip(self, group: str, name: str, detail: Any = "") -> None:
        self.add(group, name, SKIP, detail)

    @property
    def fatal_failures(self) -> list[dict[str, Any]]:
        return [i for i in self.items if i["fatal"] and i["status"] == FAIL]

    def counts(self) -> dict[str, int]:
        out = {OK: 0, WARN: 0, FAIL: 0, SKIP: 0}
        for i in self.items:
            out[i["status"]] = out.get(i["status"], 0) + 1
        return out

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": not self.fatal_failures,
            "counts": self.counts(),
            "items": self.items,
            "fatal_failures": [f"{i['group']}/{i['name']}" for i in self.fatal_failures],
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        }


def _ver_tuple(text: str) -> tuple[int, ...]:
    """'1.3.2' → (1,3,2)；'0.6.7.dev1' 之类取数字前缀。"""
    out: list[int] = []
    for part in str(text).split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num) if num else 0)
    return tuple(out)


def check_env(rep: Report, env: str | None = None) -> None:
    """运行环境自检：当前是 test 还是 prod，读的哪份配置，prod 是否可直接上线。"""
    g = "env"
    try:
        from core import config_env  # noqa: PLC0415 —— 相对 ROOT 的 sys.path 已在文件头注入
    except Exception as e:  # noqa: BLE001
        rep.fail(g, "config_env", f"导入失败：{type(e).__name__}: {e}")
        return
    try:
        info = config_env.bootstrap_environment(env)
    except ValueError as e:  # 未知环境名
        rep.fail(g, "环境名", str(e))
        return

    def _rel(p: str) -> str:
        try:
            return str(Path(p).relative_to(ROOT))
        except ValueError:
            return str(p)

    report = config_env.validate_environment(info["env"])
    sources = report["sources"]
    rep.ok(
        g, "环境",
        f"{report['env']}（profile={_rel(sources['profile_dir'])} "
        f"激活={sources['profile_active']}）",
        fatal=True,
    )
    for name, meta in (sources.get("config_files") or {}).items():
        chosen = meta["profile"] if meta["profile_active"] else meta["base"]
        rep.ok(g, name, _rel(chosen))
    if info["dotenv"]:
        rep.ok(g, "dotenv", ", ".join(_rel(p) for p in info["dotenv"]))
    else:
        rep.warn(g, "dotenv", "未找到 .env / .env.{env}（全部依赖 shell 环境变量）")

    # prod：任何 error 都是致命项（占位符/空口令/残留 JAC_NOW）；
    # test：只提示，不阻塞 —— 本地少配一个库也要能起服务排查。
    for err in report["errors"]:
        if report["env"] == "prod":
            rep.fail(g, "配置", err)
        else:
            rep.warn(g, "配置", err)
    for warning in report["warnings"]:
        rep.warn(g, "配置", warning)


def check_python(rep: Report) -> None:
    g = "python"
    major, minor = sys.version_info[:2]
    if (major, minor) >= (3, 11):
        rep.ok(g, "版本", f"{major}.{minor}.{sys.version_info[2]}（要求 ≥3.11）", fatal=True)
    else:
        # 最常见的接坑方式：shell 里 `python` 指向 conda base(3.11)，而不是项目环境。
        # 含糊的“版本太低”提示只会让人去升级 base，而正确做法是换解释器。
        hint = "请用项目环境解释器：/root/anaconda3/envs/shiyu/bin/python tools/preflight.py"
        if Path("/root/anaconda3/envs/shiyu/bin/python").exists():
            hint += "（或先 `conda activate shiyu`）"
        rep.fail(g, "版本", f"{major}.{minor}，要求 ≥3.11。{hint}")
    rep.ok(g, "解释器", sys.executable)


def check_deps(rep: Report) -> None:
    g = "deps"
    for mod, want in DEPS.items():
        try:
            m = importlib.import_module(mod)
        except Exception as e:  # noqa: BLE001
            rep.fail(g, mod, f"导入失败：{type(e).__name__}: {e}")
            continue
        raw = getattr(m, "__version__", "")
        if not raw:
            try:  # importlib.metadata 兜底
                from importlib.metadata import version as _v

                raw = _v(mod.replace("_", "-") if mod == "multipart" else mod)
            except Exception:  # noqa: BLE001
                raw = "?"
        got = _ver_tuple(raw)
        need = _ver_tuple(want)
        if raw == "?":
            rep.warn(g, mod, "已安装但版本未知")
        elif got >= need:
            rep.ok(g, mod, f"{raw} ≥ {want}")
        else:
            rep.fail(g, mod, f"{raw} < {want}（请 pip install -U {mod}）")


def check_node(rep: Report) -> None:
    g = "node"
    for name in ("node", "npm"):
        path = shutil.which(name)
        if not path:
            rep.fail(g, name, "未安装（E2E 需要）")
            continue
        try:
            out = subprocess.run([name, "-v"], capture_output=True, text=True, timeout=20)
            rep.ok(g, name, f"{out.stdout.strip()} @ {path}")
        except Exception as e:  # noqa: BLE001
            rep.fail(g, name, f"执行失败：{e}")

    nm = ROOT / "fronted" / "jac_poc_web" / "node_modules"
    if nm.is_dir():
        rep.ok(g, "node_modules", f"{len(list(nm.iterdir()))} 个条目")
    else:
        rep.fail(g, "node_modules", "缺少依赖，请 cd fronted/jac_poc_web && npm install")


def check_browser(rep: Report) -> str | None:
    """返回可用的浏览器路径；找不到时记 FAIL（E2E 会 SKIP，不算整体失败）。"""
    g = "browser"
    env = os.environ.get("CHROME_PATH")
    if env:
        if Path(env).exists():
            rep.ok(g, "CHROME_PATH", env)
            return env
        rep.warn(g, "CHROME_PATH", f"已设置但不存在：{env}")

    for cand in BROWSER_CANDIDATES:
        if Path(cand).exists():
            rep.ok(g, "系统浏览器", cand)
            return cand

    home = Path.home()
    # 优先完整 chromium（headless_shell 缺 Page.captureScreenshot 之外的若干能力），
    # 同类型里版本号大的优先。sorted 的字符串序会把 1148 排到 1223 后面，故用版本键排序。
    found: list[tuple[int, int, str]] = []
    for prio, pattern in enumerate(BROWSER_GLOBS):
        for p in home.glob(pattern):
            m = re.search(r"-(\d+)/", str(p))
            ver = int(m.group(1)) if m else 0
            found.append((prio, -ver, str(p)))
    if found:
        found.sort()
        best = found[0][2]
        rep.ok(g, "playwright 缓存", f"{best}（另有 {len(found) - 1} 个候选）")
        return best

    rep.fail(g, "可执行文件", "未找到 Chrome/Chromium：E2E 将被跳过。修复见 scripts/browser.mjs 注释")
    return None


def check_port(rep: Report, port: int, allow_running: bool) -> bool:
    """返回 True 表示端口已有本服务在跑（可复用）。"""
    g = "service"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.6)
        busy = s.connect_ex(("127.0.0.1", port)) == 0
    if not busy:
        rep.ok(g, f"端口 {port}", "空闲（由回归脚本自行启动）")
        return False

    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            data = json.loads(r.read())
        if data.get("service"):
            rep.ok(g, f"端口 {port}", f"已有服务在跑：{data.get('service')} v{data.get('version')}")
            return True
        rep.warn(g, f"端口 {port}", "被占用但不是本服务")
    except urllib.error.HTTPError as e:
        rep.warn(g, f"端口 {port}", f"被占用，/health 返回 {e.code}")
    except Exception as e:  # noqa: BLE001
        rep.warn(g, f"端口 {port}", f"被占用且不可探测：{type(e).__name__}")
    if not allow_running:
        rep.warn(g, f"端口 {port}", "回归脚本将尝试启动新实例（可能因端口冲突失败）")
    return False


def _td_expected_stables() -> list[str]:
    """``paint_ts`` 库应有的超级表 —— 从 ``jac_ts.TD_TABLEDB`` 推导，不写死张数。

    ``ping_tdengine()`` 只跑 ``SHOW <db>.STABLES``，只能看到**一个库**；
    hourly / daily 两个库不在本项核对范围。写死 ``len(stables) == 5`` 会让
    自检永远红（实际 3 张），所以按「库里应有的清单逐个比对」。
    """
    try:
        from core.config_manager import get_tdengine_config  # noqa: PLC0415
        import jac_ts  # noqa: PLC0415

        db = get_tdengine_config().database
        return sorted({jac_ts.TD_TABLES[t] for t, d in jac_ts.TD_TABLEDB.items()
                       if d == db and t in jac_ts.TD_TABLES})
    except Exception:  # noqa: BLE001  推不出来就不卡（退化为只报张数）
        return []


def check_stores(rep: Report) -> None:
    g = "stores"
    try:
        from core import config_manager  # noqa: PLC0415

        pings = config_manager.ping_all()
    except Exception as e:  # noqa: BLE001
        rep.fail(g, "ping_all", f"{type(e).__name__}: {e}")
        return

    # 表数量刻意**精确**比对（不是 >=）：少一张说明建表脚本漏跑，多一张说明
    # 有人加了新表却没更新这里 —— 两种都该被门禁顶住。加表时同步改这个数值。
    #   mysql        24 = poc_demo_data/sql/01_mysql_ddl.sql 的 24 张业务表
    #                    （供应商画像扩展补了 5 张：供应商主数据 / 物料 / 过程样本 /
    #                    交付 / 审核 / 指标规格）
    #   archive_mysql 26 = db_schema/sql/ 下 10 个建表脚本的 26 张表
    #                    （archive 4 / attachment 1 / inspect 3 / kb 2 / ops 3 /
    #                     quality 3 / supplier 4 / supplier_t1 3 / ticket 2 / usage 2）
    #                    supplier_t1 三张 = jac_supplier_t1_profile /
    #                    jac_supplier_t1_change_event / jac_supplier_t1_claim_event
    expect_tables = {"mysql": 24, "archive_mysql": 30}
    for name, info in pings.items():
        if not isinstance(info, dict):
            continue
        if not info.get("ok"):
            rep.fail(g, name, info.get("error") or "连接失败")
            continue
        n = info.get("tables")
        want = expect_tables.get(name)
        if want is None:
            # 时序库（tdengine）没有 "tables" 概念：核对超级表清单而不是张数
            stables = info.get("stables") or []
            if name == "tdengine":
                expected = _td_expected_stables()
                missing = [t for t in expected if t not in stables]
                if missing:
                    rep.fail(g, name, f"缺超级表 {missing}（请跑 poc_demo_data/load_tdengine.py）")
                else:
                    rep.ok(g, name, f"{len(stables)} 张超级表：{', '.join(stables)}")
            else:
                rep.ok(g, name, info.get("dsn", ""))
        elif n == want:
            rep.ok(g, name, f"{n} 张表（期望 {want}）")
        else:
            rep.fail(g, name, f"{n} 张表，期望 {want}（归档库请跑一次 server 触发生命周期建表）")


def check_spec_limits(rep: Report) -> None:
    g = "spec"
    path = ROOT / "conf" / "jac_spec_limits.json"
    if not path.exists():
        rep.fail(g, "文件", f"缺失：{path}")
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        rep.fail(g, "解析", f"{type(e).__name__}: {e}")
        return

    pts = data.get("points") or {}
    meta = data.get("_meta") or {}
    if len(pts) == 56:
        rep.ok(g, "点位数", f"{len(pts)} 个（期望 56）")
    else:
        rep.fail(g, "点位数", f"{len(pts)} 个，期望 56")

    bad_order: list[str] = []
    invalid: list[str] = []
    for pid, info in pts.items():
        lo, tg, up = (info or {}).get("lsl"), (info or {}).get("target"), (info or {}).get("usl")
        if None in (lo, tg, up):
            invalid.append(pid)
            continue
        if not (float(lo) < float(tg) < float(up)):
            bad_order.append(f"{pid}({lo}/{tg}/{up})")
    if bad_order:
        rep.fail(g, "限值递增", f"{len(bad_order)} 个点不满足 lsl<target<usl：{bad_order[:5]}")
    else:
        rep.ok(g, "限值递增", "56/56 满足 lsl<target<usl", fatal=True)
    if invalid:
        rep.warn(g, "缺字段", f"{len(invalid)} 个点缺 lsl/target/usl：{invalid[:5]}")

    declared = meta.get("invalid_limits") or []
    if declared:
        rep.warn(g, "invalid_limits", f"_meta 声明 {len(declared)} 个无效点位：{declared[:5]}")
    else:
        rep.ok(g, "invalid_limits", "0 个")


def check_dicts(rep: Report) -> None:
    g = "dict"
    try:
        import jac_dict  # noqa: PLC0415

        verify = jac_dict.verify_all()
    except Exception as e:  # noqa: BLE001
        rep.fail(g, "verify_all", f"{type(e).__name__}: {e}")
        return
    # verify_all 的字段是 status ∈ {ok, missing, nosum, drift}，不是 ok 布尔
    by_status: dict[str, list[str]] = {}
    for key, info in verify.items():
        by_status.setdefault(str((info or {}).get("status")), []).append(key)
    if by_status.get("drift"):
        rep.fail(
            g,
            "sha256 漂移",
            f"{len(by_status['drift'])} 个字典被手工改动（应重新生成）：{sorted(by_status['drift'])}",
        )
    elif by_status.get("missing"):
        rep.fail(g, "缺失", f"{sorted(by_status['missing'])}")
    else:
        rep.ok(g, "sha256", f"{len(verify)} 个字典指纹一致", fatal=True)
    if by_status.get("nosum"):
        rep.warn(g, "无指纹", f"{sorted(by_status['nosum'])} 缺 .sha256 文件")


def check_skills_subagents(rep: Report) -> None:
    g = "skills"
    try:
        from core.skill_bridge import list_skills  # noqa: PLC0415

        skills = list_skills()
        if len(skills) == 21:
            rep.ok(g, "技能数", "21 个")
        else:
            rep.fail(g, "技能数", f"{len(skills)} 个，期望 21")
    except Exception as e:  # noqa: BLE001
        rep.fail(g, "skill_bridge", f"{type(e).__name__}: {e}")

    # 直接 import ``subagents`` 来数，而不是读 ``app_runtime.SUBAGENT_NAMES``：
    # ``app_runtime._SLOTS`` 是**进程内**字典，preflight 是独立进程，读到的永远
    # 是空列表 —— 那会把"加载失败"和"没跑过 server"混成一个恒亮 WARN。
    # 这里的口径才对得上：新进程里能否装配出 11 个子 Agent + 有无降级。
    try:
        from subagents import SUBAGENT_LOAD_ERRORS as errs, SUBAGENT_NAMES as names  # noqa: PLC0415

        if errs:
            rep.fail("subagents", "加载", f"{len(errs)} 个降级：{list(errs)[:3]}")
        elif len(names) == 11:
            rep.ok("subagents", "加载", f"{len(names)} 个")
        else:
            rep.fail("subagents", "加载", f"{len(names)} 个，期望 11：{list(names)}")
    except Exception as e:  # noqa: BLE001
        rep.fail("subagents", "加载", f"{type(e).__name__}: {e}")


def check_paths(rep: Report) -> None:
    g = "paths"
    for rel, kind in [
        ("server.py", "file"),
        ("fronted/jac_poc_web/package.json", "file"),
        ("fronted/jac_poc_web/src/api/index.js", "file"),
        ("skills/_shared/jac_archive.py", "file"),
        ("dao/base.py", "file"),
        ("routes/api_v1/__init__.py", "file"),
    ]:
        p = ROOT / rel
        if (p.is_file() if kind == "file" else p.is_dir()):
            rep.ok(g, rel, "存在")
        else:
            rep.fail(g, rel, "缺失")

    out = ROOT / "data" / "log" / "regression"
    try:
        out.mkdir(parents=True, exist_ok=True)
        rep.ok(g, "输出目录", str(out.relative_to(ROOT)))
    except Exception as e:  # noqa: BLE001
        rep.fail(g, "输出目录", f"无法创建 {out}：{e}")


def check_frontend_dist(rep: Report) -> None:
    g = "frontend"
    dist = ROOT / "fronted" / "jac_poc_web" / "dist"
    if not dist.is_dir():
        rep.warn(g, "dist", "尚未构建（E2E 会先 npm run build）")
        return
    idx = dist / "index.html"
    if not idx.exists():
        rep.fail(g, "dist/index.html", "缺失，dist 产物不完整")
        return
    mt = datetime.fromtimestamp(idx.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    age_h = (datetime.now() - datetime.fromtimestamp(idx.stat().st_mtime)).total_seconds() / 3600
    if age_h > 72:
        rep.warn(g, "dist 新鲜度", f"构建于 {mt}（{age_h:.0f} 小时前），E2E 会强制重建")
    else:
        rep.ok(g, "dist 新鲜度", f"构建于 {mt}")


def render(rep: Report) -> str:
    lines: list[str] = []
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in rep.items:
        groups.setdefault(item["group"], []).append(item)
    for group, items in groups.items():
        lines.append(f"\n[{group}]")
        for i in items:
            mark = {OK: "✓", WARN: "!", FAIL: "✗", SKIP: "-"}.get(i["status"], "?")
            lines.append(f"  {mark} {i['name']:<22s} {i['detail']}")
    c = rep.counts()
    lines.append("")
    lines.append(f"合计  PASS={c[OK]}  WARN={c[WARN]}  FAIL={c[FAIL]}  SKIP={c[SKIP]}")
    if rep.fatal_failures:
        lines.append("致命失败：" + ", ".join(f"{i['group']}/{i['name']}" for i in rep.fatal_failures))
    else:
        lines.append("前置条件满足，可以开始回归。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="回归前置环境自检")
    ap.add_argument("--json", default="", help="把结果写成 JSON 到指定路径")
    ap.add_argument("--env", "-e", default=None,
                    help="运行环境 test / prod（默认取 JAC_ENV，否则 test）")
    ap.add_argument("--port", type=int, default=int(os.environ.get("JAC_PORT", "8012")))
    ap.add_argument("--allow-running", action="store_true", help="8012 已有服务视为正常（复用）")
    ap.add_argument("--skip-stores", action="store_true", help="跳过三库连通（离线形态可省）")
    args = ap.parse_args(argv)

    rep = Report()
    check_env(rep, args.env)
    check_python(rep)
    check_paths(rep)
    check_deps(rep)
    check_node(rep)
    check_browser(rep)
    check_port(rep, args.port, args.allow_running)
    if args.skip_stores:
        rep.skip("stores", "三库连通", "--skip-stores")
    else:
        check_stores(rep)
    check_spec_limits(rep)
    check_dicts(rep)
    check_skills_subagents(rep)
    check_frontend_dist(rep)

    print(render(rep))

    payload = rep.as_dict()
    out = Path(args.json) if args.json else ROOT / "data" / "log" / "regression" / "preflight.json"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n结果已写入 {out}")
    except Exception as e:  # noqa: BLE001
        print(f"\n[WARN] 结果写盘失败：{e}")

    return 0 if payload["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())

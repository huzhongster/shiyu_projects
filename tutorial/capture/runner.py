"""教程截图流水线入口。

用法::

    python tutorial/capture/runner.py --list                 # 看有哪些章
    python tutorial/capture/runner.py --all                  # 全量重截
    python tutorial/capture/runner.py --only ch07            # 只重截第 7 章
    python tutorial/capture/runner.py --all --reseed         # 先把教学库重建到同一状态
    python tutorial/capture/runner.py --all --headed         # 带界面跑，调试用

前置（两个终端，见 ``tutorial/capture/README.md``）::

    # 后端：教学库
    cd backend && APP_DATABASE_URL="sqlite+aiosqlite:////root/blacklake_project/backend/tutorial.db" \
        python -m uvicorn app.main:app --host 0.0.0.0 --port 8031
    # 前端：教学 vite（租户 F002、教学工厂）
    cd web && VITE_DEMO_TENANT=F002 VITE_DEMO_FACTORY_NAME=教学工厂 \
        VITE_DEV_API_TARGET=http://127.0.0.1:8031 \
        node node_modules/vite/bin/vite.js --config vite.tutorial.config.ts

约定
----
* 一章一个 spec 模块（``specs/ch07.py``），必须导出 ``CHAPTER`` / ``TITLE`` /
  ``ROLE`` / ``run(ctx)``。
* 任何一步失败就**整章失败**并返回非 0 退出码 —— 宁可不插图，也别插错图。
* 重截某一章默认先清空该章目录，避免旧图冒充新图（``--keep-images`` 可保留）。
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import subprocess
import sys
import traceback
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (  # noqa: E402 - 需要先补 sys.path
    API_URL,
    BACKEND_DIR,
    BASE_URL,
    HIDE_CSS,
    IMAGES_DIR,
    ROLE_ACCOUNTS,
    Capture,
    CaptureError,
    list_pngs,
)

SPECS_DIR = Path(__file__).resolve().parent / "specs"
VIEWPORT = {"width": 1440, "height": 900}


def discover() -> list[str]:
    """按文件名排序列出所有 spec（``ch01`` … ``ch21``，附录用 ``apx`` 前缀）。"""
    return sorted(p.stem for p in SPECS_DIR.glob("ch*.py")) + sorted(
        p.stem for p in SPECS_DIR.glob("apx*.py")
    )


def load_spec(name: str):
    path = SPECS_DIR / f"{name}.py"
    if not path.exists():
        raise SystemExit(f"没有这个 spec：{path}")
    spec = importlib.util.spec_from_file_location(f"tutorial_spec_{name}", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"无法加载 spec：{path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    for attr in ("CHAPTER", "TITLE", "ROLE", "run"):
        if not hasattr(module, attr):
            raise SystemExit(f"{path.name} 缺少必填字段 {attr}")
    return module


def check_env() -> None:
    """开跑前确认前端/后端都活着，免得截出一堆白图。

    只判断「连得上」：后端多数接口要鉴权，返回 401 也说明服务是活的。
    """
    for label, url in (("前端", BASE_URL), ("后端", f"{API_URL}/api/v1/auth/me")):
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:  # noqa: S310
                resp.read(0)
        except urllib.error.HTTPError:
            continue  # 401/403 都算活着
        except (urllib.error.URLError, TimeoutError) as exc:
            raise SystemExit(
                f"{label} 连不上：{url}\n  {exc}\n"
                "  先按 tutorial/capture/README.md 起两个终端再跑截图。"
            ) from exc


def reseed() -> None:
    """把教学库重建回同一个起点（不动 dev.db / F001）。"""
    print("[reseed] 重建教学库 tutorial.db（删表重建，后端不停机）…", flush=True)
    proc = subprocess.run(  # noqa: S603 - 固定命令
        [sys.executable, "-m", "tools.seed_tutorial_tenant", "--in-place"],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout[-4000:])
        sys.stderr.write(proc.stderr[-4000:])
        raise SystemExit("[reseed] 失败，先手动跑 python -m tools.seed_tutorial_tenant --in-place")
    for line in proc.stdout.splitlines():
        if "行数汇总" in line or "就绪" in line:
            print(f"  {line}", flush=True)
    print("[reseed] 完成", flush=True)


def capture_chapter(browser, name: str, *, headed: bool, keep_images: bool) -> tuple[str, int]:
    module = load_spec(name)
    role = getattr(module, "ROLE", "admin")
    if role not in ROLE_ACCOUNTS:
        raise SystemExit(f"{name} 的 ROLE={role} 不在 ROLE_ACCOUNTS 里")
    account = ROLE_ACCOUNTS[role]

    context = browser.new_context(
        viewport=VIEWPORT,
        device_scale_factor=1,
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        reduced_motion="reduce",
    )
    # 自动登录：DEV 下 auth.ts 会读 localStorage 的账号密码（租户由 vite 环境变量固定）
    context.add_init_script(
        "(() => { try {"
        f"localStorage.setItem('cfg.demo.account', {json.dumps(account['account'])});"
        f"localStorage.setItem('cfg.demo.password', {json.dumps(account['password'])});"
        "} catch (e) {} })();"
    )
    context.add_init_script(f"(() => {{ const s = document.createElement('style');"
                            f"s.textContent = {json.dumps(HIDE_CSS)};"
                            "document.addEventListener('DOMContentLoaded',"
                            " () => document.head.appendChild(s)); })();")
    page = context.new_page()
    page.set_default_timeout(15000)
    ctx = Capture(page, module.CHAPTER, module.TITLE, keep=keep_images)
    try:
        module.run(ctx)
    finally:
        context.close()
    return module.TITLE, len(ctx.shots)


def collect_stats() -> dict[str, int]:
    return {name: len(list_pngs(name)) for name in discover()} if SPECS_DIR.exists() else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python tutorial/capture/runner.py",
        description="按章重截教程图片（Playwright，产物在 tutorial/images/）",
    )
    parser.add_argument("--all", action="store_true", help="重截全部章节")
    parser.add_argument("--only", nargs="+", metavar="CH", help="只重截指定章，如 ch07 ch09")
    parser.add_argument("--list", action="store_true", help="列出章节，不截图")
    parser.add_argument("--reseed", action="store_true", help="截图前重建教学库")
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口（调试）")
    parser.add_argument("--keep-images", action="store_true", help="不清空旧图，追加")
    parser.add_argument("--no-check", action="store_true", help="跳过前后端健康检查")
    args = parser.parse_args(argv)

    names = discover()
    if args.list:
        for name in names:
            module = load_spec(name)
            count = len(list_pngs(module.CHAPTER))
            print(f"{name:<6} {module.CHAPTER:<6} {module.TITLE:<28} "
                  f"角色={getattr(module, 'ROLE', 'admin'):<8} 现有 {count} 张")
        return 0

    targets = names if args.all or not args.only else []
    if args.only:
        unknown = [n for n in args.only if n not in names]
        if unknown:
            raise SystemExit(f"未知章节：{', '.join(unknown)}（先跑 --list 看看）")
        targets = args.only
    if not targets:
        parser.print_help()
        return 1

    if not args.no_check:
        check_env()
    if args.reseed:
        reseed()

    from playwright.sync_api import sync_playwright  # 延迟导入，--list 不需要浏览器

    failures: list[tuple[str, str]] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed)
        try:
            for name in targets:
                module = load_spec(name)
                print(f"\n[{module.CHAPTER}] {module.TITLE}", flush=True)
                try:
                    _title, count = capture_chapter(
                        browser, name, headed=args.headed, keep_images=args.keep_images
                    )
                    print(f"    → {count} 张", flush=True)
                except CaptureError as exc:
                    failures.append((module.CHAPTER, str(exc)))
                    print(f"    ✗ {exc}", flush=True)
                except Exception as exc:  # noqa: BLE001 - 一章崩了不影响后面的章
                    failures.append((module.CHAPTER, f"{type(exc).__name__}: {exc}"))
                    print(f"    ✗ {type(exc).__name__}: {exc}", flush=True)
                    traceback.print_exc()
        finally:
            browser.close()

    print("\n=== 汇总 ===")
    total = 0
    for name in names:
        module = load_spec(name)
        count = len(list_pngs(module.CHAPTER))
        total += count
        flag = " " if count else "（空）"
        print(f"  {module.CHAPTER}  {module.TITLE:<26} {count:>3} 张 {flag}")
    print(f"  合计 {total} 张，输出目录 {IMAGES_DIR}")

    if failures:
        print("\n失败章节：")
        for chapter, reason in failures:
            print(f"  {chapter}: {reason}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

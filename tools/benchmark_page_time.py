#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/benchmark_page_time.py —— 3.1 基准测试（页面响应时间）实测脚本。

用 Playwright（Chromium headless）驱动真实前端，逐页测量：
* **TTFB**：`performance.navigation.responseStart`（文档首字节）
* **DOM / Load**：`domContentLoadedEventEnd` / `loadEventEnd`
* **完整加载时间（ready_ms）**：
  `max(loadEventEnd, 关键选择器出现时刻, 首屏所有 /api/* 响应完成时刻)`
  即「页面结构 + 关键内容 + 首屏业务数据全部落定」的时间点。

口径
----
* 浏览器每次加载禁用缓存（`Network.setCacheDisabled`），等价于 e2e 的逐页清缓存；
  服务端为预热后状态（先跑 1 轮预热，不纳入统计）。
* 页面清单按当前前端菜单/路由核对（34 个页面：菜单 30 页 + SPC 3 页 + 报警中心 1 页）。
* 默认每页测 5 轮，输出平均 / P95 / 最大，同时记录该页首屏 `/api/*` 调用次数与最慢接口。

用法
----
    /root/anaconda3/envs/shiyu/bin/python tools/benchmark_page_time.py \\
        --frontend http://127.0.0.1:5174 --api-base http://127.0.0.1:8012 \\
        --runs 5 --out data/log/benchmark/page_response.json
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: 当前前端实际页面清单（2026-12-17 按 router/index.js + config/menu.js 核对）：
#: 菜单 30 页（overview 1 + datahub 3 + tightening 5 + rootcause 2 + trace 3 +
#: blockchain 1 + supplier 1 + maintenance 5 + rectify 1 + inspect 3 +
#: knowledge 2 + vision 2 + qa 1）+ spc 3 页 + alarm 1 页 = 34 页。
#: (name, route, key_selector, is_key)
PAGES: list[tuple[str, str, str, bool]] = [
    ("overview", "/overview", ".ov-module-card", True),
    ("datahub-ingest", "/datahub/ingest", "table.tbl tbody tr", False),
    ("datahub-govern", "/datahub/govern", "table.tbl tbody tr", False),
    ("datahub-service", "/datahub/service", "table.tbl tbody tr", False),
    ("spc-chart", "/spc/chart", ".chart canvas", True),
    ("spc-alarm3", "/spc/alarm3", "table.tbl tbody tr", False),
    ("spc-report", "/spc/report", ".desc-box", False),
    ("tightening-realtime", "/tightening/realtime", ".chart canvas", True),
    ("tightening-cpk", "/tightening/cpk", ".chart canvas", True),
    ("tightening-stats", "/tightening/stats", "table.tbl tbody tr", False),
    ("tightening-detail", "/tightening/detail", "table.tbl tbody tr", False),
    ("tightening-rootcause", "/tightening/rootcause", ".rc-report", False),
    ("rootcause-engine", "/rootcause/engine", ".kpi-card", True),
    ("rootcause-suggest", "/rootcause/suggest", ".desc-box", False),
    ("trace-backward", "/trace/backward", ".chain-step", False),
    ("trace-forward", "/trace/forward", "table.tbl tbody tr", True),
    ("trace-chain", "/trace/chain", "table.tbl tbody tr", False),
    ("blockchain", "/blockchain", ".evidence-ledger .kpi-card", True),
    ("supplier-baolong", "/supplier/baolong", ".bl-report", True),
    ("maintenance-workshop", "/maintenance/workshop", ".pdm-risk-table tbody tr", True),
    ("maintenance-health", "/maintenance/health", ".hs-kpi", True),
    ("maintenance-tsanomaly", "/maintenance/tsanomaly", ".tsa-scope__canvas canvas", False),
    ("maintenance-foundation", "/maintenance/foundation", ".df-group-head", False),
    ("maintenance-qa", "/maintenance/qa", ".ask-composer", False),
    ("rectify", "/rectify", ".kpi-card", True),
    ("inspect-plan", "/inspect/plan", "table.tbl tbody tr", False),
    ("inspect-run", "/inspect/run", "table.tbl tbody tr", False),
    ("inspect-result", "/inspect/result", ".kpi-card", True),
    ("knowledge-graph", "/knowledge/graph", ".chart canvas", True),
    ("knowledge-fmea", "/knowledge/fmea", "table.tbl tbody tr", False),
    ("vision-detect", "/vision/detect", ".vision-page table.tbl", False),
    ("vision-samples", "/vision/samples", ".vision-page .vision-head", False),
    ("qa", "/qa", ".ask-welcome__card", True),
    ("alarm", "/alarm", ".alarm-item", True),
]

def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    rank = (len(xs) - 1) * p
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (rank - lo)


def stat(values: list[float]) -> dict[str, float]:
    if not values:
        return {"avg": 0.0, "p95": 0.0, "min": 0.0, "max": 0.0}
    return {
        "avg": round(statistics.fmean(values), 1),
        "p95": round(percentile(values, 0.95), 1),
        "min": round(min(values), 1),
        "max": round(max(values), 1),
    }


def resolve_token(base: str) -> str:
    from tools._bench_auth import resolve_bench_token  # noqa: PLC0415

    return resolve_bench_token(base)


def is_api_url(url: str) -> bool:
    try:
        path = urllib.parse.urlparse(url).path
    except Exception:  # noqa: BLE001
        return False
    return path.startswith("/api/")


def page_url(frontend: str, route: str) -> str:
    frag = route[1:] if route.startswith("/#") else route
    if not frag.startswith("#"):
        frag = "#" + frag.lstrip("/")
    return f"{frontend.rstrip('/')}/?t={int(time.time() * 1000)}{frag}"


def measure_once(page: Any, frontend: str, route: str, selector: str, timeout_s: float = 25.0) -> dict[str, Any]:
    """加载一个路由并返回 TTFB / load / 完整加载时间等指标。"""
    active: dict[Any, float] = {}
    last_api_event = [time.monotonic()]
    api_errors: list[str] = []

    def on_request(req: Any) -> None:
        if is_api_url(req.url):
            active[req] = time.monotonic()
            last_api_event[0] = time.monotonic()

    def on_done(req: Any) -> None:
        if req in active:
            active.pop(req, None)
            last_api_event[0] = time.monotonic()

    def on_failed(req: Any) -> None:
        if req in active:
            active.pop(req, None)
            last_api_event[0] = time.monotonic()
            api_errors.append(f"{req.method} {req.url} {req.failure}")

    def on_response(resp: Any) -> None:
        # 501/502/503 表示该能力尚未交付（与 e2e_web.mjs 口径一致），单列不判页面失败
        if is_api_url(resp.url) and resp.status >= 400 and resp.status not in (501, 502, 503):
            api_errors.append(f"{resp.request.method} {resp.url} HTTP {resp.status}")

    page.on("request", on_request)
    page.on("requestfinished", on_done)
    page.on("requestfailed", on_failed)
    page.on("response", on_response)

    result: dict[str, Any] = {
        "url": page_url(frontend, route),
        "ok": False,
        "missing": [],
    }
    try:
        page.goto(result["url"], wait_until="domcontentloaded", timeout=int(timeout_s * 1000))
        try:
            page.wait_for_load_state("load", timeout=int(timeout_s * 1000))
        except Exception:  # noqa: BLE001
            result["missing"].append("wait load timeout")
        page.wait_for_selector(selector, state="attached", timeout=int(timeout_s * 1000))
        selector_ms = float(page.evaluate("performance.now()"))
        result["selector_ms"] = round(selector_ms, 1)

        # 等待首屏 API 全部落定：没有在途 /api/* 请求，且静默 350ms
        deadline = time.monotonic() + timeout_s
        quiet = False
        while time.monotonic() < deadline:
            if not active and (time.monotonic() - last_api_event[0]) >= 0.35:
                quiet = True
                break
            page.wait_for_timeout(40)
        if not quiet:
            result["missing"].append("api quiet timeout")
        # 再让出一帧，确保渲染提交
        page.wait_for_timeout(60)

        metrics = page.evaluate(
            """() => {
              const nav = performance.getEntriesByType('navigation')[0] || {};
              const resources = performance.getEntriesByType('resource')
                .filter((r) => {
                  try { return new URL(r.name).pathname.startsWith('/api/'); }
                  catch (e) { return false; }
                })
                .map((r) => ({
                  name: new URL(r.name).pathname + (new URL(r.name).search || ''),
                  start: r.startTime,
                  end: r.responseEnd,
                  duration: r.duration,
                  status: r.responseStatus || 0,
                }));
              return { nav: {
                  ttfb: nav.responseStart || 0,
                  dom: nav.domContentLoadedEventEnd || 0,
                  load: nav.loadEventEnd || 0,
                  duration: nav.duration || 0,
                }, resources };
            }"""
        )
        nav = metrics["nav"]
        resources = metrics["resources"]
        api_end = max((r["end"] for r in resources), default=0.0)
        api_max = max((r["duration"] for r in resources), default=0.0)
        slowest = ""
        if resources:
            slow = max(resources, key=lambda r: r["duration"])
            slowest = slow["name"]
        full_ms = max(float(nav.get("load") or 0), selector_ms, float(api_end))
        result.update({
            "ok": True,
            "ttfb_ms": round(float(nav.get("ttfb") or 0), 1),
            "dom_ms": round(float(nav.get("dom") or 0), 1),
            "load_ms": round(float(nav.get("load") or 0), 1),
            "full_ms": round(full_ms, 1),
            "api_count": len(resources),
            "api_max_ms": round(float(api_max), 1),
            "api_slowest": slowest,
            "api_errors": api_errors[:5],
        })
        if api_errors:
            result["missing"].append(f"api errors {len(api_errors)}")
    except Exception as e:  # noqa: BLE001
        result["missing"].append(f"{type(e).__name__}: {str(e).splitlines()[0][:180]}")
    finally:
        for evt, fn in (
            ("request", on_request),
            ("requestfinished", on_done),
            ("requestfailed", on_failed),
            ("response", on_response),
        ):
            try:
                page.remove_listener(evt, fn)
            except Exception:  # noqa: BLE001
                pass
    if result["missing"]:
        result["ok"] = False
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="3.1 基准测试（页面响应时间）")
    ap.add_argument("--frontend", default="http://127.0.0.1:5174")
    ap.add_argument("--api-base", default="http://127.0.0.1:8012")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--only", default="", help="逗号分隔的页面 name，仅测指定页")
    ap.add_argument("--skip-warmup", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "data" / "log" / "benchmark" / "page_response.json"))
    args = ap.parse_args()

    token = resolve_token(args.api_base)
    if not token:
        print("无法获取测试令牌", file=sys.stderr)
        return 2

    pages = PAGES
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        pages = [p for p in PAGES if p[0] in wanted]
        if not pages:
            print(f"--only {args.only} 没有匹配到页面", file=sys.stderr)
            return 2

    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    started_at = datetime.now().isoformat(timespec="seconds")
    report: dict[str, Any] = {
        "started_at": started_at,
        "frontend": args.frontend.rstrip("/"),
        "api_base": args.api_base.rstrip("/"),
        "runs": args.runs,
        "cache_state": "浏览器每次加载禁用缓存（Network.setCacheDisabled）；服务端预热后",
        "viewport": {"width": 1680, "height": 1000},
        "pages": [],
        "summary": {},
    }

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        report["browser"] = {"name": "chromium", "version": browser.version}
        context = browser.new_context(viewport={"width": 1680, "height": 1000})
        context.add_init_script(
            "try { localStorage.setItem('jac_auth_token', '"
            + token.replace("'", "\\'")
            + "'); } catch (e) {}"
        )
        context.add_init_script("try { localStorage.setItem('jac.qa.historyCollapsed', '1'); } catch (e) {}")

        # 新开 page 并禁用缓存
        def new_page() -> Any:
            pg = context.new_page()
            cdp = context.new_cdp_session(pg)
            cdp.send("Network.enable")
            cdp.send("Network.setCacheDisabled", {"cacheDisabled": True})
            return pg

        # 预热：每页跑一次，让 Vite 模块转换缓存与服务端缓存热起来
        if not args.skip_warmup:
            print(f"预热 {len(pages)} 页…")
            wp = new_page()
            for name, route, selector, is_key in pages:
                r = measure_once(wp, args.frontend, route, selector, timeout_s=25.0)
                print(f"  [warm] {name:28s} full={r.get('full_ms', '-')}ms ok={r['ok']}", flush=True)
            wp.close()

        for name, route, selector, is_key in pages:
            runs: list[dict[str, Any]] = []
            for i in range(max(1, args.runs)):
                r: dict[str, Any] = {"ok": False, "missing": ["not-run"]}
                attempts = 0
                for attempt in range(3):
                    attempts = attempt + 1
                    pg = new_page()
                    r = measure_once(pg, args.frontend, route, selector, timeout_s=25.0)
                    try:
                        pg.close()
                    except Exception:  # noqa: BLE001
                        pass
                    if r.get("ok"):
                        break
                    # 并发环境偶发后端重启/瞬时 500：短暂等待后重试该轮
                    time.sleep(1.0)
                r["run"] = i + 1
                r["attempts"] = attempts
                runs.append(r)
            ok_runs = [x for x in runs if x.get("ok")]
            fulls = [x["full_ms"] for x in ok_runs]
            ttfbs = [x["ttfb_ms"] for x in ok_runs]
            loads = [x["load_ms"] for x in ok_runs]
            entry = {
                "name": name,
                "route": route,
                "key_selector": selector,
                "is_key": is_key,
                "ok": len(ok_runs) == len(runs),
                "ok_runs": len(ok_runs),
                "runs": runs,
                "stats": {
                    "full": stat(fulls),
                    "ttfb": stat(ttfbs),
                    "load": stat(loads),
                },
                "missing": sorted({m for x in runs for m in (x.get("missing") or [])})[:8],
            }
            report["pages"].append(entry)
            st = entry["stats"]["full"]
            print(
                f"  {'✓' if entry['ok'] else '✗'} {name:28s} full avg={st['avg']:7.1f} "
                f"p95={st['p95']:7.1f} max={st['max']:7.1f} ok={entry['ok_runs']}/{len(runs)}"
                + (f" missing={entry['missing']}" if entry["missing"] else ""),
                flush=True,
            )

        context.close()
        browser.close()

    # 汇总
    all_pages = report["pages"]
    key_pages = [p for p in all_pages if p["is_key"]]
    unique_routes: dict[str, dict[str, Any]] = {}
    for p in all_pages:
        unique_routes.setdefault(p["route"], p)

    def page_avg(entries: list[dict[str, Any]], metric: str = "full") -> dict[str, Any]:
        vals = [e["stats"][metric]["avg"] for e in entries if e["ok_runs"]]
        all_samples = [
            x[f"{metric}_ms"] for e in entries for x in e["runs"] if x.get("ok")
        ]
        return {
            "pages": len(entries),
            "mean_of_page_avg_ms": round(statistics.fmean(vals), 1) if vals else 0.0,
            "max_page_avg_ms": round(max(vals), 1) if vals else 0.0,
            "pooled_avg_ms": round(statistics.fmean(all_samples), 1) if all_samples else 0.0,
            "pooled_p95_ms": round(percentile(all_samples, 0.95), 1) if all_samples else 0.0,
        }

    report["summary"] = {
        "all_pages": page_avg(all_pages),
        "key_pages": page_avg(key_pages),
        "unique_routes": len(unique_routes),
        "failed_pages": [p["name"] for p in all_pages if not p["ok"]],
        "thresholds_ms": {"key_page_avg": 3000, "all_page_avg": 5000},
    }
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始结果已写入: {out_path}")
    s = report["summary"]
    print(
        f"关键页 {s['key_pages']['pages']} 个：平均={s['key_pages']['mean_of_page_avg_ms']}ms，"
        f"最大页均值={s['key_pages']['max_page_avg_ms']}ms"
    )
    print(
        f"全部页 {s['all_pages']['pages']} 条场景（{s['unique_routes']} 独立路由）："
        f"平均={s['all_pages']['mean_of_page_avg_ms']}ms，"
        f"最大页均值={s['all_pages']['max_page_avg_ms']}ms，"
        f"失败页={s['failed_pages']}"
    )
    return 0 if not s["failed_pages"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

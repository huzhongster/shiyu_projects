#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AI智能运营驾驶舱只读 UAT。

验证：
- 四个周期切换、URL 查询参数与报告联动；
- 计划/停机/质量/风险/设备/口径六个折叠区可展开；
- 折叠状态刷新后保留；
- 计划/停机/质量三个快捷入口可达；
- 1440 / 1100 / 850 宽度无横向溢出；
- 不发送聊天、不上传、不点击任何写操作。
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

PERIODS = [
    ("当日", "1d"),
    ("最近7日", "7d"),
    ("最近15日", "15d"),
    ("最近30日", "30d"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:5175")
    parser.add_argument("--out", default="log/qa")
    args = parser.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) / f"uat-cockpit-{stamp}"
    out.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    failures = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        errors: list[str] = []
        bad_responses: list[dict] = []

        page.on(
            "console",
            lambda message: errors.append(f"console.{message.type}: {message.text}")
            if message.type == "error" else None,
        )
        page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
        page.on(
            "response",
            lambda response: bad_responses.append(
                {"status": response.status, "url": response.url}
            ) if response.status >= 500 else None,
        )

        try:
            page.goto(
                f"{args.base}/#/production/index?period=1d",
                wait_until="domcontentloaded",
                timeout=120000,
            )
            page.wait_for_function(
                """() => {
                  const h = document.querySelector('.cockpit-report h3');
                  return h && h.innerText.includes('本期计划');
                }""",
                timeout=120000,
            )
            page.wait_for_timeout(2500)

            assert page.locator(".cockpit-period").count() == 4, "周期按钮不是 4 个"
            assert page.locator(".cockpit-kpi").count() == 6, "默认应只展开「计划执行」6 项"
            assert page.locator(".cockpit-kpi-group").count() == 5, "KPI 分组不是 5 个"
            assert page.locator(".cockpit-kpi-group.is-open").count() == 1, "默认只应展开计划执行组"
            assert page.locator(".cockpit-section").count() == 6, "折叠区不是 6 个"
            assert page.locator(".cockpit-section.is-open").count() == 0, "详情区默认没有全部收起"
            assert "当日" in page.locator(".cockpit-period.is-active").inner_text()

            # 非计划组的 KPI 折叠/展开也要可点击
            second_group = page.locator(".cockpit-kpi-group").nth(1)
            second_group.locator(".cockpit-kpi-group__head").click()
            page.wait_for_timeout(300)
            assert "is-open" in (second_group.get_attribute("class") or ""), "KPI 分组没有展开"
            assert page.locator(".cockpit-kpi").count() > 6
            second_group.locator(".cockpit-kpi-group__head").click()
            page.wait_for_timeout(300)
            assert "is-open" not in (second_group.get_attribute("class") or ""), "KPI 分组没有收起"
            assert page.locator(".cockpit-kpi").count() == 6
            results.append({"case": "kpi-group:toggle", "status": "pass"})

            # 直接点「展开/收起」文字也必须生效（用户实际点击的位置）
            first_section = page.locator(".cockpit-section").first
            first_section.locator(".cockpit-section__toggle-text").click()
            page.wait_for_timeout(500)
            assert "is-open" in (first_section.get_attribute("class") or ""), "点击展开文字没有展开"
            assert first_section.locator(".cockpit-section__toggle-text").inner_text() == "收起"
            first_section.locator(".cockpit-section__toggle-text").click()
            page.wait_for_timeout(300)
            assert "is-open" not in (first_section.get_attribute("class") or ""), "点击收起文字没有收起"
            results.append({"case": "section:toggle-text", "status": "pass"})

            previous = page.locator(".cockpit-report h3").inner_text()
            for label, key in PERIODS:
                page.get_by_role("tab", name=label, exact=True).click()
                if key != "1d":
                    page.wait_for_function(
                        """(oldText) => {
                          const h = document.querySelector('.cockpit-report h3');
                          return h && h.innerText.includes('本期计划') && h.innerText !== oldText;
                        }""",
                        arg=previous,
                        timeout=120000,
                    )
                page.wait_for_timeout(1200)
                previous = page.locator(".cockpit-report h3").inner_text()
                # 等当前周期的所有 KPI 请求收口，避免测试在请求中途导航制造假异常
                page.wait_for_function(
                    "() => document.querySelectorAll('.hx-kpi__skeleton').length === 0",
                    timeout=120000,
                )
                page.wait_for_timeout(300)
                assert f"period={key}" in page.url, f"{label} 未同步 URL"
                screenshot = out / f"period-{key}.png"
                page.screenshot(path=str(screenshot), full_page=True)
                results.append(
                    {
                        "case": f"period:{label}",
                        "status": "pass",
                        "url": page.url,
                        "headline": previous,
                        "screenshot": str(screenshot),
                    }
                )

            # 浏览器后退/前进应恢复对应周期（周期切换走 push，不是 replace）
            page.go_back()
            page.wait_for_timeout(2500)
            assert "period=15d" in page.url, f"后退未回到 15d：{page.url}"
            assert "本期计划" in page.locator(".cockpit-report h3").inner_text()
            page.go_forward()
            page.wait_for_timeout(2500)
            assert "period=30d" in page.url, f"前进未回到 30d：{page.url}"
            results.append({"case": "history:back-forward", "status": "pass", "url": page.url})

            # 展开所有 KPI 组，确认 23 项指标都能渲染
            for _ in range(6):
                closed_groups = page.locator(".cockpit-kpi-group:not(.is-open)")
                if not closed_groups.count():
                    break
                closed_groups.first.locator(".cockpit-kpi-group__head").click()
                page.wait_for_timeout(350)
            assert page.locator(".cockpit-kpi-group.is-open").count() == 5, "仍有 KPI 分组未展开"
            assert page.locator(".cockpit-kpi").count() == 23, "展开后 KPI 不是 23 项"
            results.append({"case": "kpi-group:all-open", "status": "pass"})

            # 展开全部区块（每个区块是独立折叠容器）
            for _ in range(8):
                closed = page.locator(".cockpit-section:not(.is-open)")
                if not closed.count():
                    break
                closed.first.locator(".cockpit-section__head").click(timeout=30000)
                page.wait_for_timeout(1200)
            page.wait_for_timeout(2500)
            assert page.locator(".cockpit-section.is-open").count() == 6, "仍有折叠区未展开"
            assert page.locator(".cockpit-section canvas").count() >= 1, "没有渲染趋势图"
            assert "时间窗口" in page.locator(".cockpit-caliber").inner_text(), "口径说明内容未渲染"
            page.screenshot(path=str(out / "all-sections-open.png"), full_page=True)

            # 刷新后折叠状态应保留（口径说明之前被展开）
            page.reload(wait_until="domcontentloaded", timeout=120000)
            page.wait_for_timeout(7000)
            assert page.locator(".cockpit-section.is-open").count() == 6, "刷新后折叠状态丢失"

            # 三个详情入口
            for label, route, shot in [
                ("计划达成", "/production/plan", "quick-plan.png"),
                ("停机分析", "/production/downtime", "quick-downtime.png"),
                ("质量运营", "/production/quality", "quick-quality.png"),
            ]:
                page.goto(
                    f"{args.base}/#/production/index?period=7d",
                    wait_until="domcontentloaded",
                    timeout=120000,
                )
                page.wait_for_timeout(7000)
                page.get_by_role("button", name=label, exact=True).first.click()
                page.wait_for_timeout(1800)
                assert route in page.url, f"{label} 快捷入口未跳到 {route}"
                page.screenshot(path=str(out / shot), full_page=True)
                results.append({"case": f"quick-link:{label}", "status": "pass", "url": page.url})

            # 响应式：不出现整页横向滚动
            page.goto(
                f"{args.base}/#/production/index?period=7d",
                wait_until="domcontentloaded",
                timeout=120000,
            )
            page.wait_for_timeout(7000)
            for width, height, name in [(1440, 1000, "1440"), (1100, 900, "1100"), (850, 900, "850")]:
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(1200)
                overflow = page.evaluate(
                    """() => {
                      const root = document.documentElement;
                      const grid = document.querySelector('.cockpit-grid');
                      return {
                        page: root.scrollWidth - window.innerWidth,
                        grid: grid ? grid.scrollWidth - grid.clientWidth : 0,
                      };
                    }"""
                )
                assert overflow["page"] <= 2, f"{width}px 页面横向溢出 {overflow['page']}px"
                assert overflow["grid"] <= 2, f"{width}px 驾驶舱横向溢出 {overflow['grid']}px"
                page.screenshot(path=str(out / f"responsive-{name}.png"), full_page=True)
                results.append(
                    {
                        "case": f"responsive:{name}",
                        "status": "pass",
                        "overflow": overflow,
                    }
                )

            if errors:
                raise AssertionError(f"浏览器错误：{errors[:10]}")
            if bad_responses:
                raise AssertionError(f"5xx 响应：{bad_responses[:10]}")

            results.append({"case": "console", "status": "pass", "errors": []})
        except Exception as exc:  # noqa: BLE001
            failures += 1
            results.append(
                {
                    "case": "uat",
                    "status": "fail",
                    "error": f"{type(exc).__name__}: {exc}",
                    "console_errors": errors[:20],
                    "bad_responses": bad_responses[:20],
                }
            )
            try:
                page.screenshot(path=str(out / "failure.png"), full_page=True)
            except Exception:  # noqa: BLE001
                pass
        finally:
            browser.close()

    report = {
        "started_at": stamp,
        "base": args.base,
        "results": results,
        "failures": failures,
        "console_errors": errors[:20],
        "bad_responses": bad_responses[:20],
    }
    (out / "result.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

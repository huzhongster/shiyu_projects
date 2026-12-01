"""截图流水线的公共能力：页面操作 + 图内标注（不依赖 Pillow）。

设计取舍
--------
* **不截图前先"造数据"**：数据由 ``backend/tools/seed_tutorial_tenant.py`` 负责，
  截图脚本只负责「点哪里、看到什么」，出图才有可重放性。
* **标注用 DOM 注入**：红框 + 圆形序号徽标是临时插进页面的 ``div``，
  截完立刻删掉 —— 不需要 Pillow 画图，也不会污染产品代码。
* **失败即抛错**：选择器找不到、文字没出现，直接抛 :class:`CaptureError`，
  绝不静默产出一张旧图。教程图片错一张比缺一张危害大。

给写 spec 的同学
----------------
``ctx.goto('/wo/WO-01')`` → ``ctx.shot('工单列表', highlight='新建工单')``
一句话一张图。需要点开弹窗就先 ``ctx.click('新建工单')`` 再 ``ctx.shot(...)``。
"""

from __future__ import annotations

import os
import struct
import time
from pathlib import Path
from typing import Sequence

from playwright.sync_api import Locator, Page

TUTORIAL_DIR = Path(__file__).resolve().parents[1]
IMAGES_DIR = TUTORIAL_DIR / "images"
REPO_ROOT = TUTORIAL_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"

#: 截图用的前端地址：默认走教学 vite（``vite.tutorial.config.ts``，端口 5200）。
BASE_URL = os.environ.get("TUTORIAL_BASE_URL", "http://127.0.0.1:5200").rstrip("/")
#: 教学后端地址，只用于开跑前的健康检查。
API_URL = os.environ.get("TUTORIAL_API_URL", "http://127.0.0.1:8031").rstrip("/")

#: 六个演示账号（与 ``backend/app/cli.py`` 的 seed 一致）。
ROLE_ACCOUNTS: dict[str, dict[str, str]] = {
    "admin": {"account": "admin", "password": "Admin@123", "label": "系统管理员"},
    "planner": {"account": "planner", "password": "Aa123456", "label": "计划员"},
    "worker": {"account": "worker", "password": "Aa123456", "label": "操作工"},
    "keeper": {"account": "keeper", "password": "Aa123456", "label": "仓管员"},
    "qc": {"account": "qc", "password": "Aa123456", "label": "质检员"},
    "finance": {"account": "finance", "password": "Aa123456", "label": "财务"},
}

#: 截图前注入的样式：隐藏只在开发态出现的 Mock 面板，避免出现在教程图里。
HIDE_CSS = """
.dev-mock { display: none !important; }
/* 截图时禁用所有过渡/动画，避免花图 */
*, *::before, *::after { transition: none !important; animation: none !important; }
"""


class CaptureError(RuntimeError):
    """截图脚本无法继续时抛出（选择器不对、文字没出现、图片不算数）。"""


def png_size(path: Path) -> tuple[int, int]:
    """读 PNG 头拿宽高，不依赖 Pillow。"""
    with path.open("rb") as fh:
        head = fh.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        raise CaptureError(f"不是合法 PNG：{path}")
    return struct.unpack(">II", head[16:24])


class Capture:
    """一章一个实例：负责导航、点击、标注、截图、记账。"""

    def __init__(self, page: Page, chapter: str, title: str, *, keep: bool = False) -> None:
        self.page = page
        self.chapter = chapter
        self.title = title
        self.out_dir = IMAGES_DIR / chapter
        self.keep = keep
        self.shots: list[Path] = []
        self._seq = 0
        if not keep and self.out_dir.exists():
            for old in sorted(self.out_dir.glob("*.png")):
                old.unlink()

    # ------------------------------------------------------------------ 导航
    def goto(self, path: str, *, settle: int = 900) -> None:
        """打开站内页面并等它渲染稳（history 路由，直接给真实路径）。"""
        url = path if path.startswith("http") else f"{BASE_URL}{path}"
        self.page.goto(url, wait_until="domcontentloaded")
        self.page.wait_for_selector("main", timeout=20000)
        self.page.wait_for_timeout(settle)

    def reload(self, *, settle: int = 900) -> None:
        self.page.reload(wait_until="domcontentloaded")
        self.page.wait_for_selector("main", timeout=20000)
        self.page.wait_for_timeout(settle)

    def as_role(self, role: str, *, path: str | None = None, settle: int = 1200) -> None:
        """切换到另一个演示账号（换人看界面，用于「角色视角」类截图）。"""
        if role not in ROLE_ACCOUNTS:
            raise CaptureError(f"未知角色：{role}")
        account = ROLE_ACCOUNTS[role]
        current = path or (self.page.url.replace(BASE_URL, "") or "/")
        self.page.evaluate(
            """([a, p]) => {
                localStorage.setItem('cfg.demo.account', a);
                localStorage.setItem('cfg.demo.password', p);
                sessionStorage.removeItem('cfg.auth.token');
            }""",
            [account["account"], account["password"]],
        )
        self.goto(current, settle=settle)

    # ------------------------------------------------------------------ 交互
    def locator(self, target: str | Locator) -> Locator:
        """把「中文字面量 / CSS 选择器 / Locator」统一成 Locator。

        纯中文（不含 CSS 元字符）时按**可见文字**找，取第一个可见的；
        以 ``.`` ``#`` ``[`` ``text=`` 开头时当选择器用。
        """
        if isinstance(target, Locator):
            return target
        # 是否是选择器：以 . # [ 开头，或含 CSS/Playwright 链式语法的 > : [ 等字符。
        # 中文文案里不会出现这些半角符号，所以这个判断足够稳。
        looks_like_css = (
            target[:1] in ".#["
            or target.startswith(("text=", "css=", "xpath="))
            or any(ch in target for ch in ">:[")
        )
        if looks_like_css:
            loc = self.page.locator(target)
            if loc.count() == 0:
                raise CaptureError(f"选择器没匹配到元素：{target}")
            return loc.first
        # 文字匹配：按钮/链接/表格单元格都适用
        loc = self.page.get_by_text(target, exact=False)
        count = loc.count()
        for i in range(count):
            item = loc.nth(i)
            try:
                if item.is_visible():
                    return item.first
            except Exception:  # noqa: BLE001 - 元素在动画里被替换，继续找下一个
                continue
        raise CaptureError(f"页面上找不到可见文字：{target}")

    def click(self, target: str | Locator, *, settle: int = 700, nth: int = 0) -> None:
        """点按钮/链接/菜单项，点完给界面留出反应时间。"""
        loc = self.locator(target)
        if nth:
            loc = loc.nth(nth)
        loc.click()
        self.page.wait_for_timeout(settle)

    def fill(self, label: str, value: str, *, settle: int = 250) -> None:
        """按界面上看得见的中文字段名填值。"""
        field = self.field(label)
        field.fill(str(value))
        self.page.wait_for_timeout(settle)

    def select(self, label: str, option: str, *, settle: int = 400) -> None:
        """按字段名选中下拉里的某个选项文案。

        选项文案常带空格（如 ``张三（E001） ``），精确匹配会失败，
        所以精确匹配不中时退化为「包含匹配」，直接改 value 并派发 change。
        """
        field = self.field(label, kind="select")
        try:
            field.select_option(label=option)
        except Exception:  # noqa: BLE001
            handle = field.element_handle()
            matched = self.page.evaluate(
                """([el, want]) => {
                    const opt = [...el.options].find(o => (o.text || '').trim().includes(want));
                    if (!opt) return '';
                    el.value = opt.value;
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    return (opt.text || '').trim();
                }""",
                [handle, option],
            )
            if not matched:
                raise CaptureError(f"下拉「{label}」里没有选项「{option}」") from None
        self.page.wait_for_timeout(settle)

    def field(self, label: str, *, kind: str = "input, textarea, select") -> Locator:
        """按字段标签找输入控件（兼容本项目 cfg 组件与引擎页两种写法）。"""
        scopes = (
            f'.cfg-field:has-text("{label}")',
            f'.app-field:has-text("{label}")',
            f'.form-item:has-text("{label}")',
            f'.el-form-item:has-text("{label}")',
            f'label:has-text("{label}")',
        )
        for scope in scopes:
            box = self.page.locator(scope)
            if box.count() == 0:
                continue
            target = box.first.locator(kind)
            if target.count() == 0:
                continue
            candidate = target.first
            try:
                if candidate.is_visible():
                    return candidate
            except Exception:  # noqa: BLE001
                continue
        raise CaptureError(f"找不到字段「{label}」的输入控件")

    def wait_text(self, text: str, *, timeout: int = 10000) -> None:
        """等某段文字出现（用于确认保存成功、列表刷新等）。"""
        try:
            self.page.get_by_text(text, exact=False).first.wait_for(timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            raise CaptureError(f"等不到文字「{text}」出现：{exc}") from exc

    def wait(self, ms: int = 500) -> None:
        self.page.wait_for_timeout(ms)

    def scroll_to(self, target: str | Locator, *, settle: int = 300) -> None:
        """把元素滚到视口中央，长表单截图时用。"""
        loc = self.locator(target)
        loc.scroll_into_view_if_needed()
        self.page.wait_for_timeout(settle)

    def js(self, script: str, arg: object = None):
        """执行一段页面脚本；``arg`` 会被序列化成参数。"""
        return self.page.evaluate(script, arg) if arg is not None else self.page.evaluate(script)

    # ------------------------------------------------------------------ 截图
    def shot(
        self,
        name: str,
        *,
        highlight: str | Locator | Sequence[str | Locator] | None = None,
        labels: Sequence[str] | None = None,
        full_page: bool = False,
        badge: bool = True,
    ) -> Path:
        """截一张图并落盘，返回文件路径。

        :param name: 图片名（中文即可），自动加 ``01_`` 序号前缀
        :param highlight: 要框起来的元素，可给多个；纯文字时按界面文案匹配
        :param labels: 徽标文字，缺省用 ①②③ 数字
        :param full_page: 是否为整页长图
        """
        targets: list[str | Locator] = []
        if highlight is not None:
            targets = list(highlight) if isinstance(highlight, (list, tuple)) else [highlight]

        # 先把目标滚进视口，保证框和元素都在画面里
        boxes = []
        for item in targets:
            loc = self.locator(item)
            try:
                loc.scroll_into_view_if_needed(timeout=5000)
            except Exception:  # noqa: BLE001 - 已经完整可见时 Playwright 会跳过
                pass
            box = loc.bounding_box()
            if box is None:
                raise CaptureError(f"元素不可见，无法标注：{item}")
            boxes.append(box)
        self.page.wait_for_timeout(200)

        self._annotate(boxes, labels=labels, full_page=full_page, badge=badge)
        path = self._next_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=full_page, animations="disabled")
        self._clear_annotate()

        width, height = png_size(path)
        if path.stat().st_size < 5_000:
            raise CaptureError(f"图片太小（{path.stat().st_size} 字节），疑似白屏：{path.name}")
        self.shots.append(path)
        print(f"    ✓ {self.chapter}/{path.name}  {width}x{height}", flush=True)
        return path

    # ------------------------------------------------------------------ 内部
    def _next_path(self, name: str) -> Path:
        self._seq += 1
        slug = name.replace("/", "_").replace(" ", "_")
        return self.out_dir / f"{self._seq:02d}_{slug}.png"

    def _annotate(
        self,
        boxes: list[dict],
        *,
        labels: Sequence[str] | None,
        full_page: bool,
        badge: bool,
    ) -> None:
        payload = {
            "mode": "full" if full_page else "viewport",
            "boxes": [
                {"x": b["x"], "y": b["y"], "w": b["width"], "h": b["height"]} for b in boxes
            ],
            "labels": list(labels) if labels else [],
            "badge": badge,
        }
        self.page.evaluate(ANNOTATE_JS, payload)

    def _clear_annotate(self) -> None:
        self.page.evaluate(
            "() => { const el = document.getElementById('__cap_overlay');"
            " if (el) el.remove(); }"
        )


#: 注入红框 + 序号徽标。坐标换算交给浏览器，Python 只给视口坐标。
ANNOTATE_JS = r"""
(payload) => {
  const old = document.getElementById('__cap_overlay');
  if (old) old.remove();
  const wrap = document.createElement('div');
  wrap.id = '__cap_overlay';
  if (payload.mode === 'full') {
    const sx = window.scrollX, sy = window.scrollY;
    wrap.style.cssText =
      'position:absolute;left:' + sx + 'px;top:' + sy + 'px;width:1px;height:1px;' +
      'overflow:visible;pointer-events:none;z-index:2147483000';
  } else {
    wrap.style.cssText =
      'position:fixed;inset:0;pointer-events:none;z-index:2147483000';
  }
  const nums = '①②③④⑤⑥⑦⑧⑨⑩';
  payload.boxes.forEach((b, i) => {
    const ring = document.createElement('div');
    const pad = 4;
    ring.style.cssText =
      'position:absolute;box-sizing:border-box;' +
      'left:' + (b.x - pad) + 'px;top:' + (b.y - pad) + 'px;' +
      'width:' + (b.w + pad * 2) + 'px;height:' + (b.h + pad * 2) + 'px;' +
      'border:3px solid #ff3b30;border-radius:8px;' +
      'background:rgba(255,59,48,0.07);' +
      'box-shadow:0 0 0 3px rgba(255,255,255,0.65)';
    wrap.appendChild(ring);
    if (!payload.badge) return;
    const text = payload.labels[i] || (i < nums.length ? nums[i] : String(i + 1));
    const tag = document.createElement('div');
    const big = text.length > 2;
    tag.style.cssText =
      'position:absolute;left:' + (b.x - pad - 12) + 'px;top:' + (b.y - pad - 14) + 'px;' +
      'min-width:26px;height:26px;padding:0 8px;box-sizing:border-box;' +
      'display:flex;align-items:center;justify-content:center;' +
      'background:#ff3b30;color:#fff;border:2px solid #fff;border-radius:13px;' +
      'font:' + (big ? '600 13px/1' : '700 15px/1') +
      ' -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;' +
      'box-shadow:0 2px 6px rgba(0,0,0,0.25);white-space:nowrap';
    tag.textContent = text;
    wrap.appendChild(tag);
  });
  document.body.appendChild(wrap);
}
"""


def chapter_dir(chapter: str) -> Path:
    return IMAGES_DIR / chapter


def list_pngs(chapter: str) -> list[Path]:
    folder = chapter_dir(chapter)
    return sorted(folder.glob("*.png")) if folder.exists() else []


def stamp() -> str:
    return time.strftime("%H:%M:%S")


__all__ = [
    "API_URL",
    "BASE_URL",
    "BACKEND_DIR",
    "Capture",
    "CaptureError",
    "HIDE_CSS",
    "IMAGES_DIR",
    "REPO_ROOT",
    "ROLE_ACCOUNTS",
    "TUTORIAL_DIR",
    "chapter_dir",
    "list_pngs",
    "png_size",
    "stamp",
]

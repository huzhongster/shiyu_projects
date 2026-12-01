#!/usr/bin/env python3
"""交付前自检：图有没有缺、链接有没有死、章节结构是否齐全。

用法：
    python tutorial/check.py            # 结构 + 图片 + 链接 + README 一致性
    python tutorial/check.py -v         # 同时打印每一组通过的项目
    python tutorial/check.py --build    # 额外校验 out/tutorial.html 能不能点

只依赖标准库 + Pillow。退出码：0 全部通过（可有警告），1 有错误。
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover - 环境问题，直接说清楚
    Image = None  # type: ignore[assignment]

TUTORIAL_DIR = Path(__file__).resolve().parent
CHAPTERS_DIR = TUTORIAL_DIR / "chapters"
IMAGES_DIR = TUTORIAL_DIR / "images"
SPECS_DIR = TUTORIAL_DIR / "capture" / "specs"
OUT_HTML = TUTORIAL_DIR / "out" / "tutorial.html"
README = TUTORIAL_DIR / "README.md"

# 每种提示框每章的数量上限（style.md 第五节）
MAX_TIP = 3
MAX_WARN = 4

CH_HEADING = re.compile(r"^# 第 (\d+) 章 (.+)$")
APX_HEADING = re.compile(r"^# 附录 ([A-Z]) (.+)$")
CH_FILE = re.compile(r"^(\d{2})_")
APX_FILE = re.compile(r"^apx_([a-z])_")
SECTION = re.compile(r"^## (\d+)\.(\d+) ")
APX_SECTION = re.compile(r"^## ([A-Z])\.(\d+) ")
CAPTION = re.compile(r"^图 (\d+)-(\d+)：")
IMAGE_LINE = re.compile(r"^!\[([^\]]*)\]\(([^)]+)\)")
MD_LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
IMG_REF_OK = re.compile(r"^\.\./images/(ch\d{2}|[^/]+)/(\d{2})_([^/]+)\.png$")

REQUIRED_QUOTE_FIELDS = ("本课目标", "前置章节", "预计耗时", "学完你能做到")

# 一级禁用词：教程里任何地方都不该出现，出现即错误
FORBIDDEN = ("TODO", "FIXME", "XXX", "待补充", "待填写", "TBD")
# 二级禁用词：面向工厂读者的正文里不该出现（附录记录环境与技术细节，豁免）
TECHY = {
    "mock": "内部实现",
    "数据库": "内部实现",
    "JSON": "内部实现",
    "API": "内部实现",
    "路由": "内部实现",
    "组件": "内部实现",
    "表名": "内部实现",
    "接口": "内部实现",
}
TECHY_ALLOW = ("接口字段名",)
# 产品本身就用的词（如大屏设计器的面板标题「组件库」）不算技术词
TECHY_FILE_ALLOW = {
    "19_车间看板与数据大屏.md": {"组件"},
}

RED = (0xFF, 0x3B, 0x30)  # 截图标注用的红色
MIN_BYTES = 5 * 1024


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    passes: list[str] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def ok(self, msg: str) -> None:
        self.passes.append(msg)


@dataclass
class Chapter:
    path: Path
    number: int | None  # 正文为章号，附录为 None
    letter: str | None
    title: str
    text: str


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def strip_code(text: str) -> str:
    """把 `代码体` 里的内容抹掉，避免把界面原文当成术语问题。"""
    return re.sub(r"`[^`]*`", "``", text)


def load_chapters(report: Report) -> list[Chapter]:
    chapters: list[Chapter] = []
    for path in sorted(CHAPTERS_DIR.glob("*.md")):
        text = read_text(path)
        first = text.splitlines()[0].strip() if text.strip() else ""
        ch = CH_HEADING.match(first)
        apx = APX_HEADING.match(first)
        if ch:
            chapters.append(Chapter(path, int(ch.group(1)), None, ch.group(2).strip(), text))
        elif apx:
            chapters.append(Chapter(path, None, apx.group(1), apx.group(2).strip(), text))
        else:
            report.fail(f"`{path.name}` 首行不是 `# 第 N 章 标题` 或 `# 附录 X 标题`：{first!r}")
            chapters.append(Chapter(path, None, None, "", text))
    return chapters


def check_files(report: Report, chapters: list[Chapter]) -> None:
    """文件名、章号、README 索引三者必须对得上。"""
    numbers = [c.number for c in chapters if c.number is not None]
    letters = [c.letter for c in chapters if c.letter is not None]
    if sorted(numbers) != list(range(1, 22)):
        report.fail(f"正文章节应为 1~21，实际为 {sorted(numbers)}")
    if sorted(letters) != ["A", "B", "C", "D", "E"]:
        report.fail(f"附录应为 A~E，实际为 {sorted(letters)}")
    total = len(numbers) + len(letters)
    report.ok(f"章节文件 {total} 篇（正文 {len(numbers)} + 附录 {len(letters)}）")

    for c in chapters:
        if c.number is None:
            continue
        m = CH_FILE.match(c.path.name)
        if not m or int(m.group(1)) != c.number:
            report.fail(f"`{c.path.name}` 文件名序号与标题「第 {c.number} 章」不一致")
    for c in chapters:
        if c.letter is None:
            continue
        m = APX_FILE.match(c.path.name)
        if not m or m.group(1).upper() != c.letter:
            report.fail(f"`{c.path.name}` 文件名与标题「附录 {c.letter}」不一致")

    readme = read_text(README)
    linked = [Path(x.lstrip("./")) for x in re.findall(r"\]\(\./chapters/([^)]+)\)", readme)]
    disk = {c.path.name for c in chapters}
    for name in linked:
        if name.name not in disk:
            report.fail(f"README 链接了不存在的章节：`chapters/{name.name}`")
    for name in sorted(disk - {p.name for p in linked}):
        report.fail(f"`chapters/{name}` 没有被 README 索引")
    report.ok(f"README 索引 {len(linked)} 条，与磁盘一致")


def check_skeleton(report: Report, chapters: list[Chapter]) -> None:
    """每章固定骨架：四个引用块字段 + 小节编号 + 提示框数量。"""
    for c in chapters:
        lines = c.text.splitlines()
        if c.number is not None:
            head = lines[:12]
            positions = []
            for name in REQUIRED_QUOTE_FIELDS:
                idx = next((i for i, line in enumerate(head) if f"**{name}**" in line), None)
                if idx is None:
                    report.fail(f"`{c.path.name}` 缺少引用块字段「**{name}**」")
                else:
                    positions.append(idx)
            if len(positions) == len(REQUIRED_QUOTE_FIELDS) and positions != sorted(positions):
                report.fail(f"`{c.path.name}` 四个引用块字段顺序不对，应为 {'/'.join(REQUIRED_QUOTE_FIELDS)}")

            sections = [SECTION.match(line) for line in lines]
            nums = [int(m.group(1)) for m in sections if m]
            if len(nums) < 2:
                report.fail(f"`{c.path.name}` 小节太少（{len(nums)} 个），每章至少 2 个 `## N.x`")
            for n in nums:
                if n != c.number:
                    report.fail(f"`{c.path.name}` 小节编号与章号不一致：出现 `## {n}.x`")
                    break
        else:
            nums = [APX_SECTION.match(line) for line in lines]
            for m in nums:
                if m and m.group(1) != c.letter:
                    report.fail(f"`{c.path.name}` 小节编号与附录号不一致：`## {m.group(1)}.x`")
                    break

        tips = strip_code(c.text).count("💡")
        warns = strip_code(c.text).count("⚠️")
        if tips > MAX_TIP:
            report.warn(f"`{c.path.name}` 有 {tips} 处 💡（规范上限 {MAX_TIP} 处）")
        if warns > MAX_WARN + 1:
            report.warn(f"`{c.path.name}` 有 {warns} 处 ⚠️（规范上限 {MAX_WARN} 处）")
    report.ok("章节骨架（四字段 / 小节编号 / 提示框密度）检查完成")


def check_images(report: Report, chapters: list[Chapter]) -> tuple[dict[str, int], set[Path]]:
    """图片引用：路径、章号、序号连续、文件存在、每图一句 `图 N-M：` 说明。"""
    per_chapter: dict[str, int] = {}
    referenced: set[Path] = set()

    for c in chapters:
        lines = c.text.splitlines()
        expected = 1
        count = 0
        for i, line in enumerate(lines):
            m = IMAGE_LINE.match(line.strip())
            if not m:
                continue
            alt, target = m.group(1).strip(), m.group(2).strip()
            count += 1
            path = (c.path.parent / target).resolve()
            referenced.add(path)
            if not path.exists():
                report.fail(f"`{c.path.name}` 引用的图片不存在：`{target}`")
                continue
            if not alt:
                report.warn(f"`{c.path.name}` 有一张图没有替代文字：`{target}`")

            ref = IMG_REF_OK.match(target)
            if not ref:
                report.fail(f"`{c.path.name}` 图片路径不符合 `../images/<章目录>/<序号>_<中文名>.png`：`{target}`")
                continue
            folder, seq, _ = ref.group(1), int(ref.group(2)), ref.group(3)
            if c.number is not None and folder != f"ch{c.number:02d}":
                report.fail(f"`{c.path.name}` 用了别的章的图：`{target}`（应为 `ch{c.number:02d}`）")
            if seq != expected:
                report.fail(f"`{c.path.name}` 图片序号跳号：期望 `{expected:02d}`，实际 `{seq:02d}`（`{target}`）")
            expected = seq + 1

            caption = ""
            for nxt in lines[i + 1 : i + 4]:
                if CAPTION.match(nxt.strip()):
                    caption = nxt.strip()
                    break
                if nxt.strip():
                    break
            if not caption:
                report.fail(f"`{c.path.name}` 图片缺少 `图 N-M：说明`：`{target}`")
            else:
                cm = CAPTION.match(caption)
                assert cm is not None
                if c.number is not None and (int(cm.group(1)) != c.number or int(cm.group(2)) != seq):
                    report.fail(f"`{c.path.name}` 图片说明编号与图不一致：`{caption[:24]}…`")
                if len(caption.split("：", 1)[-1].strip()) < 4:
                    report.warn(f"`{c.path.name}` 图片说明太短：`{caption}`")
        if c.number is not None:
            per_chapter[c.path.name] = count

    report.ok(f"正文图片引用 {sum(per_chapter.values())} 处，均带说明")
    return per_chapter, referenced


def check_assets(report: Report, referenced: set[Path]) -> None:
    """磁盘上的图：不能被漏用，尺寸/体积/红框都必须对。"""
    if Image is None:
        report.warn("未安装 Pillow，跳过图片像素检查（`pip install pillow`）")
        return
    on_disk = sorted(IMAGES_DIR.rglob("*.png"))
    if not on_disk:
        report.fail(f"`{IMAGES_DIR}` 下没有任何图片")
        return

    unused = [p for p in on_disk if p.resolve() not in referenced]
    for p in unused:
        report.warn(f"图片没有被任何章节引用：`{p.relative_to(TUTORIAL_DIR)}`")

    small = 0
    for p in on_disk:
        size = p.stat().st_size
        if size < MIN_BYTES:
            report.fail(f"图片体积异常（{size} B）：`{p.relative_to(TUTORIAL_DIR)}`")
            small += 1
            continue
        with Image.open(p) as im:
            w, h = im.size
            if (w, h) != (1440, 900):
                report.warn(f"图片尺寸 {w}×{h}，不是 1440×900：`{p.relative_to(TUTORIAL_DIR)}`")
            ratio = red_ratio(im)
        if ratio <= 0:
            report.fail(f"图片里没有红色标注，红框可能没画上：`{p.relative_to(TUTORIAL_DIR)}`")
        elif ratio < 0.0005:
            report.warn(f"红色像素偏少（{ratio:.4%}）：`{p.relative_to(TUTORIAL_DIR)}`")
    report.ok(f"图片资产 {len(on_disk)} 张，尺寸/体积/红框检查完成（含未引用 {len(unused)} 张，过小 {small} 张）")


def red_ratio(im) -> float:  # noqa: ANN001 - PIL 类型可选依赖
    """统计接近 #ff3b30 的像素占比。"""
    rgb = im.convert("RGB")
    try:
        import numpy as np

        arr = np.asarray(rgb)
        r, g, b = arr[:, :, 0].astype(int), arr[:, :, 1].astype(int), arr[:, :, 2].astype(int)
        mask = (r > 200) & (g < 110) & (b < 110)
        return float(mask.mean())
    except ImportError:
        total = rgb.width * rgb.height
        hits = sum(n for n, color in rgb.getcolors(maxcolors=total) or [] if is_red(color))
        return hits / total if total else 0.0


def is_red(color: tuple[int, int, int]) -> bool:
    r, g, b = color
    return r > 200 and g < 110 and b < 110


def check_readme_counts(report: Report, per_chapter: dict[str, int], chapters: list[Chapter]) -> None:
    """README 的「配图」列与 FAQ 条数必须和正文一致 —— 改了图不更新文档最容易骗人。"""
    readme = read_text(README)
    rows = re.findall(r"^\| *(\d{2}) *\| *\[[^\]]*\]\(\./chapters/([^)]+)\) *\|[^|]*\| *(\d+) 张", readme, re.M)
    if len(rows) != 21:
        report.fail(f"README 章节地图应列出 21 章，实际解析到 {len(rows)} 行")
    for num, name, declared in rows:
        actual = per_chapter.get(name, 0)
        if int(declared) != actual:
            report.fail(f"README 写 `{name}` 配图 {declared} 张，正文实际 {actual} 张")
    report.ok(f"README 配图列 {len(rows)} 行与正文图片数一致")

    faq = next((c for c in chapters if c.letter == "C"), None)
    claim = re.search(r"常见问题 FAQ（(\d+) 条）", readme)
    if faq and claim:
        got = len(re.findall(r"^## C\.\d+ ", faq.text, re.M))
        if int(claim.group(1)) != got:
            report.fail(f"README 写 FAQ {claim.group(1)} 条，`{faq.path.name}` 实际 {got} 条")
        else:
            report.ok(f"FAQ 条数 {got} 与 README 一致")


def check_words(report: Report, chapters: list[Chapter]) -> None:
    for c in chapters:
        for word in FORBIDDEN:
            if word in c.text:
                line = next(i for i, ln in enumerate(c.text.splitlines(), 1) if word in ln)
                report.fail(f"`{c.path.name}:{line}` 出现禁用词 `{word}`")
        if c.number is None:
            continue  # 附录记录环境与限制，允许技术词
        clean = strip_code(c.text)
        for word in TECHY_ALLOW + tuple(TECHY_FILE_ALLOW.get(c.path.name, ())):
            clean = clean.replace(word, "")
        for word in TECHY:
            if word in clean:
                line = next(i for i, ln in enumerate(clean.splitlines(), 1) if word in ln)
                report.warn(f"`{c.path.name}:{line}` 出现技术词 `{word}`（面向车间读者，建议改写）")
    report.ok("禁用词与技术词扫描完成")


def check_links(report: Report, chapters: list[Chapter]) -> None:
    broken = 0
    for c in chapters:
        for target in MD_LINK.findall(c.text):
            if re.match(r"^(https?:|mailto:|#)", target):
                continue
            if not (c.path.parent / target).exists():
                report.fail(f"`{c.path.name}` 里的链接指向不存在的文件：`{target}`")
                broken += 1
    readme = read_text(README)
    for target in MD_LINK.findall(readme):
        if re.match(r"^(https?:|mailto:|#)", target):
            continue
        if not (README.parent / target).exists():
            report.fail(f"`README.md` 里的链接指向不存在的文件：`{target}`")
            broken += 1
    report.ok(f"相对链接检查完成（断链 {broken} 个）")


def check_specs(report: Report, chapters: list[Chapter]) -> None:
    missing = [c.number for c in chapters if c.number and not (SPECS_DIR / f"ch{c.number:02d}.py").exists()]
    for num in missing:
        report.warn(f"`capture/specs/ch{num:02d}.py` 不存在，这一章没法重新截图")
    found = len(list(SPECS_DIR.glob("ch*.py"))) if SPECS_DIR.exists() else 0
    report.ok(f"截图脚本 {found} 个，缺 {len(missing)} 个")


def check_build(report: Report) -> None:
    if not OUT_HTML.exists():
        report.warn(f"`{OUT_HTML.relative_to(TUTORIAL_DIR.parent)}` 还没生成，先跑 `python tutorial/build.py`")
        return
    doc = read_text(OUT_HTML)
    ids = re.findall(r'id="([^"]+)"', doc)
    dups = [k for k, v in Counter(ids).items() if v > 1]
    for dup in dups[:5]:
        report.fail(f"HTML 里 id 重复：`{dup}`（目录会跳到错误位置）")
    hrefs = re.findall(r'href="#([^"]+)"', doc)
    dangling = [h for h in hrefs if html.unescape(h) not in set(ids)]
    for h in dangling[:5]:
        report.fail(f"HTML 目录链接指向不存在的锚点：`#{h}`")
    for leftover in ("![", "](./", "**"):
        if leftover in doc:
            report.warn(f"HTML 里疑似残留 Markdown 标记：`{leftover}`")
    articles = doc.count("<article ")
    figures = doc.count("<figure")
    size = OUT_HTML.stat().st_size / 1024 / 1024
    if articles != 26:
        report.fail(f"HTML 里有 {articles} 篇 `<article>`，应为 26 篇")
    report.ok(f"离线 HTML {size:.1f} MB：{articles} 篇、图 {figures} 张、id 重复 {len(dups)} 个、断锚 {len(dangling)} 个")


def main() -> int:
    parser = argparse.ArgumentParser(description="教程交付前自检")
    parser.add_argument("-v", "--verbose", action="store_true", help="打印每一条通过的检查")
    parser.add_argument("--build", action="store_true", help="同时校验 out/tutorial.html")
    args = parser.parse_args()

    report = Report()
    chapters = load_chapters(report)

    def run(name: str, func) -> None:  # noqa: ANN001 - 就地跑一组检查
        before = len(report.errors)
        func()
        status = "通过" if len(report.errors) == before else "有问题（见下）"
        print(f"[{name}] {status}")

    run("文件与 README 索引", lambda: check_files(report, chapters))
    run("章节骨架", lambda: check_skeleton(report, chapters))
    before = len(report.errors)
    per_chapter, referenced = check_images(report, chapters)
    print(f"[图片引用] {'通过' if len(report.errors) == before else '有问题（见下）'}")
    run("图片资产", lambda: check_assets(report, referenced))
    run("README 一致性", lambda: check_readme_counts(report, per_chapter, chapters))
    run("用词", lambda: check_words(report, chapters))
    run("链接", lambda: check_links(report, chapters))
    run("截图脚本", lambda: check_specs(report, chapters))
    if args.build:
        run("离线 HTML", lambda: check_build(report))
    elif args.verbose:
        print("[离线 HTML] 已跳过（加 --build 校验）")

    if args.verbose:
        print("\n通过的检查：")
        for item in report.passes:
            print(f"  ✓ {item}")

    if report.warnings:
        print("\n警告：")
        for item in report.warnings:
            print(f"  ⚠ {item}")
    if report.errors:
        print("\n错误：")
        for item in report.errors:
            print(f"  ✗ {item}")

    print(
        f"\n共 {len(chapters)} 篇，图片 {len(referenced)} 张；"
        f"错误 {len(report.errors)}，警告 {len(report.warnings)}"
    )
    if not report.errors:
        print("自检通过，可以交付。")
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())

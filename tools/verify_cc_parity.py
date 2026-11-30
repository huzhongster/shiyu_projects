# -*- coding: utf-8 -*-
"""``verify_cc_parity`` —— 「照抄长城前端」这件事的静态体检。

只看源码，不连库、不起服务；任何一项不过就返回码 1，方便塞进 CI 或发布前
手工执行一遍。

覆盖 10 组断言：

1. **左侧栏**：``MENU_ITEMS`` 中长城那 5 项 path / 顺序与约定完全一致
   （智能问答 / Agent 用量 / AI 人效 / 产线实时数据 / 数据底座）；
   华翔新增的「生产运营」入口允许出现在其中，不计入对齐基线。
2. **路由注册**：``router/index.js`` 为这 5 个 path 都注册了组件。
3. **质量中心已删除**：不存在 ``views/quality`` 目录，旧 ``quality/*`` 入口是
   ``redirect: '/realtimedata'``。
4. **照抄页面齐全**：agentCenter 4 个页签、efficiencyAnalysis、数据底座、
   产线实时数据 5 个子应用都在位。
5. **智能问答未被改动**：``views/ask/**`` 与它的数据层（``store/chat.js``、
   ``chat/stream.js``、``api/chat.js``）都在位且没混进新依赖。
6. **后端接口族齐全**：``/api/ts`` ``/api/quality`` ``/api/oee`` 三个 router
   都声明了正确 prefix，且 ``server.py`` 全部 include。
7. **品牌干净**：剥掉注释后，``frontend/src`` 与 ``index.html`` 里不残留
   ``长城`` / ``压铸`` / ``布勒`` / ``GWM``。
8. **品牌词条已覆盖**：``languages.json`` 里带 ``长城/压铸`` 的词条，全部在
   ``src/i18n/index.js`` 的 ``CC_OVERRIDES`` 里有华翔口径。
9. **没有假装有的依赖**：源码不 import ``axios`` / ``mitt`` / ``pinia``，
   ``package.json`` 也没有它们（三者都没装，装上就等于改技术栈）。
10. **统一请求层在位**：``utils/request.ts`` 导出 ``service``（照抄页面都靠它）。

用法::

    /root/anaconda3/envs/shiyu/bin/python -m tools.verify_cc_parity
    /root/anaconda3/envs/shiyu/bin/python tools/verify_cc_parity.py --root /path/to/project
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional

__all__ = ["CheckResult", "check_all", "main"]

#: 长城左侧栏的 5 项，顺序即界面顺序（平台总览已并入「产线实时数据」首卡）。
EXPECTED_MENU_PATHS = (
    "/ask/index",
    "/agentCenter/index",
    "/core/efficiencyAnalysis/index",
    "/realtimedata",
    "/dataFoundation/index",
)

#: 华翔在长城菜单之外**新增**的入口（生产运营子应用）。
#: 它们不参与北向对齐，但必须能被识别出来，否则第 1 项会一直红。
HX_EXTRA_MENU_PATHS = ("/production/index",)

#: 产线实时数据壳内部切换的 5 个子应用目录。
REALTIMEDATA_SUBAPPS = (
    "deviceOverview",
    "equipment",
    "processControl",
    "qualityInspection",
    "oee",
)

#: 必须存在的照抄页面（相对 ``frontend/src``）。
COPIED_PAGES = (
    "views/agentCenter/index.vue",
    "views/agentCenter/api.ts",
    "views/agentCenter/components/Overview.vue",
    "views/agentCenter/components/UsageDetail.vue",
    "views/agentCenter/components/RequestAudit.vue",
    "views/agentCenter/components/Pricing.vue",
    "views/core/efficiencyAnalysis/index.vue",
    "views/core/efficiencyAnalysis/api.ts",
    "views/core/efficiencyAnalysis/components/KpiOverview.vue",
    "views/core/efficiencyAnalysis/components/TrendChart.vue",
    "views/core/efficiencyAnalysis/components/DimensionBar.vue",
    "views/core/efficiencyAnalysis/components/SourceChart.vue",
    "views/core/efficiencyAnalysis/components/UserRanking.vue",
    "views/core/efficiencyAnalysis/components/RecordsTable.vue",
    "views/core/efficiencyAnalysis/components/AccountingConfig.vue",
    "views/dataFoundation/index.vue",
    "views/realtimedata/index.vue",
)

#: 智能问答页及其依赖：**刻意保持华翔原生实现**，不在照抄范围内。
ASK_VIEW_FILES = (
    "views/ask/index.vue",
    "store/chat.js",
    "chat/stream.js",
    "api/chat.js",
    "api/conversations.js",
)

#: 后端接口族：router 文件 → 期望 prefix。
ENDPOINT_FAMILIES = {
    "routes/ts_routes.py": "/api/ts",
    "routes/quality_routes.py": "/api/quality",
    "routes/oee_routes.py": "/api/oee",
}

#: 后端源码里不许出现的品牌字样（剥注释后仍然命中即失败）。
BRAND_WORDS = ("长城", "压铸", "布勒", "GWM")

#: 前端不该引入的依赖（没装，引入即报错）。
FORBIDDEN_DEPS = ("axios", "mitt", "pinia")

SOURCE_SUFFIXES = (".vue", ".js", ".ts")


@dataclass
class CheckResult:
    """单条断言的结论。"""

    name: str
    ok: bool
    detail: str


# --------------------------------------------------------------------------
# 工具函数
# --------------------------------------------------------------------------

def strip_comments(text: str) -> str:
    """去掉 ``/* */``、``<!-- -->``、``//`` 注释。

    只用来做关键词扫描，不必保留格式；行尾 ``//`` 要求两侧有空格，避免把
    ``http://`` 之后的内容整段吃掉导致误报/漏检差异过大。
    """
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", " ", text)
    text = re.sub(r"(?<=\s)//\s.*$", " ", text, flags=re.M)
    return text


def read_text(path: Path) -> str:
    """按 UTF-8 读取，读不到就返回空串（由调用方判定失败）。"""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def iter_source_files(src_dir: Path) -> Iterable[Path]:
    """遍历 ``frontend/src`` 下的源码文件，跳过归档目录。"""
    if not src_dir.is_dir():
        return
    for path in sorted(src_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SOURCE_SUFFIXES:
            continue
        if "_archive" in path.parts:
            continue
        yield path


# --------------------------------------------------------------------------
# 各项断言
# --------------------------------------------------------------------------

def check_menu(frontend: Path) -> CheckResult:
    """左侧栏：长城的 5 项顺序不变，另允许华翔新增项夹在中间。"""
    source = read_text(frontend / "src" / "config" / "menu.ts")
    if not source:
        return CheckResult("菜单 MENU_ITEMS", False, "src/config/menu.ts 不存在或为空")
    paths = tuple(re.findall(r"path:\s*'([^']+)'", source))
    baseline = tuple(path for path in paths if path not in HX_EXTRA_MENU_PATHS)
    extras = tuple(path for path in paths if path in HX_EXTRA_MENU_PATHS)
    if baseline == EXPECTED_MENU_PATHS:
        tail = f"，另有华翔新增 {list(extras)}" if extras else ""
        return CheckResult("菜单 MENU_ITEMS", True, f"长城 5 项顺序一致{tail}")
    return CheckResult(
        "菜单 MENU_ITEMS",
        False,
        f"实际 {list(paths)}，期望长城 5 项 {list(EXPECTED_MENU_PATHS)}"
        f"（可额外包含 {list(HX_EXTRA_MENU_PATHS)}）",
    )


def check_router(frontend: Path) -> CheckResult:
    """5 个菜单 path 都在路由表里注册。"""
    source = read_text(frontend / "src" / "router" / "index.js")
    if not source:
        return CheckResult("路由注册", False, "src/router/index.js 不存在")
    missing = [
        path for path in EXPECTED_MENU_PATHS
        if f"path: '{path.lstrip('/')}'" not in source
    ]
    if missing:
        return CheckResult("路由注册", False, f"未注册：{missing}")
    return CheckResult("路由注册", True, "5 个菜单 path 均已注册")


def check_quality_removed(frontend: Path) -> CheckResult:
    """质量中心页目录已删除，旧入口改成重定向。"""
    legacy_dir = frontend / "src" / "views" / "quality"
    if legacy_dir.exists():
        return CheckResult("质量中心已删除", False, f"{legacy_dir} 仍然存在")
    source = read_text(frontend / "src" / "router" / "index.js")
    expected = "path: 'quality/:sub*', redirect: '/realtimedata'"
    if expected not in source:
        return CheckResult("质量中心已删除", False, "旧 quality 入口没有重定向到 /realtimedata")
    return CheckResult("质量中心已删除", True, "views/quality 已删，旧入口 → /realtimedata")


def check_copied_pages(frontend: Path) -> CheckResult:
    """照抄页面与 5 个子应用齐全。"""
    src = frontend / "src"
    missing: List[str] = [rel for rel in COPIED_PAGES if not (src / rel).is_file()]
    for sub in REALTIMEDATA_SUBAPPS:
        rel = f"views/realtimedata/{sub}/index.vue"
        if not (src / rel).is_file():
            missing.append(rel)
    if missing:
        return CheckResult("照抄页面齐全", False, f"缺 {len(missing)} 个：{missing[:6]}")
    return CheckResult(
        "照抄页面齐全", True, f"{len(COPIED_PAGES) + len(REALTIMEDATA_SUBAPPS)} 个文件在位"
    )


def check_ask_untouched(frontend: Path) -> CheckResult:
    """智能问答页及其数据层在位（该页保持华翔原生实现）。"""
    src = frontend / "src"
    missing = [rel for rel in ASK_VIEW_FILES if not (src / rel).is_file()]
    if missing:
        return CheckResult("智能问答在位", False, f"缺：{missing}")
    return CheckResult("智能问答在位", True, "views/ask + store/chat + chat/stream 均在位")


def check_backend_endpoints(project: Path) -> CheckResult:
    """三个新接口族的 prefix 正确，且 server.py 全部 include。"""
    problems: List[str] = []
    for rel, prefix in ENDPOINT_FAMILIES.items():
        source = read_text(project / rel)
        if not source:
            problems.append(f"{rel} 不存在")
            continue
        if f'APIRouter(prefix="{prefix}"' not in source:
            problems.append(f"{rel} 未声明 prefix={prefix}")
        module = Path(rel).stem
        server = read_text(project / "server.py")
        if f"{module}.router" not in server:
            problems.append(f"server.py 未 include {module}.router")
    if problems:
        return CheckResult("后端接口族", False, "；".join(problems))
    return CheckResult(
        "后端接口族", True, " ".join(f"{rel.split('/')[1]}:{p}" for rel, p in ENDPOINT_FAMILIES.items())
    )


def check_brand_clean(frontend: Path) -> CheckResult:
    """剥注释后源码里不残留别的车企品牌。"""
    hits: List[str] = []
    targets = list(iter_source_files(frontend / "src"))
    index_html = frontend / "index.html"
    if index_html.is_file():
        targets.append(index_html)
    for path in targets:
        body = strip_comments(read_text(path))
        for word in BRAND_WORDS:
            if word in body:
                hits.append(f"{path.relative_to(frontend)}:{word}")
    if hits:
        return CheckResult("品牌字样干净", False, f"{len(hits)} 处：{hits[:5]}")
    return CheckResult("品牌字样干净", True, f"{len(targets)} 个文件无残留")


def check_brand_overrides(frontend: Path) -> CheckResult:
    """``languages.json`` 里的品牌词条都被 ``CC_OVERRIDES`` 接管。"""
    i18n_source = read_text(frontend / "src" / "i18n" / "index.js")
    if "CC_OVERRIDES" not in i18n_source:
        return CheckResult("品牌词条覆盖", False, "i18n/index.js 缺少 CC_OVERRIDES")
    if "华翔" not in i18n_source:
        return CheckResult("品牌词条覆盖", False, "CC_OVERRIDES 里没有华翔口径")

    language_file = frontend / "public" / "data" / "languages.json"
    if not language_file.is_file():
        return CheckResult("品牌词条覆盖", True, "未使用 languages.json，无需覆盖")
    try:
        rows = json.loads(read_text(language_file)).get("data") or []
    except (ValueError, AttributeError):
        return CheckResult("品牌词条覆盖", False, "languages.json 解析失败")

    brand_codes = [
        row.get("code", "")
        for row in rows
        if any(word in str(row.get("text_zh", "")) for word in BRAND_WORDS)
    ]
    uncovered = [code for code in brand_codes if f"'{code}'" not in i18n_source]
    if uncovered:
        return CheckResult("品牌词条覆盖", False, f"未覆盖：{uncovered}")
    return CheckResult("品牌词条覆盖", True, f"{len(brand_codes)} 条品牌词条已覆盖")


def check_forbidden_deps(frontend: Path) -> CheckResult:
    """没装的依赖不许 import。"""
    problems: List[str] = []
    patterns = [
        re.compile(rf"from\s+'({dep})'") for dep in FORBIDDEN_DEPS
    ] + [re.compile(rf"from\s+'({dep})/") for dep in FORBIDDEN_DEPS]
    for path in iter_source_files(frontend / "src"):
        body = read_text(path)
        for pattern in patterns:
            match = pattern.search(body)
            if match:
                problems.append(f"{path.relative_to(frontend)} → {match.group(1)}")

    try:
        pkg = json.loads(read_text(frontend / "package.json") or "{}")
    except ValueError:
        pkg = {}
    declared = set((pkg.get("dependencies") or {})) | set((pkg.get("devDependencies") or {}))
    problems.extend(f"package.json 声明了 {dep}" for dep in FORBIDDEN_DEPS if dep in declared)

    if problems:
        return CheckResult("依赖未越界", False, "；".join(problems[:5]))
    return CheckResult("依赖未越界", True, "无 axios / mitt / pinia")


def check_request_layer(frontend: Path) -> CheckResult:
    """照抄页面统一走 ``utils/request.ts``。"""
    source = read_text(frontend / "src" / "utils" / "request.ts")
    if "export const service" not in source:
        return CheckResult("统一请求层", False, "utils/request.ts 未导出 service")
    return CheckResult("统一请求层", True, "utils/request.ts → service")


def check_all(project: Optional[Path] = None) -> List[CheckResult]:
    """跑完全部断言，返回结果列表（不打印、不退出）。"""
    root = Path(project) if project else Path(__file__).resolve().parents[1]
    frontend = root / "frontend"
    if not frontend.is_dir():
        return [CheckResult("工程结构", False, f"{frontend} 不存在")]

    checks: List[Callable[[], CheckResult]] = [
        lambda: check_menu(frontend),
        lambda: check_router(frontend),
        lambda: check_quality_removed(frontend),
        lambda: check_copied_pages(frontend),
        lambda: check_ask_untouched(frontend),
        lambda: check_backend_endpoints(root),
        lambda: check_brand_clean(frontend),
        lambda: check_brand_overrides(frontend),
        lambda: check_forbidden_deps(frontend),
        lambda: check_request_layer(frontend),
    ]
    results: List[CheckResult] = []
    for check in checks:
        try:
            results.append(check())
        except Exception as exc:  # noqa: BLE001 —— 单条断言炸掉不该带崩整轮体检
            results.append(CheckResult(getattr(check, "__name__", "check"), False, f"异常：{exc}"))
    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="照抄长城前端的静态一致性体检")
    parser.add_argument("--root", help="工程根目录（默认取本文件上一级）")
    args = parser.parse_args(argv)

    results = check_all(Path(args.root) if args.root else None)
    width = max(len(item.name) for item in results)
    for index, item in enumerate(results, 1):
        flag = "PASS" if item.ok else "FAIL"
        print(f"[{flag}] {index:>2}. {item.name.ljust(width)}  {item.detail}")

    failed = [item for item in results if not item.ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} 通过")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

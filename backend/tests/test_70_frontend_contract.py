"""L9 前端契约门禁（对应回归方案 §5「前端静态门禁」）。

前端没有 e2e 框架，也没有可用的 Node 工具链（本机无 node/npm，`vue-tsc` 与
`vite build` 无法在回归机上执行），因此这里用**源码静态断言**守住最容易悄悄
坏掉的三件事：

1. 路由里 `import()` 的组件必须真实存在 —— 少一个文件，用户点进去就是白屏；
2. 每个页面 ID 必须在 `services/pageMeta.ts` 注册 —— 漏登记会让 router 在
   初始化时直接抛错，整站打不开；
3. 页面里 `@/...` 别名导入必须能解析到真实文件 —— 这是「改文件名忘改引用」
   的唯一自动化防线。

这三条都是纯静态事实，不依赖运行时，可以在 CI 里稳定回归。
"""

from __future__ import annotations

import pathlib
import re

import pytest

WEB = pathlib.Path(__file__).resolve().parents[2] / "web"
SRC = WEB / "src"
MODULES = SRC / "modules"

#: `{ component: () => import('./pages/X.vue') }` 与 `() => import('@/x/y.vue')`
_IMPORT_RE = re.compile(r"import\(\s*['\"](?P<path>[^'\"]+)['\"]\s*\)")
#: `import X from '@/a/b'` / `import { x } from './c'`
_ALIAS_RE = re.compile(r"from\s+['\"](?P<path>@/[^'\"]+)['\"]")
#: 页面 ID 的模块前缀：``WO`` / ``RPT`` / ``AGENT``
_ID = r"[A-Z]{2,6}-\d{2}"
#: pageMeta 里的 `['WO-01', 'L', ...]`
_META_ID_RE = re.compile(rf"\[\s*'(?P<id>{_ID})'\s*,")

MODULE_DIRS = sorted(p.name for p in MODULES.iterdir() if p.is_dir())


def _resolve_alias(spec: str, *, base: pathlib.Path) -> pathlib.Path | None:
    """把 `@/a/b` 或 `./c` 解析成真实文件；解析不到返回 None。"""
    if spec.startswith("@/"):
        raw = SRC / spec[2:]
    elif spec.startswith("."):
        raw = (base / spec).resolve()
    else:
        return None  # 第三方包，不校验
    candidates = [raw, raw.with_suffix(".ts"), raw.with_suffix(".vue"),
                  raw / "index.ts"]
    for item in candidates:
        if item.is_file():
            return item
    return None


def test_module_dirs_are_discovered() -> None:
    """回归自身：模块目录必须能被发现，否则下面的用例会「假绿」。"""
    assert len(MODULE_DIRS) >= 15, f"只发现 {len(MODULE_DIRS)} 个模块目录"


@pytest.mark.parametrize("module", MODULE_DIRS)
def test_route_components_exist(module: str) -> None:
    """路由 `import()` 的组件文件必须存在（死链接 = 白屏）。"""
    routes = MODULES / module / "routes.ts"
    if not routes.is_file():
        pytest.skip(f"modules/{module}/routes.ts 不存在")
    source = routes.read_text(encoding="utf-8")
    targets = [m.group("path") for m in _IMPORT_RE.finditer(source)]
    assert targets, f"modules/{module}/routes.ts 一个组件都没引入"
    missing = []
    for spec in targets:
        resolved = _resolve_alias(spec, base=routes.parent)
        if resolved is None:
            missing.append(spec)
    assert not missing, f"modules/{module} 出现死链接：{missing}"


@pytest.mark.parametrize("module", MODULE_DIRS)
def test_page_ids_registered_in_page_meta(module: str) -> None:
    """routes.ts 里出现的页面 ID 必须在 pageMeta 注册，否则 router 初始化即抛错。"""
    routes = MODULES / module / "routes.ts"
    if not routes.is_file():
        pytest.skip(f"modules/{module}/routes.ts 不存在")
    meta_source = (SRC / "services" / "pageMeta.ts").read_text(encoding="utf-8")
    registered = {m.group("id") for m in _META_ID_RE.finditer(meta_source)}
    used = set(re.findall(rf"'({_ID})'\s*:",
                          routes.read_text(encoding="utf-8")))
    definitions = MODULES / module / "definitions.ts"
    if definitions.is_file():
        used |= set(re.findall(rf"id:\s*'({_ID})'",
                               definitions.read_text(encoding="utf-8")))
    assert used, f"modules/{module} 没有任何页面 ID"
    assert used <= registered, f"未在 pageMeta 登记的页面：{sorted(used - registered)}"


def test_every_page_meta_entry_is_reachable() -> None:
    """反方向：pageMeta 登记的页面都必须在某个模块里能被路由到（无孤儿页面）。"""
    meta_source = (SRC / "services" / "pageMeta.ts").read_text(encoding="utf-8")
    registered = {m.group("id") for m in _META_ID_RE.finditer(meta_source)}
    reachable: set[str] = set()
    for routes in MODULES.glob("*/routes.ts"):
        reachable |= set(re.findall(rf"'({_ID})'\s*:",
                                    routes.read_text(encoding="utf-8")))
        definitions = routes.with_name("definitions.ts")
        if definitions.is_file():
            reachable |= set(re.findall(rf"id:\s*'({_ID})'",
                                        definitions.read_text(encoding="utf-8")))
    orphans = registered - reachable
    assert not orphans, f"pageMeta 里存在无法路由到的页面：{sorted(orphans)}"


def test_alias_imports_resolve() -> None:
    """页面与路由里 `@/...` 别名导入必须解析到真实文件（跨模块统计）。"""
    broken: list[str] = []
    files = list(MODULES.rglob("*.vue")) + list(MODULES.rglob("*.ts"))
    for path in files:
        source = path.read_text(encoding="utf-8", errors="ignore")
        for match in _ALIAS_RE.finditer(source):
            spec = match.group("path")
            if _resolve_alias(spec, base=path.parent) is None:
                broken.append(f"{path.relative_to(WEB)} -> {spec}")
    assert not broken, "别名导入指向了不存在的文件：\n" + "\n".join(broken[:20])


def test_page_meta_ids_are_unique() -> None:
    """pageMeta 不允许重复 ID（重复会让后一条覆盖前一条，页面莫名换脸）。"""
    meta_source = (SRC / "services" / "pageMeta.ts").read_text(encoding="utf-8")
    ids = [m.group("id") for m in _META_ID_RE.finditer(meta_source)]
    duplicated = sorted({item for item in ids if ids.count(item) > 1})
    assert not duplicated, f"pageMeta 里重复登记的页面：{duplicated}"

# -*- coding: utf-8 -*-
"""文档与代码同步的守卫。

三条独立的不变量：

1. **不缺不冗**：OpenAPI 里的每个操作都要在 ``tools/gen_api_docs.py`` 的 ``RESPONSE``
   里写明 ``data`` 形状；反之，写了形状的端点必须真实存在。
   这条保证「返回：见代码」这种废话永远不会出现在文档里。
2. **落盘即一致**：``docs/api-reference.md`` / ``docs/openapi.json`` 必须等于重新生成的
   结果 —— 改了接口忘了重新生成，CI 直接红。
3. **链接不断**：文档之间的相对链接指向真实文件；错误码表覆盖 ``ErrorCode`` 全量。

改接口后的正确顺序：写路由 → 补 ``REQUIRED_ENDPOINTS`` → 补 ``RESPONSE`` →
``python tools/gen_api_docs.py``。
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCS = PROJECT_ROOT / "docs"
GENERATOR = PROJECT_ROOT / "tools" / "gen_api_docs.py"


@pytest.fixture(scope="module")
def generator() -> Any:
    """按路径加载 ``tools/gen_api_docs.py``（``tools/`` 不是包）。"""
    assert GENERATOR.is_file(), GENERATOR
    spec = importlib.util.spec_from_file_location("gen_api_docs", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- #
# 1. 生成器自检
# --------------------------------------------------------------------------- #
def test_generated_docs_are_in_sync(generator: Any) -> None:
    problems = generator.check()
    assert not problems, "文档与代码不同步：\n" + "\n".join(f"  - {p}" for p in problems)


def test_response_shapes_cover_every_operation(generator: Any, openapi: dict[str, Any]) -> None:
    """失败信息直接点名缺哪个端点，比 ``check()`` 的汇总更好定位。"""
    ops = {
        (method.upper(), path)
        for path, item in openapi["paths"].items()
        for method in item
        if method in generator.HTTP_METHODS
    }
    missing = sorted(ops - set(generator.RESPONSE))
    assert not missing, "这些端点没写 data 形状：" + ", ".join(f"{m} {p}" for m, p in missing)


# --------------------------------------------------------------------------- #
# 2. 落盘文件内容
# --------------------------------------------------------------------------- #
def test_reference_file_exists_and_mentions_every_tag(generator: Any) -> None:
    text = (DOCS / "api-reference.md").read_text(encoding="utf-8")
    missing = [tag for tag, _label, _desc in generator.TAGS if f"`{tag}`" not in text]
    assert not missing, f"参考文档缺少分组：{missing}"


def test_spec_file_is_valid_openapi() -> None:
    spec = json.loads((DOCS / "openapi.json").read_text(encoding="utf-8"))
    assert spec["openapi"].startswith("3."), spec["openapi"]
    assert len(spec["paths"]) >= 70, len(spec["paths"])
    assert spec["paths"], spec["paths"]


def test_error_table_lists_every_code() -> None:
    from core.api_errors import ErrorCode

    text = (DOCS / "api-reference.md").read_text(encoding="utf-8")
    missing = [code.name for code in ErrorCode if code != ErrorCode.OK and code.name not in text]
    assert not missing, f"错误码表漏了：{missing}"


# --------------------------------------------------------------------------- #
# 3. 链接与指南完整性
# --------------------------------------------------------------------------- #
_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _relative_links(path: Path) -> list[str]:
    return [
        target
        for target in _LINK.findall(path.read_text(encoding="utf-8"))
        if not target.startswith(("http://", "https://", "#", "mailto:"))
    ]


@pytest.mark.parametrize("name", ["api-reference.md", "api.md", "frontend-guide.md", "README.md"])
def test_relative_links_resolve(name: str) -> None:
    doc = DOCS / name
    assert doc.is_file(), doc
    broken = [t for t in _relative_links(doc) if not (doc.parent / t.split("#")[0]).exists()]
    assert not broken, f"{name} 里有断链：{broken}"


def test_frontend_guide_covers_the_tricky_parts() -> None:
    """指南最容易「悄悄丢一节」，这些是踩过的坑，必须还在。"""
    text = (DOCS / "frontend-guide.md").read_text(encoding="utf-8")
    required = [
        "__meta",            # 分页信息挂在不可枚举属性上
        "pageMeta",          # 取总数的唯一正确姿势
        "truncated",         # 截断必须提示
        "Markdown",          # 两种返回形态
        "httpStream",        # SSE 不能用 EventSource
        "at_ms",             # 时间轴用绝对偏移
        "done",              # 以 done 收口，不靠字数猜
        "attachments",       # 附件注入会话
        "stored_name",       # 上传后传的是 stored_name
        "multipart",         # 不手写 Content-Type
        "configured",        # 单价未配置时不能显示 0 元
        "assumptions",       # 人效是估算
        "spec_missing",      # 过程能力状态机（算不出来也是 200）
        "40301",             # SQL 守卫 ≠ 没权限
    ]
    missing = [token for token in required if token not in text]
    assert not missing, f"frontend-guide.md 丢了这些要点：{missing}"


def test_api_doc_points_to_generated_reference() -> None:
    text = (DOCS / "api.md").read_text(encoding="utf-8")
    assert "api-reference.md" in text, "docs/api.md 应指回自动生成的接口参考"

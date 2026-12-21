# -*- coding: utf-8 -*-
"""tests/test_build_info.py —— 构建指纹。

镜像把 skills/ prompts/ COPY 进去，运行时没有挂载；只看 version=1.0.0
无法区分新旧构建。指纹用于 /health.build 与部署包 MANIFEST 对比。
"""
from __future__ import annotations

from pathlib import Path

from core import build_info as bi


def test_tree_hash_is_content_sensitive(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    target = root / "main.py"
    target.write_text("print('v1')\n", encoding="utf-8")
    first = bi.tree_sha256(root)
    target.write_text("print('v2')\n", encoding="utf-8")
    second = bi.tree_sha256(root)
    assert len(first) == 64
    assert first != second


def test_tree_hash_ignores_pycache(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    clean = bi.tree_sha256(root)
    pycache = root / "__pycache__"
    pycache.mkdir()
    (pycache / "a.cpython-311.pyc").write_bytes(b"junk")
    assert bi.tree_sha256(root) == clean


def test_build_info_has_hashes_and_prompt_version() -> None:
    bi.clear_cache()
    info = bi.build_info("1.0.0")
    assert info["app_version"] == "1.0.0"
    assert len(info["skills_sha256"]) == 64
    assert len(info["prompts_sha256"]) == 64
    # prompts/system_main.py 定义了 PROMPT_VERSION；读不到也不该抛异常
    assert "prompt_version" in info

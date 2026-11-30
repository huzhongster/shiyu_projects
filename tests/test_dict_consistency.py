# -*- coding: utf-8 -*-
"""数据字典单源一致性：两份 ``data_dict.json`` 必须逐字节相同。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

COPIES = (
    "subagents/assets/data_dict.json",
    "skills/fmg-mes-dict/assets/data_dict.json",
)


def test_both_copies_exist(project_root: Path) -> None:
    for relative in COPIES:
        assert (project_root / relative).is_file(), relative


def test_copies_are_byte_identical(project_root: Path) -> None:
    first, second = [(project_root / relative).read_bytes() for relative in COPIES]
    assert first == second, "两份字典不一致，请运行 tools/build_data_dict_from_db.py"


def test_dictionary_covers_the_whole_schema(project_root: Path) -> None:
    data = json.loads((project_root / COPIES[0]).read_bytes())
    tables = len(data)
    columns = sum(len(item.get("columns", [])) for item in data)
    assert tables == 153, f"表数应为 153，实际 {tables}"
    assert columns == 2862, f"字段数应为 2862，实际 {columns}"


def test_dictionary_entries_are_well_formed(project_root: Path) -> None:
    data = json.loads((project_root / COPIES[0]).read_bytes())
    for item in data:
        assert item["table"].startswith("dbo."), item
        assert item["columns"], f"{item['table']} 没有字段"
        for column in item["columns"]:
            assert {"name", "type"} <= set(column), (item["table"], column)


def test_tool_output_matches_dictionary(project_root: Path) -> None:
    data = json.loads((project_root / COPIES[0]).read_bytes())
    names = {item["table"].removeprefix("dbo.") for item in data}
    from subagents.tools import TOOL_REGISTRY

    listing = TOOL_REGISTRY["list_mes_tables"].invoke({"prefix": ""})
    missing = [name for name in names if f"`{name}`" not in listing]
    assert not missing, f"这些表没被 list_mes_tables 覆盖：{missing[:5]}"
    assert listing.count("| `") == len(names)


@pytest.mark.parametrize("keyword,expected", [("扭矩", "Pack_BatteryScrew"), ("条码", "Pack_")])
def test_search_finds_business_concepts(keyword: str, expected: str) -> None:
    from subagents.tools import TOOL_REGISTRY

    assert expected in TOOL_REGISTRY["search_mes_dictionary"].invoke({"keyword": keyword})


@pytest.mark.db
def test_dictionary_matches_live_schema(requires_db: None) -> None:
    """线上 153 表字典必须能由 *当前* 数据库元数据重新生成（含注释合并）。"""
    import json

    from tools.build_data_dict_from_db import build_payload

    data = json.loads((Path(__file__).resolve().parents[1] / COPIES[0]).read_bytes())
    assert data == build_payload()

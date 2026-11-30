# -*- coding: utf-8 -*-
"""文档字典（``docs/HSMES_FengMei_SH_MP表结构信息.html``）与线上 SQL Server
结构的 schema 契约。

* 不连库的部分（解析、类型归一化、探测器负向对照）总是运行；
* 真实比对用 ``requires_db``，``pytest -m db`` 时执行。
"""
from __future__ import annotations

import copy

import pytest

from tools import audit_db_vs_doc as audit

DOC = audit.DEFAULT_HTML


@pytest.fixture(scope="module")
def doc_tables():
    return audit.load_doc(DOC)


@pytest.fixture(scope="module")
def doc_meta():
    return audit.load_doc_meta(DOC)


def test_document_inventory(doc_tables) -> None:
    assert len(doc_tables) == 92
    assert sum(len(columns) for columns in doc_tables.values()) == 1869


def test_canonical_type_normalisation() -> None:
    assert audit.canonical_type("nvarchar", -1, None, for_doc=True) == "nvarchar(MAX)"
    assert audit.canonical_type("varchar", 50, None, for_doc=True) == "varchar(50)"
    assert audit.canonical_type("decimal", 10, 2, for_doc=False) == "decimal(10,2)"
    assert audit.canonical_type("datetime2", 7, None, for_doc=True) == "datetime2(7)"
    assert audit.canonical_type("datetime2", None, None, for_doc=True) == "datetime2(7)"
    assert audit.canonical_type("float", 53, None, for_doc=True) == "float"
    assert audit.canonical_type("bigint", None, None, for_doc=False) == "bigint"


def test_self_comparison_is_clean(doc_tables) -> None:
    """同一份数据自比不应报差异（校验比较逻辑本身是自反的）。"""
    assert audit.compare(doc_tables, doc_tables)["problem_count"] == 0


def _flip(attribute: str):
    def mutate(table: dict) -> None:
        first = next(iter(table.values()))
        setattr(first, attribute, not getattr(first, attribute))

    return mutate


def _retype(table: dict) -> None:
    next(iter(table.values())).sql_type = "nvarchar"


def _drop_column(table: dict) -> None:
    table.pop(next(iter(table)))


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(_retype, id="type"),
        pytest.param(_flip("nullable"), id="nullable"),
        pytest.param(_flip("primary_key"), id="primary-key"),
        pytest.param(_flip("identity"), id="identity"),
        pytest.param(_drop_column, id="missing-column"),
    ],
)
def test_detector_flags_column_drift(doc_tables, mutate) -> None:
    mutated = copy.deepcopy(doc_tables)
    mutate(next(iter(mutated.values())))
    assert audit.compare(mutated, doc_tables)["problem_count"] >= 1


def test_detector_flags_table_drift(doc_tables) -> None:
    mutated = copy.deepcopy(doc_tables)
    mutated["Ghost_Table"] = {}
    assert audit.compare(mutated, doc_tables)["problem_count"] == 1


@pytest.mark.db
@pytest.mark.skip(
    reason="HTML 字典只覆盖 92 表；线上已 153 表，schema 契约改由 "
    "test_dict_consistency::test_dictionary_matches_live_schema 校验"
)
def test_live_schema_matches_document(doc_tables, requires_db: None) -> None:
    report = audit.compare(doc_tables, audit.load_db())
    assert report["problem_count"] == 0, audit.render(report)


@pytest.mark.db
def test_live_comments_match_document(doc_meta, requires_db: None) -> None:
    columns, comments = doc_meta
    db_table_comments, db_column_comments = audit.load_db_descriptions()
    report = audit.compare_descriptions(
        columns, comments, db_table_comments, db_column_comments
    )
    assert report["table_total"] == 92
    assert report["column_total"] == 1869
    assert report["mismatch"] == 0, (
        report["table_missing"][:5],
        report["column_missing"][:5],
        report["table_text"][:3],
        report["column_text"][:3],
    )


def test_description_comparison_detects_text_drift(doc_meta) -> None:
    columns, comments = doc_meta
    mirrored = {
        table: {key: column.description for key, column in items.items()}
        for table, items in columns.items()
    }
    clean = audit.compare_descriptions(columns, comments, dict(comments), mirrored)
    assert clean["mismatch"] == 0
    assert clean["table_matched"] == 92
    assert clean["column_matched"] == 1869

    table = next(iter(mirrored))
    column = next(iter(mirrored[table]))
    mirrored[table][column] = "篡改后的说明"
    drifted = audit.compare_descriptions(columns, comments, dict(comments), mirrored)
    assert drifted["mismatch"] == 1
    assert drifted["column_text"][0][:2] == (table, columns[table][column].name)

# -*- coding: utf-8 -*-
"""``services.advice_engine`` 的规则产出与信封测试。

建议是**规则判定**，不是模型打分，所以这里钉的是可解释性：
每条建议都要能回答「哪条规则、什么现象、依据什么阈值、预期省多少、谁去做」。
另外潜在收益**不可相加**（同一段停机可能被两条规则同时盯上），
提示语必须写在 ``summary.nettedNote`` 里，且这段文案不允许被删掉。
"""
from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import assert_envelope

ITEM_KEYS = {
    "id",
    "rule",
    "title",
    "detail",
    "severity",
    "severityText",
    "priority",
    "station",
    "code",
    "metric",
    "evidence",
    "actions",
    "expected",
    "owner",
    "status",
    "statusText",
    "note",
    "tracked",
}
SEVERITIES = {"critical", "high", "mid", "low"}


def _ok(client: Any, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.db
def test_advice_envelope_and_items(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/downtime/advice"))
    items = data["items"]
    assert items, "规则一条都没触发，说明阈值或 SQL 坏了"

    rules = {rule["id"] for rule in data["caliber"]["rules"]}
    assert len(rules) == 8

    for item in items:
        assert ITEM_KEYS <= set(item), ITEM_KEYS - set(item)
        assert item["rule"] in rules, item["rule"]
        assert item["severity"] in SEVERITIES
        assert item["severityText"]
        assert item["status"] == "new" or item["status"] in (
            "accepted",
            "doing",
            "done",
            "rejected",
        )
        assert item["actions"], f"{item['id']} 只指出问题不给动作"
        assert item["evidence"], f"{item['id']} 没有证据"
        assert item["detail"] and item["title"]
        assert item["metric"]["label"] and item["metric"]["text"]
        expected = item["expected"]
        assert expected["savedSec"] >= 0
        assert expected["savedText"], "预期收益必须带单位格式化文本"
        assert expected["basis"], "预期收益必须写清依据（比例 × 哪段停机）"

    assert len({item["id"] for item in items}) == len(items), "建议 id 必须唯一"


@pytest.mark.db
def test_advice_summary_is_consistent(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/downtime/advice"))
    summary = data["summary"]
    items = data["items"]

    assert summary["count"] == len(items)
    assert sum(summary["bySeverity"].values()) == len(items)
    assert sum(summary["byStatus"].values()) == len(items)
    assert summary["potentialSavedSec"] >= max(item["expected"]["savedSec"] for item in items)
    # 不可相加这条口径必须随数据一起下发，否则页面会把它加总
    assert "不能直接相加" in summary["nettedNote"]


@pytest.mark.db
def test_advice_is_scoped_and_station_filter_works(client: Any, requires_db: Any) -> None:
    all_data = assert_envelope(_ok(client, "/api/v1/downtime/advice"))
    one = assert_envelope(
        _ok(client, "/api/v1/downtime/advice", station="C0700A")
    )

    assert one["scope"] != all_data["scope"]
    assert all(item["station"] in ("", "C0700A") for item in one["items"])
    assert one["summary"]["count"] <= all_data["summary"]["count"]


@pytest.mark.db
def test_advice_history_page(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/v1/downtime/advice/history", limit=5)
    rows = payload["data"]
    assert isinstance(rows, list)
    assert len(rows) <= 5
    for row in rows:
        assert row["id"] and row["at"]
        assert row["before"] and row["after"]


@pytest.mark.db
def test_advice_status_rejects_unknown_status(client: Any, requires_db: Any) -> None:
    """非法状态必须在写盘前被拒 —— 不能因为一次误点就凭空创建账本条目。"""
    data = assert_envelope(_ok(client, "/api/v1/downtime/advice"))
    advice_id = data["items"][0]["id"]
    response = client.post(
        f"/api/v1/downtime/advice/{advice_id}/status",
        json={"status": "archived"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == 40001

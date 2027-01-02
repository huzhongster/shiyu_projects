# -*- coding: utf-8 -*-
"""tools.graph_reset_tightening 的离线映射与安全边界测试。"""
from __future__ import annotations

from tools import graph_reset_tightening as gr


def test_tightening_label_and_relationship_whitelist():
    assert len(gr.CATEGORY_LABELS) == 8
    assert set(gr.CATEGORY_LABELS.values()) == set(gr.ALLOWED_LABELS)
    assert all(v.startswith("Tightening") for v in gr.ALLOWED_LABELS)
    assert gr.ALLOWED_RELS == {
        "HAS_STATION", "OWNS_PROGRAM", "CONTROLS_PARAM", "HAS_POINT",
        "USES_TOOL", "USES_PROGRAM", "EQUIPPED_WITH", "AFFECTS",
        "OCCURS_IN", "MITIGATED_BY",
    }


def test_scope_predicates_and_prop_sanitising():
    assert gr._is_keep_only(["TighteningTool"], "Tightening") is True
    assert gr._is_keep_only(["TighteningTool", "PaintEquipment"], "Tightening") is False
    assert gr._is_keep_only(["PaintEquipment"], "Tightening") is False
    assert gr._is_keep_only([], "Tightening") is False
    assert gr._safe_prop({"nested": 1}) is None
    assert gr._safe_prop([1, "a", {"bad": True}]) == [1, "a"]
    assert gr._safe_prop(70) == 70


def test_expected_counts_match_snapshot_shape():
    nodes = [
        {"label": "TighteningTool"}, {"label": "TighteningTool"},
        {"label": "TighteningFailureMode"},
    ]
    links = [{"type": "AFFECTS"}, {"type": "HAS_STATION"}]
    labels, rels = gr._expected_counts(nodes, links)
    assert labels == {"TighteningTool": 2, "TighteningFailureMode": 1}
    assert rels == {"AFFECTS": 1, "HAS_STATION": 1}

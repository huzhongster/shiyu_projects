from profile.config import load_weights
from profile.scoring import anchor_score, compute_scores, grade_of


def test_anchor_score_interpolates_and_clamps():
    anchors = [[0, 100], [2, 80], [4, 0]]
    assert anchor_score(anchors, -5) == 100
    assert anchor_score(anchors, 0) == 100
    assert anchor_score(anchors, 1) == 90
    assert anchor_score(anchors, 3) == 40
    assert anchor_score(anchors, 9) == 0
    assert anchor_score(anchors, None) is None
    assert anchor_score(anchors, float("nan")) is None
    assert anchor_score(anchors, "abc") is None


def test_compute_scores_weights_and_missing():
    weights = load_weights()
    # 只提供来料维度数据；其余维度应为中性 80
    metrics = {
        "iqc_pass_rate": 100, "iqc_ppm": 0, "iqc_critical_cnt": 0, "iqc_repeat_rate": 0,
    }
    sc = compute_scores(metrics, weights)
    dims = {d["code"]: d for d in sc["dims"]}
    assert dims["incoming"]["score"] == 100.0
    assert dims["process"]["score"] == 80.0
    assert "process" in sc["missing_dims"]
    assert "incoming" not in sc["missing_dims"]
    expected = round(100 * 0.28 + 80 * (28 + 14 + 10 + 10 + 10) / 100.0, 2)
    assert abs(sc["total_score"] - expected) < 0.01


def test_compute_scores_skips_none_indicators_and_renormalizes():
    weights = load_weights()
    metrics = {"iqc_pass_rate": 100, "iqc_ppm": None, "iqc_critical_cnt": None, "iqc_repeat_rate": None}
    sc = compute_scores(metrics, weights)
    inc = next(d for d in sc["dims"] if d["code"] == "incoming")
    assert inc["score"] == 100.0  # 只剩一个指标，权重归一到自身
    assert inc["missing"] is False


def test_grade_and_veto():
    weights = load_weights()
    assert grade_of(92.5, weights)[0] == "A"
    assert grade_of(80.0, weights)[0] == "B"
    assert grade_of(59.99, weights)[0] == "E"
    sc = compute_scores({}, weights, veto_reason="致命质量事故")
    assert sc["grade"] in ("D", "E")
    assert sc["risk_level"] == "高"
    assert sc["veto_flag"] == 1

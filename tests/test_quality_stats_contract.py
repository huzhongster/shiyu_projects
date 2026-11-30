# -*- coding: utf-8 -*-
"""Cpk 口径契约 —— 接口算出来的数必须和技能算出来的数**一模一样**。

``skills/fmg-mes-spc-cpk`` 是现场已经在用的口径（``meslib.cpk``）。如果接口另写一套
公式，同一个批次会拿到两个 Cpk，现场只会相信其中他们熟悉的那个，接口就废了。
所以这里直接拿同一份数据两边各算一次做等值断言。

后半部分用临时目录跑 ``spec_store`` / ``quality_store`` 的读写，**不碰仓库里的真实账本**
（``conf/spec_limits.json``、``data/store/service.sqlite3``）—— 测试改真实数据是最烦人的坑。
"""
from __future__ import annotations

import random
import statistics
from typing import Any, Iterator

import pytest

from core import sqlite_store
from services import quality_service, quality_store, spec_store


# --------------------------------------------------------------------------- #
# 与 meslib.cpk 等值
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def samples() -> list[float]:
    rng = random.Random(20260101)
    return [round(rng.gauss(10.0, 0.31), 4) for _ in range(240)]


def test_capability_matches_skill_math(samples: list[float]) -> None:
    spec = {"lsl": 8.0, "usl": 12.0, "target": 10.0, "source": "request", "revision": None, "unit": ""}
    ours = quality_service._capability(samples, spec)  # noqa: SLF001 - 纯函数核心
    reference = quality_service._meslib().cpk(samples, lsl=8.0, usl=12.0, target=10.0)  # noqa: SLF001

    for key in ("cp", "cpk", "pp", "ppk"):
        assert ours[key] == pytest.approx(reference[key], rel=1e-12), key
    assert ours["n"] == reference["n"]
    assert ours["mean"] == pytest.approx(reference["mean"], rel=1e-12)
    assert ours["stdev"] == pytest.approx(reference["stdev"], rel=1e-12)
    assert ours["ooc"] == reference["ooc"]
    assert ours["grade"] in {"优秀", "合格", "临界", "不足"}


def test_capability_reports_grade_and_gap(samples: list[float]) -> None:
    """Cpk 与 Ppk 差得太多说明有特殊原因波动 —— 必须显式提醒，不能只看偏移。"""
    spec = {"lsl": 8.0, "usl": 12.0, "target": None}
    wide = [*samples, 11.9, 11.95, 8.05]  # 塞几个边缘值把 Pp 拉低
    result = quality_service._capability(wide, spec)  # noqa: SLF001
    assert "cpk_ppk_gap" in result
    assert result["advice"]


# --------------------------------------------------------------------------- #
# 软失败状态
# --------------------------------------------------------------------------- #
def test_missing_spec_is_a_status_not_an_error() -> None:
    result = quality_service._capability([1.0, 2.0, 3.0], {"lsl": None, "usl": None})  # noqa: SLF001
    assert result["status"] == "spec_missing"
    assert "cpk" not in result


def test_constant_column_cannot_have_cpk() -> None:
    result = quality_service._capability([5.0] * 40, {"lsl": 1, "usl": 9})  # noqa: SLF001
    assert result["status"] == "constant_column"
    assert "cpk" not in result


def test_single_sample_is_insufficient_not_a_crash() -> None:
    result = quality_service._capability([5.0], {"lsl": 1, "usl": 9})  # noqa: SLF001
    assert result["status"] == "insufficient_samples"


def test_small_sample_gets_a_warning(samples: list[float]) -> None:
    result = quality_service._capability(samples[:12], {"lsl": 8.0, "usl": 12.0})  # noqa: SLF001
    assert result["status"] == "ok"
    assert any(str(quality_service.MIN_SAMPLES) in text for text in result["warnings"])


def test_single_sided_spec_only_reports_that_side() -> None:
    values = [9.0, 9.5, 10.0, 10.5, 11.0] * 8
    result = quality_service._capability(values, {"lsl": None, "usl": 12.0})  # noqa: SLF001
    assert result["sided"] == "upper"
    assert "cp" not in result            # 单侧没有 Cp 的定义
    expected = (12.0 - statistics.fmean(values)) / (3 * statistics.stdev(values))
    assert result["cpk"] == pytest.approx(expected, rel=1e-12)


# --------------------------------------------------------------------------- #
# 规格限账本（临时目录，不碰真实配置）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def ledger(tmp_path: Any, monkeypatch: Any) -> Iterator[Any]:
    monkeypatch.setattr(spec_store, "SPEC_PATH", tmp_path / "spec_limits.json")
    monkeypatch.setattr(spec_store, "HISTORY_PATH", tmp_path / "spec_limits_history.jsonl")
    monkeypatch.setattr(spec_store, "LOCK_PATH", tmp_path / "spec_limits.lock")
    yield tmp_path


def test_upsert_bumps_revision_and_keeps_history(ledger: Any) -> None:
    first = spec_store.upsert("Pack_BatteryScrew", "Torque", lsl=8, usl=12, unit="N·m")
    assert first["action"] == "create"
    assert first["revision"] == 1

    second = spec_store.upsert("Pack_BatteryScrew", "Torque", lsl=8, usl=11, unit="N·m")
    assert second["action"] == "update"
    assert second["revision"] == 2
    assert second["before"]["usl"] == 12

    history = spec_store.history(table="Pack_BatteryScrew", limit=10)
    assert history["total"] >= 2


def test_spec_validation_rejects_inverted_limits(ledger: Any) -> None:
    from core.api_errors import ApiError, ErrorCode

    with pytest.raises(ApiError) as excinfo:
        spec_store.upsert("T", "C", lsl=12, usl=8)
    assert excinfo.value.code == ErrorCode.BAD_PARAM

    with pytest.raises(ApiError):
        spec_store.upsert("T", "C")            # 一个限值都不给，没有意义


def test_delete_logs_and_removes(ledger: Any) -> None:
    spec_store.upsert("T", "C", lsl=0, usl=1)
    removed = spec_store.delete("T", "C")
    assert removed["deleted"]["lsl"] == 0
    assert spec_store.get("T", "C") is None
    assert spec_store.history(limit=10)["total"] >= 2


def test_spec_for_hides_specless_entries(ledger: Any) -> None:
    """没有上下限的条目不算「有规格」——能力分析必须报 spec_missing 而不是 0。

    ``upsert`` 本身也不允许只给 target（没有限值的规格没有意义），所以这里
    既验证写入被拒，也验证查不到时返回 ``None`` 而不是空壳字典。
    """
    from core.api_errors import ApiError

    with pytest.raises(ApiError):
        spec_store.upsert("T", "C2", target=10)
    assert spec_store.spec_for("T", "C2") is None


# --------------------------------------------------------------------------- #
# 能力快照（临时 sqlite）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def store(tmp_path: Any, monkeypatch: Any) -> Iterator[Any]:
    monkeypatch.setattr(sqlite_store, "STORE_DIR", tmp_path)
    monkeypatch.setattr(sqlite_store, "DB_PATH", tmp_path / "service.sqlite3")
    yield tmp_path


def test_snapshot_roundtrip_and_series_order(store: Any) -> None:
    for cpk in (1.1, 1.4, 1.7):
        quality_store.save({"table_name": "T", "column_name": "C", "n": 100, "cpk": cpk})
    rows = quality_store.series(table="T", column="C", limit=10)
    # 趋势图要按时间正序（旧→新），否则折线图会画反
    assert [row["cpk"] for row in rows] == [1.1, 1.4, 1.7]
    assert quality_store.count() == 3


def test_latest_by_key_keeps_newest_per_column(store: Any) -> None:
    quality_store.save({"table_name": "T", "column_name": "C", "n": 10, "cpk": 1.0})
    quality_store.save({"table_name": "T", "column_name": "C", "n": 20, "cpk": 2.0})
    quality_store.save({"table_name": "T", "column_name": "D", "n": 30, "cpk": 0.8})
    rows = quality_store.latest_by_key(limit=10)
    assert {row["column_name"]: row["cpk"] for row in rows} == {"C": 2.0, "D": 0.8}
    # 最差的排最前，看板第一眼就能看到
    assert rows[0]["cpk"] == 0.8


def test_purge_dry_run_does_not_delete(store: Any) -> None:
    quality_store.save({"table_name": "T", "column_name": "C", "n": 1, "cpk": 1.0})
    dry = quality_store.purge(days=0, dry_run=True)
    assert dry["dry_run"] is True
    assert quality_store.count() == 1

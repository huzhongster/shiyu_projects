# -*- coding: utf-8 -*-
"""``core.improvement_store`` 的状态机与落盘测试（不碰真账本）。

账本是一个**可写的** JSON 文件，所以这里全程重定向到 ``tmp_path``：
* 状态机必须拒绝非法跳转，而不是静默纠正；
* 状态没变必须幂等（不写盘、不涨 revision），否则前端每次刷新都会「有更新」；
* 改结论但状态不变也要落盘（``review`` 与 ``set_status`` 的差别）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from core import improvement_store as store
from core.api_errors import ApiError


@pytest.fixture()
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "advices.json"
    monkeypatch.setattr(store, "STORE_PATH", path)
    monkeypatch.setattr(store, "HISTORY_PATH", tmp_path / "advices_history.jsonl")
    monkeypatch.setattr(store, "LOCK_PATH", tmp_path / "advices.lock")
    yield path


def _seed(advice_id: str = "adv-1") -> None:
    data = store.load()
    data["items"][advice_id] = {
        "id": advice_id,
        "title": "C0700A 涂胶枪堵塞",
        "status": "new",
        "statusText": "待处理",
        "owner": "设备",
        "note": "",
        "updated_at": "",
        "history_count": 0,
    }
    store._write(data)


def test_empty_store_is_a_valid_state(sandbox: Path) -> None:
    data = store.load()
    assert data["items"] == {}
    assert store.revision() == 0
    assert store.status_of("nope") == "new"
    assert store.get("nope") is None


def test_set_status_transitions_and_history(sandbox: Path) -> None:
    _seed()
    first = store.set_status("adv-1", "accepted", actor="tester", note="先做这个")
    assert first["changed"] is True
    assert first["status"] == "accepted"
    assert first["revision"] == 1

    item = store.get("adv-1")
    assert item is not None and item["status"] == "accepted" and item["note"] == "先做这个"

    rows = store.history("adv-1")["items"]
    assert rows and rows[-1]["before"]["status"] == "new"
    assert rows[-1]["after"]["status"] == "accepted"


def test_same_status_is_idempotent(sandbox: Path) -> None:
    _seed()
    store.set_status("adv-1", "accepted")
    again = store.set_status("adv-1", "accepted")
    assert again["changed"] is False
    assert again["revision"] == 1, "状态没变却又涨了 revision，前端会误判有新变化"
    assert len(store.history("adv-1")["items"]) == 1


def test_illegal_transition_rejected(sandbox: Path) -> None:
    _seed()
    with pytest.raises(ApiError) as excinfo:
        store.set_status("adv-1", "done")  # new → done 不允许
    assert excinfo.value.hint
    assert store.get("adv-1")["status"] == "new", "被拒绝的跳转不能留下痕迹"


def test_unknown_status_rejected(sandbox: Path) -> None:
    _seed()
    with pytest.raises(ApiError):
        store.set_status("adv-1", "archived")


def test_review_writes_note_without_status_change(sandbox: Path) -> None:
    _seed()
    merged = store.review("adv-1", status="new", note="现场已确认", owner="工艺")
    assert merged["changed"] is True
    assert merged["note"] == "现场已确认"
    assert merged["owner"] == "工艺"
    assert merged["status"] == "new"


def test_status_field_never_persists_by_alias(sandbox: Path) -> None:
    """``statusText`` 必须与 ``status`` 同步，中文标签不能被写成状态值。"""
    _seed()
    store.set_status("adv-1", "doing")
    raw: dict[str, Any] = json.loads(sandbox.read_text(encoding="utf-8"))
    record = raw["items"]["adv-1"]
    assert record["status"] == "doing"
    assert record["statusText"] == store.STATUS_TEXT["doing"]
    assert record["history_count"] == 1


def test_concurrent_review_keeps_revision_and_history_consistent(sandbox: Path) -> None:
    """12 个线程同时改同一条建议：丢更新、重复历史、崩锁都算回归。

    这条用例钉的是「一次加锁、一次写盘」：状态和结论必须在同一个临界区里合并，
    否则会出现「状态改了但备注没跟上」的中间态，或者两个线程各自读到旧数据后
    互相覆盖（revision 不涨）。
    """
    import threading

    _seed()

    workers = 12
    errors: list[BaseException] = []
    revisions: list[int] = []
    guard = threading.Lock()
    barrier = threading.Barrier(workers, timeout=15)

    def run(index: int) -> None:
        try:
            barrier.wait()
            if index % 3 == 0:
                # review 路径：状态不变也要把结论写进去
                out = store.review(
                    "adv-1",
                    status="accepted",
                    note=f"n{index}",
                    owner=f"o{index}",
                    actor=f"u{index}",
                )
            else:
                # set_status 路径：第一次是真跳转，之后状态没变就不该写盘
                out = store.set_status(
                    "adv-1", "accepted", actor=f"u{index}", note=f"n{index}"
                )
            if out["changed"]:
                with guard:
                    revisions.append(out["revision"])
        except BaseException as exc:  # noqa: BLE001 - 线程里必须吞住再断言
            with guard:
                errors.append(exc)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=25)
    for thread in threads:
        assert not thread.is_alive(), "线程没在超时内结束：可能死锁"

    assert not errors, errors

    data = store.load()
    assert data["revision"] == len(revisions), (data["revision"], revisions)
    # revision 各不相同 → 没有两个线程基于同一份旧数据写盘
    assert len(set(revisions)) == len(revisions)

    history_lines = [
        line
        for line in store.HISTORY_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # 只有第一次是真跳转（new → accepted），其余状态没变就不该追加历史
    assert len(history_lines) == 1, history_lines

    record = data["items"]["adv-1"]
    assert record["status"] == "accepted"
    assert record["history_count"] == 1
    assert record["note"], record
    assert record["owner"], record

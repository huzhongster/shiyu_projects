"""阶段 B 验收：工艺路线工序图（F-PLT-004 / BR-PLT-040..047，AC-PLT-040..044）。

覆盖点：
- 零迁移兼容：老路线没有 ``preKeys`` 时按 seq 串行建图（BR-PLT-046）；
- DAG 校验：普通边成环拒绝并回显环路径（BR-PLT-041）；
- 并行/汇合：多前置节点 + 唯一主末道（BR-PLT-042）；
- 返工边：``reworkTo`` 允许成环但与主图分离（BR-PLT-041）；
- 主末道缺失/非法时的报错；
- 分支条件表达式白名单；
- 保存时重建边、``detail().graph`` 摘要与功能开关（PARALLEL_ROUTE / REWORK）。
"""

from __future__ import annotations

import pytest

from app.core.errors import AppError, ErrorCode
from app.services.route_graph import build_graph, validate_branch_expr
from tests import factories as f
from tests.conftest import api_of, make_client, run
from tests.support.api import Api

FEATURE_URL = "/api/v1/tenant/features/{code}"


# --------------------------------------------------------------------- 单测
def test_linear_fallback_without_pre_keys() -> None:
    """无 preKeys 时按 seq 串行，行为与迁移前一致。"""

    graph = build_graph([
        {"seq": 1, "processId": 1},
        {"seq": 2, "processId": 2},
        {"seq": 3, "processId": 3},
    ])
    assert graph.is_linear
    assert graph.keys == ["1", "2", "3"]
    assert graph.pre_of("2") == ["1"]
    assert graph.next_of("1") == ["2"]
    assert graph.last_keys == ["3"]
    assert graph.main_last_key == "3"
    assert graph.order == ["1", "2", "3"]
    assert not graph.rework_map


def test_parallel_branch_and_merge() -> None:
    """1 → (2 ∥ 3) → 4：并行边不算线性，且汇合节点有双前置。"""

    graph = build_graph([
        {"stepKey": "cut", "seq": 1},
        {"stepKey": "lathe", "seq": 2, "preKeys": ["cut"], "relType": "PARALLEL"},
        {"stepKey": "mill", "seq": 3, "preKeys": ["cut"], "relType": "PARALLEL"},
        {"stepKey": "assy", "seq": 4, "preKeys": ["lathe", "mill"],
         "relType": "MERGE"},
    ])
    assert not graph.is_linear
    assert graph.pre_of("assy") == ["lathe", "mill"]
    assert graph.next_of("cut") == ["lathe", "mill"]
    assert graph.last_keys == ["assy"]
    assert graph.main_last_key == "assy"
    assert sorted(graph.order) == ["assy", "cut", "lathe", "mill"]
    assert graph.order[0] == "cut" and graph.order[-1] == "assy"


def test_cycle_rejected_with_path() -> None:
    """普通边成环：报 40014 并在详情里给出完整环路径。"""

    with pytest.raises(AppError) as exc:
        build_graph([
            {"stepKey": "a", "seq": 1, "preKeys": ["c"]},
            {"stepKey": "b", "seq": 2, "preKeys": ["a"]},
            {"stepKey": "c", "seq": 3, "preKeys": ["b"]},
        ])
    assert exc.value.code == ErrorCode.RULE_VIOLATION
    assert "循环" in exc.value.message
    cycle = (exc.value.detail or {}).get("cycle") or []
    assert cycle and cycle[0] == cycle[-1], f"环路径应首尾闭合：{cycle}"


def test_multiple_last_steps_need_main() -> None:
    """多个末道必须指定唯一主末道（BR-PLT-042）。"""

    items = [
        {"stepKey": "s1", "seq": 1},
        {"stepKey": "s2", "seq": 2, "preKeys": ["s1"]},
        {"stepKey": "s3", "seq": 3, "preKeys": ["s1"]},
    ]
    with pytest.raises(AppError) as exc:
        build_graph(items)
    assert exc.value.code == ErrorCode.RULE_VIOLATION
    assert sorted((exc.value.detail or {}).get("lastKeys") or []) == ["s2", "s3"]

    graph = build_graph(items, main_last_key="s3")
    assert graph.last_keys == ["s2", "s3"]
    assert graph.main_last_key == "s3"

    with pytest.raises(AppError) as exc2:
        build_graph(items, main_last_key="s1")
    assert exc2.value.code == ErrorCode.VALIDATION


def test_rework_edge_is_separate_from_main_graph() -> None:
    """返工边存放在 rework_map，不参与主图拓扑与末道判定。"""

    graph = build_graph([
        {"stepKey": "s1", "seq": 1},
        {"stepKey": "s2", "seq": 2, "preKeys": ["s1"]},
        {"stepKey": "s3", "seq": 3, "preKeys": ["s2"], "relType": "REWORK",
         "reworkTo": "s1"},
    ])
    assert graph.rework_map == {"s3": "s1"}
    assert graph.last_keys == ["s3"]
    assert graph.is_linear
    assert graph.pre_of("s1") == []


def test_unknown_pre_key_and_self_reference() -> None:
    with pytest.raises(AppError) as exc:
        build_graph([{"stepKey": "a", "seq": 1, "preKeys": ["ghost"]}])
    assert exc.value.code == ErrorCode.VALIDATION

    with pytest.raises(AppError) as exc2:
        build_graph([{"stepKey": "a", "seq": 1, "preKeys": ["a"]}])
    assert exc2.value.code == ErrorCode.RULE_VIOLATION


def test_branch_expression_whitelist() -> None:
    """分支表达式只允许白名单变量与纯比较（AC-PLT-043）。"""

    validate_branch_expr("good_qty > 0 and report_qty <= plan_qty", seq=2)
    validate_branch_expr(None, seq=1)

    for bad in ("len(good_qty) > 0", "wo.status == 'X'", "rows[0] > 1",
                "(lambda: 1)()"):
        with pytest.raises(AppError) as exc:
            validate_branch_expr(bad, seq=2)
        assert exc.value.code == ErrorCode.EXPRESSION_INVALID, bad

    with pytest.raises(AppError) as exc2:
        validate_branch_expr("unknown_var > 0", seq=2)
    assert exc2.value.code == ErrorCode.EXPRESSION_INVALID

    with pytest.raises(AppError) as exc3:
        validate_branch_expr("good_qty >", seq=2)
    assert exc3.value.code == ErrorCode.EXPRESSION_INVALID


# ------------------------------------------------------------------ 接口级
async def _make_process(api: Api, name: str) -> int:
    row = await api.ok("POST", "/api/v1/processes",
                       json={"code": f.uniq("PRC"), "name": name})
    return int(row["id"])


async def _set_feature(api: Api, code: str, enabled: bool,
                       reason: str = "自动化测试") -> None:
    await api.ok("PUT", FEATURE_URL.format(code=code),
                 json={"enabled": enabled, "reason": reason})


async def _make_route(api: Api, steps: list[dict], **extra) -> dict:
    product = await f.make_product(api)
    payload = {
        "code": f.uniq("RT"),
        "name": "工序图测试路线",
        "productId": product["id"],
        "steps": steps,
        **extra,
    }
    return await api.ok("POST", "/api/v1/routes", json=payload)


def test_route_graph_saved_and_returned(seeded) -> None:
    """线性路线：保存后 detail().graph 与工序明细一致。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            p1 = await _make_process(api, "下料")
            p2 = await _make_process(api, "车削")
            route = await _make_route(api, [
                {"stepKey": "cut", "seq": 1, "processId": p1, "planFactor": "1"},
                {"stepKey": "turn", "seq": 2, "processId": p2, "planFactor": "1"},
            ])
            graph = route["graph"]
            assert graph["linear"] is True
            assert graph["nodes"] == 2
            assert graph["edges"] == 1
            assert graph["reworkEdges"] == 0
            assert graph["lastKeys"] == ["turn"]
            assert graph["mainLastKey"] == "turn"
            assert graph["order"] == ["cut", "turn"]
            assert [s["stepKey"] for s in route["steps"]] == ["cut", "turn"]

    run(scenario())


def test_parallel_route_requires_feature(seeded) -> None:
    """并行/汇合路线受 PARALLEL_ROUTE 开关约束（关闭返回 40307）。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            p1 = await _make_process(api, "清洗")
            p2 = await _make_process(api, "装配 A")
            p3 = await _make_process(api, "装配 B")
            p4 = await _make_process(api, "总装")
            steps = [
                {"stepKey": "s1", "seq": 1, "processId": p1},
                {"stepKey": "s2", "seq": 2, "processId": p2, "preKeys": ["s1"],
                 "relType": "PARALLEL"},
                {"stepKey": "s3", "seq": 3, "processId": p3, "preKeys": ["s1"],
                 "relType": "PARALLEL"},
                {"stepKey": "s4", "seq": 4, "processId": p4,
                 "preKeys": ["s2", "s3"], "relType": "MERGE"},
            ]
            try:
                await _set_feature(api, "PARALLEL_ROUTE", False)
                await api.fail("POST", "/api/v1/routes", code=40307, json={
                    "code": f.uniq("RT"), "name": "并行路线",
                    "productId": (await f.make_product(api))["id"],
                    "steps": steps,
                })
            finally:
                await _set_feature(api, "PARALLEL_ROUTE", True)

            route = await _make_route(api, steps)
            graph = route["graph"]
            assert graph["linear"] is False
            assert graph["edges"] == 4
            assert graph["lastKeys"] == ["s4"]
            assert graph["mainLastKey"] == "s4"

            # 多个末道 + 主末道：进度按主末道计算（BR-PLT-047）
            multi = await _make_route(
                api,
                [
                    {"stepKey": "a", "seq": 1, "processId": p1},
                    {"stepKey": "b", "seq": 2, "processId": p2, "preKeys": ["a"],
                     "relType": "PARALLEL"},
                    {"stepKey": "c", "seq": 3, "processId": p3, "preKeys": ["a"],
                     "relType": "PARALLEL"},
                ],
                mainLastKey="c",
            )
            assert multi["graph"]["lastKeys"] == ["b", "c"]
            assert multi["graph"]["mainLastKey"] == "c"

    run(scenario())


def test_route_cycle_and_main_last_validation(seeded) -> None:
    """接口层同样拦截环与非法主末道，并保留错误详情。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            p1 = await _make_process(api, "循环工序 A")
            p2 = await _make_process(api, "循环工序 B")
            body = await api.fail("POST", "/api/v1/routes", code=40014, json={
                "code": f.uniq("RT"), "name": "环路线",
                "productId": (await f.make_product(api))["id"],
                "steps": [
                    {"stepKey": "a", "seq": 1, "processId": p1, "preKeys": ["b"]},
                    {"stepKey": "b", "seq": 2, "processId": p2, "preKeys": ["a"]},
                ],
            })
            cycle = ((body.get("data") or {}).get("detail") or {}).get("cycle")
            assert cycle and cycle[0] == cycle[-1], body

            await api.fail("POST", "/api/v1/routes", code=40014, json={
                "code": f.uniq("RT"), "name": "缺主末道",
                "productId": (await f.make_product(api))["id"],
                "steps": [
                    {"stepKey": "a", "seq": 1, "processId": p1},
                    {"stepKey": "b", "seq": 2, "processId": p2, "preKeys": ["a"],
                     "relType": "PARALLEL"},
                    {"stepKey": "c", "seq": 3, "processId": p1, "preKeys": ["a"],
                     "relType": "PARALLEL"},
                ],
            })

            await api.fail("POST", "/api/v1/routes", code=40001, json={
                "code": f.uniq("RT"), "name": "主末道非法",
                "productId": (await f.make_product(api))["id"],
                "mainLastKey": "a",
                "steps": [
                    {"stepKey": "a", "seq": 1, "processId": p1},
                    {"stepKey": "b", "seq": 2, "processId": p2, "preKeys": ["a"],
                     "relType": "PARALLEL"},
                    {"stepKey": "c", "seq": 3, "processId": p1, "preKeys": ["a"],
                     "relType": "PARALLEL"},
                ],
            })

    run(scenario())


def test_rework_route_and_feature_gate(seeded) -> None:
    """返工边受 REWORK 开关约束；开启后返工边落库且不破坏主图。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            p1 = await _make_process(api, "返工前")
            p2 = await _make_process(api, "返工后")
            steps = [
                {"stepKey": "s1", "seq": 1, "processId": p1},
                {"stepKey": "s2", "seq": 2, "processId": p2, "preKeys": ["s1"]},
                {"stepKey": "s3", "seq": 3, "processId": p1, "preKeys": ["s2"],
                 "relType": "REWORK", "reworkTo": "s1"},
            ]
            try:
                await _set_feature(api, "REWORK", False)
                await api.fail("POST", "/api/v1/routes", code=40307, json={
                    "code": f.uniq("RT"), "name": "返工路线",
                    "productId": (await f.make_product(api))["id"],
                    "steps": steps,
                })
            finally:
                await _set_feature(api, "REWORK", True)

            route = await _make_route(api, steps)
            assert route["graph"]["reworkEdges"] == 1
            assert route["graph"]["mainLastKey"] == "s3"
            detail = await api.ok("GET", f"/api/v1/routes/{route['id']}")
            rework_step = next(s for s in detail["steps"] if s["stepKey"] == "s3")
            assert rework_step["relType"] == "REWORK"
            assert rework_step["reworkTo"] == "s1"

            # 返工目标非法
            await api.fail("POST", "/api/v1/routes", code=40001, json={
                "code": f.uniq("RT"), "name": "返工目标非法",
                "productId": (await f.make_product(api))["id"],
                "steps": [
                    {"stepKey": "s1", "seq": 1, "processId": p1},
                    {"stepKey": "s2", "seq": 2, "processId": p2,
                     "reworkTo": "ghost"},
                ],
            })

    run(scenario())


def test_update_rebuilds_edges(seeded) -> None:
    """PUT 重建工序明细与关系边，旧边不残留。"""

    async def scenario() -> None:
        async with make_client() as client:
            api = await api_of(client)
            p1 = await _make_process(api, "重建 A")
            p2 = await _make_process(api, "重建 B")
            p3 = await _make_process(api, "重建 C")
            route = await _make_route(api, [
                {"stepKey": "a", "seq": 1, "processId": p1},
                {"stepKey": "b", "seq": 2, "processId": p2},
            ])
            assert route["graph"]["edges"] == 1

            updated = await api.ok("PUT", f"/api/v1/routes/{route['id']}", json={
                "steps": [
                    {"stepKey": "a", "seq": 1, "processId": p1},
                    {"stepKey": "b", "seq": 2, "processId": p2, "preKeys": ["a"],
                     "relType": "PARALLEL"},
                    {"stepKey": "c", "seq": 3, "processId": p3,
                     "preKeys": ["a"], "relType": "PARALLEL"},
                ],
                "mainLastKey": "c",
            })
            assert updated["graph"]["edges"] == 2
            assert updated["graph"]["lastKeys"] == ["b", "c"]
            assert len(updated["steps"]) == 3

            cleared = await api.ok("PUT", f"/api/v1/routes/{route['id']}",
                                   json={"steps": []})
            assert cleared["steps"] == []
            assert cleared["graph"]["nodes"] == 0

    run(scenario())

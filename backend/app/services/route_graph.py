"""工艺路线工序图：建图、校验与拓扑展开（F-PLT-004 / BR-PLT-040..047）。

设计约束：
- **零迁移兼容**：老路线（``route_step`` 无任何 ``pre_keys``）自动退化为
  「按 seq 顺序串行」的线性图，行为与旧实现完全一致（BR-PLT-046）。
- 只有 ``REWORK`` 边允许成环；``NORMAL`` / ``BRANCH`` 边必须构成 DAG，
  成环时在错误详情里回显完整环路径（BR-PLT-041）。
- 末道 = 出度为 0 的节点，允许多个；多个末道时必须指定唯一主末道
  （BR-PLT-042），进度按主末道计算（BR-PLT-047）。
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from app.core.errors import AppError, ErrorCode
from app.services.base import get

#: 关系类型（PRD-03 明细行「关系类型」）
REL_TYPES = ("NORMAL", "PARALLEL", "MERGE", "REWORK", "OUTSOURCE", "OPTIONAL")

#: 分支条件表达式里允许出现的变量（白名单，避免误写字段名导致静默恒真）
BRANCH_VARIABLES = frozenset({"good_qty", "defect_qty", "report_qty", "plan_qty", "seq"})


@dataclass
class RouteGraph:
    """一张工艺路线的图结构。所有 ``*_key`` 均为字符串工序标识。"""

    keys: list[str]
    seqs: dict[str, int]
    #: 普通前后关系（不含返工边）
    pre_map: dict[str, list[str]] = field(default_factory=dict)
    #: 后继关系（不含返工边）
    next_map: dict[str, list[str]] = field(default_factory=dict)
    #: 返工边：step_key -> 回退目标 step_key
    rework_map: dict[str, str] = field(default_factory=dict)
    #: 出度为 0 的节点（末道）
    last_keys: list[str] = field(default_factory=list)
    #: 唯一主末道
    main_last_key: str | None = None
    #: 拓扑顺序
    order: list[str] = field(default_factory=list)

    @property
    def is_linear(self) -> bool:
        """是否等价于一条直线（每步最多一个前置、一个后继）。"""
        return all(len(v) <= 1 for v in self.pre_map.values()) and all(
            len(v) <= 1 for v in self.next_map.values()
        )

    def pre_of(self, key: str) -> list[str]:
        return list(self.pre_map.get(key) or [])

    def next_of(self, key: str) -> list[str]:
        return list(self.next_map.get(key) or [])


def _as_keys(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        parts = [part.strip() for part in value.replace("，", ",").split(",")]
        return [part for part in parts if part]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()]


def validate_branch_expr(expr: str | None, *, seq: int) -> None:
    """分支条件只允许纯比较表达式（禁止调用、属性、下标、推导式）。"""

    if not expr:
        return
    text = str(expr).strip()
    if not text:
        return
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise AppError(
            ErrorCode.EXPRESSION_INVALID, f"第 {seq} 道工序分支条件语法错误：{exc.msg}"
        ) from exc
    for node in ast.walk(tree.body):
        if isinstance(node, (ast.Call, ast.Attribute, ast.Subscript, ast.Lambda, ast.NamedExpr)):
            raise AppError(
                ErrorCode.EXPRESSION_INVALID,
                f"第 {seq} 道工序分支条件包含不允许的语法：{type(node).__name__}",
            )
        if isinstance(node, ast.Name) and node.id not in BRANCH_VARIABLES:
            raise AppError(
                ErrorCode.EXPRESSION_INVALID,
                f"第 {seq} 道工序分支条件包含未知变量：{node.id}",
            )


def _find_cycle(keys: Sequence[str], next_map: Mapping[str, Sequence[str]]) -> list[str] | None:
    """返回一条环路径（含首尾重复节点），无环返回 ``None``。"""

    WHITE, GREY, BLACK = 0, 1, 2
    color = {key: WHITE for key in keys}
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        color[node] = GREY
        stack.append(node)
        for nxt in next_map.get(node) or []:
            if color.get(nxt, WHITE) == GREY:
                index = stack.index(nxt)
                return [*stack[index:], nxt]
            if color.get(nxt, WHITE) == WHITE:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        color[node] = BLACK
        return None

    for key in keys:
        if color[key] == WHITE:
            found = visit(key)
            if found:
                return found
    return None


def _topo_order(keys: Sequence[str], next_map: Mapping[str, Sequence[str]],
                seqs: Mapping[str, int]) -> list[str]:
    indegree = {key: 0 for key in keys}
    for key in keys:
        for nxt in next_map.get(key) or []:
            indegree[nxt] += 1
    ready = sorted((key for key in keys if indegree[key] == 0), key=lambda k: seqs[k])
    order: list[str] = []
    while ready:
        key = ready.pop(0)
        order.append(key)
        for nxt in next_map.get(key) or []:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
        ready.sort(key=lambda k: seqs[k])
    return order


def build_graph(
    items: Sequence[Mapping[str, Any]],
    *,
    main_last_key: Any = None,
    allow_empty: bool = False,
) -> RouteGraph:
    """从明细行（或 ``RouteStep`` 序列化结果）构建并校验工序图。

    行字段（camelCase 与 snake_case 均可）：
    ``stepKey`` / ``preKeys`` / ``relType`` / ``reworkTo`` / ``branchExpr``。
    """

    if not items:
        if allow_empty:
            return RouteGraph(keys=[], seqs={})
        raise AppError(ErrorCode.RULE_VIOLATION, "请至少添加一道工序")

    keys: list[str] = []
    seqs: dict[str, int] = {}
    for index, item in enumerate(items, start=1):
        raw = get(item, "stepKey") or get(item, "step_key") or str(index)
        key = str(raw).strip() or str(index)
        if key in seqs:
            raise AppError(ErrorCode.VALIDATION, f"工序标识「{key}」重复")
        seqs[key] = int(get(item, "seq") or index)
        keys.append(key)

    explicit = any(_as_keys(get(item, "preKeys") or get(item, "pre_keys")) for item in items)
    pre_map: dict[str, list[str]] = {key: [] for key in keys}
    next_map: dict[str, list[str]] = {key: [] for key in keys}
    rework_map: dict[str, str] = {}

    def link(src: str, dst: str) -> None:
        if dst not in pre_map[src]:
            pre_map[src].append(dst)
        if src not in next_map[dst]:
            next_map[dst].append(src)

    for index, item in enumerate(items, start=1):
        key = keys[index - 1]
        pres = _as_keys(get(item, "preKeys") or get(item, "pre_keys"))
        for pre in pres:
            if pre not in seqs:
                raise AppError(
                    ErrorCode.VALIDATION, f"工序「{key}」的前置工序「{pre}」不存在"
                )
            if pre == key:
                raise AppError(ErrorCode.RULE_VIOLATION, f"工序「{key}」不能以自身为前置")
            link(key, pre)
        rel_type = str(get(item, "relType") or get(item, "rel_type") or "NORMAL").upper()
        if rel_type not in REL_TYPES:
            raise AppError(ErrorCode.ENUM_INVALID, f"关系类型「{rel_type}」不合法")
        validate_branch_expr(
            get(item, "branchExpr") or get(item, "branch_expr"), seq=seqs[key]
        )
        rework_to = get(item, "reworkTo") or get(item, "rework_to")
        if rel_type == "REWORK" or rework_to:
            target = str(rework_to or "").strip()
            if not target:
                raise AppError(
                    ErrorCode.VALIDATION, f"工序「{key}」为返工工序，必须指定返工目标"
                )
            if target == key:
                raise AppError(ErrorCode.RULE_VIOLATION, f"工序「{key}」的返工目标不能是自身")
            if target not in seqs:
                raise AppError(
                    ErrorCode.VALIDATION, f"工序「{key}」的返工目标「{target}」不存在"
                )
            rework_map[key] = target

    if not explicit:
        for index in range(1, len(keys)):
            link(keys[index], keys[index - 1])

    cycle = _find_cycle(keys, next_map)
    if cycle:
        raise AppError(
            ErrorCode.RULE_VIOLATION,
            "工艺路线存在循环：" + " → ".join(cycle),
            detail={"cycle": cycle},
        )

    last_keys = [key for key in keys if not next_map[key]]
    if not last_keys:
        raise AppError(ErrorCode.RULE_VIOLATION, "工艺路线缺少末道工序")
    raw_main = main_last_key or None
    main_key: str | None = None
    if len(last_keys) == 1:
        main_key = last_keys[0]
    else:
        if not raw_main:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"存在 {len(last_keys)} 个末道工序，请指定用于计算进度的主末道",
                detail={"lastKeys": last_keys},
            )
        main_key = str(raw_main).strip()
        if main_key not in last_keys:
            raise AppError(
                ErrorCode.VALIDATION,
                f"主末道「{main_key}」不是末道工序，可选：{'、'.join(last_keys)}",
                detail={"lastKeys": last_keys},
            )

    return RouteGraph(
        keys=keys,
        seqs=seqs,
        pre_map=pre_map,
        next_map=next_map,
        rework_map=rework_map,
        last_keys=last_keys,
        main_last_key=main_key,
        order=_topo_order(keys, next_map, seqs),
    )

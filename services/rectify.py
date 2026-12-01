# -*- coding: utf-8 -*-
"""services.rectify —— 整改工单（``/rectify/list`` 的 ``data``）。

## 数据源

``mes_rectify_order`` 8 行（RW001–RW008，演示数据）+ ``jac_agent.jac_rectify_ticket``
（Agent 侧生成的工单，当前 **0 行**）。两者列名一致，用 ``UNION ALL`` 合并 ——
写 UNION 是为了 Phase D 对话落库后不用再改这里；若 Agent 库不可访问则自动
降级为只读 ``mes_`` 表，不会 500。

## 12 个字段（``check_rectify`` 断言）

``rw / source / problem / dept / person / create / measure / plan / actual / status / verify / kb``

## ``actual`` / ``verify`` 可以是 ``null``

RW007（TQ-026 温度）状态是 **进行中**，``actual_finish`` 与 ``verify_result``
在库里就是 ``NULL``。早期 mock 用字面量 ``"\\N"`` 占位，前端会把它当成真实
日期渲染成「\\N」；这里统一输出 ``null``，前端显示「—」。

``kb`` 只有 ``是 / 否`` 两种取值（``feedback_kb``），页面用 ``=== '是'`` 判定。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from core.api_errors import bad_param, conflict, not_found
from core.cache import clear_all, ttl_cache
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, normalize_page, now
from skills._shared import jac_db

__all__ = [
    "listing",
    "stats",
    "detail",
    "create",
    "update",
    "feedback",
    "verify",
    "close",
    "STATUSES",
    "SOURCES",
]

STATUSES = ("待处理", "进行中", "已闭环")
SOURCES = ("SPC判异", "缺陷", "预测维护", "供应商", "IQC")

_COLS = (
    "rw_no, source, problem_desc, resp_dept, resp_person, create_time, measure, "
    "plan_finish, actual_finish, status, verify_result, feedback_kb"
)

#: 可写列（``jac_rectify_ticket`` 上除主键与 updated_at 外的全部业务列）
_WRITE_COLS = _COLS.replace(" ", "").split(",")


def _text(value: Any) -> str:
    """任意单元格 → 去空白字符串。

    归档行是从 MySQL 直接读出来的，``DATE`` / ``DATETIME`` 列拿到的是
    ``datetime.date`` / ``datetime.datetime`` 对象，直接 ``.strip()`` 会抛
    ``AttributeError``（关闭一张只有 MES 侧的工单时必现 500）。日期列统一
    走 ``fmt_time`` 格式化。
    """
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return fmt_time(value)
    return str(value).strip()


def _date(value: Any) -> str | None:
    text = fmt_time(value)
    return text[:10] if text else None


def _row(raw: dict[str, Any]) -> dict[str, Any]:
    """12 字段映射；``actual`` / ``verify`` 空值给 ``null``。"""
    kb = _text(raw.get("feedback_kb"))
    return {
        "rw": _text(raw.get("rw_no")),
        "source": _text(raw.get("source")),
        "problem": _text(raw.get("problem_desc")),
        "dept": _text(raw.get("resp_dept")),
        "person": _text(raw.get("resp_person")),
        "create": fmt_time(raw.get("create_time")),
        "measure": _text(raw.get("measure")),
        "plan": _date(raw.get("plan_finish")),
        "actual": _date(raw.get("actual_finish")),
        "status": _text(raw.get("status")),
        "verify": _text(raw.get("verify_result")) or None,
        "kb": kb if kb in ("是", "否") else "否",
        "closed": _text(raw.get("status")) == "已闭环",
        "overdue": bool(
            _text(raw.get("status")) != "已闭环"
            and _date(raw.get("plan_finish"))
            and _date(raw.get("plan_finish")) < fmt_time(now())[:10]
        ),
    }


#: 两库各自一次拉取的行数上限。
#:
#: POC 只有 8 张 MES 单 + 归档覆盖行，500 远远够用；但上限一旦真的生效，
#: ``total`` / ``byStatus`` / ``closeRate`` 就会静默变成"前 500 行的统计" ——
#: 数字看着正常，其实少算了一半。所以 :func:`truncated` 把它报出来，
#: 接口带上 ``truncated: true``，前端可提示"仅统计前 500 单"。
_MAX_ROWS = 500


@ttl_cache(60, name="services.rectify.rows")
def _rows() -> list[dict[str, Any]]:
    """``jac_agent.jac_rectify_ticket`` **覆盖** ``mes_rectify_order``（按 ``rw_no`` 去重）。

    为什么要"归档库优先"：MES 库本服务只读，而 ``PATCH/POST`` 要能改历史工单
    （RW001–RW008 上的分派、反馈、验证、闭环）。做法是**同号覆盖行** ——
    首次改动时把 MES 那一行整行抄进 ``jac_rectify_ticket``（同 ``rw_no``），
    之后所有变更只落归档库，读的时候归档库胜出。

    这样既不动 MES 演示数据（重灌不会丢运行期状态），又不用为"历史单能不能
    改"写两套分支。
    """
    rows: list[dict[str, Any]] = []
    try:
        rows += jac_db.query(f"SELECT {_COLS} FROM jac_agent.jac_rectify_ticket", limit=_MAX_ROWS)
    except Exception:  # pragma: no cover - Agent 库未建/无权限时只用业务库
        pass
    have = {_text(r.get("rw_no")).upper() for r in rows}
    for raw in jac_db.query(f"SELECT {_COLS} FROM mes_rectify_order", limit=_MAX_ROWS):
        if _text(raw.get("rw_no")).upper() not in have:
            rows.append(raw)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in rows:
        item = _row(raw)
        if item["rw"] and item["rw"] not in seen:
            seen.add(item["rw"])
            out.append(item)
    out.sort(key=lambda x: (x["create"] or "", x["rw"]), reverse=True)
    return out


def truncated() -> bool:
    """当前列表是否可能被 :data:`_MAX_ROWS` 截断。

    只看"取回的行数是否已达到上限"，不额外发 ``COUNT(*)`` ——
    恰好取满 500 行本身就说明风险成立，宁可误报也不静默少算。
    """
    return len(_rows()) >= _MAX_ROWS


def listing(
    *,
    status: str | None = None,
    source: str | None = None,
    dept: str | None = None,
    person: str | None = None,
    kb: str | None = None,
    start: str | None = None,
    end: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """工单列表（``GET /api/v1/rectify/list``），返回 ``(当页 items, total)``。"""
    page_no, size = normalize_page(page, page_size)
    want_status = _text(status) or None
    if want_status and want_status not in STATUSES:
        raise bad_param(f"未知工单状态 {want_status}", detail={"known": list(STATUSES)})

    items = _rows()
    want_source = _text(source) or None
    want_dept = _text(dept) or None
    want_person = _text(person) or None
    want_kb = _text(kb) or None
    lo = _text(start)[:10] or None
    hi = _text(end)[:10] or None
    words = _text(keyword).lower()

    def keep(x: dict[str, Any]) -> bool:
        create = (x["create"] or "")[:10]
        if want_status and x["status"] != want_status:
            return False
        if want_source and x["source"] != want_source:
            return False
        if want_dept and x["dept"] != want_dept:
            return False
        if want_person and x["person"] != want_person:
            return False
        if want_kb and x["kb"] != want_kb:
            return False
        if lo and create < lo:
            return False
        if hi and create > hi:
            return False
        if words and words not in " ".join(
            str(x[k]) for k in ("rw", "problem", "measure", "dept", "person", "verify")
        ).lower():
            return False
        return True

    filtered = [x for x in items if keep(x)]
    total = len(filtered)
    begin = (page_no - 1) * size
    return filtered[begin : begin + size], total


def stats(
    *,
    days: int = 0,
    start: str | None = None,
    end: str | None = None,
    source: str | None = None,
    dept: str | None = None,
) -> dict[str, Any]:
    """工单统计（``GET /api/v1/rectify/stats``）。

    ``start`` / ``end`` 按建单日闭区间过滤；``days`` 只在没给 ``start`` 时生效
    （只筛"最近 N 天创建"的工单，避免把历史闭环单算成未闭环）。
    ``source`` / ``dept`` 与列表接口同口径。
    """
    items = _rows()
    if start:
        items = [x for x in items if (x["create"] or "")[:10] >= start[:10]]
    elif days and int(days) > 0:
        from datetime import date, timedelta

        floor = (date.fromisoformat(fmt_time(now())[:10]) - timedelta(days=int(days) - 1)).isoformat()
        items = [x for x in items if (x["create"] or "")[:10] >= floor]
    if end:
        items = [x for x in items if (x["create"] or "")[:10] <= end[:10]]
    if source:
        items = [x for x in items if x["source"] == source]
    if dept:
        items = [x for x in items if x["dept"] == dept]
    by_status = {s: sum(1 for x in items if x["status"] == s) for s in STATUSES}
    by_source: dict[str, int] = {}
    by_dept: dict[str, int] = {}
    for x in items:
        by_source[x["source"]] = by_source.get(x["source"], 0) + 1
        by_dept[x["dept"]] = by_dept.get(x["dept"], 0) + 1
    closed = sum(1 for x in items if x["closed"])
    return {
        "total": len(items),
        "closed": closed,
        "open": len(items) - closed,
        "overdue": sum(1 for x in items if x["overdue"]),
        "kb": sum(1 for x in items if x["kb"] == "是"),
        "byStatus": by_status,
        "bySource": by_source,
        "byDept": by_dept,
        "closeRate": round(100.0 * closed / len(items), 1) if items else 0.0,
        # 达到行数上限时，上面所有数字都只是前 N 单的统计
        "truncated": truncated(),
        "filters": {"days": int(days or 0), "start": start, "end": end, "source": source, "dept": dept},
        "generatedAt": fmt_time(now()),
    }


def detail(rw_no: str) -> dict[str, Any]:
    """单工单（``GET /api/v1/rectify/{rw_no}``），含 ``events[]`` 时间线。

    ``events`` 只有归档库里的工单才有（MES 历史单没有时间线表），
    没有就是空列表 —— 前端按 ``v-for`` 渲染空态，不需要 guard。
    """
    key = _text(rw_no).upper()
    hit = next((x for x in _rows() if x["rw"].upper() == key), None)
    if hit is None:
        raise not_found(f"工单 {rw_no} 不存在", hint="工单号形如 RW001")
    return {**hit, "events": timeline(hit["rw"]), "generatedAt": fmt_time(now())}


def timeline(rw_no: str) -> list[dict[str, Any]]:
    """工单动作时间线（``jac_rectify_event``，新→旧）。"""
    rows = dao_base.query(
        "SELECT at, action, actor, note, payload FROM jac_rectify_event "
        "WHERE rw_no = %s ORDER BY at DESC, id DESC",
        [_text(rw_no)],
        limit=200,
    )
    return [
        {
            "at": fmt_time(r.get("at")),
            "action": _text(r.get("action")),
            "actor": _text(r.get("actor")),
            "note": _text(r.get("note")),
            "payload": dao_base.payload_of(r.get("payload"), None),
        }
        for r in rows
    ]


# ============================================================
# 写操作（全部落 ``jac_rectify_ticket`` + ``jac_rectify_event``）
# ============================================================
#: 状态机：只允许这几个值，且**已闭环是终态**
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "待处理": ("进行中", "已闭环"),
    "进行中": ("待处理", "已闭环"),
    "已闭环": (),  # 终态，禁止回退（要重开就新建一张单）
}


def _log_event(
    rw_no: str,
    action: str,
    actor: str | None,
    note: str | None = None,
    payload: Any = None,
) -> None:
    """写一条时间线。``action`` 取值见 ``ticket.sql``：
    created / assigned / feedback / verified / closed / updated。"""
    dao_base.execute(
        "INSERT INTO jac_rectify_event (rw_no, at, action, actor, note, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        [
            rw_no,
            fmt_time(now()),
            action[:16],
            _text(actor) or "系统",
            _text(note)[:1000] or None,
            json.dumps(payload, ensure_ascii=False, default=str) if payload else None,
        ],
    )


def _archive_row(rw_no: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        "SELECT * FROM jac_rectify_ticket WHERE rw_no = %s", [_text(rw_no)]
    )


def _writable(hit: dict[str, Any]) -> dict[str, Any]:
    """确保工单在**归档库**里有可写行（MES 历史单首次改动时抄一份覆盖行）。

    返回归档行（含 ``id``），后续 ``UPDATE`` 只认它。
    """
    row = _archive_row(hit["rw"])
    if row is not None:
        return row
    dao_base.upsert(
        "jac_rectify_ticket",
        {
            "rw_no": hit["rw"],
            "source": hit["source"] or "缺陷",
            "problem_desc": hit["problem"][:1024],
            "resp_dept": hit["dept"],
            "resp_person": hit["person"],
            "create_time": hit["create"] or fmt_time(now()),
            "measure": hit["measure"] or None,
            # plan_finish / actual_finish 是 DATETIME(3)，前端只给 YYYY-MM-DD
            "plan_finish": f"{hit['plan']} 00:00:00" if hit["plan"] else None,
            "actual_finish": f"{hit['actual']} 00:00:00" if hit["actual"] else None,
            "status": hit["status"] or "待处理",
            "verify_result": hit["verify"] or None,
            "feedback_kb": hit["kb"],
            "link_type": "rectify",
            "link_ref": hit["rw"],
        },
    )
    row = _archive_row(hit["rw"])
    if row is None:  # pragma: no cover - 写入失败应当抛错，不该走到这里
        raise conflict(f"工单 {hit['rw']} 无法在归档库建立可写行")
    return row


def _require(rw_no: str) -> dict[str, Any]:
    key = _text(rw_no).upper()
    hit = next((x for x in _rows() if x["rw"].upper() == key), None)
    if hit is None:
        raise not_found(f"工单 {rw_no} 不存在", hint="工单号形如 RW001")
    return hit


def _check_status(status: str | None) -> str | None:
    want = _text(status) or None
    if want and want not in STATUSES:
        raise bad_param(
            f"未知工单状态 {want}",
            hint=f"可选 {(' / '.join(STATUSES))}",
            detail={"known": list(STATUSES)},
        )
    return want


def _day(value: str | None) -> str | None:
    """``YYYY-MM-DD`` → ``YYYY-MM-DD 00:00:00``；非法日期直接 400。"""
    text = _text(value)
    if not text:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text[:10]):
        raise bad_param(
            f"日期格式应为 YYYY-MM-DD：{text}",
            hint="如 2026-11-20",
            detail={"field": "plan_finish / actual_finish"},
        )
    return f"{text[:10]} 00:00:00"


def _next_rw_no() -> str:
    """新工单号：两表 ``RW<数字>`` 取最大 +1（``RW-INS-*`` 这类不参与编号）。"""
    nums = [int(m.group(1)) for x in _rows() if (m := re.fullmatch(r"RW(\d+)", x["rw"]))]
    return f"RW{max(nums, default=0) + 1:03d}"


def create(
    *,
    source: str = "缺陷",
    problem_desc: str,
    resp_dept: str | None = None,
    resp_person: str | None = None,
    measure: str | None = None,
    plan_finish: str | None = None,
    link_type: str | None = None,
    link_ref: str | None = None,
    thread_id: str | None = None,
    operator: str | None = None,
    supplier_code: str | None = None,
    owner_type: str | None = None,
    d8_stage: str | None = None,
    d8_due: str | None = None,
) -> dict[str, Any]:
    """新建工单（``POST /api/v1/rectify``）。

    编号走 ``MAX(RW<n>)+1``；并发撞 ``uk_rw_no`` 时重试 3 次 —— 演示环境够用，
    不引入额外序列表。
    """
    problem = _text(problem_desc)
    if not problem:
        raise bad_param("问题描述不能为空", hint="problem_desc 是必填")
    src = _text(source) or "缺陷"
    if src not in SOURCES:
        raise bad_param(
            f"未知来源 {src}", hint=f"可选 {(' / '.join(SOURCES))}", detail={"known": list(SOURCES)}
        )
    plan = _day(plan_finish)
    payload = {
        "source": src,
        "problem_desc": problem[:1024],
        "resp_dept": _text(resp_dept),
        "resp_person": _text(resp_person),
        "measure": _text(measure) or None,
        "plan_finish": plan,
        "create_time": fmt_time(now()),
        # 有责任人就等于已分派；否则停在"待处理"等分派
        "status": "进行中" if _text(resp_person) else "待处理",
        "feedback_kb": "否",
        "link_type": _text(link_type) or None,
        "link_ref": _text(link_ref) or None,
        "thread_id": _text(thread_id) or None,
        # 供应商责任链（docx 1.4.5 协同整改闭环）：内部单也显式写 owner_type，
        # 否则 UNION 读取时 NULL 混进"供应商单"筛选结果。
        "supplier_code": _text(supplier_code) or None,
        "owner_type": _text(owner_type) or ("供应商" if _text(supplier_code) else "内部"),
        "d8_stage": _text(d8_stage) or None,
        "d8_due": _day(d8_due),
    }
    last_err: Exception | None = None
    for _ in range(3):
        rw_no = _next_rw_no()
        row = {"rw_no": rw_no, **payload}
        try:
            dao_base.insert(
                "INSERT INTO jac_rectify_ticket "
                f"({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})",
                [row[k] for k in row],
            )
        except Exception as exc:  # noqa: BLE001 - 只对重号重试
            last_err = exc
            if "uk_rw_no" not in str(exc) and "Duplicate" not in str(exc):
                raise
            # 号段被抢：清缓存后重新取 MAX，否则重试会拿到同一个号
            clear_all()
            continue
        _log_event(
            rw_no,
            "created",
            operator,
            f"新建工单：{problem[:80]}",
            {"source": src, "link_type": payload["link_type"], "link_ref": payload["link_ref"]},
        )
        clear_all()
        return detail(rw_no)
    raise conflict(f"工单号分配失败（连续撞号）：{last_err}")


def update(
    rw_no: str,
    *,
    resp_dept: str | None = None,
    resp_person: str | None = None,
    measure: str | None = None,
    plan_finish: str | None = None,
    status: str | None = None,
    operator: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """分派 / 改期 / 改措施 / 改状态（``PATCH /api/v1/rectify/{rw_no}``）。

    只更新**显式传了非空值**的字段（``None`` 表示"这次不改"），
    需要清空字段时用 ``/close`` 或直接反馈接口，避免误把整行刷空。
    """
    hit = _require(rw_no)
    row = _writable(hit)
    if _text(row.get("status")) == "已闭环" and _text(status) not in ("", "已闭环"):
        raise conflict(
            f"工单 {hit['rw']} 已闭环，不能再改状态",
            hint="终态不允许回退，需要重开请新建工单",
            detail={"status": _text(row.get("status"))},
        )
    want_status = _check_status(status)
    # 分派到具体责任人 = 开始干活：待处理 → 进行中（显式传 status 时以传的为准）
    if want_status is None and _text(row.get("status")) == "待处理" and _text(resp_person):
        want_status = "进行中"
    if want_status:
        current = _text(row.get("status")) or "待处理"
        allowed = _TRANSITIONS.get(current, ())
        if want_status != current and want_status not in allowed:
            raise conflict(
                f"非法状态流转 {current} → {want_status}",
                hint=f"{current} 只能流转到 {(' / '.join(allowed)) or '（终态）'}",
                detail={"from": current, "to": want_status},
            )

    sets: list[str] = []
    args: list[Any] = []
    changed: dict[str, Any] = {}
    for col, value in (
        ("resp_dept", _text(resp_dept)),
        ("resp_person", _text(resp_person)),
        ("measure", _text(measure)),
        ("plan_finish", _day(plan_finish)),
        ("status", want_status),
    ):
        if value is None or value == "":
            continue
        old = _text(row.get(col))
        if old == str(value):
            continue
        sets.append(f"{col} = %s")
        args.append(value)
        changed[col] = {"from": old or None, "to": value}
    if not sets:
        # 幂等：没有任何实际变化也返回当前工单，不写时间线
        return detail(hit["rw"])
    args.append(row["id"])
    dao_base.execute(f"UPDATE jac_rectify_ticket SET {', '.join(sets)} WHERE id = %s", args)
    # 只改了部门/责任人（顺带推进到"进行中"）算分派，其余算普通更新
    touched = set(changed) - {"status"}
    action = (
        "assigned"
        if touched and touched <= {"resp_dept", "resp_person"}
        else "updated"
    )
    if changed.get("status", {}).get("to") == "已闭环":
        action = "closed"
    _log_event(hit["rw"], action, operator, _text(note) or "更新：" + "、".join(changed), changed)
    clear_all()
    return detail(hit["rw"])


def feedback(
    rw_no: str,
    *,
    measure: str,
    actual_finish: str | None = None,
    operator: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """整改反馈（``POST /api/v1/rectify/{rw_no}/feedback``）→ 工单进入"进行中"。"""
    hit = _require(rw_no)
    row = _writable(hit)
    if _text(row.get("status")) == "已闭环":
        raise conflict(f"工单 {hit['rw']} 已闭环，不能再提交反馈")
    text = _text(measure)
    if not text:
        raise bad_param("整改措施不能为空", hint="measure 是必填")
    actual = _day(actual_finish) or fmt_time(now())
    dao_base.execute(
        "UPDATE jac_rectify_ticket SET measure = %s, actual_finish = %s, status = %s "
        "WHERE id = %s",
        [text[:1024], actual, "进行中", row["id"]],
    )
    _log_event(hit["rw"], "feedback", operator, _text(note) or text, {"actual_finish": actual})
    clear_all()
    return detail(hit["rw"])


def verify(
    rw_no: str,
    *,
    result: str = "通过",
    metric: str | None = None,
    before: float | None = None,
    after: float | None = None,
    verify_result: str | None = None,
    operator: str | None = None,
) -> dict[str, Any]:
    """效果验证（``POST /api/v1/rectify/{rw_no}/verify``）。

    ``passed`` **算出来**（``result == 通过`` 且 ``after`` 不劣于 ``before``），
    与 ``/rectify/stats`` 的 ``passed`` 口径一致：结论只能来自数据。
    """
    hit = _require(rw_no)
    row = _writable(hit)
    verdict = _text(result) or "通过"
    if verdict not in ("通过", "不通过"):
        raise bad_param(
            f"验证结论只能是 通过 / 不通过：{verdict}", detail={"field": "result"}
        )
    passed = verdict == "通过"
    if passed and before is not None and after is not None and after < before:
        passed = False  # 数字比结论更可信：指标退步就不算通过
    summary = _text(verify_result) or (
        f"{metric or '验证指标'} {before if before is not None else '—'} → "
        f"{after if after is not None else '—'}（{'通过' if passed else '不通过'}）"
    )
    dao_base.execute(
        "UPDATE jac_rectify_ticket SET verify_result = %s WHERE id = %s",
        [summary[:512], row["id"]],
    )
    _log_event(
        hit["rw"],
        "verified",
        operator,
        summary,
        {"metric": metric, "before": before, "after": after, "passed": passed},
    )
    clear_all()
    return {**detail(hit["rw"]), "passed": passed}


def close(
    rw_no: str,
    *,
    actual_finish: str | None = None,
    verify_result: str | None = None,
    feedback_kb: str = "是",
    operator: str | None = None,
) -> dict[str, Any]:
    """关闭工单（``POST /api/v1/rectify/{rw_no}/close``）。

    写 ``actual_finish`` + ``feedback_kb``（是否回流知识库）并把状态置
    ``已闭环``；``/rectify/stats`` 的闭环率随之上升。
    """
    hit = _require(rw_no)
    row = _writable(hit)
    kb = _text(feedback_kb) or "是"
    if kb not in ("是", "否"):
        raise bad_param(f"feedback_kb 只能是 是 / 否：{kb}", detail={"field": "feedback_kb"})
    actual = _day(actual_finish) or _date(row.get("actual_finish")) or fmt_time(now())
    verify_text = _text(verify_result) or _text(row.get("verify_result")) or None
    dao_base.execute(
        "UPDATE jac_rectify_ticket SET status = %s, actual_finish = %s, "
        "feedback_kb = %s, verify_result = COALESCE(%s, verify_result) WHERE id = %s",
        ["已闭环", actual, kb, verify_text, row["id"]],
    )
    _log_event(
        hit["rw"],
        "closed",
        operator,
        verify_text or "工单闭环",
        {"actual_finish": actual, "feedback_kb": kb},
    )
    clear_all()
    return detail(hit["rw"])

# -*- coding: utf-8 -*-
"""例行化巡检中心 —— 计划调度 / 执行台账 / 告警闭环。

三层结构（与前端三个 tab 一一对应）：

    ┌ 巡检计划与调度   inspect_task     cron + 阈值 + 启停
    ├ 巡检执行台账     inspect_run      UNIQUE(task_id, scheduled_at) 保证一槽一次
    └ 巡检告警闭环     inspect_alarm    指纹去重 + 状态机 + 全链路留痕

## 为什么状态全落 SQLite

MES 库是**只读**的（``read_user`` 只有 ``db_datareader``），巡检的每一次执行、
每一条告警、每一次确认/派单/闭环都必须有地方写。这些是**服务自身的运行账本**，
不是 MES 业务数据，所以进 ``data/store/service.sqlite3``（见
:mod:`core.sqlite_store`），与 token 用量、能力快照同一介质。

## 三条不能违反的规则

**1. 自动扫描永远不许覆盖人工状态。**
``_UPSERT_ALARM`` 的 ``DO UPDATE`` 只碰「观测列」（等级取高、数值、次数、
最后出现时间），``status / ack_* / mute_until / rw_no / dispatch_* / closed_*``
一律不动。否则「我已确认」会在下一轮巡检后变回「待处理」，闭环就成了摆设。

**2. ``spc`` 不进自动闭环白名单。**
一条 SPC 判异是**历史事件**（那一刻的值确实越界了），下一轮扫描「没再越界」
不代表问题消失，只能人工判读后关闭。其余 kind 是**状态型**指标（Cpk 低、
停机超阈值、计划缺口），条件消失即自动闭环才合理。

**3. 一个 cron 槽位只允许跑一次。**
幂等靠 ``inspect_run`` 的 ``UNIQUE(task_id, scheduled_at)`` + :func:`slot_of`
把时刻对齐到 cron 粒度。重复触发、手工补跑、将来多 worker 都撞在这条约束上，
撞上了就返回 ``status="skipped"``，不重复写告警、不重复发通知。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import time
from typing import Any, Iterable

from core import paths, sqlite_store
from core.api_errors import ApiError, ErrorCode

__all__ = [
    "KINDS",
    "KIND_NAMES",
    "LEVELS",
    "LEVEL_RANK",
    "STATUSES",
    "TRANSITIONS",
    "ACTIONS",
    "AUTO_RESOLVE_KINDS",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "TZ_NAME",
    "check_cron",
    "cron_ok",
    "next_run_at",
    "slot_of",
    "fingerprint",
    "alarm_id_of",
    "seed_plans",
    "list_plans",
    "get_plan",
    "update_plan",
    "list_runs",
    "latest_runs",
    "get_run",
    "list_alarms",
    "get_alarm",
    "alarm_stats",
    "list_actions",
    "ack_alarm",
    "mute_alarm",
    "dispatch_alarm",
    "close_alarm",
    "apply_findings",
    "resolve_stale",
    "run_task",
    "run_all",
    "overview",
]

# --------------------------------------------------------------------- 常量

TZ_NAME = "Asia/Shanghai"
try:  # pragma: no cover - 取决于系统 tzdata
    from zoneinfo import ZoneInfo

    TZ: dt.tzinfo = ZoneInfo(TZ_NAME)
except Exception:  # pragma: no cover
    TZ = dt.timezone(dt.timedelta(hours=8))

#: 巡检种类。键是**业务键**（写进 DB、走 HTTP、前端直接用），值是中文名。
KINDS: dict[str, str] = {
    "spc": "SPC 判异",
    "cpk": "过程能力",
    "plan": "计划达成",
    "downtime": "停机阈值",
    "alarm_repeat": "设备报警重复",
    "spec_gap": "规格限缺失",
}

KIND_NAMES: dict[str, str] = dict(KINDS)

#: 三档等级（与既有 SPC 口径一致，红灯最重）。
LEVELS: tuple[str, ...] = ("红灯", "判异", "预警")

#: 等级排序权。``min_level`` 过滤与「upsert 取高等级」都用它，**不要**用字符串比大小。
LEVEL_RANK: dict[str, int] = {"预警": 1, "判异": 2, "红灯": 3}

#: 告警状态机。``已闭环`` 是终态 —— 重新命中会开一条**新的**告警（新指纹），
#: 而不是把老单子重开，否则一条告警的生命周期就说不清了。
STATUSES: tuple[str, ...] = ("待处理", "已确认", "已静默", "已派单", "已闭环")

TRANSITIONS: dict[str, tuple[str, ...]] = {
    "待处理": ("已确认", "已静默", "已派单", "已闭环"),
    "已确认": ("已静默", "已派单", "已闭环"),
    "已静默": ("已确认", "已派单", "已闭环"),
    "已派单": ("已确认", "已闭环"),
    "已闭环": (),
}

#: 留痕动作名（``inspect_action.action``）。
ACTIONS: tuple[str, ...] = (
    "created",
    "notified",
    "notify_failed",
    "ack",
    "mute",
    "dispatch",
    "close",
    "auto_resolve",
    "plan_update",
)

#: 可自动闭环的种类 —— **``spc`` 必须在外面**，理由见模块 docstring 规则 2。
AUTO_RESOLVE_KINDS: tuple[str, ...] = ("cpk", "plan", "downtime", "alarm_repeat", "spec_gap")

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 200

#: 单个计划允许的初始 cron 缺省值（计划文件缺字段时兜底）。
DEFAULT_CRON = "*/30 * * * *"

#: 巡检种子文件名（``conf/`` 下）。
SEED_FILE = "inspect_plans.json"


# --------------------------------------------------------------------- 小工具
def _now() -> dt.datetime:
    return dt.datetime.now(TZ)


def _sql_time(value: dt.datetime | None = None) -> str:
    """统一时间字面量：``YYYY-MM-DD HH:MM:SS``（本地时区、无毫秒）。

    这个格式的**字典序等于时间序**，所以 SQL 里直接 ``ORDER BY ts DESC`` /
    ``ts < '...'`` 就够，不需要 ``datetime()`` 转换。
    """
    return (value or _now()).strftime("%Y-%m-%d %H:%M:%S")


def _parse_time(text: Any) -> dt.datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _json_load(text: Any, default: Any = None) -> Any:
    if isinstance(text, (dict, list)):
        return text
    raw = str(text or "").strip()
    if not raw:
        return default if default is not None else {}
    try:
        return json.loads(raw)
    except ValueError:
        return default if default is not None else {}


def _json_dump(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):  # pragma: no cover - 兜底
        return "{}"


def _page_args(page: Any, page_size: Any) -> tuple[int, int]:
    """分页参数收敛：页码 ≥1，每页 1..200（超大值**夹紧**而不是报错）。"""
    current = max(1, _int(page, 1))
    size = _int(page_size, DEFAULT_PAGE_SIZE)
    if size < 1:
        size = DEFAULT_PAGE_SIZE
    size = min(MAX_PAGE_SIZE, size)
    return current, size


def _rows(sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
    return sqlite_store.query(sql, tuple(params))


def _one(sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
    found = _rows(sql, params)
    return found[0] if found else None


def _scalar(sql: str, params: Iterable[Any] = (), default: Any = 0) -> Any:
    return sqlite_store.scalar(sql, tuple(params), default)


# --------------------------------------------------------------------- cron
_FIELD_RE = re.compile(r"^[\d*/,\-]+$")


def _cron_fields(cron: str) -> list[str]:
    fields = str(cron or "").split()
    if len(fields) != 5:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"cron 必须是 5 段（分 时 日 月 周），当前 {len(fields)} 段：{cron!r}",
            hint="例：*/10 * * * *（每 10 分钟）、45 7 * * *（每天 07:45）",
        )
    return fields


def _validate_by_hand(cron: str) -> None:
    """APScheduler 缺包时的降级校验：只查结构与数值范围，不查语义。"""
    minute, hour, dom, month, dow = _cron_fields(cron)
    bounds = ((minute, 0, 59, "分"), (hour, 0, 23, "时"), (dom, 1, 31, "日"),
              (month, 1, 12, "月"), (dow, 0, 6, "周"))
    for field, low, high, label in bounds:
        if not _FIELD_RE.match(field):
            raise ApiError(
                ErrorCode.BAD_PARAM,
                f"cron 的{label}段不合法：{field!r}",
                hint="只允许数字、*、/、,、- 这几种写法",
            )
        # ``*/N`` / ``A-B`` / 纯数字 / 逗号列表 —— 逐个数字都要在范围内
        for piece in re.split(r"[,/\-]", field):
            if not piece or piece == "*":
                continue
            value = _int(piece, -1)
            if value < 0 or not (low <= value <= high):
                raise ApiError(
                    ErrorCode.BAD_PARAM,
                    f"cron 的{label}段越界：{piece}（允许 {low}~{high}）",
                    hint=f"整天写 * 就行，别写 0-{high + 1}",
                )


def check_cron(cron: Any) -> str:
    """校验并归一化 cron。**写入边界必须过这一关**。

    ``reload_jobs()`` 是按计划逐个注册 job 的，一条脏 cron 抛异常会连带后面
    所有计划一起丢掉（jac 踩过这个坑）。所以在**写库之前**就用 APScheduler 的
    真解析器验一遍，验不过直接 40001。

    APScheduler 没装时降级成手写结构校验（服务仍能跑，只是校验松一档）。
    """
    value = str(cron or "").strip()
    if not value:
        raise ApiError(ErrorCode.BAD_PARAM, "cron 不能为空", hint="例：*/10 * * * *")
    _cron_fields(value)
    _validate_by_hand(value)
    try:
        from apscheduler.triggers.cron import CronTrigger

        try:
            CronTrigger.from_crontab(value, timezone=TZ)
        except (ValueError, TypeError, KeyError) as exc:
            raise ApiError(
                ErrorCode.BAD_PARAM,
                f"cron 解析失败：{exc}",
                hint="例：*/10 * * * *（每 10 分钟）、45 7 * * *（每天 07:45）",
                detail=value,
            ) from None
    except ImportError:  # pragma: no cover - 未装 APScheduler
        pass
    return " ".join(value.split())


def cron_ok(cron: Any) -> bool:
    """只判断不抛异常 —— 读路径用（库里可能存着历史脏数据）。"""
    try:
        check_cron(cron)
        return True
    except ApiError:
        return False


def _is_number(field: str) -> bool:
    return field.isdigit()


def slot_of(cron: str, at: dt.datetime | None = None, *, manual: bool = False) -> str:
    """把时刻对齐到 cron 槽位 —— 幂等的真正来源。

    粒度按 cron 形状决定（越细越安全，但**只要稳定**就够）：

    ==========================  ==================  ==============================
    cron 形状                    槽位粒度             例
    ==========================  ==================  ==============================
    ``*/N * * * *``              小时内 N 分钟         ``2026-11-26 10:30``
    ``M */N * * *``              2N 小时 + 固定分      ``2026-11-26 10:10``
    ``M H * * *``                整天（日期）           ``2026-11-26``
    其它                         整点                  ``2026-11-26 10:00``
    ==========================  ==================  ==============================

    ``manual=True`` 时一律对齐到**当前整分**：既能让「连点两次」被识别成重复
    提交，又不会把手工补跑和 cron 槽位混成一条。
    """
    moment = (at or _now()).replace(second=0, microsecond=0)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=TZ)
    if manual:
        return _sql_time(moment)
    fields = str(cron or "").split()
    if len(fields) != 5:
        return _sql_time(moment)
    minute_f, hour_f = fields[0], fields[1]

    if minute_f.startswith("*/"):
        step = max(1, _int(minute_f[2:], 1))
        return _sql_time(moment.replace(minute=(moment.minute // step) * step))

    if _is_number(minute_f) and hour_f.startswith("*/"):
        step = max(1, _int(hour_f[2:], 1))
        fixed = min(59, max(0, _int(minute_f, 0)))
        floored = moment.replace(hour=(moment.hour // step) * step, minute=fixed)
        if floored > moment:  # 该槽位还没到 → 归到上一个槽位
            floored -= dt.timedelta(hours=step)
        return _sql_time(floored)

    if _is_number(minute_f) and _is_number(hour_f):
        target = moment.replace(hour=_int(hour_f, 0), minute=_int(minute_f, 0))
        day = moment if moment >= target else moment - dt.timedelta(days=1)
        return day.strftime("%Y-%m-%d")

    return _sql_time(moment.replace(minute=0))


def next_run_at(cron: Any, after: dt.datetime | None = None) -> str | None:
    """下次触发时刻（读路径，**宽进**：任何异常都返回 ``None``，不抛）。"""
    value = str(cron or "").strip()
    if not value:
        return None
    try:
        from apscheduler.triggers.cron import CronTrigger

        trigger = CronTrigger.from_crontab(value, timezone=TZ)
        moment = after or _now()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=TZ)
        fire = trigger.get_next_fire_time(None, moment)
        return _sql_time(fire) if fire else None
    except Exception:
        return None


# ------------------------------------------------------------------- 指纹
def fingerprint(kind: str, subject: str, rule_code: str, bucket: str) -> str:
    """告警去重指纹：``sha1(kind|subject|rule_code|bucket)``。

    **不含** ``value / detail / level`` —— 同一个对象在同一条规则上、同一个时间桶
    里命中多次，是「同一条告警又出现了」，只该让 ``occur_count`` 涨，不该开出
    一片重复单子。数值变化体现在观测列里。
    """
    raw = "|".join([_text(kind), _text(subject), _text(rule_code), _text(bucket)])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def alarm_id_of(kind: str, fp: str) -> str:
    """对外可见的告警号。由 kind + 指纹前 10 位反推，人类可读且稳定。"""
    prefix = "".join(ch for ch in _text(kind).upper() if ch.isalnum())[:12] or "GEN"
    return f"ALM-{prefix}-{_text(fp)[:10]}"


# ---------------------------------------------------------------- 种子计划
def _seed_path():
    return paths.CONF_DIR / SEED_FILE


def _seed_items() -> list[dict[str, Any]]:
    path = _seed_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    plans = payload.get("plans") if isinstance(payload, dict) else None
    if not isinstance(plans, list):
        return []
    items: list[dict[str, Any]] = []
    for raw in plans:
        if not isinstance(raw, dict):
            continue
        task_id = _text(raw.get("task_id")).strip()
        kind = _text(raw.get("kind")).strip()
        if not task_id or kind not in KINDS:
            continue
        items.append(
            {
                "task_id": task_id,
                "kind": kind,
                "name": _text(raw.get("name")).strip() or KINDS[kind],
                "cron": _text(raw.get("cron")).strip() or DEFAULT_CRON,
                "enabled": 1 if _int(raw.get("enabled"), 1) else 0,
                "params": raw.get("params") if isinstance(raw.get("params"), dict) else {},
            }
        )
    return items


def seed_plans() -> dict[str, Any]:
    """把种子计划写进 DB。**只补缺，不回滚**。

    ``inspect_task.task_id`` 上有唯一索引，所以重复调用是幂等的；更重要的是
    ``INSERT OR IGNORE`` 保证**用户在页面上改过的 cron / 阈值，重启后不会被
    本文件冲掉**（DB 才是运行时真源，见模块 docstring）。

    种子里 cron 非法的计划会被跳过（记进 ``skipped``），不阻断其它计划。
    """
    seeded: list[str] = []
    skipped: list[dict[str, str]] = []
    now = _sql_time()
    for item in _seed_items():
        try:
            cron = check_cron(item["cron"])
        except ApiError as exc:
            skipped.append({"taskId": item["task_id"], "reason": exc.message})
            continue
        changed = sqlite_store.execute(
            """
            INSERT OR IGNORE INTO inspect_task
                (task_id, kind, name, cron, enabled, params_json, revision, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                item["task_id"],
                item["kind"],
                item["name"],
                cron,
                item["enabled"],
                _json_dump(item["params"]),
                now,
                now,
            ),
        )
        if changed:
            seeded.append(item["task_id"])
    return {
        "seeded": seeded,
        "skipped": skipped,
        "source": str(_seed_path()),
        "total": _int(_scalar("SELECT COUNT(*) FROM inspect_task", default=0)),
    }


def _ensure_seeded() -> None:
    """表为空时自动播种 —— 新装/清库后第一次打开页面就看到 6 条计划。"""
    if _int(_scalar("SELECT COUNT(*) FROM inspect_task", default=0)) == 0:
        seed_plans()


# ------------------------------------------------------------------- 计划
def _plan_row(row: dict[str, Any]) -> dict[str, Any]:
    cron = _text(row.get("cron"))
    params = _json_load(row.get("params_json"), {})
    return {
        "taskId": _text(row.get("task_id")),
        "kind": _text(row.get("kind")),
        "kindName": KINDS.get(_text(row.get("kind")), _text(row.get("kind"))),
        "name": _text(row.get("name")),
        "cron": cron,
        "cronValid": cron_ok(cron),
        "enabled": bool(_int(row.get("enabled"), 1)),
        "params": params,
        "lastRunAt": row.get("last_run_at"),
        "lastStatus": row.get("last_status"),
        "lastHits": _int(row.get("last_hits"), 0),
        "lastError": row.get("last_error"),
        "nextRunAt": next_run_at(cron) if _int(row.get("enabled"), 1) else None,
        "revision": _int(row.get("revision"), 1),
        "createdAt": row.get("created_at"),
        "updatedAt": row.get("updated_at"),
    }


def list_plans(*, kind: str = "", enabled_only: bool = False) -> dict[str, Any]:
    _ensure_seeded()
    where: list[str] = []
    params: list[Any] = []
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if enabled_only:
        where.append("enabled = 1")
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    rows = _rows(f"SELECT * FROM inspect_task{clause} ORDER BY kind, task_id", params)
    items = [_plan_row(row) for row in rows]
    # 调度器在跑时用它算出的真实下次执行覆盖 cron 推算值：注册表才是权威，
    # 而 _plan_row 只是纯函数（pytest / 未启动调度器时仍要有值可显示）。
    try:
        from core import scheduler as scheduler_mod

        live = scheduler_mod.next_runs()
    except Exception:  # noqa: BLE001 - 调度器不可用不该让计划列表打不开
        live = {}
    for item in items:
        if live.get(item["taskId"]):
            item["nextRunAt"] = live[item["taskId"]]
    return {
        "items": items,
        "total": len(items),
        "enabled": sum(1 for item in items if item["enabled"]),
        "kinds": [{"kind": key, "name": label} for key, label in KINDS.items()],
    }


def get_plan(task_id: str) -> dict[str, Any]:
    _ensure_seeded()
    row = _one("SELECT * FROM inspect_task WHERE task_id = ?", (_text(task_id),))
    if row is None:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"巡检计划不存在：{task_id}",
            hint="GET /api/v1/inspect/plans 可列出全部计划",
        )
    return _plan_row(row)


def update_plan(
    task_id: str,
    *,
    cron: str | None = None,
    enabled: int | bool | None = None,
    params: Any = None,
    name: str | None = None,
) -> dict[str, Any]:
    """改计划。``cron`` 在**写库前**真解析，非法直接 40001。"""
    current = _one("SELECT * FROM inspect_task WHERE task_id = ?", (_text(task_id),))
    if current is None:
        get_plan(task_id)  # 抛 NOT_FOUND（顺带自动播种）
        raise ApiError(ErrorCode.NOT_FOUND, f"巡检计划不存在：{task_id}")

    fields: dict[str, Any] = {}
    if cron is not None:
        fields["cron"] = check_cron(cron)
    if enabled is not None:
        fields["enabled"] = 1 if _int(enabled, 1) else 0
    if name is not None:
        cleaned = _text(name).strip()
        if not cleaned:
            raise ApiError(ErrorCode.BAD_PARAM, "计划名称不能为空")
        fields["name"] = cleaned
    if params is not None:
        payload = _json_load(params, None) if isinstance(params, str) else params
        if not isinstance(payload, dict):
            raise ApiError(
                ErrorCode.BAD_PARAM,
                "params 必须是 JSON 对象",
                hint='例：{"window_hours": 24, "event_warn_minutes": 30}',
                detail=str(params)[:200],
            )
        fields["params_json"] = _json_dump(payload)

    if not fields:
        return get_plan(task_id)

    fields["revision"] = _int(current.get("revision"), 1) + 1
    fields["updated_at"] = _sql_time()
    assignments = ", ".join(f"{key} = ?" for key in fields)
    sqlite_store.execute(
        f"UPDATE inspect_task SET {assignments} WHERE task_id = ?",
        (*fields.values(), _text(task_id)),
    )
    return get_plan(task_id)


# ------------------------------------------------------------------- 台账
def _run_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "runId": _text(row.get("run_id")),
        "taskId": _text(row.get("task_id")),
        "kind": _text(row.get("kind")),
        "kindName": KINDS.get(_text(row.get("kind")), _text(row.get("kind"))),
        "trigger": _text(row.get("trigger_kind")),
        "scheduledAt": row.get("scheduled_at"),
        "startedAt": row.get("started_at"),
        "finishedAt": row.get("finished_at"),
        "elapsedMs": None if row.get("elapsed_ms") is None else _int(row.get("elapsed_ms"), 0),
        "status": _text(row.get("status")),
        "scanned": _int(row.get("scanned"), 0),
        "hits": _int(row.get("hits"), 0),
        "newHits": _int(row.get("new_hits"), 0),
        "resolved": _int(row.get("resolved"), 0),
        "notified": _int(row.get("notified"), 0),
        "error": row.get("error_text"),
        "meta": _json_load(row.get("meta_json"), {}),
    }


def list_runs(
    *,
    task_id: str = "",
    kind: str = "",
    status: str = "",
    page: Any = 1,
    page_size: Any = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if task_id:
        where.append("task_id = ?")
        params.append(task_id)
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if status:
        where.append("status = ?")
        params.append(status)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    total = _int(_scalar(f"SELECT COUNT(*) FROM inspect_run{clause}", params, 0))
    current, size = _page_args(page, page_size)
    rows = _rows(
        f"SELECT * FROM inspect_run{clause} ORDER BY scheduled_at DESC, id DESC LIMIT ? OFFSET ?",
        (*params, size, (current - 1) * size),
    )
    return {
        "items": [_run_row(row) for row in rows],
        "total": total,
        "page": current,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
        "statuses": list(("ok", "skipped", "failed", "running")),
    }


def latest_runs() -> dict[str, Any]:
    """每个计划的最新一次执行 —— 计划表里的「上次执行」列读它。"""
    rows = _rows(
        """
        SELECT r.* FROM inspect_run r
        JOIN (SELECT task_id, MAX(scheduled_at) AS last_at FROM inspect_run GROUP BY task_id) m
          ON m.task_id = r.task_id AND m.last_at = r.scheduled_at
        ORDER BY r.task_id
        """
    )
    return {"items": [_run_row(row) for row in rows], "total": len(rows)}


def get_run(run_id: str) -> dict[str, Any]:
    row = _one("SELECT * FROM inspect_run WHERE run_id = ?", (_text(run_id),))
    if row is None:
        raise ApiError(ErrorCode.NOT_FOUND, f"巡检批次不存在：{run_id}")
    payload = _run_row(row)
    payload["alarms"] = [
        _alarm_row(item)
        for item in _rows(
            "SELECT * FROM inspect_alarm WHERE last_seen_at >= ? AND kind = ? "
            "ORDER BY last_seen_at DESC LIMIT 200",
            (_text(payload.get("startedAt")), payload["kind"]),
        )
    ]
    return payload


# ------------------------------------------------------------------- 告警
def _alarm_row(row: dict[str, Any]) -> dict[str, Any]:
    kind = _text(row.get("kind"))
    status = _text(row.get("status")) or "待处理"
    level = _text(row.get("level")) or "预警"
    return {
        "alarmId": _text(row.get("alarm_id")),
        "fingerprint": _text(row.get("fingerprint")),
        "kind": kind,
        "kindName": KINDS.get(kind, kind),
        "level": level,
        "status": status,
        "nextStatuses": list(TRANSITIONS.get(status, ())),
        "source": _text(row.get("source")),
        "subject": _text(row.get("subject")),
        "title": _text(row.get("title")),
        "detail": row.get("detail"),
        "metric": _text(row.get("metric")),
        "value": _text(row.get("value")),
        "threshold": _text(row.get("threshold")),
        "unit": _text(row.get("unit")),
        "ruleCode": _text(row.get("rule_code")),
        "ruleName": _text(row.get("rule_name")),
        "bucket": _text(row.get("bucket")),
        "occurCount": _int(row.get("occur_count"), 1),
        "firstSeenAt": row.get("first_seen_at"),
        "lastSeenAt": row.get("last_seen_at"),
        "ackBy": row.get("ack_by"),
        "ackAt": row.get("ack_at"),
        "ackNote": row.get("ack_note"),
        "muteUntil": row.get("mute_until"),
        "muteBy": row.get("mute_by"),
        "rectifyNo": row.get("rw_no"),
        "dispatchDept": row.get("dispatch_dept"),
        "dispatchPerson": row.get("dispatch_person"),
        "dispatchMeasure": row.get("dispatch_measure"),
        "planFinish": row.get("plan_finish"),
        "dispatchedAt": row.get("dispatched_at"),
        "closedAt": row.get("closed_at"),
        "closedBy": row.get("closed_by"),
        "closeNote": row.get("close_note"),
        "autoResolved": bool(_int(row.get("auto_resolved"), 0)),
        "notifyCount": _int(row.get("notify_count"), 0),
        "lastNotifyAt": row.get("last_notify_at"),
        "payload": _json_load(row.get("payload_json"), {}),
    }


def list_alarms(
    *,
    kind: str = "",
    level: str = "",
    status: str = "",
    subject: str = "",
    keyword: str = "",
    task_id: str = "",
    page: Any = 1,
    page_size: Any = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if level:
        where.append("level = ?")
        params.append(level)
    if status:
        where.append("status = ?")
        params.append(status)
    if subject:
        where.append("subject LIKE ?")
        params.append(f"%{subject}%")
    if task_id:
        where.append("payload_json LIKE ?")
        params.append(f"%{task_id}%")
    if keyword:
        like = f"%{keyword}%"
        where.append(
            "(alarm_id LIKE ? OR title LIKE ? OR detail LIKE ? OR subject LIKE ? OR rule_code LIKE ?)"
        )
        params.extend([like] * 5)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    total = _int(_scalar(f"SELECT COUNT(*) FROM inspect_alarm{clause}", params, 0))
    current, size = _page_args(page, page_size)
    rows = _rows(
        f"SELECT * FROM inspect_alarm{clause} "
        "ORDER BY CASE level WHEN '红灯' THEN 3 WHEN '判异' THEN 2 ELSE 1 END DESC, "
        "last_seen_at DESC LIMIT ? OFFSET ?",
        (*params, size, (current - 1) * size),
    )
    return {
        "items": [_alarm_row(row) for row in rows],
        "total": total,
        "page": current,
        "size": size,
        "pages": max(1, (total + size - 1) // size),
        "levels": list(LEVELS),
        "statuses": list(STATUSES),
        # 列表页头部的 KPI 直接读这里，省掉一次 /alarms/stats 往返。
        # 文档（tools/gen_api_docs.py）已经把 meta.stats 写进契约，这里必须真给，
        # 否则外部调用方拿到的是 `{}` —— 字段「存在但永远是空」，比缺字段更难查。
        "stats": alarm_stats(),
    }


def _require_alarm(alarm_id: str) -> dict[str, Any]:
    row = _one("SELECT * FROM inspect_alarm WHERE alarm_id = ?", (_text(alarm_id),))
    if row is None:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"告警不存在：{alarm_id}",
            hint="GET /api/v1/inspect/alarms 可列出全部告警",
        )
    return row


def get_alarm(alarm_id: str) -> dict[str, Any]:
    payload = _alarm_row(_require_alarm(alarm_id))
    payload["actions"] = list_actions(alarm_id)["items"]
    return payload


def list_actions(alarm_id: str = "", *, limit: Any = 200) -> dict[str, Any]:
    size = max(1, min(1000, _int(limit, 200)))
    if alarm_id:
        rows = _rows(
            "SELECT * FROM inspect_action WHERE alarm_id = ? ORDER BY id DESC LIMIT ?",
            (_text(alarm_id), size),
        )
    else:
        rows = _rows("SELECT * FROM inspect_action ORDER BY id DESC LIMIT ?", (size,))
    items = [
        {
            "id": _int(row.get("id"), 0),
            "alarmId": _text(row.get("alarm_id")),
            "taskId": _text(row.get("task_id")),
            "action": _text(row.get("action")),
            "operator": _text(row.get("operator")),
            "note": row.get("note"),
            "at": row.get("at"),
            "meta": _json_load(row.get("meta_json"), {}),
        }
        for row in rows
    ]
    return {"items": items, "total": len(items)}


def _log_action(
    action: str,
    *,
    alarm_id: str = "",
    task_id: str = "",
    operator: str = "",
    note: str = "",
    meta: Any = None,
) -> None:
    """留痕。**只增不改** —— 与 ``conf/*_history.jsonl`` 同精神。"""
    sqlite_store.execute(
        "INSERT INTO inspect_action (alarm_id, task_id, action, operator, note, at, meta_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            _text(alarm_id),
            _text(task_id),
            _text(action),
            _text(operator),
            _text(note),
            _sql_time(),
            _json_dump(meta or {}),
        ),
    )


def alarm_stats() -> dict[str, Any]:
    """告警汇总（按状态 / 等级 / 种类）。前端 KPI 与筛选项读它。"""
    by_status = {name: 0 for name in STATUSES}
    for row in _rows("SELECT status, COUNT(*) AS n FROM inspect_alarm GROUP BY status"):
        by_status[_text(row.get("status"))] = _int(row.get("n"), 0)
    by_level = {name: 0 for name in LEVELS}
    for row in _rows("SELECT level, COUNT(*) AS n FROM inspect_alarm GROUP BY level"):
        by_level[_text(row.get("level"))] = _int(row.get("n"), 0)
    by_kind: dict[str, int] = {}
    for row in _rows("SELECT kind, COUNT(*) AS n FROM inspect_alarm GROUP BY kind"):
        by_kind[_text(row.get("kind"))] = _int(row.get("n"), 0)
    total = sum(by_status.values())
    return {
        "total": total,
        "pending": by_status.get("待处理", 0) + by_status.get("已确认", 0) + by_status.get("已派单", 0),
        "byStatus": by_status,
        "byLevel": by_level,
        "byKind": by_kind,
        "latestSeen": _scalar("SELECT MAX(last_seen_at) FROM inspect_alarm", default=None),
        "generatedAt": _sql_time(),
    }


# --------------------------------------------------------------- 状态机
def _apply_transition(current: str, target: str) -> str:
    """纯函数状态机。非法跳转 → ``40901``（不是静默忽略）。"""
    source = _text(current) or "待处理"
    want = _text(target)
    if want not in STATUSES:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"未知状态：{want}",
            hint=f"可选：{' / '.join(STATUSES)}",
        )
    if want == source:
        return want
    allowed = TRANSITIONS.get(source, ())
    if want not in allowed:
        raise ApiError(
            ErrorCode.CONFLICT,
            f"告警状态不能从「{source}」直接跳到「{want}」",
            hint=f"「{source}」之后只能：{' / '.join(allowed) if allowed else '（终态，不可再变更）'}",
            detail={"from": source, "to": want},
        )
    return want


def _write_status(alarm_id: str, target: str, **fields: Any) -> None:
    assignments = {"status": target, **fields}
    clause = ", ".join(f"{key} = ?" for key in assignments)
    sqlite_store.execute(
        f"UPDATE inspect_alarm SET {clause} WHERE alarm_id = ?",
        (*assignments.values(), _text(alarm_id)),
    )


def ack_alarm(alarm_id: str, *, operator: str = "", note: str = "") -> dict[str, Any]:
    """确认告警：表示「人已经看到了」，**不闭环**，下一轮巡检仍会更新观测值。"""
    row = _require_alarm(alarm_id)
    target = _apply_transition(_text(row.get("status")), "已确认")
    now = _sql_time()
    _write_status(
        alarm_id,
        target,
        ack_by=_text(operator),
        ack_at=now,
        ack_note=_text(note),
        mute_until=None,
        mute_by=None,
    )
    _log_action("ack", alarm_id=alarm_id, operator=operator, note=note)
    return get_alarm(alarm_id)


def mute_alarm(alarm_id: str, *, minutes: Any = 60, operator: str = "", note: str = "") -> dict[str, Any]:
    """静默告警。``minutes=0`` 是**合法值**（立即失效），不许被 ``or 60`` 吞掉。"""
    row = _require_alarm(alarm_id)
    span = _int(minutes, 60)
    if span < 0 or span > 43200:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"静默时长必须在 0~43200 分钟（30 天）之间，当前 {span}",
            hint="0 = 立即解除静默；60 = 静默 1 小时",
        )
    target = _apply_transition(_text(row.get("status")), "已静默")
    until = _sql_time(_now() + dt.timedelta(minutes=span))
    _write_status(alarm_id, target, mute_until=until, mute_by=_text(operator))
    _log_action(
        "mute",
        alarm_id=alarm_id,
        operator=operator,
        note=note,
        meta={"minutes": span, "until": until},
    )
    return get_alarm(alarm_id)


def dispatch_alarm(
    alarm_id: str,
    *,
    dept: str = "",
    person: str = "",
    measure: str = "",
    plan_finish: str = "",
    operator: str = "",
    note: str = "",
) -> dict[str, Any]:
    """派单闭环。生成整改号 ``RW-INS-<8 位>``，同一告警重复派单复用同一个号。

    jac 侧这里是往 ``jac_rectify_ticket`` 写一张整改单；华翔没有整改工单表，
    所以**整改号只落在告警台账里**（:attr:`inspect_alarm.rw_no`），并在动作
    时间线上留一条 ``dispatch`` 记录 —— 对外承诺的是「有单号、可追溯」，
    不假装已经接进了不存在的工单系统。
    """
    row = _require_alarm(alarm_id)
    target = _apply_transition(_text(row.get("status")), "已派单")
    person_name = _text(person).strip()
    if not person_name:
        raise ApiError(ErrorCode.BAD_PARAM, "派单必须指定责任人", hint="person=张三")
    rw_no = _text(row.get("rw_no")) or (
        "RW-INS-" + hashlib.sha1(_text(alarm_id).encode("utf-8")).hexdigest()[:8].upper()
    )
    now = _sql_time()
    _write_status(
        alarm_id,
        target,
        rw_no=rw_no,
        dispatch_dept=_text(dept) or "质量部",
        dispatch_person=person_name,
        dispatch_measure=_text(measure),
        plan_finish=_text(plan_finish),
        dispatched_at=now,
    )
    _log_action(
        "dispatch",
        alarm_id=alarm_id,
        operator=operator,
        note=note,
        meta={
            "rectifyNo": rw_no,
            "dept": _text(dept) or "质量部",
            "person": person_name,
            "measure": _text(measure),
            "planFinish": _text(plan_finish),
        },
    )
    return get_alarm(alarm_id)


def close_alarm(alarm_id: str, *, operator: str = "", note: str = "") -> dict[str, Any]:
    """闭环告警。终态 —— 同一指纹后续再命中会更新观测值并**保持已闭环**，
    真正的新问题会开出新指纹（新桶）的新单子。"""
    row = _require_alarm(alarm_id)
    target = _apply_transition(_text(row.get("status")), "已闭环")
    now = _sql_time()
    _write_status(
        alarm_id,
        target,
        closed_at=now,
        closed_by=_text(operator) or "巡检员",
        close_note=_text(note),
    )
    _log_action("close", alarm_id=alarm_id, operator=operator, note=note)
    return get_alarm(alarm_id)


# --------------------------------------------------------------- 引擎
_INSERT_ALARM = """
    INSERT INTO inspect_alarm (
        alarm_id, fingerprint, kind, level, status, source, subject, title, detail,
        metric, value, threshold, unit, rule_code, rule_name, bucket,
        occur_count, first_seen_at, last_seen_at, payload_json
    ) VALUES (?, ?, ?, ?, '待处理', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
"""

#: **只更新观测列**。人工状态列一个都不在这里 —— 这条是模块 docstring 规则 1。
_UPDATE_ALARM = """
    UPDATE inspect_alarm SET
        level = CASE WHEN ? > CASE level WHEN '红灯' THEN 3 WHEN '判异' THEN 2 ELSE 1 END
                     THEN ? ELSE level END,
        title = ?, detail = ?, metric = ?, value = ?, threshold = ?, unit = ?,
        rule_name = ?, occur_count = occur_count + 1, last_seen_at = ?, payload_json = ?
    WHERE fingerprint = ?
"""


def _finding_bucket(item: dict[str, Any], fallback: str) -> str:
    return _text(item.get("bucket")) or fallback


def apply_findings(
    task: dict[str, Any],
    findings: Iterable[dict[str, Any]],
    *,
    run_id: str = "",
    bucket_fallback: str = "",
) -> dict[str, Any]:
    """把扫描结果写进告警台账。返回 ``{hits, newHits, alarmIds, created}``。

    「新增」的判定靠**先查后插**（不是靠 ``rowcount``，sqlite 的 upsert 对
    插入和更新都返回 1）：同一指纹已存在就只更新观测列并让 ``occur_count`` +1。
    """
    kind = _text(task.get("kind"))
    task_id = _text(task.get("taskId") or task.get("task_id"))
    now = _sql_time()
    hits = 0
    new_hits = 0
    alarm_ids: list[str] = []
    created: list[str] = []
    fallback = bucket_fallback or slot_of(_text(task.get("cron")), manual=False)

    for item in findings:
        if not isinstance(item, dict):
            continue
        hits += 1
        bucket = _finding_bucket(item, fallback)
        level = _text(item.get("level")) or "预警"
        if level not in LEVEL_RANK:
            level = "预警"
        rule_code = _text(item.get("rule_code")) or "unknown"
        subject = _text(item.get("subject"))
        fp = fingerprint(kind, subject, rule_code, bucket)
        alarm_id = alarm_id_of(kind, fp)
        alarm_ids.append(alarm_id)
        payload_json = _json_dump(item.get("payload") or {})

        existing = _one("SELECT alarm_id FROM inspect_alarm WHERE fingerprint = ?", (fp,))
        if existing is None:
            try:
                sqlite_store.execute(
                    _INSERT_ALARM,
                    (
                        alarm_id,
                        fp,
                        kind,
                        level,
                        _text(item.get("source")),
                        subject,
                        _text(item.get("title")),
                        _text(item.get("detail")),
                        _text(item.get("metric")),
                        _text(item.get("value")),
                        _text(item.get("threshold")),
                        _text(item.get("unit")),
                        rule_code,
                        _text(item.get("rule_name")),
                        bucket,
                        _text(item.get("occurred_at")) or now,
                        now,
                        payload_json,
                    ),
                )
                new_hits += 1
                created.append(alarm_id)
                _log_action(
                    "created",
                    alarm_id=alarm_id,
                    task_id=task_id,
                    operator="system",
                    note=_text(item.get("title")),
                    meta={"level": level, "rule": rule_code, "bucket": bucket, "runId": run_id},
                )
                continue
            except sqlite3.IntegrityError:  # pragma: no cover - 并发下撞唯一索引
                existing = {"alarm_id": alarm_id}
        sqlite_store.execute(
            _UPDATE_ALARM,
            (
                LEVEL_RANK[level],
                level,
                _text(item.get("title")),
                _text(item.get("detail")),
                _text(item.get("metric")),
                _text(item.get("value")),
                _text(item.get("threshold")),
                _text(item.get("unit")),
                _text(item.get("rule_name")),
                now,
                payload_json,
                fp,
            ),
        )
        # 已闭环的老单子被重新命中 → 说明问题回来了，但没有人工动作就不该开除新单。
        # 这里只更新观测值（occur_count 已经 +1），状态保持不变，页面能看出「它又来了」。
    return {"hits": hits, "newHits": new_hits, "alarmIds": alarm_ids, "created": created}


def resolve_stale(
    task: dict[str, Any], started_at: str, *, run_id: str = ""
) -> dict[str, Any]:
    """自动闭环「本轮没再命中」的状态型告警。

    ``spc`` **不参与**（见 docstring 规则 2）。判定条件是 ``last_seen_at < started_at``
    —— 本轮命中过的告警在 :func:`apply_findings` 里已经被推到 ``now``，
    所以这条比较天然就排除了它们，不需要把指纹列表拼进 ``NOT IN``。
    """
    kind = _text(task.get("kind"))
    if kind not in AUTO_RESOLVE_KINDS:
        return {"resolved": 0, "alarmIds": [], "skipped": True}
    placeholders = ", ".join("?" for _ in ("待处理", "已确认", "已派单"))
    rows = _rows(
        f"SELECT alarm_id FROM inspect_alarm WHERE kind = ? AND status IN ({placeholders}) "
        "AND last_seen_at < ?",
        (kind, "待处理", "已确认", "已派单", started_at),
    )
    if not rows:
        return {"resolved": 0, "alarmIds": [], "skipped": False}
    now = _sql_time()
    ids = [_text(row.get("alarm_id")) for row in rows]
    for alarm_id in ids:
        sqlite_store.execute(
            "UPDATE inspect_alarm SET status = '已闭环', closed_at = ?, closed_by = 'system', "
            "close_note = '自动闭环：本轮巡检未再命中', auto_resolved = 1 WHERE alarm_id = ?",
            (now, alarm_id),
        )
        _log_action(
            "auto_resolve",
            alarm_id=alarm_id,
            task_id=_text(task.get("taskId")),
            operator="system",
            note="本轮巡检未再命中，自动闭环",
            meta={"runId": run_id},
        )
    return {"resolved": len(ids), "alarmIds": ids, "skipped": False}


def _open_run(task_id: str, kind: str, trigger: str, scheduled_at: str) -> str | None:
    """抢槽。返回 ``None`` 表示该槽位已被占用（调用方转 ``skipped``）。"""
    run_id = "RUN-" + hashlib.sha1(
        f"{task_id}|{scheduled_at}".encode("utf-8")
    ).hexdigest()[:12]
    try:
        sqlite_store.execute(
            "INSERT INTO inspect_run "
            "(run_id, task_id, kind, trigger_kind, scheduled_at, started_at, status) "
            "VALUES (?, ?, ?, ?, ?, ?, 'running')",
            (run_id, task_id, kind, trigger, scheduled_at, _sql_time()),
        )
    except sqlite3.IntegrityError:
        return None
    return run_id


def _close_run(run_id: str, **fields: Any) -> None:
    if not fields:
        return
    assignments = dict(fields)
    assignments.setdefault("finished_at", _sql_time())
    clause = ", ".join(f"{key} = ?" for key in assignments)
    sqlite_store.execute(
        f"UPDATE inspect_run SET {clause} WHERE run_id = ?",
        (*assignments.values(), run_id),
    )


def _touch_task(task_id: str, *, status: str, hits: int, error: str = "") -> None:
    sqlite_store.execute(
        "UPDATE inspect_task SET last_run_at = ?, last_status = ?, last_hits = ?, "
        "last_error = ? WHERE task_id = ?",
        (_sql_time(), status, hits, error or None, task_id),
    )


def _scanner_of(kind: str) -> Any:
    """取扫描器。``services.inspect_scanners.SCANNERS`` 是唯一注册表。"""
    from services import inspect_scanners

    scanner = inspect_scanners.SCANNERS.get(kind)
    if scanner is None:
        raise ApiError(
            ErrorCode.NOT_IMPLEMENTED,
            f"巡检种类未实现扫描器：{kind}",
            hint=f"已注册：{' / '.join(sorted(inspect_scanners.SCANNERS))}",
        )
    return scanner


def run_task(
    task_id: str,
    *,
    trigger: str = "manual",
    dry_run: bool = False,
    notify: bool = True,
) -> dict[str, Any]:
    """执行一次巡检。**永不抛** —— 失败也要在台账上留一条 ``failed``。

    流程：抢槽 → 扫描 → 写告警 → 自动闭环 → 发通知 → 收尾。
    ``dry_run=True`` 时零写入（不占槽、不写告警、不发通知），只返回扫描结果，
    用于「改完阈值先看看会命中什么」。
    """
    task = get_plan(task_id)
    kind = task["kind"]
    trigger_kind = "manual" if trigger not in ("cron", "manual", "seed") else trigger
    scheduled_at = slot_of(task["cron"], manual=(trigger_kind == "manual"))
    started_at = _sql_time()
    started = time.monotonic()

    run_id = ""
    if not dry_run:
        run_id = _open_run(task["taskId"], kind, trigger_kind, scheduled_at) or ""
        if not run_id:
            return {
                "status": "skipped",
                "taskId": task["taskId"],
                "kind": kind,
                "trigger": trigger_kind,
                "scheduledAt": scheduled_at,
                "message": "该时间槽已执行过（幂等键 task_id + scheduled_at）",
                "elapsedMs": 0,
            }

    def _finish(payload: dict[str, Any], **fields: Any) -> dict[str, Any]:
        payload["elapsedMs"] = int((time.monotonic() - started) * 1000)
        if run_id:
            _close_run(run_id, elapsed_ms=payload["elapsedMs"], **fields)
            payload["runId"] = run_id
        return payload

    try:
        result = _scanner_of(kind)(task["params"], run_id=run_id)
    except ApiError as exc:
        message = f"{exc.message}{('：' + exc.hint) if exc.hint else ''}"
        if run_id:
            _touch_task(task["taskId"], status="failed", hits=0, error=message)
        return _finish(
            {
                "status": "failed",
                "taskId": task["taskId"],
                "kind": kind,
                "trigger": trigger_kind,
                "scheduledAt": scheduled_at,
                "error": message,
                "errorCode": int(exc.code),
            },
            status="failed",
            error_text=message,
        )
    except Exception as exc:  # noqa: BLE001 - 调度线程里绝不能冒泡
        message = f"{type(exc).__name__}: {exc}"
        if run_id:
            _touch_task(task["taskId"], status="failed", hits=0, error=message)
        return _finish(
            {
                "status": "failed",
                "taskId": task["taskId"],
                "kind": kind,
                "trigger": trigger_kind,
                "scheduledAt": scheduled_at,
                "error": message,
            },
            status="failed",
            error_text=message,
        )

    findings = list(result.get("findings") or [])
    if dry_run:
        return {
            "status": "dry-run",
            "dryRun": True,
            "taskId": task["taskId"],
            "kind": kind,
            "trigger": trigger_kind,
            "scheduledAt": scheduled_at,
            "scanned": _int(result.get("scanned"), 0),
            "hits": len(findings),
            "findings": findings[:200],
            "note": _text(result.get("note")),
            "elapsedMs": int((time.monotonic() - started) * 1000),
        }

    applied = apply_findings(task, findings, run_id=run_id, bucket_fallback=scheduled_at)
    scanned = _int(result.get("scanned"), 0)
    # 源表为空 / 扫描器没有有效样本时，不能把「本轮未命中」解释成「问题已解决」，
    # 更不能自动闭环存量告警。此时记为 skipped，保留历史告警。
    complete = result.get("complete")
    source_empty = complete is False or (scanned == 0 and not findings)
    if source_empty:
        resolved = {
            "resolved": 0,
            "alarmIds": [],
            "skipped": True,
            "reason": "源表为空或没有有效样本，未执行自动闭环",
        }
        run_status = "skipped"
    else:
        resolved = resolve_stale(task, started_at, run_id=run_id)
        run_status = "ok"

    notified: dict[str, Any] = {"sent": 0, "failed": 0, "suppressed": 0, "channels": []}
    if notify and findings:
        try:
            from services import notify_service

            notified = notify_service.dispatch(
                created_alarm_ids=applied["created"],
                task_id=task["taskId"],
                run_id=run_id,
            )
        except Exception as exc:  # noqa: BLE001 - 通知挂了不许影响巡检结论
            notified = {
                "sent": 0,
                "failed": 1,
                "suppressed": 0,
                "error": f"{type(exc).__name__}: {exc}",
                "channels": [],
            }

    _touch_task(task["taskId"], status=run_status, hits=applied["hits"])
    meta = {
        "levels": _level_counts(findings),
        "violationsWritten": applied["newHits"],
        "resolved": resolved["resolved"],
        "notified": notified.get("sent", 0),
        "notifyFailed": notified.get("failed", 0),
        "suppressed": notified.get("suppressed", 0),
        "watermarkFrom": _text(result.get("watermark")),
        "note": _text(result.get("note")),
        "scanned": scanned,
        "channels": notified.get("channels") or [],
        "skipResolve": bool(source_empty),
    }
    return _finish(
        {
            "status": run_status,
            "taskId": task["taskId"],
            "kind": kind,
            "trigger": trigger_kind,
            "scheduledAt": scheduled_at,
            "scanned": meta["scanned"],
            "hits": applied["hits"],
            "newHits": applied["newHits"],
            "resolved": resolved["resolved"],
            "notified": meta["notified"],
            "alarmIds": applied["alarmIds"][:200],
            "meta": meta,
        },
        status=run_status,
        scanned=meta["scanned"],
        hits=applied["hits"],
        new_hits=applied["newHits"],
        resolved=resolved["resolved"],
        notified=meta["notified"],
        meta_json=_json_dump(meta),
    )


def _level_counts(findings: Iterable[dict[str, Any]]) -> dict[str, int]:
    counts = {name: 0 for name in LEVELS}
    for item in findings:
        level = _text((item or {}).get("level")) if isinstance(item, dict) else ""
        if level in counts:
            counts[level] += 1
    return counts


def run_all(*, kinds: str = "", trigger: str = "manual", dry_run: bool = False) -> dict[str, Any]:
    """一键全跑。``kinds`` 逗号分隔，留空跑全部启用的计划（``dry_run`` 时也跑停用的）。"""
    wanted = {item.strip() for item in _text(kinds).split(",") if item.strip()}
    unknown = wanted - set(KINDS)
    if unknown:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"未知巡检种类：{', '.join(sorted(unknown))}",
            hint=f"可选：{' / '.join(KINDS)}",
        )
    plans = list_plans()["items"]
    targets = [
        plan
        for plan in plans
        if (not wanted or plan["kind"] in wanted) and (plan["enabled"] or dry_run)
    ]
    if not targets:
        return {"items": [], "total": 0, "kinds": sorted(wanted), "message": "没有匹配的启用计划"}
    results = [
        run_task(plan["taskId"], trigger=trigger, dry_run=dry_run, notify=not dry_run)
        for plan in targets
    ]
    return {
        "items": results,
        "total": len(results),
        "ok": sum(1 for item in results if item.get("status") == "ok"),
        "skipped": sum(1 for item in results if item.get("status") == "skipped"),
        "failed": sum(1 for item in results if item.get("status") == "failed"),
        "dry": sum(1 for item in results if item.get("status") == "dry-run"),
        "kinds": sorted(wanted) or list(KINDS),
    }


# ------------------------------------------------------------------ 总览
def _runs_window(hours: int = 24) -> dict[str, Any]:
    since = _sql_time(_now() - dt.timedelta(hours=hours))
    rows = _rows(
        "SELECT status, COUNT(*) AS n, SUM(hits) AS hits, SUM(new_hits) AS new_hits "
        "FROM inspect_run WHERE started_at >= ? GROUP BY status",
        (since,),
    )
    total = ok = failed = skipped = hits = new_hits = 0
    for row in rows:
        count = _int(row.get("n"), 0)
        total += count
        status = _text(row.get("status"))
        if status == "ok":
            ok = count
        elif status == "failed":
            failed = count
        elif status == "skipped":
            skipped = count
        hits += _int(row.get("hits"), 0)
        new_hits += _int(row.get("new_hits"), 0)
    return {
        "hours": hours,
        "since": since,
        "total": total,
        "ok": ok,
        "failed": failed,
        "skipped": skipped,
        "hits": hits,
        "newHits": new_hits,
    }


def _trend(days: int = 7) -> list[dict[str, Any]]:
    """近 N 天逐日执行/命中 —— 按 ``started_at`` 的前 10 位（日期）分组。"""
    start = (_now() - dt.timedelta(days=days - 1)).strftime("%Y-%m-%d")
    rows = _rows(
        "SELECT substr(started_at, 1, 10) AS day, COUNT(*) AS n, "
        "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed, "
        "SUM(hits) AS hits, SUM(new_hits) AS new_hits "
        "FROM inspect_run WHERE started_at >= ? GROUP BY day ORDER BY day",
        (start,),
    )
    found = {_text(row.get("day")): row for row in rows}
    series: list[dict[str, Any]] = []
    for offset in range(days):
        day = (_now() - dt.timedelta(days=days - 1 - offset)).strftime("%Y-%m-%d")
        row = found.get(day) or {}
        series.append(
            {
                "date": day,
                "runs": _int(row.get("n"), 0),
                "failed": _int(row.get("failed"), 0),
                "hits": _int(row.get("hits"), 0),
                "newHits": _int(row.get("new_hits"), 0),
            }
        )
    return series


def overview() -> dict[str, Any]:
    """状态条聚合：计划数 / 上次 / 下次 / 24h 执行·失败·命中 / 待处理 / 7 日趋势。"""
    _ensure_seeded()
    plans = list_plans()["items"]
    enabled = [plan for plan in plans if plan["enabled"]]
    upcoming = sorted(
        (plan for plan in enabled if plan.get("nextRunAt")),
        key=lambda plan: _text(plan["nextRunAt"]),
    )
    last = _one("SELECT * FROM inspect_run ORDER BY scheduled_at DESC, id DESC LIMIT 1")
    scheduler: dict[str, Any] = {}
    try:
        from core import scheduler as scheduler_mod

        scheduler = scheduler_mod.status()
    except Exception as exc:  # noqa: BLE001 - 调度器没起来也要能看台账
        scheduler = {"enabled": False, "running": False, "error": str(exc), "jobs": []}
    stats = alarm_stats()
    return {
        "serverTime": _sql_time(),
        "timezone": TZ_NAME,
        "scheduler": scheduler,
        "tasks": {
            "total": len(plans),
            "enabled": len(enabled),
            "paused": len(plans) - len(enabled),
            "kinds": len({plan["kind"] for plan in plans}),
            "invalidCron": [plan["taskId"] for plan in plans if not plan["cronValid"]],
        },
        "lastRun": _run_row(last) if last else None,
        "nextRun": (
            {"taskId": upcoming[0]["taskId"], "name": upcoming[0]["name"], "at": upcoming[0]["nextRunAt"]}
            if upcoming
            else None
        ),
        "runs24h": _runs_window(24),
        "alarms": {
            "total": stats["total"],
            "pending": stats["pending"],
            "byStatus": stats["byStatus"],
            "byLevel": stats["byLevel"],
            "byKind": stats["byKind"],
            "latestSeen": stats["latestSeen"],
        },
        "trend": _trend(7),
    }

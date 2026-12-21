# -*- coding: utf-8 -*-
"""jac-blockchain-query :: scripts/main.py —— 涂装区块链存证台账只读查询。

数据来源（全部只读归档库 ``jac_paint_agent.jac_evidence``）
----------------------------------------------------------
不写库、不调用 BaaS、不调用 /api/v1/evidence 写接口；SQL 仅用 ``%s`` 占位与
两栈公共函数 ``DATE()``，不使用 ``DATE_FORMAT`` / ``TO_CHAR``。

子命令
------
``summary``  过滤范围内总量、状态分布、类型分布、模式分布、成功率
``list``     台账分页列表（默认不返回 payload）
``detail``   单条详情（kind+ref_id / id / data_id 定位），复算本地哈希
``trend``    按日存证数量与状态分布，默认 14 天、上限 90 天
``types``    类型 / 状态 / 模式 / 时间字段字典
``check``    只读自检：归档库可用性、表可查询性、枚举异常值
"""

from __future__ import annotations

import sys
import pathlib

_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
import hashlib  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import jac_cli  # noqa: E402
import jac_archive  # noqa: E402

TABLE = "jac_evidence"

KINDS = {
    "trace": ("追溯链路", "追溯结果，需显式 payload"),
    "spc": ("SPC 判异", "SPC 判异记录快照"),
    "rca": ("根因分析", "根因结论与证据链"),
    "rectify": ("整改工单", "8D 整改工单快照"),
    "supplier": ("供应商风险", "供应商风险预警与评级快照"),
    "inspect": ("巡检结果", "巡检批次命中情况"),
    "ts": ("时序异常", "测点异常检测快照"),
    "report": ("质量报告", "报告元信息与摘要"),
}
KIND_ORDER = ("trace", "spc", "rca", "rectify", "supplier", "inspect", "ts", "report")

STATUSES = {
    "local_hash": "仅本地哈希",
    "pending": "待上链",
    "chained": "已上链",
    "failed": "上链失败",
    "verified": "校验通过",
    "mismatch": "校验不一致",
}
STATUS_ORDER = ("local_hash", "pending", "chained", "failed", "verified", "mismatch")

MODES = {
    "local_hash": "仅本地哈希",
    "mock": "本地模拟链",
    "baas": "真实链（BaaS）",
}
MODE_ORDER = ("local_hash", "mock", "baas")

TIME_FIELDS = {
    "chained_at": "台账登记时间（默认）",
    "occurred_at": "业务事件发生时间",
    "chain_time": "链上时间（可能为空）",
}
TIME_ORDER = ("chained_at", "occurred_at", "chain_time")

BASE_COLS = (
    "id", "kind", "ref_id", "summary", "occurred_at", "sha256", "mode",
    "data_id", "chain_hash", "block_number", "chain_time", "account",
    "status", "attempts", "last_error", "batch_id", "verified_at",
    "verify_result", "chained_at",
)
PAYLOAD_MAX_CHARS = 4000
MAX_PAGE_SIZE = 200
MAX_TREND_DAYS = 90


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _fmt(dt):
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    try:
        return dt.isoformat(sep=" ", timespec="seconds")
    except Exception:
        try:
            return dt.isoformat()
        except Exception:
            return str(dt)


def _parse_bound(text, *, end=False):
    """把 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS] 解析成窗口边界。

    统一采用半开区间 ``[start, end)``：仅日期时 end 自动加 1 天；
    带时刻时 end 自动加 1 秒，避免漏掉同一秒内的毫秒记录。
    """
    text = str(text or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if not end:
            return dt
        if fmt == "%Y-%m-%d":
            return dt + timedelta(days=1)
        return dt + timedelta(seconds=1)
    raise ValueError(f"时间格式无法识别：{text!r}，请用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS]")


def _resolve_window(args, *, default_days=0, now=None):
    """返回 (start_dt, end_dt, meta)。end_dt 为排他上界。"""
    now = now or datetime.now()
    start_raw = getattr(args, "start", None)
    end_raw = getattr(args, "end", None)
    days = int(getattr(args, "days", 0) or 0)

    end_dt = _parse_bound(end_raw, end=True) if end_raw else None

    if start_raw:
        start_dt = _parse_bound(start_raw, end=False)
        return start_dt, end_dt, {
            "start": _fmt(start_dt), "end": _fmt(end_dt), "days": None,
            "basis": "explicit",
        }

    use_days = days if days > 0 else int(default_days or 0)
    if use_days > 0:
        if use_days > MAX_TREND_DAYS:
            raise ValueError(f"--days 最大 {MAX_TREND_DAYS}，收到 {use_days}")
        anchor = end_dt or now
        start_dt = anchor - timedelta(days=use_days)
        return start_dt, end_dt, {
            "start": _fmt(start_dt), "end": _fmt(end_dt), "days": use_days,
            "basis": "days",
        }

    return None, end_dt, {
        "start": None, "end": _fmt(end_dt), "days": None,
        "basis": "end-only" if end_dt else "all",
    }


def _multi(value, allowed, label):
    if value is None:
        return []
    items = [p.strip() for p in str(value).split(",") if p.strip()]
    if not items:
        return []
    bad = [x for x in items if x not in allowed]
    if bad:
        raise ValueError(
            f"{label} 不支持：{', '.join(bad)}；可选：{', '.join(allowed)}"
        )
    # 去重保序
    out = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


def _norm(value):
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _like(value):
    safe = str(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{safe}%"


def _build_filters(args, *, default_days=0, time_by_default="chained_at"):
    where = []
    params = []
    fmeta = {}

    kinds = _multi(getattr(args, "kind", None), KINDS, "kind")
    if kinds:
        marks = ", ".join(["%s"] * len(kinds))
        where.append(f"kind IN ({marks})")
        params.extend(kinds)
        fmeta["kind"] = kinds

    statuses = _multi(getattr(args, "status", None), STATUSES, "status")
    if statuses:
        marks = ", ".join(["%s"] * len(statuses))
        where.append(f"status IN ({marks})")
        params.extend(statuses)
        fmeta["status"] = statuses

    modes = _multi(getattr(args, "mode", None), MODES, "mode")
    if modes:
        marks = ", ".join(["%s"] * len(modes))
        where.append(f"mode IN ({marks})")
        params.extend(modes)
        fmeta["mode"] = modes

    keyword = _norm(getattr(args, "keyword", None))
    if keyword:
        kw = _like(keyword)
        where.append(
            "(ref_id LIKE %s OR summary LIKE %s OR data_id LIKE %s OR sha256 LIKE %s)"
        )
        params.extend([kw, kw, kw, kw])
        fmeta["keyword"] = keyword

    for field, col in (
        ("ref_id", "ref_id"),
        ("data_id", "data_id"),
        ("batch_id", "batch_id"),
        ("sha256", "sha256"),
    ):
        val = _norm(getattr(args, field, None))
        if val:
            where.append(f"{col} = %s")
            params.append(val.lower() if field == "sha256" else val)
            fmeta[field] = val

    summary = _norm(getattr(args, "summary", None))
    if summary:
        where.append("summary LIKE %s")
        params.append(_like(summary))
        fmeta["summary"] = summary

    time_by = _norm(getattr(args, "time_by", None)) or time_by_default
    if time_by not in TIME_FIELDS:
        raise ValueError(
            f"--time-by 不支持：{time_by}；可选：{', '.join(TIME_ORDER)}"
        )

    start_dt, end_dt, win = _resolve_window(args, default_days=default_days)
    if start_dt is not None:
        where.append(f"{time_by} >= %s")
        params.append(start_dt)
    if end_dt is not None:
        where.append(f"{time_by} < %s")
        params.append(end_dt)

    window = dict(win)
    window["timeField"] = time_by
    if start_dt is not None or end_dt is not None:
        window["note"] = f"时间区间作用于 {time_by}，半开区间 [start, end)"
    return where, params, fmeta, window


def _where_sql(where):
    return (" WHERE " + " AND ".join(where)) if where else ""


def _public(row):
    return {
        "id": row.get("id"),
        "kind": row.get("kind"),
        "kindLabel": KINDS.get(row.get("kind"), (row.get("kind"), ""))[0],
        "refId": row.get("ref_id"),
        "summary": row.get("summary") or "",
        "occurredAt": _fmt(row.get("occurred_at")),
        "sha256": row.get("sha256"),
        "mode": row.get("mode"),
        "status": row.get("status"),
        "statusLabel": STATUSES.get(row.get("status"), row.get("status")),
        "dataId": row.get("data_id"),
        "chainHash": row.get("chain_hash"),
        "blockNumber": row.get("block_number"),
        "chainTime": _fmt(row.get("chain_time")),
        "account": row.get("account"),
        "attempts": row.get("attempts"),
        "lastError": row.get("last_error"),
        "batchId": row.get("batch_id"),
        "verifiedAt": _fmt(row.get("verified_at")),
        "verifyResult": row.get("verify_result"),
        "chainedAt": _fmt(row.get("chained_at")),
    }


def _pagination(args, *, default_size=20):
    try:
        page = int(getattr(args, "page", 1) or 1)
        page_size = int(getattr(args, "page_size", default_size) or default_size)
    except (TypeError, ValueError):
        raise ValueError("--page / --page-size 必须是整数")
    if page < 1:
        raise ValueError("--page 必须 >= 1")
    if page_size < 1:
        raise ValueError("--page-size 必须 >= 1")
    if page_size > MAX_PAGE_SIZE:
        page_size = MAX_PAGE_SIZE
    return page, page_size


def _summary_payload(where, params, fmeta, window):
    wsql = _where_sql(where)
    total = int(jac_archive.scalar(f"SELECT COUNT(*) FROM {TABLE}{wsql}", params) or 0)

    st_rows = jac_archive.query(
        f"SELECT status, COUNT(*) AS n FROM {TABLE}{wsql} GROUP BY status", params
    )
    kind_rows = jac_archive.query(
        f"SELECT kind, COUNT(*) AS n FROM {TABLE}{wsql} GROUP BY kind", params
    )
    mode_rows = jac_archive.query(
        f"SELECT mode, COUNT(*) AS n FROM {TABLE}{wsql} GROUP BY mode", params
    )

    by_status = {k: 0 for k in STATUS_ORDER}
    for r in st_rows:
        by_status[r.get("status")] = int(r.get("n") or 0)
    by_kind = {k: 0 for k in KIND_ORDER}
    for r in kind_rows:
        by_kind[r.get("kind")] = int(r.get("n") or 0)
    by_mode = {k: 0 for k in MODE_ORDER}
    for r in mode_rows:
        by_mode[r.get("mode")] = int(r.get("n") or 0)

    chained = by_status.get("chained", 0) + by_status.get("verified", 0)
    pending = by_status.get("pending", 0)
    local_only = by_status.get("local_hash", 0)
    failed = by_status.get("failed", 0)
    mismatch = by_status.get("mismatch", 0)
    chainable = total - local_only - pending
    success_rate = round(100.0 * chained / chainable, 2) if chainable > 0 else 0.0

    latest = None
    try:
        rows = jac_archive.query(
            f"SELECT MAX(chained_at) AS latest FROM {TABLE}{wsql}", params
        )
        if rows:
            latest = _fmt(rows[0].get("latest"))
    except Exception:
        latest = None

    return {
        "total": total,
        "byStatus": by_status,
        "byStatusLabel": {k: STATUSES.get(k, k) for k in by_status},
        "byKind": by_kind,
        "byKindLabel": {k: KINDS.get(k, (k, ""))[0] for k in by_kind},
        "byMode": by_mode,
        "chainedCount": chained,
        "failedCount": failed,
        "mismatchCount": mismatch,
        "pendingCount": pending,
        "localHashOnlyCount": local_only,
        "successRate": success_rate,
        "successRateBasis": {
            "numerator": "chained + verified",
            "denominator": "total - local_hash - pending",
            "chainable": chainable,
        },
        "latestChainedAt": latest,
        "filters": fmeta,
        "window": window,
    }


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
def _cmd_summary(args):
    where, params, fmeta, window = _build_filters(args)
    data = _summary_payload(where, params, fmeta, window)
    data["metricNote"] = "成功率为台账口径（chained+verified)/(total-local_hash-pending)，不是链上校验通过率"
    return jac_cli.ok(data)


def _cmd_list(args):
    where, params, fmeta, window = _build_filters(args)
    page, page_size = _pagination(args)
    wsql = _where_sql(where)
    total = int(jac_archive.scalar(f"SELECT COUNT(*) FROM {TABLE}{wsql}", params) or 0)
    offset = (page - 1) * page_size
    cols = ", ".join(BASE_COLS)
    sql = (
        f"SELECT {cols} FROM {TABLE}{wsql} "
        f"ORDER BY chained_at DESC, id DESC LIMIT %s OFFSET %s"
    )
    rows = jac_archive.query(sql, list(params) + [page_size, offset])
    return jac_cli.ok({
        "items": [_public(r) for r in rows],
        "page": page,
        "pageSize": page_size,
        "total": total,
        "hasMore": offset + len(rows) < total,
        "filters": fmeta,
        "window": window,
    })


def _locate(args):
    rid = _norm(getattr(args, "ref_id", None))
    kind = _norm(getattr(args, "kind", None))
    id_ = getattr(args, "id", None)
    data_id = _norm(getattr(args, "data_id", None))

    modes = sum([
        1 if id_ is not None else 0,
        1 if (kind and rid) else 0,
        1 if data_id else 0,
    ])
    if modes == 0:
        raise ValueError(
            "detail 需要定位条件：--kind + --ref-id，或 --id，或 --data-id"
        )
    if id_ is not None and (kind or rid) and not (kind and rid):
        raise ValueError("--kind 与 --ref-id 必须成对使用")

    if id_ is not None:
        try:
            id_ = int(id_)
        except (TypeError, ValueError):
            raise ValueError("--id 必须是整数")
        return "id = %s", [id_], {"id": id_}

    if kind and rid:
        _multi(kind, KINDS, "kind")
        return "kind = %s AND ref_id = %s", [kind, rid], {"kind": kind, "refId": rid}

    return "data_id = %s", [data_id], {"dataId": data_id}


def _cmd_detail(args):
    cond, params, locator = _locate(args)
    cols = ", ".join(BASE_COLS) + ", payload"
    rows = jac_archive.query(
        f"SELECT {cols} FROM {TABLE} WHERE {cond} ORDER BY id DESC LIMIT 2", params
    )
    if not rows:
        return jac_cli.fail(
            "未找到匹配的存证记录",
            kind="not_found",
            hint="可先用 list --keyword 或 summary 确认 kind/ref_id 是否存在于台账",
            locator=locator,
        )
    if len(rows) > 1:
        return jac_cli.fail(
            "定位条件命中多条存证，请改用 --kind + --ref-id 或 --id",
            kind="ambiguous",
            hint="data_id 不保证唯一，请先用 list 查看候选 id",
            locator=locator,
        )

    row = rows[0]
    payload_raw = row.get("payload")
    payload_text = None if payload_raw is None else str(payload_raw)
    payload_chars = len(payload_text) if payload_text is not None else 0
    payload_bytes = len(payload_text.encode("utf-8")) if payload_text is not None else 0

    recomputed = None
    consistent = None
    if payload_text is not None:
        recomputed = hashlib.sha256(payload_text.encode("utf-8")).hexdigest()
        consistent = bool(row.get("sha256")) and recomputed.lower() == str(row["sha256"]).lower()

    data = {
        "item": _public(row),
        "payloadSize": payload_chars,
        "payloadBytes": payload_bytes,
        "recomputedSha256": recomputed,
        "hashConsistent": consistent,
        "hashConsistentNote": (
            "hashConsistent 仅表示本地 payload 重算 SHA-256 与台账 sha256 字段是否一致，"
            "不代表链上校验通过；链上校验结论请看 verifyResult/verifiedAt"
        ),
        "locator": locator,
    }

    if getattr(args, "with_payload", False):
        if payload_text is None:
            data["payload"] = None
            data["payloadTruncated"] = False
            data["payloadNote"] = "台账中 payload 为空（该类型可能不上传 payload）"
        else:
            truncated = len(payload_text) > PAYLOAD_MAX_CHARS
            data["payload"] = payload_text[:PAYLOAD_MAX_CHARS]
            data["payloadTruncated"] = truncated
            data["payloadReturnedChars"] = min(len(payload_text), PAYLOAD_MAX_CHARS)
            if truncated:
                data["payloadNote"] = (
                    f"payload 已截断至 {PAYLOAD_MAX_CHARS} 字符（原 {payload_chars} 字符）"
                )
    else:
        data["payloadOmitted"] = True
        data["payloadNote"] = "默认不返回 payload；需要请加 --with-payload（会截断）"

    return jac_cli.ok(data)


def _cmd_trend(args):
    where, params, fmeta, window = _build_filters(args, default_days=14)
    time_by = window["timeField"]
    wsql = _where_sql(where)
    sql = (
        f"SELECT DATE({time_by}) AS d, status, COUNT(*) AS n "
        f"FROM {TABLE}{wsql} GROUP BY DATE({time_by}), status ORDER BY d"
    )
    rows = jac_archive.query(sql, params)

    days = {}
    for r in rows:
        d = r.get("d")
        key = d.isoformat() if hasattr(d, "isoformat") else str(d)
        bucket = days.setdefault(key, {
            "date": key,
            "total": 0,
            "byStatus": {k: 0 for k in STATUS_ORDER},
        })
        n = int(r.get("n") or 0)
        st = r.get("status")
        bucket["total"] += n
        if st in bucket["byStatus"]:
            bucket["byStatus"][st] += n
        else:
            bucket["byStatus"][st] = bucket["byStatus"].get(st, 0) + n

    series = [days[k] for k in sorted(days.keys())]
    for item in series:
        chained = item["byStatus"].get("chained", 0) + item["byStatus"].get("verified", 0)
        failed = item["byStatus"].get("failed", 0) + item["byStatus"].get("mismatch", 0)
        item["chainedLikeCount"] = chained
        item["failedLikeCount"] = failed
        chainable = (
            item["total"]
            - item["byStatus"].get("local_hash", 0)
            - item["byStatus"].get("pending", 0)
        )
        item["successRate"] = round(100.0 * chained / chainable, 2) if chainable > 0 else 0.0

    return jac_cli.ok({
        "days": len(series),
        "series": series,
        "totals": {
            "total": sum(x["total"] for x in series),
            "byStatus": {
                k: sum(x["byStatus"].get(k, 0) for x in series) for k in STATUS_ORDER
            },
        },
        "filters": fmeta,
        "window": window,
        "note": f"按 DATE({time_by}) 分组；空日期不补零行",
    })


def _cmd_types(args):
    return jac_cli.ok({
        "kinds": [
            {
                "value": k,
                "label": KINDS[k][0],
                "description": KINDS[k][1],
                "needPayload": k in ("trace", "rca"),
            }
            for k in KIND_ORDER
        ],
        "statuses": [
            {"value": s, "label": STATUSES[s]} for s in STATUS_ORDER
        ],
        "modes": [
            {"value": m, "label": MODES[m]} for m in MODE_ORDER
        ],
        "timeFields": [
            {"value": t, "label": TIME_FIELDS[t], "default": t == "chained_at"}
            for t in TIME_ORDER
        ],
    })


def _cmd_check(args):
    if not jac_archive.available():
        return jac_cli.fail(
            "归档库不可用（jac_paint_agent 连接失败）",
            kind="store_unavailable",
            hint="确认归档库已启动并已初始化 jac_evidence 表；本命令只读、不写库",
        )
    try:
        total = int(jac_archive.count(TABLE) or 0)
        st_rows = jac_archive.query(
            f"SELECT status, COUNT(*) AS n FROM {TABLE} GROUP BY status"
        )
        kind_rows = jac_archive.query(
            f"SELECT kind, COUNT(*) AS n FROM {TABLE} GROUP BY kind"
        )
        mode_rows = jac_archive.query(
            f"SELECT mode, COUNT(*) AS n FROM {TABLE} GROUP BY mode"
        )
    except Exception as exc:
        return jac_cli.fail(
            f"只读自检失败：{exc}",
            kind="store_unavailable",
            hint="检查 jac_evidence 表结构与归档库连接；本命令不执行任何写入",
        )

    warnings = []
    unknown_status = sorted(
        str(r.get("status")) for r in st_rows if r.get("status") not in STATUSES
    )
    unknown_kind = sorted(
        str(r.get("kind")) for r in kind_rows if r.get("kind") not in KINDS
    )
    unknown_mode = sorted(
        str(r.get("mode")) for r in mode_rows if r.get("mode") not in MODES
    )
    if unknown_status:
        warnings.append(f"发现字典外 status：{', '.join(unknown_status)}")
    if unknown_kind:
        warnings.append(f"发现字典外 kind：{', '.join(unknown_kind)}")
    if unknown_mode:
        warnings.append(f"发现字典外 mode：{', '.join(unknown_mode)}")

    return jac_cli.ok({
        "archiveAvailable": True,
        "table": TABLE,
        "total": total,
        "statusCounts": {r.get("status"): int(r.get("n") or 0) for r in st_rows},
        "kindCounts": {r.get("kind"): int(r.get("n") or 0) for r in kind_rows},
        "modeCounts": {r.get("mode"): int(r.get("n") or 0) for r in mode_rows},
        "unknown": {
            "status": unknown_status,
            "kind": unknown_kind,
            "mode": unknown_mode,
        },
        "warnings": warnings,
        "readOnly": True,
        "notes": [
            "本命令只做只读探测，不调用 BaaS、不触发回链校验、不修改台账",
            "成功率口径：(chained+verified)/(total-local_hash-pending)",
            "hashConsistent 仅本地 payload 重算比对，不是链上校验结论",
        ],
    })


# ---------------------------------------------------------------------------
# 参数与入口
# ---------------------------------------------------------------------------
_HANDLERS = {
    "summary": _cmd_summary,
    "list": _cmd_list,
    "detail": _cmd_detail,
    "trend": _cmd_trend,
    "types": _cmd_types,
    "check": _cmd_check,
}


def _add_common_filters(p, *, with_time_by=True):
    p.add_argument("--kind", help="存证类型；逗号分隔多值，可选：%s" % ", ".join(KIND_ORDER))
    p.add_argument("--status", help="状态；逗号分隔多值，可选：%s" % ", ".join(STATUS_ORDER))
    p.add_argument("--mode", help="上链模式；逗号分隔：%s" % ", ".join(MODE_ORDER))
    p.add_argument("--keyword", help="模糊搜索 ref_id/summary/data_id/sha256")
    p.add_argument("--ref-id", dest="ref_id", help="业务 ID 精确匹配")
    p.add_argument("--summary", help="摘要模糊匹配")
    p.add_argument("--data-id", dest="data_id", help="BaaS dataId 精确匹配")
    p.add_argument("--sha256", help="sha256 精确匹配（大小写不敏感）")
    p.add_argument("--batch-id", dest="batch_id", help="上链批次号精确匹配")
    p.add_argument("--start", help="起始时间（含），YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS]")
    p.add_argument("--end", help="结束时间（含），YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS]")
    if with_time_by:
        p.add_argument(
            "--time-by", dest="time_by", choices=TIME_ORDER,
            help="时间过滤字段，默认 chained_at",
        )


def _add_paging(p):
    p.add_argument("--page", type=int, default=1, help="页码，默认 1")
    p.add_argument("--page-size", dest="page_size", type=int, default=20,
                   help="每页条数，默认 20，最大 %d" % MAX_PAGE_SIZE)


def build_parser():
    parser = jac_cli.build_parser(
        "江淮涂装区块链存证台账只读查询（状态/数量/类型/时间/ID/摘要）",
        with_common=False,
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("summary", parents=[jac_cli.common_parent()],
                       help="过滤范围内总量、状态/类型/模式分布、成功率")
    _add_common_filters(p)

    p = sub.add_parser("list", parents=[jac_cli.common_parent()],
                       help="台账分页列表（默认不含 payload）")
    _add_common_filters(p)
    _add_paging(p)

    p = sub.add_parser("detail", parents=[jac_cli.common_parent()],
                       help="单条详情（kind+ref_id / id / data_id 定位）")
    p.add_argument("--id", type=int, help="台账主键 id")
    p.add_argument("--kind", help="存证类型（与 --ref-id 成对使用）")
    p.add_argument("--ref-id", dest="ref_id", help="业务 ID（与 --kind 成对使用）")
    p.add_argument("--data-id", dest="data_id", help="BaaS dataId")
    p.add_argument("--with-payload", dest="with_payload", action="store_true",
                   help="返回截断后的 payload（最多 %d 字符）" % PAYLOAD_MAX_CHARS)

    p = sub.add_parser("trend", parents=[jac_cli.common_parent()],
                       help="按日存证数量与状态分布（默认近 14 天）")
    _add_common_filters(p)

    sub.add_parser("types", parents=[jac_cli.common_parent()],
                   help="类型/状态/模式/时间字段字典")

    sub.add_parser("check", parents=[jac_cli.common_parent()],
                   help="只读自检归档库、表可查询性与枚举异常值")
    return parser


def run(args):
    handler = _HANDLERS.get(args.cmd)
    if handler is None:
        return jac_cli.fail(
            f"未知子命令：{args.cmd}",
            kind="bad_input",
            hint="可选子命令：%s" % ", ".join(_HANDLERS),
        )
    try:
        return handler(args)
    except (ValueError, KeyError, PermissionError):
        raise
    except Exception as exc:
        return jac_cli.fail(
            f"归档库查询失败：{exc}",
            kind="store_unavailable",
            hint=(
                "确认归档库 jac_paint_agent 可连接且 jac_evidence 表已初始化；"
                "本技能只读，不写库、不调用 BaaS"
            ),
        )


def _main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(x in ("-h", "--help") for x in argv):
        build_parser().parse_args(argv)
        return 0
    if not argv:
        build_parser().parse_args(argv)
        return 0
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    sys.exit(_main())

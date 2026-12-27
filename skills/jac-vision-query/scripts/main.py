# -*- coding: utf-8 -*-
"""jac-vision-query :: scripts/main.py —— 涂装视觉检测历史只读查询。

数据来源（全部只读归档库 ``jac_paint_agent``）
-----------------------------------------------
``jac_vision_task``    视觉检测任务（状态、总数/完成/OK/NG/失败）
``jac_vision_image``   任务图片明细（状态、判定 OK/NG、标签、置信度、检测框）
``jac_vision_sample``  样本库（normal/abnormal、标签、批次、软删除）

不读 ``jac_vision_blob``，不返回图片二进制与内部路径，不触发检测/上传/删除/导出。
SQL 仅用 ``%s`` 占位与两栈公共函数 ``DATE()``，不使用 ``DATE_FORMAT`` / ``TO_CHAR``。

子命令
------
``summary``          任务状态计数、累计检测量/OK/NG/失败/NG 率、图片分布、Top 标签
``tasks``            任务分页列表
``task``             单任务详情 + 图片列表
``images``           跨任务图片筛选分页
``samples``          样本库分页
``sample``           单样本详情
``samples-summary``  样本库分布（类型/Top 标签/Top 批次/软删除数）
``trend``            按日任务创建量与图片 OK/NG/失败/NG 率
``types``            状态/判定/样本类型/导出格式字典 + 库内 Top 标签
``check``            只读自检与口径差异告警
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
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import jac_cli  # noqa: E402
import jac_archive  # noqa: E402

T_TASK = "jac_vision_task"
T_IMAGE = "jac_vision_image"
T_SAMPLE = "jac_vision_sample"

TASK_STATUSES = {
    "queued": "排队中",
    "running": "检测中",
    "completed": "已完成",
    "partial": "部分成功",
    "failed": "任务失败",
    "cancelled": "已取消",
}
TASK_STATUS_ORDER = ("queued", "running", "completed", "partial", "failed", "cancelled")

IMAGE_STATUSES = {
    "queued": "排队中",
    "running": "检测中",
    "success": "检测成功",
    "failed": "检测失败",
}
IMAGE_STATUS_ORDER = ("queued", "running", "success", "failed")

VERDICTS = {"OK": "合格", "NG": "不合格"}
VERDICT_ORDER = ("OK", "NG")

SAMPLE_TYPES = {"normal": "正常样本", "abnormal": "异常样本"}
SAMPLE_TYPE_ORDER = ("normal", "abnormal")

EXPORT_FORMATS = {
    "json": "任务结果 JSON",
    "csv": "图片结果 CSV",
    "xml_zip": "Pascal VOC XML 压缩包",
    "annotated_zip": "标注图压缩包",
    "originals_zip": "原图压缩包",
    "report_pdf": "检测报告 PDF",
    "bundle_zip": "结果+图片打包",
}

MAX_PAGE_SIZE = 200
MAX_TREND_DAYS = 90
MAX_BOXES = 200
MAX_JSON_CHARS = 4000

TASK_COLS = (
    "id", "task_id", "status", "total", "done", "ok_count", "ng_count",
    "failed_count", "threshold", "operator", "error", "created_at",
    "started_at", "finished_at",
)
IMAGE_BASE_COLS = (
    "id", "image_id", "task_id", "seq", "filename", "sha256", "bytes",
    "width", "height", "status", "verdict", "box_count", "max_score",
    "labels", "cost_ms", "error", "annotated_path", "annotated_error",
    "created_at", "finished_at",
)
SAMPLE_COLS = (
    "id", "sample_id", "sample_type", "label", "filename", "annotation_path",
    "box_count", "labels", "sha256", "bytes", "width", "height", "batch_id",
    "source", "remark", "is_deleted", "version", "created_by", "updated_by",
    "created_at", "updated_at", "deleted_by", "deleted_at",
)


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


def _num(value, n=4):
    if value is None:
        return None
    try:
        return round(float(value), n)
    except (TypeError, ValueError):
        return None


def _int(value, default=0):
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _parse_bound(text, *, end=False):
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
    now = now or datetime.now()
    start_raw = getattr(args, "start", None)
    end_raw = getattr(args, "end", None)
    days = _int(getattr(args, "days", 0), 0)

    end_dt = _parse_bound(end_raw, end=True) if end_raw else None

    if start_raw:
        start_dt = _parse_bound(start_raw, end=False)
        return start_dt, end_dt, {
            "start": _fmt(start_dt), "end": _fmt(end_dt), "days": None,
            "basis": "explicit",
        }

    use_days = days if days > 0 else _int(default_days, 0)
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


def _multi(value, allowed, label, *, normalize=None):
    if value is None:
        return []
    items = [p.strip() for p in str(value).split(",") if p.strip()]
    out = []
    for item in items:
        if normalize:
            item = normalize(item)
        if item not in allowed:
            raise ValueError(
                f"{label} 不支持：{item}；可选：{', '.join(allowed)}"
            )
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


def _where_sql(where):
    return (" WHERE " + " AND ".join(where)) if where else ""


def _split_labels(text):
    if text is None:
        return []
    if isinstance(text, (list, tuple)):
        return [str(x).strip() for x in text if str(x).strip()]
    return [x.strip() for x in str(text).split(",") if x.strip()]


def _top_labels(label_rows, *, top=10, field="labels"):
    counts = {}
    for row in label_rows:
        for tok in _split_labels(row.get(field)):
            counts[tok] = counts.get(tok, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"label": k, "count": v} for k, v in ordered[: max(1, top)]]


def _parse_boxes(row):
    raw = row.get("boxes_json")
    if raw is None:
        return None, False, None
    if isinstance(raw, (list, dict)):
        data = raw
    else:
        try:
            data = json.loads(raw)
        except Exception as exc:
            return str(raw)[:MAX_JSON_CHARS], False, f"boxes_json 解析失败：{exc}"
    if isinstance(data, list):
        if len(data) > MAX_BOXES:
            return data[:MAX_BOXES], True, None
        return data, False, None
    return data, False, None


# ---------------------------------------------------------------------------
# 过滤条件
# ---------------------------------------------------------------------------
def _task_where(args, *, alias="", default_days=0):
    col = f"{alias}." if alias else ""
    where = []
    params = []
    fmeta = {}

    statuses = _multi(getattr(args, "status", None), TASK_STATUSES, "status")
    if statuses:
        marks = ", ".join(["%s"] * len(statuses))
        where.append(f"{col}status IN ({marks})")
        params.extend(statuses)
        fmeta["status"] = statuses

    keyword = _norm(getattr(args, "keyword", None))
    if keyword:
        kw = _like(keyword)
        where.append(f"({col}task_id LIKE %s OR {col}operator LIKE %s)")
        params.extend([kw, kw])
        fmeta["keyword"] = keyword

    task_id = _norm(getattr(args, "task_id", None))
    if task_id:
        where.append(f"{col}task_id = %s")
        params.append(task_id)
        fmeta["taskId"] = task_id

    operator = _norm(getattr(args, "operator", None))
    if operator:
        where.append(f"{col}operator = %s")
        params.append(operator)
        fmeta["operator"] = operator

    start_dt, end_dt, win = _resolve_window(args, default_days=default_days)
    if start_dt is not None:
        where.append(f"{col}created_at >= %s")
        params.append(start_dt)
    if end_dt is not None:
        where.append(f"{col}created_at < %s")
        params.append(end_dt)

    window = dict(win)
    window["timeField"] = f"{col}created_at"
    if start_dt is not None or end_dt is not None:
        window["note"] = "时间区间作用于任务 created_at，半开区间 [start, end)"
    return where, params, fmeta, window


def _sample_where(args, *, deleted_mode=None, default_days=0):
    where = []
    params = []
    fmeta = {}

    types = _multi(
        getattr(args, "sample_type", None), SAMPLE_TYPES, "sample_type",
        normalize=lambda s: s.lower(),
    )
    if types:
        marks = ", ".join(["%s"] * len(types))
        where.append(f"sample_type IN ({marks})")
        params.extend(types)
        fmeta["sampleType"] = types

    label = _norm(getattr(args, "label", None))
    if label:
        where.append("label LIKE %s")
        params.append(_like(label))
        fmeta["label"] = label

    keyword = _norm(getattr(args, "keyword", None))
    if keyword:
        kw = _like(keyword)
        where.append(
            "(filename LIKE %s OR label LIKE %s OR sample_id LIKE %s OR remark LIKE %s)"
        )
        params.extend([kw, kw, kw, kw])
        fmeta["keyword"] = keyword

    batch_id = _norm(getattr(args, "batch_id", None))
    if batch_id:
        where.append("batch_id = %s")
        params.append(batch_id)
        fmeta["batchId"] = batch_id

    sample_id = _norm(getattr(args, "sample_id", None))
    if sample_id:
        where.append("sample_id = %s")
        params.append(sample_id)
        fmeta["sampleId"] = sample_id

    sha256 = _norm(getattr(args, "sha256", None))
    if sha256:
        where.append("sha256 = %s")
        params.append(sha256.lower())
        fmeta["sha256"] = sha256

    mode = deleted_mode
    if mode is None:
        if getattr(args, "deleted_only", False):
            mode = "only"
        elif getattr(args, "include_deleted", False):
            mode = "include"
        else:
            mode = "exclude"
    if mode == "only":
        where.append("is_deleted = 1")
    elif mode == "exclude":
        where.append("is_deleted = 0")
    fmeta["deletedMode"] = mode

    start_dt, end_dt, win = _resolve_window(args, default_days=default_days)
    if start_dt is not None:
        where.append("created_at >= %s")
        params.append(start_dt)
    if end_dt is not None:
        where.append("created_at < %s")
        params.append(end_dt)

    window = dict(win)
    window["timeField"] = "created_at"
    if start_dt is not None or end_dt is not None:
        window["note"] = "时间区间作用于样本 created_at，半开区间 [start, end)"
    return where, params, fmeta, window


# ---------------------------------------------------------------------------
# DTO
# ---------------------------------------------------------------------------
def _task_dto(row):
    total = _int(row.get("total"))
    done = _int(row.get("done"))
    progress = round(100.0 * done / total, 1) if total > 0 else 0.0
    return {
        "taskId": row.get("task_id"),
        "status": row.get("status"),
        "statusLabel": TASK_STATUSES.get(row.get("status"), row.get("status")),
        "total": total,
        "done": done,
        "okCount": _int(row.get("ok_count")),
        "ngCount": _int(row.get("ng_count")),
        "failedCount": _int(row.get("failed_count")),
        "progress": progress,
        "threshold": _num(row.get("threshold")),
        "operator": row.get("operator"),
        "error": row.get("error"),
        "createdAt": _fmt(row.get("created_at")),
        "startedAt": _fmt(row.get("started_at")),
        "finishedAt": _fmt(row.get("finished_at")),
    }


def _image_dto(row, *, with_boxes=False):
    dto = {
        "imageId": row.get("image_id"),
        "taskId": row.get("task_id"),
        "seq": row.get("seq"),
        "filename": row.get("filename"),
        "width": row.get("width"),
        "height": row.get("height"),
        "bytes": _int(row.get("bytes"), None),
        "sha256": row.get("sha256"),
        "status": row.get("status"),
        "statusLabel": IMAGE_STATUSES.get(row.get("status"), row.get("status")),
        "verdict": row.get("verdict"),
        "verdictLabel": VERDICTS.get(row.get("verdict")),
        "boxCount": _int(row.get("box_count")),
        "maxScore": _num(row.get("max_score")),
        "labels": row.get("labels"),
        "labelList": _split_labels(row.get("labels")),
        "costMs": row.get("cost_ms"),
        "error": row.get("error"),
        "hasAnnotated": bool(row.get("annotated_path")),
        "annotatedError": row.get("annotated_error"),
        "createdAt": _fmt(row.get("created_at")),
        "finishedAt": _fmt(row.get("finished_at")),
    }
    if with_boxes:
        boxes, truncated, err = _parse_boxes(row)
        dto["boxes"] = boxes
        dto["boxesTruncated"] = truncated
        if err:
            dto["boxesParseError"] = err
        if truncated:
            dto["boxesNote"] = f"检测框已截断至 {MAX_BOXES} 个（boxCount={row.get('box_count')}）"
    return dto


def _sample_dto(row):
    has_annotation = bool(row.get("annotation_path")) or bool(row.get("annotation_json"))
    dto = {
        "sampleId": row.get("sample_id"),
        "sampleType": row.get("sample_type"),
        "sampleTypeLabel": SAMPLE_TYPES.get(row.get("sample_type"), row.get("sample_type")),
        "label": row.get("label"),
        "filename": row.get("filename"),
        "width": row.get("width"),
        "height": row.get("height"),
        "bytes": _int(row.get("bytes"), None),
        "sha256": row.get("sha256"),
        "boxCount": _int(row.get("box_count")),
        "labels": row.get("labels"),
        "labelList": _split_labels(row.get("labels")),
        "hasAnnotation": has_annotation,
        "batchId": row.get("batch_id"),
        "source": row.get("source"),
        "remark": row.get("remark"),
        "isDeleted": bool(_int(row.get("is_deleted"))),
        "version": _int(row.get("version")),
        "createdBy": row.get("created_by"),
        "updatedBy": row.get("updated_by"),
        "createdAt": _fmt(row.get("created_at")),
        "updatedAt": _fmt(row.get("updated_at")),
        "deletedBy": row.get("deleted_by"),
        "deletedAt": _fmt(row.get("deleted_at")),
    }
    return dto


# ---------------------------------------------------------------------------
# 子命令：summary / tasks / task
# ---------------------------------------------------------------------------
def _cmd_summary(args):
    top = _int(getattr(args, "top", 10), 10)
    if top < 1:
        top = 1
    if top > 50:
        top = 50

    where, params, fmeta, window = _task_where(args)
    wsql = _where_sql(where)

    trows = jac_archive.query(
        f"SELECT status, COUNT(*) AS n, "
        f"SUM(COALESCE(total,0)) AS total, SUM(COALESCE(done,0)) AS done, "
        f"SUM(COALESCE(ok_count,0)) AS ok_count, "
        f"SUM(COALESCE(ng_count,0)) AS ng_count, "
        f"SUM(COALESCE(failed_count,0)) AS failed_count "
        f"FROM {T_TASK}{wsql} GROUP BY status",
        params,
    )
    by_status = {k: 0 for k in TASK_STATUS_ORDER}
    total_tasks = 0
    sum_total = sum_done = sum_ok = sum_ng = sum_failed = 0
    for r in trows:
        n = _int(r.get("n"))
        st = r.get("status")
        by_status[st] = by_status.get(st, 0) + n
        total_tasks += n
        sum_total += _int(r.get("total"))
        sum_done += _int(r.get("done"))
        sum_ok += _int(r.get("ok_count"))
        sum_ng += _int(r.get("ng_count"))
        sum_failed += _int(r.get("failed_count"))

    # 图片分布：与任务过滤条件对齐（JOIN 任务表过滤）
    iwhere, iparams, _, _ = _task_where(args, alias="t")
    iwsql = _where_sql(iwhere)
    join_sql = (
        f"FROM {T_IMAGE} i JOIN {T_TASK} t ON t.task_id = i.task_id{iwsql}"
    )
    irows = jac_archive.query(
        "SELECT i.status AS status, i.verdict AS verdict, COUNT(*) AS n, "
        "SUM(COALESCE(i.box_count,0)) AS boxes, AVG(i.max_score) AS avg_score "
        + join_sql
        + " GROUP BY i.status, i.verdict",
        iparams,
    )
    by_image_status = {k: 0 for k in IMAGE_STATUS_ORDER}
    img_total = img_ok = img_ng = img_failed = img_boxes = 0
    for r in irows:
        n = _int(r.get("n"))
        st = r.get("status")
        verdict = r.get("verdict")
        by_image_status[st] = by_image_status.get(st, 0) + n
        img_total += n
        img_boxes += _int(r.get("boxes"))
        if verdict == "OK":
            img_ok += n
        elif verdict == "NG":
            img_ng += n
        if st == "failed":
            img_failed += n
    ng_base = img_ok + img_ng
    ng_rate = round(100.0 * img_ng / ng_base, 2) if ng_base > 0 else 0.0

    label_rows = jac_archive.query(
        f"SELECT i.labels AS labels {join_sql} AND i.labels IS NOT NULL AND i.labels <> '' LIMIT 20000",
        iparams,
    )
    top_labels = _top_labels(label_rows, top=top)

    # 直接用任务聚合字段算一份总 NG 率（与图片级口径并列展示）
    task_ng_base = sum_ok + sum_ng
    task_ng_rate = round(100.0 * sum_ng / task_ng_base, 2) if task_ng_base > 0 else 0.0

    return jac_cli.ok({
        "totalTasks": total_tasks,
        "tasksByStatus": {k: by_status.get(k, 0) for k in TASK_STATUS_ORDER},
        "tasksByStatusLabel": {k: TASK_STATUSES[k] for k in TASK_STATUS_ORDER},
        "taskTotals": {
            "total": sum_total,
            "done": sum_done,
            "okCount": sum_ok,
            "ngCount": sum_ng,
            "failedCount": sum_failed,
            "ngRate": task_ng_rate,
            "ngRateBasis": "ngCount / (okCount + ngCount)，分母不含 failedCount",
        },
        "imageTotals": {
            "total": img_total,
            "okCount": img_ok,
            "ngCount": img_ng,
            "failedCount": img_failed,
            "successCount": by_image_status.get("success", 0),
            "boxCount": img_boxes,
            "ngRate": ng_rate,
            "ngRateBasis": "图片 verdict=NG / (verdict=OK + verdict=NG)，分母不含失败图片",
        },
        "imagesByStatus": {k: by_image_status.get(k, 0) for k in IMAGE_STATUS_ORDER},
        "topLabels": top_labels,
        "filters": fmeta,
        "window": window,
        "metricNote": "任务聚合字段（ok_count/ng_count）与图片明细按状态计数可能因进行中任务存在短暂差异，权威明细请用 task/images",
    })


def _cmd_tasks(args):
    where, params, fmeta, window = _task_where(args)
    page, page_size = _pagination(args)
    wsql = _where_sql(where)
    total = _int(jac_archive.scalar(f"SELECT COUNT(*) FROM {T_TASK}{wsql}", params))
    offset = (page - 1) * page_size
    cols = ", ".join(TASK_COLS)
    rows = jac_archive.query(
        f"SELECT {cols} FROM {T_TASK}{wsql} "
        f"ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        list(params) + [page_size, offset],
    )
    return jac_cli.ok({
        "items": [_task_dto(r) for r in rows],
        "page": page,
        "pageSize": page_size,
        "total": total,
        "hasMore": offset + len(rows) < total,
        "filters": fmeta,
        "window": window,
    })


def _cmd_task(args):
    task_id = _norm(getattr(args, "task_id", None))
    if not task_id:
        raise ValueError("task 需要 --task-id")
    rows = jac_archive.query(
        f"SELECT {', '.join(TASK_COLS)} FROM {T_TASK} WHERE task_id = %s LIMIT 1",
        [task_id],
    )
    if not rows:
        return jac_cli.fail(
            "未找到视觉任务",
            kind="not_found",
            hint="可用 tasks --keyword 或 summary 确认 task_id",
            taskId=task_id,
        )
    task = rows[0]

    verdicts = _multi(getattr(args, "verdict", None), VERDICTS, "verdict",
                      normalize=lambda s: s.upper())
    image_statuses = _multi(
        getattr(args, "image_status", None), IMAGE_STATUSES, "image-status",
        normalize=lambda s: s.lower(),
    )

    try:
        image_limit = int(getattr(args, "image_limit", 100) or 100)
    except (TypeError, ValueError):
        raise ValueError("--image-limit 必须是整数")
    if image_limit < 1:
        raise ValueError("--image-limit 必须 >= 1")
    if image_limit > 500:
        image_limit = 500

    img_total_db = _int(jac_archive.scalar(
        f"SELECT COUNT(*) FROM {T_IMAGE} WHERE task_id = %s", [task_id]
    ))
    cols = ", ".join(IMAGE_BASE_COLS)
    if getattr(args, "with_boxes", False):
        cols += ", boxes_json"
    img_rows = jac_archive.query(
        f"SELECT {cols} FROM {T_IMAGE} WHERE task_id = %s "
        f"ORDER BY seq ASC, id ASC LIMIT 5000",
        [task_id],
    )

    # 基于已取回图片计算任务内图片汇总（上限 5000，超出时告警）
    by_img_status = {k: 0 for k in IMAGE_STATUS_ORDER}
    img_ok = img_ng = img_failed = img_boxes = 0
    for r in img_rows:
        st = r.get("status")
        if st in by_img_status:
            by_img_status[st] += 1
        else:
            by_img_status[st] = by_img_status.get(st, 0) + 1
        if r.get("verdict") == "OK":
            img_ok += 1
        elif r.get("verdict") == "NG":
            img_ng += 1
        if st == "failed":
            img_failed += 1
        img_boxes += _int(r.get("box_count"))

    filtered = img_rows
    if verdicts:
        filtered = [r for r in filtered if r.get("verdict") in verdicts]
    if image_statuses:
        filtered = [r for r in filtered if r.get("status") in image_statuses]

    shown = filtered[:image_limit]
    with_boxes = bool(getattr(args, "with_boxes", False))
    base = img_ok + img_ng
    warnings = []
    if img_total_db > len(img_rows):
        warnings.append(
            f"任务图片总数 {img_total_db} 超过单次读取上限 5000，图片汇总仅基于前 5000 条；"
            "请用 images --task-id 分页查询完整明细"
        )

    return jac_cli.ok({
        "task": _task_dto(task),
        "imageSummary": {
            "totalInDb": img_total_db,
            "totalScanned": len(img_rows),
            "byStatus": {k: by_img_status.get(k, 0) for k in IMAGE_STATUS_ORDER},
            "okCount": img_ok,
            "ngCount": img_ng,
            "failedCount": img_failed,
            "boxCount": img_boxes,
            "ngRate": round(100.0 * img_ng / base, 2) if base > 0 else 0.0,
            "ngRateBasis": "verdict=NG / (verdict=OK + verdict=NG)，分母不含失败图片",
        },
        "images": [_image_dto(r, with_boxes=with_boxes) for r in shown],
        "imagesMatched": len(filtered),
        "imagesReturned": len(shown),
        "imagesTruncated": len(filtered) > len(shown),
        "imageFilters": {
            "verdict": verdicts,
            "imageStatus": image_statuses,
            "imageLimit": image_limit,
        },
        "warnings": warnings,
    })


# ---------------------------------------------------------------------------
# 子命令：images
# ---------------------------------------------------------------------------
def _image_where(args):
    where = []
    params = []
    fmeta = {}

    task_id = _norm(getattr(args, "task_id", None))
    if task_id:
        where.append("task_id = %s")
        params.append(task_id)
        fmeta["taskId"] = task_id

    image_id = _norm(getattr(args, "image_id", None))
    if image_id:
        where.append("image_id = %s")
        params.append(image_id)
        fmeta["imageId"] = image_id

    keyword = _norm(getattr(args, "keyword", None))
    if keyword:
        where.append("filename LIKE %s")
        params.append(_like(keyword))
        fmeta["keyword"] = keyword

    statuses = _multi(
        getattr(args, "status", None), IMAGE_STATUSES, "status",
        normalize=lambda s: s.lower(),
    )
    if statuses:
        marks = ", ".join(["%s"] * len(statuses))
        where.append(f"status IN ({marks})")
        params.extend(statuses)
        fmeta["status"] = statuses

    verdicts = _multi(getattr(args, "verdict", None), VERDICTS, "verdict",
                      normalize=lambda s: s.upper())
    if verdicts:
        marks = ", ".join(["%s"] * len(verdicts))
        where.append(f"verdict IN ({marks})")
        params.extend(verdicts)
        fmeta["verdict"] = verdicts

    label = _norm(getattr(args, "label", None))
    if label:
        where.append("labels LIKE %s")
        params.append(_like(label))
        fmeta["label"] = label

    min_score = getattr(args, "min_score", None)
    if min_score is not None:
        where.append("max_score >= %s")
        params.append(float(min_score))
        fmeta["minScore"] = float(min_score)

    max_score = getattr(args, "max_score", None)
    if max_score is not None:
        where.append("max_score <= %s")
        params.append(float(max_score))
        fmeta["maxScore"] = float(max_score)

    start_dt, end_dt, win = _resolve_window(args, default_days=0)
    if start_dt is not None:
        where.append("created_at >= %s")
        params.append(start_dt)
    if end_dt is not None:
        where.append("created_at < %s")
        params.append(end_dt)

    window = dict(win)
    window["timeField"] = "created_at"
    if start_dt is not None or end_dt is not None:
        window["note"] = "时间区间作用于图片 created_at，半开区间 [start, end)"
    return where, params, fmeta, window


def _cmd_images(args):
    where, params, fmeta, window = _image_where(args)
    page, page_size = _pagination(args)
    wsql = _where_sql(where)
    total = _int(jac_archive.scalar(f"SELECT COUNT(*) FROM {T_IMAGE}{wsql}", params))
    offset = (page - 1) * page_size
    with_boxes = bool(getattr(args, "with_boxes", False))
    cols = ", ".join(IMAGE_BASE_COLS)
    if with_boxes:
        cols += ", boxes_json"
    rows = jac_archive.query(
        f"SELECT {cols} FROM {T_IMAGE}{wsql} "
        f"ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        list(params) + [page_size, offset],
    )
    return jac_cli.ok({
        "items": [_image_dto(r, with_boxes=with_boxes) for r in rows],
        "page": page,
        "pageSize": page_size,
        "total": total,
        "hasMore": offset + len(rows) < total,
        "filters": fmeta,
        "window": window,
    })


# ---------------------------------------------------------------------------
# 子命令：samples / sample / samples-summary
# ---------------------------------------------------------------------------
def _cmd_samples(args):
    where, params, fmeta, window = _sample_where(args)
    page, page_size = _pagination(args)
    wsql = _where_sql(where)
    total = _int(jac_archive.scalar(f"SELECT COUNT(*) FROM {T_SAMPLE}{wsql}", params))
    offset = (page - 1) * page_size
    cols = ", ".join(SAMPLE_COLS)
    rows = jac_archive.query(
        f"SELECT {cols} FROM {T_SAMPLE}{wsql} "
        f"ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s",
        list(params) + [page_size, offset],
    )
    return jac_cli.ok({
        "items": [_sample_dto(r) for r in rows],
        "page": page,
        "pageSize": page_size,
        "total": total,
        "hasMore": offset + len(rows) < total,
        "filters": fmeta,
        "window": window,
        "softDeleteNote": "默认排除 is_deleted=1 的软删除样本；可用 --include-deleted 或 --deleted-only 调整",
    })


def _cmd_sample(args):
    sample_id = _norm(getattr(args, "sample_id", None))
    if not sample_id:
        raise ValueError("sample 需要 --sample-id")
    cols = ", ".join(SAMPLE_COLS) + ", annotation_json"
    rows = jac_archive.query(
        f"SELECT {cols} FROM {T_SAMPLE} WHERE sample_id = %s LIMIT 1",
        [sample_id],
    )
    if not rows:
        return jac_cli.fail(
            "未找到样本",
            kind="not_found",
            hint="可用 samples --keyword/--label 或 samples-summary 确认 sample_id",
            sampleId=sample_id,
        )
    row = rows[0]
    dto = _sample_dto(row)
    data = {
        "sample": dto,
        "annotationSummary": {
            "hasAnnotation": dto["hasAnnotation"],
            "boxCount": dto["boxCount"],
            "labelCount": len(dto["labelList"]),
            "version": dto["version"],
            "isDeleted": dto["isDeleted"],
        },
        "warnings": [],
    }
    if dto["isDeleted"]:
        data["warnings"].append("该样本已被软删除（is_deleted=1）")

    if getattr(args, "with_annotation", False):
        raw = row.get("annotation_json")
        if raw is None:
            data["annotationJson"] = None
            data["annotationTruncated"] = False
            data["annotationNote"] = "该样本 annotation_json 为空"
        else:
            if isinstance(raw, (dict, list)):
                raw_text = json.dumps(raw, ensure_ascii=False)
            else:
                raw_text = str(raw)
            truncated = len(raw_text) > MAX_JSON_CHARS
            data["annotationJson"] = raw_text[:MAX_JSON_CHARS]
            data["annotationTruncated"] = truncated
            data["annotationChars"] = len(raw_text)
            if truncated:
                data["annotationNote"] = (
                    f"标注 JSON 已截断至 {MAX_JSON_CHARS} 字符（原 {len(raw_text)} 字符）"
                )
    else:
        data["annotationOmitted"] = True
        data["annotationNote"] = "默认不返回 annotation_json；需要请加 --with-annotation（会截断）"
    return jac_cli.ok(data)


def _cmd_samples_summary(args):
    top = _int(getattr(args, "top", 10), 10)
    if top < 1:
        top = 1
    if top > 50:
        top = 50

    where, params, fmeta, window = _sample_where(args)
    wsql = _where_sql(where)

    total = _int(jac_archive.scalar(f"SELECT COUNT(*) FROM {T_SAMPLE}{wsql}", params))
    type_rows = jac_archive.query(
        f"SELECT sample_type, COUNT(*) AS n FROM {T_SAMPLE}{wsql} GROUP BY sample_type",
        params,
    )
    by_type = {k: 0 for k in SAMPLE_TYPE_ORDER}
    for r in type_rows:
        by_type[r.get("sample_type")] = by_type.get(r.get("sample_type"), 0) + _int(r.get("n"))

    label_rows = jac_archive.query(
        f"SELECT label, COUNT(*) AS n FROM {T_SAMPLE}{wsql} "
        f"{'AND' if where else 'WHERE'} label IS NOT NULL AND label <> '' "
        f"GROUP BY label ORDER BY n DESC LIMIT %s",
        list(params) + [top],
    )
    batch_rows = jac_archive.query(
        f"SELECT batch_id, COUNT(*) AS n FROM {T_SAMPLE}{wsql} "
        f"{'AND' if where else 'WHERE'} batch_id IS NOT NULL AND batch_id <> '' "
        f"GROUP BY batch_id ORDER BY n DESC LIMIT %s",
        list(params) + [top],
    )

    dwhere, dparams, _, _ = _sample_where(args, deleted_mode="only")
    deleted_count = _int(jac_archive.scalar(
        f"SELECT COUNT(*) FROM {T_SAMPLE}{_where_sql(dwhere)}", dparams
    ))

    return jac_cli.ok({
        "total": total,
        "byType": {k: by_type.get(k, 0) for k in SAMPLE_TYPE_ORDER},
        "byTypeLabel": {k: SAMPLE_TYPES[k] for k in SAMPLE_TYPE_ORDER},
        "topLabels": [
            {"label": r.get("label"), "count": _int(r.get("n"))} for r in label_rows
        ],
        "topBatches": [
            {"batchId": r.get("batch_id"), "count": _int(r.get("n"))} for r in batch_rows
        ],
        "deletedCountMatchingOtherFilters": deleted_count,
        "filters": fmeta,
        "window": window,
        "softDeleteNote": "total/byType/top* 遵循 --include-deleted/--deleted-only；deletedCountMatchingOtherFilters 始终统计已删除样本",
    })


# ---------------------------------------------------------------------------
# 子命令：trend / types / check
# ---------------------------------------------------------------------------
def _cmd_trend(args):
    where, params, fmeta, window = _task_where(args, default_days=14)
    wsql = _where_sql(where)
    trows = jac_archive.query(
        f"SELECT DATE(created_at) AS d, COUNT(*) AS n "
        f"FROM {T_TASK}{wsql} GROUP BY DATE(created_at) ORDER BY d",
        params,
    )

    iwhere, iparams, _, _ = _task_where(args, alias="t", default_days=14)
    iwsql = _where_sql(iwhere)
    irows = jac_archive.query(
        f"SELECT DATE(t.created_at) AS d, i.status AS status, i.verdict AS verdict, "
        f"COUNT(*) AS n FROM {T_IMAGE} i JOIN {T_TASK} t ON t.task_id = i.task_id"
        f"{iwsql} GROUP BY DATE(t.created_at), i.status, i.verdict ORDER BY d",
        iparams,
    )

    days = {}

    def _bucket(raw):
        key = raw.isoformat() if hasattr(raw, "isoformat") else str(raw)
        return days.setdefault(key, {
            "date": key,
            "tasks": 0,
            "images": 0,
            "ok": 0,
            "ng": 0,
            "failed": 0,
            "ngRate": 0.0,
        })

    for r in trows:
        _bucket(r.get("d"))["tasks"] += _int(r.get("n"))
    for r in irows:
        b = _bucket(r.get("d"))
        n = _int(r.get("n"))
        b["images"] += n
        if r.get("status") == "failed":
            b["failed"] += n
        if r.get("verdict") == "OK":
            b["ok"] += n
        elif r.get("verdict") == "NG":
            b["ng"] += n

    series = [days[k] for k in sorted(days.keys())]
    for item in series:
        base = item["ok"] + item["ng"]
        item["ngRate"] = round(100.0 * item["ng"] / base, 2) if base > 0 else 0.0

    total_ok = sum(x["ok"] for x in series)
    total_ng = sum(x["ng"] for x in series)
    base = total_ok + total_ng
    return jac_cli.ok({
        "days": len(series),
        "series": series,
        "totals": {
            "tasks": sum(x["tasks"] for x in series),
            "images": sum(x["images"] for x in series),
            "ok": total_ok,
            "ng": total_ng,
            "failed": sum(x["failed"] for x in series),
            "ngRate": round(100.0 * total_ng / base, 2) if base > 0 else 0.0,
            "ngRateBasis": "NG / (OK + NG)，分母不含失败图片",
        },
        "filters": fmeta,
        "window": window,
        "note": "按任务 created_at 的 DATE() 分组；空日期不补零行；图片统计归属其任务的创建日期",
    })


def _cmd_types(args):
    top = _int(getattr(args, "top", 10), 10)
    if top < 1:
        top = 1
    if top > 50:
        top = 50

    data = {
        "taskStatuses": [
            {"value": k, "label": TASK_STATUSES[k]} for k in TASK_STATUS_ORDER
        ],
        "imageStatuses": [
            {"value": k, "label": IMAGE_STATUSES[k]} for k in IMAGE_STATUS_ORDER
        ],
        "verdicts": [
            {"value": k, "label": VERDICTS[k]} for k in VERDICT_ORDER
        ],
        "sampleTypes": [
            {"value": k, "label": SAMPLE_TYPES[k]} for k in SAMPLE_TYPE_ORDER
        ],
        "exportFormats": [
            {"value": k, "label": v, "note": "本技能只返回格式字典，不执行导出"}
            for k, v in EXPORT_FORMATS.items()
        ],
        "actualTopLabels": {
            "taskImages": [],
            "samples": [],
        },
        "warnings": [],
    }

    try:
        img_rows = jac_archive.query(
            f"SELECT labels FROM {T_IMAGE} WHERE labels IS NOT NULL AND labels <> '' LIMIT 20000"
        )
        data["actualTopLabels"]["taskImages"] = _top_labels(img_rows, top=top)
    except Exception as exc:
        data["warnings"].append(f"读取图片标签分布失败：{exc}")

    try:
        smp_rows = jac_archive.query(
            f"SELECT labels FROM {T_SAMPLE} WHERE is_deleted = 0 "
            f"AND labels IS NOT NULL AND labels <> '' LIMIT 20000"
        )
        data["actualTopLabels"]["samples"] = _top_labels(smp_rows, top=top)
    except Exception as exc:
        data["warnings"].append(f"读取样本标签分布失败：{exc}")

    return jac_cli.ok(data)


def _cmd_check(args):
    if not jac_archive.available():
        return jac_cli.fail(
            "归档库不可用（jac_paint_agent 连接失败）",
            kind="store_unavailable",
            hint="确认归档库已启动并已初始化视觉三表；本命令只读、不写库",
        )
    warnings = []
    try:
        counts = {
            T_TASK: _int(jac_archive.count(T_TASK)),
            T_IMAGE: _int(jac_archive.count(T_IMAGE)),
            T_SAMPLE: _int(jac_archive.count(T_SAMPLE)),
        }
        task_status_rows = jac_archive.query(
            f"SELECT status, COUNT(*) AS n FROM {T_TASK} GROUP BY status"
        )
        image_status_rows = jac_archive.query(
            f"SELECT status, COUNT(*) AS n FROM {T_IMAGE} GROUP BY status"
        )
        verdict_rows = jac_archive.query(
            f"SELECT verdict, COUNT(*) AS n FROM {T_IMAGE} "
            f"WHERE verdict IS NOT NULL GROUP BY verdict"
        )
        sample_type_rows = jac_archive.query(
            f"SELECT sample_type, COUNT(*) AS n FROM {T_SAMPLE} GROUP BY sample_type"
        )
        deleted_rows = jac_archive.query(
            f"SELECT is_deleted, COUNT(*) AS n FROM {T_SAMPLE} GROUP BY is_deleted"
        )
        diff_rows = jac_archive.query(
            f"SELECT t.task_id, t.status, t.ok_count, t.ng_count, t.failed_count, "
            f"COUNT(i.id) AS image_rows, "
            f"SUM(CASE WHEN i.status='success' AND i.verdict='OK' THEN 1 ELSE 0 END) AS img_ok, "
            f"SUM(CASE WHEN i.status='success' AND i.verdict='NG' THEN 1 ELSE 0 END) AS img_ng, "
            f"SUM(CASE WHEN i.status='failed' THEN 1 ELSE 0 END) AS img_failed "
            f"FROM {T_TASK} t LEFT JOIN {T_IMAGE} i ON i.task_id = t.task_id "
            f"GROUP BY t.task_id, t.status, t.ok_count, t.ng_count, t.failed_count "
            f"LIMIT 2000"
        )
    except Exception as exc:
        return jac_cli.fail(
            f"只读自检失败：{exc}",
            kind="store_unavailable",
            hint="检查 jac_vision_task / jac_vision_image / jac_vision_sample 表结构与归档库连接",
        )

    unknown_task_status = sorted(
        str(r.get("status")) for r in task_status_rows
        if r.get("status") not in TASK_STATUSES
    )
    unknown_image_status = sorted(
        str(r.get("status")) for r in image_status_rows
        if r.get("status") not in IMAGE_STATUSES
    )
    unknown_verdict = sorted(
        str(r.get("verdict")) for r in verdict_rows if r.get("verdict") not in VERDICTS
    )
    unknown_sample_type = sorted(
        str(r.get("sample_type")) for r in sample_type_rows
        if r.get("sample_type") not in SAMPLE_TYPES
    )
    unknown_deleted = sorted(
        _int(r.get("is_deleted")) for r in deleted_rows
        if _int(r.get("is_deleted")) not in (0, 1)
    )
    if unknown_task_status:
        warnings.append(f"发现字典外任务状态：{', '.join(unknown_task_status)}")
    if unknown_image_status:
        warnings.append(f"发现字典外图片状态：{', '.join(unknown_image_status)}")
    if unknown_verdict:
        warnings.append(f"发现字典外判定值：{', '.join(unknown_verdict)}")
    if unknown_sample_type:
        warnings.append(f"发现字典外样本类型：{', '.join(unknown_sample_type)}")
    if unknown_deleted:
        warnings.append(f"发现非 0/1 的软删除标记：{unknown_deleted}")

    discrepancies = []
    for r in diff_rows:
        st = r.get("status")
        if st not in ("completed", "partial", "failed"):
            continue
        t_ok = _int(r.get("ok_count"))
        t_ng = _int(r.get("ng_count"))
        t_fail = _int(r.get("failed_count"))
        i_ok = _int(r.get("img_ok"))
        i_ng = _int(r.get("img_ng"))
        i_fail = _int(r.get("img_failed"))
        if (t_ok, t_ng, t_fail) != (i_ok, i_ng, i_fail):
            discrepancies.append({
                "taskId": r.get("task_id"),
                "status": st,
                "taskCounts": {"ok": t_ok, "ng": t_ng, "failed": t_fail},
                "imageCounts": {"ok": i_ok, "ng": i_ng, "failed": i_fail},
            })
    if discrepancies:
        warnings.append(
            f"{len(discrepancies)} 个已结束任务的汇总计数与图片明细不一致（最多展示 20 条）"
        )

    return jac_cli.ok({
        "archiveAvailable": True,
        "tables": counts,
        "taskStatusCounts": {
            r.get("status"): _int(r.get("n")) for r in task_status_rows
        },
        "imageStatusCounts": {
            r.get("status"): _int(r.get("n")) for r in image_status_rows
        },
        "imageVerdictCounts": {
            r.get("verdict"): _int(r.get("n")) for r in verdict_rows
        },
        "sampleTypeCounts": {
            r.get("sample_type"): _int(r.get("n")) for r in sample_type_rows
        },
        "sampleDeletedCounts": {
            str(_int(r.get("is_deleted"))): _int(r.get("n")) for r in deleted_rows
        },
        "unknown": {
            "taskStatus": unknown_task_status,
            "imageStatus": unknown_image_status,
            "verdict": unknown_verdict,
            "sampleType": unknown_sample_type,
            "isDeleted": unknown_deleted,
        },
        "taskImageDiscrepancies": discrepancies[:20],
        "warnings": warnings,
        "readOnly": True,
        "notes": [
            "本命令只做只读探测，不触发检测、不上传/删除样本、不导出文件",
            "NG 率口径：NG/(OK+NG)，分母不含失败图片",
            "样本默认排除 is_deleted=1；软删除数量在 sampleDeletedCounts 单独给出",
            "未读取 jac_vision_blob，也未返回任何图片二进制或内部路径",
        ],
    })


# ---------------------------------------------------------------------------
# 参数与入口
# ---------------------------------------------------------------------------
_HANDLERS = {
    "summary": _cmd_summary,
    "tasks": _cmd_tasks,
    "task": _cmd_task,
    "images": _cmd_images,
    "samples": _cmd_samples,
    "sample": _cmd_sample,
    "samples-summary": _cmd_samples_summary,
    "trend": _cmd_trend,
    "types": _cmd_types,
    "check": _cmd_check,
}


def _add_window(p):
    p.add_argument("--start", help="起始时间（含），YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS]")
    p.add_argument("--end", help="结束时间（含），YYYY-MM-DD 或 YYYY-MM-DD HH:MM[:SS]")


def _add_task_filters(p):
    p.add_argument("--status", help="任务状态；逗号分隔多值：%s" % ", ".join(TASK_STATUS_ORDER))
    p.add_argument("--keyword", help="任务号/操作员模糊搜索")
    p.add_argument("--task-id", dest="task_id", help="任务号精确匹配")
    p.add_argument("--operator", help="操作员精确匹配")
    _add_window(p)


def _add_sample_filters(p):
    p.add_argument("--type", "--sample-type", dest="sample_type",
                   help="样本类型；逗号分隔：normal,abnormal")
    p.add_argument("--label", help="标签模糊匹配")
    p.add_argument("--keyword", help="文件名/标签/样本号/备注模糊搜索")
    p.add_argument("--batch-id", dest="batch_id", help="批次号精确匹配")
    p.add_argument("--sample-id", dest="sample_id", help="样本号精确匹配")
    p.add_argument("--sha256", help="sha256 精确匹配（大小写不敏感）")
    _add_window(p)
    p.add_argument("--include-deleted", dest="include_deleted", action="store_true",
                   help="包含软删除样本（默认排除）")
    p.add_argument("--deleted-only", dest="deleted_only", action="store_true",
                   help="只看软删除样本")


def _add_paging(p):
    p.add_argument("--page", type=int, default=1, help="页码，默认 1")
    p.add_argument("--page-size", dest="page_size", type=int, default=20,
                   help="每页条数，默认 20，最大 %d" % MAX_PAGE_SIZE)


def build_parser():
    parser = jac_cli.build_parser(
        "江淮涂装视觉检测历史只读查询（任务/图片/样本/趋势）",
        with_common=False,
    )
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("summary", parents=[jac_cli.common_parent()],
                       help="任务/图片/标签汇总与 NG 率")
    _add_task_filters(p)
    p.add_argument("--top", type=int, default=10, help="Top 标签数量，默认 10，最大 50")

    p = sub.add_parser("tasks", parents=[jac_cli.common_parent()],
                       help="视觉任务分页列表")
    _add_task_filters(p)
    _add_paging(p)

    p = sub.add_parser("task", parents=[jac_cli.common_parent()],
                       help="单任务详情 + 图片列表")
    p.add_argument("--task-id", dest="task_id", required=True, help="任务号")
    p.add_argument("--verdict", help="按判定筛选：OK,NG（逗号分隔）")
    p.add_argument("--image-status", dest="image_status",
                   help="按图片状态筛选：%s" % ", ".join(IMAGE_STATUS_ORDER))
    p.add_argument("--image-limit", dest="image_limit", type=int, default=100,
                   help="最多返回图片数，默认 100，最大 500")
    p.add_argument("--with-boxes", dest="with_boxes", action="store_true",
                   help="返回检测框（最多 %d 个，超出截断）" % MAX_BOXES)

    p = sub.add_parser("images", parents=[jac_cli.common_parent()],
                       help="跨任务图片筛选分页")
    p.add_argument("--task-id", dest="task_id", help="任务号精确匹配")
    p.add_argument("--image-id", dest="image_id", help="图片号精确匹配")
    p.add_argument("--keyword", help="文件名模糊搜索")
    p.add_argument("--status", help="图片状态；逗号分隔：%s" % ", ".join(IMAGE_STATUS_ORDER))
    p.add_argument("--verdict", help="判定；逗号分隔：OK,NG")
    p.add_argument("--label", help="标签模糊匹配")
    p.add_argument("--min-score", dest="min_score", type=float, help="最低置信度（含）")
    p.add_argument("--max-score", dest="max_score", type=float, help="最高置信度（含）")
    _add_window(p)
    p.add_argument("--with-boxes", dest="with_boxes", action="store_true",
                   help="返回检测框（最多 %d 个，超出截断）" % MAX_BOXES)
    _add_paging(p)

    p = sub.add_parser("samples", parents=[jac_cli.common_parent()],
                       help="样本库分页")
    _add_sample_filters(p)
    _add_paging(p)

    p = sub.add_parser("sample", parents=[jac_cli.common_parent()],
                       help="单样本详情")
    p.add_argument("--sample-id", dest="sample_id", required=True, help="样本号")
    p.add_argument("--with-annotation", dest="with_annotation", action="store_true",
                   help="返回截断后的 annotation_json（最多 %d 字符）" % MAX_JSON_CHARS)

    p = sub.add_parser("samples-summary", parents=[jac_cli.common_parent()],
                       help="样本库分布（类型/Top 标签/Top 批次/软删除数）")
    _add_sample_filters(p)
    p.add_argument("--top", type=int, default=10, help="Top 标签/批次数量，默认 10，最大 50")

    p = sub.add_parser("trend", parents=[jac_cli.common_parent()],
                       help="按日任务数量与图片 OK/NG/失败/NG 率（默认近 14 天）")
    _add_task_filters(p)

    p = sub.add_parser("types", parents=[jac_cli.common_parent()],
                       help="状态/判定/样本类型/导出格式字典 + 库内 Top 标签")
    p.add_argument("--top", type=int, default=10, help="Top 标签数量，默认 10，最大 50")

    sub.add_parser("check", parents=[jac_cli.common_parent()],
                   help="只读自检三表、枚举异常与口径差异")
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
                "确认归档库 jac_paint_agent 可连接且视觉三表已初始化；"
                "本技能只读，不读取 jac_vision_blob，不触发检测/上传/删除/导出"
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

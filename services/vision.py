# -*- coding: utf-8 -*-
"""services.vision —— 视觉检测业务逻辑（批量检测任务 + 样本维护）。

* 外部视觉模型协议：``POST <api_url>`` JSON ``{"images": "<base64>", "threshold": "0.5"}``
  响应 ``{"result": [{"label": "...", "Score": 0.91, "Box": {"X":..,"Y":..,"Width":..,"Height":..,"Angle":..}}]}``
* 批量任务：原图 Base64 文本直接写入归档库 ``jac_vision_blob`` 并建 ``jac_vision_task`` /
  ``jac_vision_image``，后台守护线程逐图调用 :func:`infer_image`，结果与标注图写回数据库；
  测试可同步调用 :func:`run_task`。
* 样本维护：图片 + 可选 VOC XML / JSON 标注，按文件名 stem 配对；支持去重、列表、
  编辑、软删、恢复、彻底删除（admin）。
* 导出：JSON / CSV / VOC XML ZIP / 标注图 ZIP / 原图 ZIP / PDF 报告 / 打包 ZIP。
"""
from __future__ import annotations

import base64
import contextlib
import csv
import io
import json
import logging
import re
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from core import paths
from core.api_errors import (
    ApiError, bad_param, conflict, internal, not_found, role_denied,
    store_unavailable, unprocessable,
)
from core.cache import clear_all
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now, parse_time
from services import fmea, vision_blob as vb, vision_storage as vs

logger = logging.getLogger("jac_s800.vision")

__all__ = [
    "config", "meta", "infer_image", "normalize_response", "apply_threshold", "verdict_of",
    "draw_annotated", "build_voc_xml", "parse_annotation", "alloc_task_id",
    "save_task_image", "create_task", "run_task", "cancel_task", "get_task",
    "list_tasks", "delete_task", "get_task_image_bytes", "rebuild_annotated", "export_task",
    "upload_samples", "list_samples", "get_sample", "update_sample", "delete_sample",
    "restore_sample", "purge_sample", "get_sample_file_bytes",
    "sample_stats", "sample_facets", "batch_samples",
]

_TASK_COLS = (
    "task_id, status, total, done, ok_count, ng_count, failed_count, threshold, "
    "operator, error, created_at, started_at, finished_at"
)
_IMAGE_COLS = (
    "image_id, task_id, seq, filename, stored_path, annotated_path, annotated_error, "
    "sha256, bytes, width, height, status, verdict, boxes_json, box_count, max_score, "
    "labels, cost_ms, error, created_at, finished_at"
)
_SAMPLE_COLS = (
    "sample_id, sample_type, label, filename, stored_path, annotation_path, "
    "annotation_json, box_count, labels, sha256, bytes, width, height, batch_id, "
    "source, remark, is_deleted, version, created_by, updated_by, created_at, "
    "updated_at, deleted_by, deleted_at"
)

_CANCEL_EVENTS: dict[str, threading.Event] = {}
_CANCEL_LOCK = threading.Lock()


# ============================================================
# 通用小工具
# ============================================================
def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _now_s() -> str:
    return fmt_time(now())


def _iso(value: Any) -> str | None:
    return fmt_time(value) or None


def _int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


def _clip(text: str, limit: int) -> str:
    return text[:limit] if len(text) > limit else text


def _json_dump(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _audit(*, entity_type: str, entity_id: str, action: str, before: Any = None,
           after: Any = None, actor: str = "system", role: str = "system") -> None:
    fmea.audit_event(
        entity_type=entity_type, entity_id=entity_id, action=action,
        before=before, after=after, actor=actor, role=role, source="vision",
    )


def _save_error(exc: Exception) -> str:
    return _clip(_s(getattr(exc, "message", None) or str(exc) or type(exc).__name__), 500)


# ============================================================
# 配置 / 元数据
# ============================================================
def config() -> dict[str, Any]:
    return vs.load_config()


def meta() -> dict[str, Any]:
    cfg = config()
    return {
        "config": {
            "apiUrl": cfg["api_url"],
            "threshold": float(cfg["threshold"]),
            "timeoutS": float(cfg["timeout_s"]),
            "verifyTls": bool(cfg["verify_tls"]),
            "hasAppCode": "X-Apig-AppCode" in (cfg.get("headers") or {}),
            "hasAuthToken": "X-Auth-Token" in (cfg.get("headers") or {}),
            "okKeywords": list(cfg.get("ok_keywords") or []),
            "ngKeywords": list(cfg.get("ng_keywords") or []),
        },
        "limits": vs.public_limits(cfg),
        "sampleTypes": [
            {"value": "normal", "label": "正常样本"},
            {"value": "abnormal", "label": "异常样本"},
        ],
        "exportFormats": [
            {"value": "json", "label": "检测结果 JSON"},
            {"value": "csv", "label": "检测结果 CSV"},
            {"value": "xml_zip", "label": "VOC 标注 XML（ZIP）"},
            {"value": "annotated_zip", "label": "标注图（ZIP）"},
            {"value": "originals_zip", "label": "原图（ZIP）"},
            {"value": "report_pdf", "label": "检测报告 PDF"},
            {"value": "bundle_zip", "label": "全部打包（ZIP）"},
        ],
    }


# ============================================================
# 外部视觉模型调用
# ============================================================
def _key_any(d: dict[str, Any], *names: str) -> Any:
    low = {str(k).lower(): v for k, v in d.items()}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


def normalize_response(payload: Any) -> list[dict[str, Any]]:
    """把模型返回归一为 ``[{label, score, box:{x,y,width,height,angle}}]``。"""
    raw_items: Any = None
    if isinstance(payload, dict):
        for key in ("result", "results", "data", "predictions", "detections"):
            val = _key_any(payload, key)
            if val is not None:
                raw_items = val
                break
        if raw_items is None:
            raw_items = [payload]
    elif isinstance(payload, list):
        raw_items = payload
    else:
        raise ValueError("模型响应不是 JSON 对象或数组")
    if isinstance(raw_items, dict):
        # 可能是 {"result": [...]} 嵌套，或单条结果
        nested = None
        for key in ("result", "results", "data", "predictions", "detections"):
            if isinstance(_key_any(raw_items, key), list):
                nested = _key_any(raw_items, key)
                break
        raw_items = nested if nested is not None else [raw_items]
    if not isinstance(raw_items, list):
        raise ValueError("模型响应 result 不是数组")
    out: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        label = _s(_key_any(item, "label", "name", "class", "category", "class_name"))
        score = _float(_key_any(item, "Score", "score", "confidence", "probability"), 0.0)
        box_raw = _key_any(item, "Box", "box", "bbox", "bndbox", "bounding_box")
        x = y = w = h = 0.0
        angle = 0.0
        if isinstance(box_raw, dict):
            x = _float(_key_any(box_raw, "X", "x", "xmin", "left"), 0.0)
            y = _float(_key_any(box_raw, "Y", "y", "ymin", "top"), 0.0)
            right = _key_any(box_raw, "xmax", "right", "X2")
            bottom = _key_any(box_raw, "ymax", "bottom", "Y2")
            if right is not None and bottom is not None and _key_any(box_raw, "Width", "width") is None:
                w = _float(right, 0.0) - x
                h = _float(bottom, 0.0) - y
            else:
                w = _float(_key_any(box_raw, "Width", "width", "w"), 0.0)
                h = _float(_key_any(box_raw, "Height", "height", "h"), 0.0)
            angle = _float(_key_any(box_raw, "Angle", "angle", "rotation"), 0.0)
        elif isinstance(box_raw, (list, tuple)) and len(box_raw) >= 4:
            x, y, w, h = (_float(v) for v in box_raw[:4])
        out.append({
            "label": label or "unknown",
            "score": round(max(0.0, min(score, 1.0)), 4),
            "box": {
                "x": round(x, 2), "y": round(y, 2),
                "width": round(max(0.0, w), 2), "height": round(max(0.0, h), 2),
                "angle": round(angle, 2),
            },
        })
    return out


def apply_threshold(boxes: list[dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    try:
        t = float(threshold)
    except (TypeError, ValueError):
        t = 0.0
    return [b for b in boxes if float(b.get("score") or 0.0) >= t]


def verdict_of(boxes: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> str:
    """无框 → OK；存在任何非 OK 标签（或命中 NG 关键字）→ NG。"""
    if not boxes:
        return "OK"
    conf = cfg or config()
    ok_kws = [str(x).upper() for x in (conf.get("ok_keywords") or [])]
    ng_kws = [str(x).upper() for x in (conf.get("ng_keywords") or [])]
    for b in boxes:
        label = _s(b.get("label")).upper()
        if any(k in label for k in ng_kws):
            return "NG"
        if ok_kws and not any(k in label for k in ok_kws):
            return "NG"
    return "OK"


def infer_image(source: Path | bytes | bytearray | memoryview,
                threshold: float | None = None) -> list[dict[str, Any]]:
    """调用外部视觉检测接口，返回归一化后的检测框列表（支持 bytes 或 Path）。"""
    import httpx

    cfg = config()
    url = _s(cfg.get("api_url"))
    if not url:
        raise ValueError("未配置视觉检测接口地址（conf/vision_config.json api_url）")
    th = float(cfg.get("threshold", 0.5) if threshold is None else threshold)
    data = bytes(source) if isinstance(source, (bytes, bytearray, memoryview)) else Path(source).read_bytes()
    body: dict[str, Any] = {
        "images": base64.b64encode(data).decode("ascii"),
        "threshold": str(th),
    }
    headers = {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()}
    headers.setdefault("Content-Type", "application/json")
    timeout = httpx.Timeout(float(cfg.get("timeout_s") or 120), connect=float(cfg.get("connect_timeout_s") or 5))
    try:
        with httpx.Client(timeout=timeout, verify=bool(cfg.get("verify_tls", True)),
                          headers=headers, trust_env=False) as client:
            resp = client.post(url, json=body)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"调用视觉检测接口失败：{type(exc).__name__}: {exc}") from exc
    if resp.status_code < 200 or resp.status_code >= 300:
        text = _clip(resp.text or "", 300)
        raise RuntimeError(f"视觉检测接口返回 HTTP {resp.status_code}：{text}")
    try:
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("视觉检测接口返回内容不是合法 JSON") from exc
    boxes = normalize_response(payload)
    return apply_threshold(boxes, th)


# ============================================================
# 图像处理 / 标注 / 导出格式
# ============================================================
def _pil():
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageOps
        return Image, ImageDraw, ImageFont, ImageOps
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("缺少 Pillow 依赖，无法处理图片") from exc


def _open_rgb(source: Path | bytes | bytearray | memoryview):
    Image, _, _, ImageOps = _pil()
    if isinstance(source, (bytes, bytearray, memoryview)):
        img = Image.open(io.BytesIO(bytes(source)))
    else:
        img = Image.open(source)
    img.load()
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    if img.mode == "RGBA":
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
        img = bg
    return img


def image_size(source: Path | bytes | bytearray | memoryview) -> tuple[int, int]:
    img = _open_rgb(source)
    return int(img.width), int(img.height)


def _font(cfg: dict[str, Any], size: int):
    _, _, ImageFont, _ = _pil()
    candidates: list[str] = []
    configured = _s((cfg.get("draw") or {}).get("font_path"))
    if configured:
        candidates.append(configured)
    candidates.extend([
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ])
    for path in candidates:
        try:
            if path and Path(path).is_file():
                return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    try:
        return ImageFont.load_default()
    except Exception:  # noqa: BLE001
        return None


def draw_annotated(source: Path | bytes | bytearray | memoryview,
                   boxes: list[dict[str, Any]], out_path: Path | None = None,
                   cfg: dict[str, Any] | None = None) -> bytes:
    """在原图（EXIF 转正）上画框与标签，返回 PNG 字节（可选兼容写盘）。"""
    Image, ImageDraw, _, _ = _pil()
    conf = cfg or config()
    dc = conf.get("draw") or {}
    img = _open_rgb(source)
    draw = ImageDraw.Draw(img)
    width_px = max(1, _int(dc.get("line_width"), 3))
    font = _font(conf, max(10, _int(dc.get("font_size"), 18)))
    ok_color = tuple(int(x) for x in (dc.get("ok_color") or [0, 255, 0]))[:3]
    ng_color = tuple(int(x) for x in (dc.get("ng_color") or [255, 0, 0]))[:3]
    ng_kws = [str(x).upper() for x in (conf.get("ng_keywords") or [])]
    ok_kws = [str(x).upper() for x in (conf.get("ok_keywords") or [])]
    W, H = img.size
    for b in boxes:
        box = b.get("box") or {}
        x0 = max(0, min(W, int(round(_float(box.get("x"))))))
        y0 = max(0, min(H, int(round(_float(box.get("y"))))))
        x1 = max(0, min(W, int(round(_float(box.get("x")) + _float(box.get("width"))))))
        y1 = max(0, min(H, int(round(_float(box.get("y")) + _float(box.get("height"))))))
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        label = _s(b.get("label"))
        upper = label.upper()
        is_ng = any(k in upper for k in ng_kws) or (bool(ok_kws) and not any(k in upper for k in ok_kws))
        color = ng_color if is_ng else ok_color
        draw.rectangle([x0, y0, x1, y1], outline=color, width=width_px)
        text = f"{label} {float(b.get('score') or 0):.2f}".strip()
        if font is not None and text:
            ty = max(0, y0 - _int(dc.get("font_size"), 18) - 4)
            try:
                draw.text((x0 + 2, ty), text, fill=color, font=font)
            except Exception:  # noqa: BLE001 - 字体缺字形时不阻断
                try:
                    draw.text((x0 + 2, ty), text.encode("ascii", "ignore").decode() or "x", fill=color, font=font)
                except Exception:  # noqa: BLE001
                    pass
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    data = buf.getvalue()
    if not data:
        raise RuntimeError("标注图输出为空")
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = out_path.with_name(out_path.name + ".part")
        try:
            tmp_path.write_bytes(data)
            tmp_path.replace(out_path)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
    return data


def _render_annotated(src_data: bytes, boxes: list[dict[str, Any]],
                      cfg: dict[str, Any], *, context: str = "") -> tuple[bytes | None, str | None]:
    """生成标注图 PNG 字节，返回 ``(bytes, 错误信息)``；失败不抛出。"""
    try:
        data = draw_annotated(src_data, boxes, None, cfg)
        if not data:
            raise RuntimeError("标注图输出为空")
        return data, None
    except Exception as exc:  # noqa: BLE001 - 标注图失败不阻断检测/导出主流程
        logger.exception("生成标注图失败 | %s", context or "vision")
        return None, _clip(f"标注图生成失败：{_save_error(exc)}", 500)


def _indent_xml(elem: ET.Element, level: int = 0) -> None:
    i = "\n" + level * "  "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + "  "
        for child in elem:
            _indent_xml(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = i
    if level and (not elem.tail or not elem.tail.strip()):
        elem.tail = i


def build_voc_xml(filename: str, width: int, height: int,
                  boxes: list[dict[str, Any]], folder: str = "images") -> bytes:
    root = ET.Element("annotation")
    ET.SubElement(root, "folder").text = folder
    ET.SubElement(root, "filename").text = filename
    size = ET.SubElement(root, "size")
    ET.SubElement(size, "width").text = str(int(width))
    ET.SubElement(size, "height").text = str(int(height))
    ET.SubElement(size, "depth").text = "3"
    ET.SubElement(root, "segmented").text = "0"
    for b in boxes:
        box = b.get("box") or {}
        x = max(0.0, _float(box.get("x")))
        y = max(0.0, _float(box.get("y")))
        x2 = min(float(width), x + max(0.0, _float(box.get("width"))))
        y2 = min(float(height), y + max(0.0, _float(box.get("height"))))
        obj = ET.SubElement(root, "object")
        ET.SubElement(obj, "name").text = _s(b.get("label")) or "unknown"
        ET.SubElement(obj, "pose").text = "Unspecified"
        ET.SubElement(obj, "truncated").text = "0"
        ET.SubElement(obj, "difficult").text = "0"
        ET.SubElement(obj, "score").text = f"{float(b.get('score') or 0):.4f}"
        bb = ET.SubElement(obj, "bndbox")
        ET.SubElement(bb, "xmin").text = str(int(round(x)))
        ET.SubElement(bb, "ymin").text = str(int(round(y)))
        ET.SubElement(bb, "xmax").text = str(int(round(x2)))
        ET.SubElement(bb, "ymax").text = str(int(round(y2)))
    _indent_xml(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _parse_boxes_from_obj(obj: Any) -> list[dict[str, Any]]:
    if obj is None:
        return []
    if isinstance(obj, dict):
        for key in ("annotations", "objects", "boxes", "result", "results", "data"):
            if isinstance(_key_any(obj, key), list):
                obj = _key_any(obj, key)
                break
        else:
            obj = [obj]
    if not isinstance(obj, list):
        return []
    out: list[dict[str, Any]] = []
    for item in obj:
        if isinstance(item, dict):
            label = _s(_key_any(item, "label", "name", "class", "category")) or "unknown"
            box_raw = _key_any(item, "box", "bbox", "bndbox", "bounds")
            if isinstance(box_raw, dict):
                x = _float(_key_any(box_raw, "x", "X", "xmin", "left"))
                y = _float(_key_any(box_raw, "y", "Y", "ymin", "top"))
                right = _key_any(box_raw, "xmax", "X2", "right")
                bottom = _key_any(box_raw, "ymax", "Y2", "bottom")
                if right is not None and bottom is not None and _key_any(box_raw, "width", "Width") is None:
                    w = _float(right) - x
                    h = _float(bottom) - y
                else:
                    w = _float(_key_any(box_raw, "width", "Width", "w"))
                    h = _float(_key_any(box_raw, "height", "Height", "h"))
            elif isinstance(box_raw, (list, tuple)) and len(box_raw) >= 4:
                x, y, w, h = (_float(v) for v in box_raw[:4])
            else:
                x = _float(_key_any(item, "x", "X", "xmin", "left"))
                y = _float(_key_any(item, "y", "Y", "ymin", "top"))
                left = _key_any(item, "xmin", "left")
                top = _key_any(item, "ymin", "top")
                x = _float(left if left is not None else x)
                y = _float(top if top is not None else y)
                right = _key_any(item, "xmax", "X2", "right")
                bottom = _key_any(item, "ymax", "Y2", "bottom")
                if right is not None and bottom is not None and _key_any(item, "width", "Width") is None:
                    w = _float(right) - x
                    h = _float(bottom) - y
                else:
                    w = _float(_key_any(item, "width", "Width", "w"))
                    h = _float(_key_any(item, "height", "Height", "h"))
            score = _float(_key_any(item, "score", "Score", "confidence"), 1.0)
            out.append({
                "label": label, "score": max(0.0, min(score, 1.0)),
                "box": {"x": x, "y": y, "width": max(0.0, w), "height": max(0.0, h), "angle": 0.0},
            })
    return out


def parse_annotation(data: bytes, filename: str) -> list[dict[str, Any]]:
    """解析 VOC XML 或 JSON 标注，返回归一化框列表；解析失败抛 ``ValueError``。"""
    ext = vs.ext_of(filename)
    if ext == "json":
        try:
            payload = json.loads(data.decode("utf-8-sig"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"JSON 标注解析失败：{exc}") from exc
        boxes: list[dict[str, Any]] = []
        if isinstance(payload, dict) and isinstance(_key_any(payload, "images", "items"), list):
            for entry in _key_any(payload, "images", "items"):
                boxes.extend(_parse_boxes_from_obj(entry))
        else:
            boxes = _parse_boxes_from_obj(payload)
        return boxes
    if ext == "xml":
        low = data[:4096].lower()
        if b"<!doctype" in low or b"<!entity" in low:
            raise ValueError("XML 标注不允许 DOCTYPE 或外部实体")
        try:
            root = ET.fromstring(data)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"XML 标注解析失败：{exc}") from exc
        boxes = []
        for obj in root.findall(".//object"):
            label = _s(obj.findtext("name")) or "unknown"
            bb = obj.find("bndbox")
            if bb is None:
                continue
            try:
                x = _float(bb.findtext("xmin"))
                y = _float(bb.findtext("ymin"))
                x2 = _float(bb.findtext("xmax"))
                y2 = _float(bb.findtext("ymax"))
            except Exception:  # noqa: BLE001
                continue
            boxes.append({
                "label": label, "score": 1.0,
                "box": {"x": x, "y": y, "width": max(0.0, x2 - x),
                        "height": max(0.0, y2 - y), "angle": 0.0},
            })
        return boxes
    raise ValueError(f"不支持的标注文件类型：.{ext or '?'}")


def _labels_csv(boxes: list[dict[str, Any]], limit: int = 512) -> str:
    labels: list[str] = []
    for b in boxes:
        label = _s(b.get("label"))
        if label and label not in labels:
            labels.append(label)
    return _clip(",".join(labels), limit)


# ============================================================
# 检测任务
# ============================================================
def _next_daily_id(table: str, col: str, prefix: str) -> str:
    day = now().strftime("%Y%m%d")
    base = f"{prefix}-{day}-"
    try:
        rows = dao_base.query(
            f"SELECT {col} AS k FROM {table} WHERE {col} LIKE %s ORDER BY {col} DESC LIMIT 20",
            (base + "%",),
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法生成编号", detail=str(exc)) from exc
    biggest = 0
    for r in rows:
        m = re.fullmatch(rf"{re.escape(base)}(\d+)", _s(r.get("k")))
        if m:
            biggest = max(biggest, int(m.group(1)))
    return f"{base}{biggest + 1:04d}"


def alloc_task_id() -> str:
    return _next_daily_id("jac_vision_task", "task_id", "VT")


def _logical_path(*parts: str) -> str:
    """数据库存储的逻辑定位标识（只用于展示/判空，不再对应容器文件）。"""
    return "db://vision/" + "/".join(str(p).strip("/") for p in parts if str(p))


def _read_legacy_file(stored: str) -> bytes | None:
    """兼容旧记录：读取历史本地文件；新数据（db://）直接返回 None。"""
    raw = _s(stored)
    if not raw or raw.startswith("db://"):
        return None
    try:
        return vs.resolve_path(raw).read_bytes()
    except Exception:  # noqa: BLE001
        return None


def _task_image_bytes(row: dict[str, Any], image_id: str,
                      kind: str) -> tuple[bytes | None, str | None]:
    """读取任务图片字节：优先数据库 blob，兼容旧磁盘路径。"""
    blob_kind = vb.KIND_ANNOTATED if kind == "annotated" else vb.KIND_ORIGINAL
    blob = vb.get_blob(vb.OWNER_TASK_IMAGE, image_id, blob_kind)
    if blob:
        return blob["data"], blob["mime"]
    stored = _s(row.get("annotated_path")) if kind == "annotated" else _s(row.get("stored_path"))
    data = _read_legacy_file(stored)
    if data is not None:
        return data, ("image/png" if kind == "annotated"
                      else vb.guess_mime(_s(row.get("filename")), data))
    return None, None


def save_task_image(task_id: str, fileobj: Any, filename: str,
                    *, seq: int, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """在内存中校验单张待检测原图并读取尺寸（不落盘）。"""
    conf = cfg or config()
    lim = vs.limits(conf)
    name = vs.safe_name(filename)
    if not name:
        raise vs.VisionStorageError("文件名为空", "bad_name")
    ext = vs.ext_of(name)
    allowed = [str(x).lower() for x in (lim.get("allowed_image_exts") or [])]
    if ext not in allowed:
        raise vs.VisionStorageError(f"不支持的图片类型：.{ext or '?'}", "unsupported_type")
    meta = vs.read_upload_bytes(
        fileobj, filename=name,
        max_bytes=int(float(lim.get("max_image_mb") or 10) * 1024 * 1024),
        allowed_exts=allowed, require_image=True,
    )
    try:
        width, height = image_size(meta["data"])
    except Exception as exc:  # noqa: BLE001
        raise vs.VisionStorageError(f"不支持的图片类型：.{ext or '?'}", "unsupported_type") from exc
    meta.update({
        "originalName": name,
        "width": width, "height": height,
        "storedPath": _logical_path("tasks", task_id, "originals", f"{seq:03d}_{name}"),
        "seq": seq,
        "mime": vb.guess_mime(name, meta["data"]),
    })
    return meta


def create_task(task_id: str, metas: list[dict[str, Any]], *, threshold: float | None = None,
                operator: str = "anonymous", role: str = "anonymous",
                background: bool = True, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    if not metas:
        raise bad_param("至少需要一张有效图片")
    conf = cfg or config()
    th = float(conf.get("threshold", 0.5) if threshold is None else threshold)
    th = max(0.0, min(1.0, th))
    ts = _now_s()
    created_ids: list[str] = []
    try:
        dao_base.execute(
            "INSERT INTO jac_vision_task "
            "(task_id, status, total, done, ok_count, ng_count, failed_count, threshold, "
            " operator, error, created_at, started_at, finished_at) "
            "VALUES (%s,'queued',%s,0,0,0,0,%s,%s,NULL,%s,NULL,NULL)",
            (task_id, len(metas), round(th, 4), _s(operator) or "anonymous", ts),
        )
        for idx, m in enumerate(metas, start=1):
            image_id = "VI-" + uuid.uuid4().hex[:12]
            dao_base.execute(
                "INSERT INTO jac_vision_image "
                "(image_id, task_id, seq, filename, stored_path, annotated_path, sha256, bytes, "
                " width, height, status, verdict, boxes_json, box_count, max_score, labels, "
                " cost_ms, error, created_at, finished_at) "
                "VALUES (%s,%s,%s,%s,%s,NULL,%s,%s,%s,%s,'queued',NULL,NULL,0,NULL,NULL,NULL,NULL,%s,NULL)",
                (
                    image_id, task_id, idx, m["originalName"], m["storedPath"],
                    m.get("sha256"), int(m.get("bytes") or 0),
                    int(m.get("width") or 0), int(m.get("height") or 0), ts,
                ),
            )
            created_ids.append(image_id)
            vb.put_blob(
                vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ORIGINAL, m.get("data"),
                mime=m.get("mime"), filename=m.get("originalName") or "",
                sha256=m.get("sha256"),
            )
    except Exception as exc:  # noqa: BLE001
        for iid in created_ids:
            with contextlib.suppress(Exception):
                vb.delete_blobs(vb.OWNER_TASK_IMAGE, iid)
        with contextlib.suppress(Exception):
            dao_base.execute("DELETE FROM jac_vision_image WHERE task_id = %s", (task_id,))
        with contextlib.suppress(Exception):
            dao_base.execute("DELETE FROM jac_vision_task WHERE task_id = %s", (task_id,))
        if isinstance(exc, ApiError):
            raise
        raise store_unavailable("归档库不可用，无法创建检测任务", detail=str(exc)) from exc
    _audit(entity_type="vision_task", entity_id=task_id, action="create",
           after={"total": len(metas), "threshold": th}, actor=operator, role=role)
    clear_all()
    if background:
        ev = threading.Event()
        with _CANCEL_LOCK:
            _CANCEL_EVENTS[task_id] = ev
        thread = threading.Thread(
            target=run_task, args=(task_id,), kwargs={"role": role},
            name=f"vision-task-{task_id[-8:]}", daemon=True,
        )
        thread.start()
    return get_task(task_id)


def _task_row(task_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_TASK_COLS} FROM jac_vision_task WHERE task_id = %s", (_s(task_id),)
    )


def _task_images(task_id: str) -> list[dict[str, Any]]:
    return dao_base.query(
        f"SELECT {_IMAGE_COLS} FROM jac_vision_image WHERE task_id = %s ORDER BY seq, id",
        (_s(task_id),), limit=5000,
    )


def _image_row(task_id: str, image_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_IMAGE_COLS} FROM jac_vision_image WHERE task_id = %s AND image_id = %s",
        (_s(task_id), _s(image_id)),
    )


def _update_task(task_id: str, **fields: Any) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = %s" for k in fields)
    dao_base.execute(
        f"UPDATE jac_vision_task SET {sets} WHERE task_id = %s",
        list(fields.values()) + [task_id],
    )


def _update_image(task_id: str, image_id: str, **fields: Any) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = %s" for k in fields)
    dao_base.execute(
        f"UPDATE jac_vision_image SET {sets} WHERE task_id = %s AND image_id = %s",
        list(fields.values()) + [task_id, image_id],
    )


def _is_cancelled(task_id: str) -> bool:
    with _CANCEL_LOCK:
        ev = _CANCEL_EVENTS.get(task_id)
    if ev is not None and ev.is_set():
        return True
    try:
        row = _task_row(task_id)
        return bool(row and _s(row.get("status")) == "cancelled")
    except Exception:  # noqa: BLE001
        return False


def run_task(task_id: str, *, role: str = "system") -> dict[str, Any]:
    """同步执行批量检测任务；供后台线程和测试共用。"""
    row = _task_row(task_id)
    if not row:
        raise not_found(f"检测任务 {task_id} 不存在")
    if _s(row.get("status")) in ("cancelled", "completed", "partial", "failed"):
        return _task_dto(row)
    threshold = _float(row.get("threshold"), float(config().get("threshold", 0.5)))
    start_ts = _now_s()
    try:
        _update_task(task_id, status="running", started_at=start_ts, error=None)
        images = _task_images(task_id)
        done = ok_n = ng_n = failed_n = 0
        for img in images:
            if _is_cancelled(task_id):
                _update_task(task_id, status="cancelled", done=done, ok_count=ok_n,
                             ng_count=ng_n, failed_count=failed_n,
                             error="用户取消", finished_at=_now_s())
                _audit(entity_type="vision_task", entity_id=task_id, action="cancel",
                       before={"status": "running"}, after={"status": "cancelled"},
                       actor=_s(row.get("operator")) or "system", role=role)
                return _task_dto(_task_row(task_id) or row)
            image_id = _s(img.get("image_id"))
            _update_image(task_id, image_id, status="running", error=None)
            t0 = time.perf_counter()
            try:
                cfg = config()
                src_data, _src_mime = _task_image_bytes(img, image_id, "original")
                if src_data is None:
                    raise vs.VisionStorageError("原图不存在或已丢失", "not_found")
                boxes = infer_image(src_data, threshold)
                cost_ms = int((time.perf_counter() - t0) * 1000)
                verdict = verdict_of(boxes, cfg)
                annotated_data, annotated_error = _render_annotated(
                    src_data, boxes, cfg,
                    context=f"task={task_id} image={image_id}",
                )
                annotated_path: str | None = None
                if annotated_data is not None:
                    try:
                        vb.put_blob(vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ANNOTATED,
                                    annotated_data, mime="image/png")
                        annotated_path = _logical_path("tasks", task_id, "annotated", f"{image_id}.png")
                    except Exception as exc:  # noqa: BLE001
                        annotated_error = _clip(f"标注图生成失败：{_save_error(exc)}", 500)
                        annotated_path = None
                if annotated_error:
                    logger.warning("标注图未生成 | task=%s image=%s: %s",
                                   task_id, image_id, annotated_error)
                max_score = max((float(b.get("score") or 0) for b in boxes), default=None)
                _update_image(
                    task_id, image_id, status="success", verdict=verdict,
                    boxes_json=_json_dump(boxes), box_count=len(boxes),
                    max_score=round(max_score, 4) if max_score is not None else None,
                    labels=_labels_csv(boxes), annotated_path=annotated_path,
                    annotated_error=annotated_error,
                    cost_ms=cost_ms, error=None, finished_at=_now_s(),
                )
                if verdict == "NG":
                    ng_n += 1
                else:
                    ok_n += 1
            except Exception as exc:  # noqa: BLE001 - 单图失败继续其他图片
                failed_n += 1
                cost_ms = int((time.perf_counter() - t0) * 1000)
                _update_image(
                    task_id, image_id, status="failed", verdict=None, annotated_path=None,
                    annotated_error=None, error=_clip(_save_error(exc), 500),
                    cost_ms=cost_ms, finished_at=_now_s(),
                )
            done += 1
            _update_task(task_id, done=done, ok_count=ok_n, ng_count=ng_n,
                         failed_count=failed_n)
        total = len(images)
        if failed_n and failed_n == total:
            final_status = "failed"
        elif failed_n:
            final_status = "partial"
        else:
            final_status = "completed"
        err_msg = None
        if final_status == "failed":
            first_err = next((_s(i.get("error")) for i in _task_images(task_id) if _s(i.get("error"))), "")
            err_msg = first_err[:500] or "全部图片检测失败"
        _update_task(task_id, status=final_status, done=done, ok_count=ok_n,
                     ng_count=ng_n, failed_count=failed_n, error=err_msg,
                     finished_at=_now_s())
        _audit(entity_type="vision_task", entity_id=task_id,
               action="complete" if final_status != "failed" else "fail",
               after={"status": final_status, "ok": ok_n, "ng": ng_n, "failed": failed_n},
               actor=_s(row.get("operator")) or "system", role=role)
    except Exception as exc:  # noqa: BLE001
        msg = _save_error(exc)
        try:
            _update_task(task_id, status="failed", error=msg[:500], finished_at=_now_s())
        except Exception:  # noqa: BLE001
            pass
        _audit(entity_type="vision_task", entity_id=task_id, action="fail",
               after={"error": msg[:500]},
               actor=_s(row.get("operator")) or "system", role=role)
    finally:
        with _CANCEL_LOCK:
            _CANCEL_EVENTS.pop(task_id, None)
        clear_all()
    return _task_dto(_task_row(task_id) or row)


def cancel_task(task_id: str, *, actor: str = "anonymous", role: str = "anonymous") -> dict[str, Any]:
    row = _task_row(task_id)
    if not row:
        raise not_found(f"检测任务 {task_id} 不存在")
    status = _s(row.get("status"))
    if status in ("completed", "partial", "failed", "cancelled"):
        raise conflict(f"任务状态为 {status}，无法取消")
    with _CANCEL_LOCK:
        ev = _CANCEL_EVENTS.get(task_id)
        if ev:
            ev.set()
    try:
        _update_task(task_id, status="cancelled", error="用户取消", finished_at=_now_s())
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法取消任务", detail=str(exc)) from exc
    _audit(entity_type="vision_task", entity_id=task_id, action="cancel",
           before={"status": status}, after={"status": "cancelled"}, actor=actor, role=role)
    clear_all()
    return _task_dto(_task_row(task_id) or row)


def get_task(task_id: str, *, include_images: bool = True) -> dict[str, Any]:
    try:
        row = _task_row(task_id)
        if not row:
            raise not_found(f"检测任务 {task_id} 不存在")
        dto = _task_dto(row)
        if include_images:
            dto["items"] = [_image_dto(r, task_id) for r in _task_images(task_id)]
        return dto
    except ApiError:
        raise
    except Exception as exc:
        raise store_unavailable("归档库不可用，无法读取检测任务", detail=str(exc)) from exc


def list_tasks(*, status: str | None = None, keyword: str | None = None,
               start: str | None = None, end: str | None = None,
               page: int = 1, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
    sql = f"SELECT {_TASK_COLS} FROM jac_vision_task WHERE 1=1"
    params: list[Any] = []
    if _s(status):
        sql += " AND status = %s"
        params.append(_s(status))
    if _s(keyword):
        sql += " AND (task_id LIKE %s OR operator LIKE %s)"
        like = f"%{_s(keyword)}%"
        params.extend([like, like])
    st = fmt_time(start)
    ed = fmt_time(end, default=None)
    if st:
        sql += " AND created_at >= %s"
        params.append(st)
    if ed:
        sql += " AND created_at <= %s"
        params.append(ed)
    sql += " ORDER BY created_at DESC, id DESC"
    try:
        rows = dao_base.query(sql, params, limit=2000)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取检测任务", detail=str(exc)) from exc
    items = [_task_dto(r) for r in rows]
    total = len(items)
    p = max(1, _int(page, 1))
    size = max(1, min(_int(page_size, 20), 200))
    return items[(p - 1) * size: p * size], total


def delete_task(task_id: str, *, actor: str = "anonymous", role: str = "anonymous") -> dict[str, Any]:
    row = _task_row(task_id)
    if not row:
        raise not_found(f"检测任务 {task_id} 不存在")
    status = _s(row.get("status"))
    if status in ("queued", "running"):
        with _CANCEL_LOCK:
            ev = _CANCEL_EVENTS.get(task_id)
            if ev:
                ev.set()
    try:
        image_rows = _task_images(task_id)
    except Exception:  # noqa: BLE001
        image_rows = []
    for img in image_rows:
        with contextlib.suppress(Exception):
            vb.delete_blobs(vb.OWNER_TASK_IMAGE, _s(img.get("image_id")))
    try:
        dao_base.execute("DELETE FROM jac_vision_image WHERE task_id = %s", (task_id,))
        dao_base.execute("DELETE FROM jac_vision_task WHERE task_id = %s", (task_id,))
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法删除任务", detail=str(exc)) from exc
    with contextlib.suppress(Exception):
        vs.remove_tree(paths.UPLOAD_DIR / "vision" / "tasks" / task_id)
    _audit(entity_type="vision_task", entity_id=task_id, action="delete",
           before={"status": status}, actor=actor, role=role)
    clear_all()
    return {"taskId": task_id, "deleted": True}


def get_task_image_bytes(task_id: str, image_id: str,
                         kind: str = "original") -> tuple[bytes, str, str]:
    """读取任务图片字节：优先数据库 blob，兼容旧磁盘路径。

    返回 ``(data, filename, mime)``。
    """
    try:
        row = _image_row(task_id, image_id)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取检测结果", detail=str(exc)) from exc
    if not row:
        raise not_found(f"图片 {image_id} 不存在")
    kind = "annotated" if _s(kind).lower() == "annotated" else "original"
    name = _s(row.get("filename")) or f"{image_id}.png"
    if kind == "annotated":
        stored = _s(row.get("annotated_path"))
        if not stored:
            reason = _s(row.get("annotated_error")) or "标注图尚未生成"
            raise not_found(
                reason,
                hint="可调用 POST /api/v1/vision/tasks/{task_id}/images/{image_id}/annotated/rebuild 重新生成",
            )
        blob = vb.get_blob(vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ANNOTATED)
        if blob:
            return blob["data"], name, blob["mime"] or "image/png"
        data = _read_legacy_file(stored)
        if data is not None:
            return data, name, "image/png"
        raise not_found(
            "标注图不存在或已丢失",
            hint="可调用标注图重建接口重新生成",
        )
    blob = vb.get_blob(vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ORIGINAL)
    if blob:
        return blob["data"], name, blob["mime"] or vb.guess_mime(name, blob["data"])
    data = _read_legacy_file(_s(row.get("stored_path")))
    if data is not None:
        return data, name, vb.guess_mime(name, data)
    raise not_found("原图不存在或已丢失，请确认旧文件是否已回填到数据库")


def rebuild_annotated(task_id: str, image_id: str, *, actor: str = "anonymous",
                      role: str = "anonymous") -> dict[str, Any]:
    """用已保存的检测框和原图重新生成标注图，不调用外部视觉模型。"""
    try:
        row = _image_row(task_id, image_id)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取检测结果", detail=str(exc)) from exc
    if not row:
        raise not_found(f"图片 {image_id} 不存在")
    status = _s(row.get("status"))
    if status in ("queued", "running"):
        raise conflict("图片仍在检测中，请等待完成后再生成标注图")
    if status == "failed":
        raise conflict("图片检测失败，无法生成标注图", hint="请重新创建检测任务")
    stored = _s(row.get("stored_path"))
    if not stored:
        raise not_found("原图不存在，无法重建标注图")
    src_data, _mime = _task_image_bytes(row, image_id, "original")
    if src_data is None:
        raise not_found("原图不存在或已丢失，无法重建标注图")
    boxes = dao_base.payload_of(row.get("boxes_json"), []) or []
    if not isinstance(boxes, list):
        boxes = []
    cfg = config()
    annotated_data, annotated_error = _render_annotated(
        src_data, boxes, cfg, context=f"rebuild task={task_id} image={image_id}",
    )
    annotated_path: str | None = None
    if annotated_data is not None:
        try:
            vb.put_blob(vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ANNOTATED,
                        annotated_data, mime="image/png")
            annotated_path = _logical_path("tasks", task_id, "annotated", f"{image_id}.png")
        except Exception as exc:  # noqa: BLE001
            annotated_error = _clip(f"标注图生成失败：{_save_error(exc)}", 500)
            annotated_path = None
    try:
        if annotated_error:
            _update_image(task_id, image_id, annotated_error=annotated_error)
        else:
            _update_image(task_id, image_id, annotated_path=annotated_path,
                          annotated_error=None)
    except Exception as exc:  # noqa: BLE001
        if annotated_path:
            with contextlib.suppress(Exception):
                vb.delete_blob(vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ANNOTATED)
        raise store_unavailable("归档库不可用，无法保存标注图状态", detail=str(exc)) from exc
    if annotated_error:
        raise internal(
            annotated_error,
            hint="请检查原图是否有效，以及服务端 Pillow 与字体配置",
            detail={"imageId": image_id},
        )
    _audit(
        entity_type="vision_image", entity_id=image_id, action="rebuild_annotated",
        before={"annotatedPath": _s(row.get("annotated_path")) or None,
                "annotatedError": _s(row.get("annotated_error")) or None},
        after={"annotatedPath": annotated_path, "annotatedError": None},
        actor=actor, role=role,
    )
    fresh = _image_row(task_id, image_id)
    if fresh is None:
        fresh = {**row, "annotated_path": annotated_path, "annotated_error": None}
    return _image_dto(fresh, task_id)


# ============================================================
# 导出
# ============================================================
def _export_rows(task: dict[str, Any], images: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for img in images:
        boxes = img.get("boxes") or []
        base = {
            "task_id": task["taskId"],
            "image_id": img["imageId"],
            "seq": img["seq"],
            "filename": img["filename"],
            "verdict": img["verdict"] or "",
            "box_count": img["boxCount"],
            "cost_ms": img["costMs"] if img["costMs"] is not None else "",
            "error": img["error"] or "",
        }
        if not boxes:
            rows.append({**base, "label": "", "score": "", "x": "", "y": "", "width": "", "height": "", "angle": ""})
        else:
            for b in boxes:
                box = b.get("box") or {}
                rows.append({
                    **base, "label": b.get("label") or "", "score": b.get("score"),
                    "x": box.get("x"), "y": box.get("y"),
                    "width": box.get("width"), "height": box.get("height"),
                    "angle": box.get("angle"),
                })
    return rows


def _export_image_bytes(img: dict[str, Any], kind: str) -> bytes | None:
    """导出时取图片字节：优先数据库 blob，兼容旧磁盘路径。"""
    image_id = _s(img.get("imageId"))
    if not image_id:
        return None
    blob = vb.get_blob(vb.OWNER_TASK_IMAGE, image_id, kind)
    if blob:
        return blob["data"]
    stored = _s(img.get("annotatedPath")) if kind == vb.KIND_ANNOTATED else _s(img.get("storedPath"))
    if not stored:
        # DTO 不暴露存储路径；旧磁盘记录回查元数据行取 stored_path/annotated_path
        task_id = _s(img.get("taskId"))
        if task_id:
            try:
                row = _image_row(task_id, image_id) or {}
            except Exception:  # noqa: BLE001
                row = {}
            stored = _s(row.get("annotated_path")) if kind == vb.KIND_ANNOTATED else _s(row.get("stored_path"))
    return _read_legacy_file(stored)


def _build_report_pdf(task: dict[str, Any], images: list[dict[str, Any]], out_path: Path) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image as RLImage
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font_name = "Helvetica"
    try:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        font_name = "STSong-Light"
    except Exception:  # noqa: BLE001
        pass
    cfg_font = _s((config().get("draw") or {}).get("font_path"))
    if cfg_font and Path(cfg_font).is_file():
        try:
            from reportlab.pdfbase.ttfonts import TTFont
            pdfmetrics.registerFont(TTFont("VisionFont", cfg_font))
            font_name = "VisionFont"
        except Exception:  # noqa: BLE001
            pass
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("VTTitle", parent=styles["Title"], fontName=font_name, fontSize=16)
    body_style = ParagraphStyle("VTBody", parent=styles["Normal"], fontName=font_name, fontSize=9)
    doc = SimpleDocTemplate(str(out_path), pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm)
    story: list[Any] = [Paragraph(f"视觉检测报告 {task.get('taskId') or ''}", title_style), Spacer(1, 4 * mm)]
    summary = [
        ["任务编号", task.get("taskId") or "", "状态", task.get("status") or ""],
        ["图片总数", str(task.get("total") or 0), "OK / NG", f"{task.get('okCount') or 0} / {task.get('ngCount') or 0}"],
        ["失败数", str(task.get("failedCount") or 0), "阈值", f"{task.get('threshold')}"],
        ["操作人", task.get("operator") or "-", "创建时间", task.get("createdAt") or "-"],
    ]
    tbl = Table(summary, colWidths=[26 * mm, 55 * mm, 26 * mm, 65 * mm])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font_name),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c8c8c8")),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f4f4f4")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f4f4f4")),
    ]))
    story.extend([tbl, Spacer(1, 4 * mm)])
    head = ["序号", "文件名", "判定", "框数", "最高分", "耗时(ms)", "错误"]
    data = [head]
    for img in images:
        data.append([
            str(img.get("seq") or ""), _clip(img.get("filename") or "", 42),
            img.get("verdict") or img.get("status") or "",
            str(img.get("boxCount") or 0),
            "" if img.get("maxScore") is None else f"{img.get('maxScore'):.2f}",
            "" if img.get("costMs") is None else str(img.get("costMs")),
            _clip(img.get("error") or "", 26),
        ])
    t = Table(data, colWidths=[11 * mm, 49 * mm, 13 * mm, 13 * mm, 16 * mm, 19 * mm, 51 * mm], repeatRows=1)
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font_name),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#d0d0d0")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eaeaea")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.extend([t, Spacer(1, 4 * mm)])
    for img in images:
        raw = _export_image_bytes(img, vb.KIND_ANNOTATED)
        if raw is None:
            raw = _export_image_bytes(img, vb.KIND_ORIGINAL)
        if raw is None:
            continue
        try:
            reader = ImageReader(io.BytesIO(raw))
            iw, ih = reader.getSize()
            max_w = 80 * mm
            scale = min(1.0, max_w / max(iw, 1))
            w, h = iw * scale, ih * scale
            story.append(Paragraph(f"#{img.get('seq')} {img.get('filename')} · {img.get('verdict') or ''}", body_style))
            story.append(RLImage(io.BytesIO(raw), width=w, height=h))
            story.append(Spacer(1, 2.5 * mm))
        except Exception:  # noqa: BLE001
            continue
    doc.build(story)


def _write_annotated_zip(task: dict[str, Any], images: list[dict[str, Any]],
                         out_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """写标注图 ZIP 与 manifest.json，返回 ``(已打包条目, 缺失条目)``。"""
    entries: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for img in images:
            reason = _s(img.get("annotatedError")) or "标注图尚未生成"
            if not (img.get("hasAnnotated") or img.get("annotatedUrl")):
                missing.append({"imageId": img.get("imageId"), "seq": img.get("seq"),
                                "filename": img.get("filename"), "reason": reason})
                continue
            raw = _export_image_bytes(img, vb.KIND_ANNOTATED)
            if raw is None:
                missing.append({"imageId": img.get("imageId"), "seq": img.get("seq"),
                                "filename": img.get("filename"),
                                "reason": "标注图不存在或已丢失"})
                continue
            arc = f"annotated/{int(img.get('seq') or 0):03d}_{Path(_s(img.get('filename'))).stem}.png"
            zf.writestr(arc, raw)
            entries.append({"imageId": img.get("imageId"), "seq": img.get("seq"),
                            "filename": img.get("filename"), "path": arc})
        manifest = {
            "taskId": task.get("taskId"),
            "format": "annotated_zip",
            "generatedAt": _now_s(),
            "total": len(images),
            "annotated": len(entries),
            "missing": len(missing),
            "items": entries,
            "missingItems": missing,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return entries, missing


def export_task(task_id: str, fmt: str) -> tuple[Path, str, str]:
    """生成导出文件，返回 ``(path, download_name, media_type)``。"""
    fmt = _s(fmt).lower() or "json"
    valid = {"json", "csv", "xml_zip", "annotated_zip", "originals_zip", "report_pdf", "bundle_zip"}
    if fmt not in valid:
        raise bad_param(f"不支持的导出格式：{fmt}", detail={"allowed": sorted(valid)})
    try:
        row = _task_row(task_id)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取检测任务", detail=str(exc)) from exc
    if not row:
        raise not_found(f"检测任务 {task_id} 不存在")
    if _s(row.get("status")) in ("queued", "running"):
        raise conflict("任务仍在执行中，请等待完成后再导出")
    task = _task_dto(row)
    images = [_image_dto(r, task_id) for r in _task_images(task_id)]
    exp_dir = vs.vision_root() / "tasks" / task_id / "exports"
    exp_dir.mkdir(parents=True, exist_ok=True)
    rows = _export_rows(task, images)
    if fmt == "json":
        out = exp_dir / f"{task_id}.json"
        vs.write_json(out, {"task": task, "rows": rows, "items": images})
        return out, out.name, "application/json; charset=utf-8"
    if fmt == "csv":
        out = exp_dir / f"{task_id}.csv"
        cols = ["task_id", "image_id", "seq", "filename", "verdict", "box_count", "label",
                "score", "x", "y", "width", "height", "angle", "cost_ms", "error"]
        with open(out, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                writer.writerow(r)
        return out, out.name, "text/csv; charset=utf-8"
    if fmt == "report_pdf":
        out = exp_dir / f"{task_id}_report.pdf"
        _build_report_pdf(task, images, out)
        return out, out.name, "application/pdf"
    if fmt == "originals_zip":
        out = exp_dir / f"{task_id}_originals.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for img in images:
                raw = _export_image_bytes(img, vb.KIND_ORIGINAL)
                if raw is None:
                    continue
                zf.writestr(f"images/{img['seq']:03d}_{img['filename']}", raw)
        return out, out.name, "application/zip"
    if fmt == "annotated_zip":
        out = exp_dir / f"{task_id}_annotated.zip"
        entries, missing = _write_annotated_zip(task, images, out)
        if not entries:
            try:
                out.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
            raise unprocessable(
                "当前任务没有可导出的标注图",
                hint="请确认存在检测成功的图片，或先调用标注图重建接口重新生成",
                detail={"total": len(images), "missing": missing[:50]},
            )
        return out, out.name, "application/zip"
    if fmt == "xml_zip":
        out = exp_dir / f"{task_id}_xml.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for img in images:
                xml_bytes = build_voc_xml(
                    img["filename"], int(img.get("width") or 0), int(img.get("height") or 0),
                    img.get("boxes") or [],
                )
                zf.writestr(f"annotations/{Path(img['filename']).stem}.xml", xml_bytes)
        return out, out.name, "application/zip"
    # bundle_zip
    out = exp_dir / f"{task_id}_bundle.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for item_fmt in ("json", "csv", "xml_zip", "annotated_zip", "originals_zip", "report_pdf"):
            if item_fmt == "annotated_zip":
                p = exp_dir / f"{task_id}_annotated.zip"
                _write_annotated_zip(task, images, p)
                zf.write(p, arcname=p.name)
                continue
            p, name, _mime = export_task(task_id, item_fmt)
            zf.write(p, arcname=name)
    return out, out.name, "application/zip"


# ============================================================
# DTO
# ============================================================
def _task_dto(row: dict[str, Any]) -> dict[str, Any]:
    total = _int(row.get("total"))
    done = _int(row.get("done"))
    task_id = _s(row.get("task_id"))
    base = ""
    return {
        "taskId": task_id,
        "status": _s(row.get("status")) or "queued",
        "total": total,
        "done": done,
        "okCount": _int(row.get("ok_count")),
        "ngCount": _int(row.get("ng_count")),
        "failedCount": _int(row.get("failed_count")),
        "progress": round(done / total, 4) if total else 0.0,
        "threshold": _float(row.get("threshold"), 0.5),
        "operator": _s(row.get("operator")) or None,
        "error": _s(row.get("error")) or None,
        "createdAt": _iso(row.get("created_at")),
        "startedAt": _iso(row.get("started_at")),
        "finishedAt": _iso(row.get("finished_at")),
        "exportUrls": {
            fmt: f"{base}/api/v1/vision/tasks/{task_id}/export?format={fmt}"
            for fmt in ("json", "csv", "xml_zip", "annotated_zip", "originals_zip", "report_pdf", "bundle_zip")
        },
    }


def _image_dto(row: dict[str, Any], task_id: str) -> dict[str, Any]:
    image_id = _s(row.get("image_id"))
    boxes = dao_base.payload_of(row.get("boxes_json"), []) or []
    return {
        "imageId": image_id,
        "taskId": task_id,
        "seq": _int(row.get("seq")),
        "filename": _s(row.get("filename")),
        "width": _int(row.get("width")) or None,
        "height": _int(row.get("height")) or None,
        "bytes": _int(row.get("bytes")),
        "sha256": _s(row.get("sha256")) or None,
        "status": _s(row.get("status")) or "queued",
        "verdict": _s(row.get("verdict")) or None,
        "boxes": boxes,
        "boxCount": _int(row.get("box_count")),
        "maxScore": _float_or_none(row.get("max_score")),
        "labels": _s(row.get("labels")),
        "costMs": _int(row.get("cost_ms")) if row.get("cost_ms") is not None else None,
        "error": _s(row.get("error")) or None,
        "annotatedError": _s(row.get("annotated_error")) or None,
        "hasAnnotated": bool(_s(row.get("annotated_path"))),
        "canRebuildAnnotated": ((_s(row.get("status")) == "success")
                                and bool(_s(row.get("stored_path")))),
        "originalUrl": f"/api/v1/vision/tasks/{task_id}/images/{image_id}/original",
        "annotatedUrl": (f"/api/v1/vision/tasks/{task_id}/images/{image_id}/annotated"
                         if _s(row.get("annotated_path")) else None),
        "createdAt": _iso(row.get("created_at")),
        "finishedAt": _iso(row.get("finished_at")),
    }


def _sample_dto(row: dict[str, Any]) -> dict[str, Any]:
    sid = _s(row.get("sample_id"))
    annotation = dao_base.payload_of(row.get("annotation_json"), None)
    return {
        "sampleId": sid,
        "sampleType": _s(row.get("sample_type")) or "normal",
        "label": _s(row.get("label")) or None,
        "filename": _s(row.get("filename")),
        "width": _int(row.get("width")) or None,
        "height": _int(row.get("height")) or None,
        "bytes": _int(row.get("bytes")),
        "sha256": _s(row.get("sha256")) or None,
        "boxCount": _int(row.get("box_count")),
        "labels": _s(row.get("labels")),
        "annotation": annotation,
        "hasAnnotation": bool(_s(row.get("annotation_path"))),
        "batchId": _s(row.get("batch_id")) or None,
        "source": _s(row.get("source")) or "upload",
        "remark": _s(row.get("remark")) or None,
        "isDeleted": bool(_int(row.get("is_deleted"))),
        "version": _int(row.get("version"), 1),
        "createdBy": _s(row.get("created_by")) or None,
        "updatedBy": _s(row.get("updated_by")) or None,
        "createdAt": _iso(row.get("created_at")),
        "updatedAt": _iso(row.get("updated_at")),
        "deletedBy": _s(row.get("deleted_by")) or None,
        "deletedAt": _iso(row.get("deleted_at")),
        "imageUrl": f"/api/v1/vision/samples/{sid}/image",
        "annotationUrl": f"/api/v1/vision/samples/{sid}/annotation" if _s(row.get("annotation_path")) else None,
    }


# ============================================================
# 样本维护
# ============================================================
def _sample_row(sample_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_SAMPLE_COLS} FROM jac_vision_sample WHERE sample_id = %s", (_s(sample_id),)
    )


def _collect_annotations(files: list[tuple[Any, str]], cfg: dict[str, Any]
                         ) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    lim = vs.limits(cfg)
    allowed = [str(x).lower() for x in (lim.get("allowed_annotation_exts") or [])]
    max_bytes = int(float(lim.get("max_annotation_mb") or 2) * 1024 * 1024)
    out: dict[str, dict[str, Any]] = {}
    rejected: list[dict[str, str]] = []
    for fh, fname in files or []:
        name = vs.safe_name(fname)
        if not name:
            rejected.append({"name": fname or "(未命名)", "reason": "标注文件名为空"})
            continue
        ext = vs.ext_of(name)
        if ext not in allowed:
            rejected.append({"name": name, "reason": f"不支持的标注类型：.{ext or '?'}"})
            continue
        try:
            if hasattr(fh, "seek"):
                fh.seek(0)
            data = fh.read(max_bytes + 1)
            if isinstance(data, str):
                data = data.encode("utf-8")
            if len(data) > max_bytes:
                raise ValueError("标注文件超过大小限制")
            boxes = parse_annotation(data, name)
        except Exception as exc:  # noqa: BLE001
            rejected.append({"name": name, "reason": f"标注解析失败：{exc}"})
            continue
        stem = Path(name).stem.lower()
        if stem in out:
            rejected.append({"name": name, "reason": "同名标注文件重复"})
            continue
        out[stem] = {"name": name, "ext": ext, "raw": data, "boxes": boxes}
    return out, rejected


def upload_samples(sample_type: str, image_files: list[tuple[Any, str]],
                   annotation_files: list[tuple[Any, str]] | None = None,
                   *, label: str | None = None, remark: str | None = None,
                   batch_id: str | None = None, operator: str = "anonymous",
                   role: str = "anonymous", cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """批量上传样本：图片 + 可选标注（按 stem 配对），自动去重。"""
    stype = _s(sample_type).lower()
    if stype not in ("normal", "abnormal"):
        raise bad_param("sample_type 只能是 normal 或 abnormal")
    if not image_files:
        raise bad_param("至少需要一张图片")
    conf = cfg or config()
    lim = vs.limits(conf)
    allowed_img = [str(x).lower() for x in (lim.get("allowed_image_exts") or [])]
    max_img = int(float(lim.get("max_image_mb") or 10) * 1024 * 1024)
    max_files = int(lim.get("max_sample_files") or 200)
    ann_map, rejected = _collect_annotations(list(annotation_files or []), conf)
    used_ann: set[str] = set()
    bid = _s(batch_id) or _next_daily_id("jac_vision_sample", "batch_id", "SB")
    items: list[dict[str, Any]] = []
    duplicated: list[dict[str, Any]] = []
    existing_shas: set[tuple[str, str]] = set()
    try:
        rows = dao_base.query(
            "SELECT sha256, sample_type FROM jac_vision_sample WHERE is_deleted = 0 AND sha256 IS NOT NULL",
            limit=100000,
        )
        existing_shas = {(_s(r.get("sha256")), _s(r.get("sample_type"))) for r in rows}
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法校验样本去重", detail=str(exc)) from exc
    ts = _now_s()
    for idx, (fh, fname) in enumerate(image_files, start=1):
        name = vs.safe_name(fname)
        if not name:
            rejected.append({"name": fname or "(未命名)", "reason": "文件名为空"})
            continue
        if len(items) + len(duplicated) >= max_files:
            rejected.append({"name": name, "reason": f"单次最多上传 {max_files} 张图片"})
            continue
        ext = vs.ext_of(name)
        if ext not in allowed_img:
            rejected.append({"name": name, "reason": f"不支持的图片类型：.{ext or '?'}"})
            continue
        sid = "VS-" + uuid.uuid4().hex[:12]
        try:
            if hasattr(fh, "seek"):
                fh.seek(0)
            meta = vs.read_upload_bytes(fh, filename=name, max_bytes=max_img,
                                        allowed_exts=allowed_img, require_image=True)
        except vs.VisionStorageError as exc:
            rejected.append({"name": name, "reason": exc.reason})
            continue
        except Exception as exc:  # noqa: BLE001
            rejected.append({"name": name, "reason": f"保存失败：{type(exc).__name__}"})
            continue
        try:
            width, height = image_size(meta["data"])
        except Exception as exc:  # noqa: BLE001
            rejected.append({"name": name, "reason": f"图片解析失败：{type(exc).__name__}"})
            continue
        sha = meta["sha256"]
        if (sha, stype) in existing_shas:
            duplicated.append({"name": name, "sha256": sha, "reason": "图片内容重复"})
            continue
        stem = Path(name).stem.lower()
        ann = ann_map.get(stem)
        ann_path_rel: str | None = None
        annotation_json: str | None = None
        boxes: list[dict[str, Any]] = []
        if ann is not None:
            used_ann.add(stem)
            ann_path_rel = _logical_path(
                "samples", bid, "annotations",
                f"{idx:03d}_{sid}_{Path(ann['name']).stem}.{ann['ext']}",
            )
            boxes = ann["boxes"]
            annotation_json = _json_dump(boxes)
        labels = _labels_csv(boxes)
        stored_path = _logical_path("samples", bid, "images", f"{idx:03d}_{sid}_{name}")
        try:
            vb.put_blob(
                vb.OWNER_SAMPLE, sid, vb.KIND_IMAGE, meta["data"],
                mime=vb.guess_mime(name, meta["data"]), filename=name, sha256=sha,
            )
            if ann is not None:
                vb.put_blob(
                    vb.OWNER_SAMPLE, sid, vb.KIND_ANNOTATION, ann["raw"],
                    mime=vb.guess_mime(ann["name"], ann["raw"]), filename=ann["name"],
                )
            dao_base.execute(
                "INSERT INTO jac_vision_sample "
                "(sample_id, sample_type, label, filename, stored_path, annotation_path, "
                " annotation_json, box_count, labels, sha256, bytes, width, height, batch_id, "
                " source, remark, is_deleted, version, created_by, updated_by, created_at, "
                " updated_at, deleted_by, deleted_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'upload',%s,0,1,%s,%s,%s,%s,NULL,NULL)",
                (
                    sid, stype, _clip(_s(label), 128) or None, name,
                    stored_path, ann_path_rel, annotation_json, len(boxes), labels,
                    sha, int(meta["bytes"]), width, height, bid,
                    _clip(_s(remark), 512) or None, operator, operator, ts, ts,
                ),
            )
        except Exception as exc:  # noqa: BLE001
            with contextlib.suppress(Exception):
                vb.delete_blobs(vb.OWNER_SAMPLE, sid)
            rejected.append({"name": name, "reason": f"入库失败：{type(exc).__name__}"})
            continue
        existing_shas.add((sha, stype))
        row = _sample_row(sid)
        if row:
            items.append(_sample_dto(row))
    for stem, ann in ann_map.items():
        if stem not in used_ann:
            rejected.append({"name": ann["name"], "reason": "未找到同名图片，标注被忽略"})
    if items:
        _audit(entity_type="vision_sample", entity_id=bid, action="upload",
               after={"batchId": bid, "sampleType": stype, "accepted": len(items)},
               actor=operator, role=role)
    clear_all()
    return {
        "batchId": bid,
        "sampleType": stype,
        "accepted": len(items),
        "duplicated": len(duplicated),
        "failed": len(rejected),
        "items": items,
        "duplicatedItems": duplicated,
        "rejected": rejected,
        "limits": vs.public_limits(conf),
    }


def list_samples(*, sample_type: str | None = None, label: str | None = None,
                 keyword: str | None = None, batch_id: str | None = None,
                 start: str | None = None, end: str | None = None,
                 include_deleted: bool = False, deleted: str | None = None,
                 sort: str | None = None, page: int = 1, page_size: int = 20
                 ) -> tuple[list[dict[str, Any]], int]:
    where = ["1=1"]
    params: list[Any] = []
    mode = _s(deleted).lower()
    if mode == "all":
        pass
    elif mode == "deleted":
        where.append("is_deleted = 1")
    elif include_deleted:
        pass
    else:
        where.append("is_deleted = 0")
    if _s(sample_type):
        where.append("sample_type = %s")
        params.append(_s(sample_type).lower())
    if _s(label):
        where.append("label LIKE %s")
        params.append(f"%{_s(label)}%")
    if _s(keyword):
        where.append(
            "(filename LIKE %s OR label LIKE %s OR sample_id LIKE %s OR remark LIKE %s "
            "OR labels LIKE %s OR batch_id LIKE %s)"
        )
        like = f"%{_s(keyword)}%"
        params.extend([like, like, like, like, like, like])
    if _s(batch_id):
        where.append("batch_id = %s")
        params.append(_s(batch_id))
    st = fmt_time(parse_time(start))
    ed = fmt_time(parse_time(end, end_of_day=True))
    if st:
        where.append("created_at >= %s")
        params.append(st)
    if ed:
        where.append("created_at <= %s")
        params.append(ed)
    order_map = {
        "created_at_desc": "created_at DESC, id DESC",
        "created_at_asc": "created_at ASC, id ASC",
        "updated_at_desc": "updated_at DESC, id DESC",
        "filename_asc": "filename ASC, id DESC",
    }
    order = order_map.get(_s(sort).lower(), "created_at DESC, id DESC")
    clause = " AND ".join(where)
    sql = f"SELECT {_SAMPLE_COLS} FROM jac_vision_sample WHERE {clause} ORDER BY {order}"
    count_sql = f"SELECT COUNT(*) AS n FROM jac_vision_sample WHERE {clause}"
    p = max(1, _int(page, 1))
    size = max(1, min(_int(page_size, 20), 200))
    try:
        rows, total = dao_base.paginate(
            sql, params, page=p, page_size=size, count_sql=count_sql,
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取样本", detail=str(exc)) from exc
    return [_sample_dto(r) for r in rows], int(total or 0)


def sample_stats() -> dict[str, Any]:
    """样本统计（页头 KPI / 筛选提示），不改变现有 DTO 契约。"""
    try:
        row = dao_base.query_one(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN is_deleted=0 THEN 1 ELSE 0 END) AS active, "
            "SUM(CASE WHEN is_deleted=1 THEN 1 ELSE 0 END) AS deleted, "
            "SUM(CASE WHEN is_deleted=0 AND sample_type='normal' THEN 1 ELSE 0 END) AS normal, "
            "SUM(CASE WHEN is_deleted=0 AND sample_type='abnormal' THEN 1 ELSE 0 END) AS abnormal, "
            "SUM(CASE WHEN is_deleted=0 AND annotation_path IS NOT NULL "
            "         AND annotation_path <> '' THEN 1 ELSE 0 END) AS annotated, "
            "SUM(CASE WHEN is_deleted=0 AND (annotation_path IS NULL OR annotation_path = '') "
            "         THEN 1 ELSE 0 END) AS unannotated "
            "FROM jac_vision_sample"
        ) or {}
        batch_row = dao_base.query_one(
            "SELECT COUNT(DISTINCT batch_id) AS n FROM jac_vision_sample "
            "WHERE is_deleted=0 AND batch_id IS NOT NULL AND batch_id <> ''"
        ) or {}
        label_rows = dao_base.query(
            "SELECT label, COUNT(*) AS n FROM jac_vision_sample "
            "WHERE is_deleted=0 AND label IS NOT NULL AND label <> '' "
            "GROUP BY label ORDER BY n DESC, label ASC",
            limit=10,
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法统计样本", detail=str(exc)) from exc
    return {
        "total": _int(row.get("total")),
        "active": _int(row.get("active")),
        "deleted": _int(row.get("deleted")),
        "normal": _int(row.get("normal")),
        "abnormal": _int(row.get("abnormal")),
        "annotated": _int(row.get("annotated")),
        "unannotated": _int(row.get("unannotated")),
        "batches": _int(batch_row.get("n")),
        "topLabels": [
            {"value": _s(r.get("label")), "count": _int(r.get("n"))}
            for r in label_rows if _s(r.get("label"))
        ],
    }


def sample_facets() -> dict[str, Any]:
    """样本筛选选项（批次、标签）。"""
    try:
        batch_rows = dao_base.query(
            "SELECT batch_id AS value, COUNT(*) AS n FROM jac_vision_sample "
            "WHERE batch_id IS NOT NULL AND batch_id <> '' "
            "GROUP BY batch_id ORDER BY n DESC, batch_id DESC",
            limit=100,
        )
        label_rows = dao_base.query(
            "SELECT label AS value, COUNT(*) AS n FROM jac_vision_sample "
            "WHERE label IS NOT NULL AND label <> '' "
            "GROUP BY label ORDER BY n DESC, label ASC",
            limit=100,
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取样本选项", detail=str(exc)) from exc
    return {
        "batches": [
            {"value": _s(r.get("value")), "count": _int(r.get("n"))}
            for r in batch_rows if _s(r.get("value"))
        ],
        "labels": [
            {"value": _s(r.get("value")), "count": _int(r.get("n"))}
            for r in label_rows if _s(r.get("value"))
        ],
    }


def batch_samples(payload: dict[str, Any], *, actor: str = "anonymous",
                  role: str = "anonymous") -> dict[str, Any]:
    """批量软删 / 恢复 / 更新样本（单次最多 200 条，逐条复用现有规则）。"""
    if not isinstance(payload, dict):
        raise bad_param("请求体必须是 JSON 对象")
    action = _s(payload.get("action")).lower()
    if action not in ("delete", "restore", "update"):
        raise bad_param("action 只能是 delete / restore / update")
    raw_ids = payload.get("sampleIds", payload.get("sample_ids"))
    if not isinstance(raw_ids, list):
        raise bad_param("sampleIds 必须是数组")
    ids: list[str] = []
    seen: set[str] = set()
    for item in raw_ids:
        sid = _s(item)
        if sid and sid not in seen:
            seen.add(sid)
            ids.append(sid)
    if not ids:
        raise bad_param("至少选择一个样本")
    if len(ids) > 200:
        raise bad_param("单次批量操作最多 200 个样本")
    update_fields: dict[str, Any] = {}
    if action == "update":
        if "sampleType" in payload or "sample_type" in payload:
            stype = _s(payload.get("sampleType", payload.get("sample_type"))).lower()
            if stype not in ("normal", "abnormal"):
                raise bad_param("sample_type 只能是 normal 或 abnormal")
            update_fields["sampleType"] = stype
        if "label" in payload:
            update_fields["label"] = _clip(_s(payload.get("label")), 128)
        if "remark" in payload:
            update_fields["remark"] = _clip(_s(payload.get("remark")), 512)
        if not update_fields:
            raise bad_param("批量更新至少需要 sampleType / label / remark 之一")
    result: dict[str, Any] = {
        "action": action, "requested": len(ids), "updated": 0, "skipped": 0,
        "notFound": [], "conflicts": [], "failed": [],
    }
    for sid in ids:
        try:
            row = _sample_row(sid)
        except Exception as exc:  # noqa: BLE001
            result["failed"].append({"sampleId": sid, "reason": f"读取失败：{type(exc).__name__}"})
            continue
        if not row:
            result["notFound"].append(sid)
            continue
        try:
            if action == "delete":
                if _int(row.get("is_deleted")):
                    result["skipped"] += 1
                    continue
                delete_sample(sid, actor=actor, role=role, purge=False)
            elif action == "restore":
                if not _int(row.get("is_deleted")):
                    result["skipped"] += 1
                    continue
                restore_sample(sid, actor=actor, role=role)
            else:
                if _int(row.get("is_deleted")):
                    result["conflicts"].append({"sampleId": sid, "reason": "样本已删除，需先恢复"})
                    continue
                update_sample(sid, dict(update_fields), actor=actor, role=role)
            result["updated"] += 1
        except ApiError as exc:
            code = int(getattr(exc, "http_status", 0) or 0)
            if code == 409:
                result["conflicts"].append({"sampleId": sid, "reason": getattr(exc, "message", str(exc))})
            elif code == 404:
                result["notFound"].append(sid)
            else:
                result["failed"].append({"sampleId": sid, "reason": getattr(exc, "message", str(exc))})
        except Exception as exc:  # noqa: BLE001
            result["failed"].append({"sampleId": sid, "reason": f"{type(exc).__name__}: {exc}"})
    _audit(entity_type="vision_sample", entity_id="batch", action=f"batch_{action}",
           after={"requested": result["requested"], "updated": result["updated"],
                  "skipped": result["skipped"], "conflicts": len(result["conflicts"]),
                  "notFound": len(result["notFound"]), "failed": len(result["failed"])},
           actor=actor, role=role)
    clear_all()
    return result


def get_sample(sample_id: str) -> dict[str, Any]:
    try:
        row = _sample_row(sample_id)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取样本", detail=str(exc)) from exc
    if not row:
        raise not_found(f"样本 {sample_id} 不存在")
    return _sample_dto(row)


def update_sample(sample_id: str, payload: dict[str, Any], *, actor: str = "anonymous",
                  role: str = "anonymous") -> dict[str, Any]:
    row = _sample_row(sample_id)
    if not row:
        raise not_found(f"样本 {sample_id} 不存在")
    if _int(row.get("is_deleted")):
        raise conflict("样本已删除，请先恢复")
    if not isinstance(payload, dict):
        raise bad_param("请求体必须是 JSON 对象")
    expected_version = payload.get("version")
    cur_version = _int(row.get("version"), 1)
    if expected_version is not None and _int(expected_version, cur_version) != cur_version:
        raise conflict("样本已被其他人修改，请刷新后重试",
                       detail={"version": cur_version})
    fields: dict[str, Any] = {}
    before = _sample_dto(row)
    if "sampleType" in payload or "sample_type" in payload:
        stype = _s(payload.get("sampleType", payload.get("sample_type"))).lower()
        if stype not in ("normal", "abnormal"):
            raise bad_param("sample_type 只能是 normal 或 abnormal")
        fields["sample_type"] = stype
    if "label" in payload:
        fields["label"] = _clip(_s(payload.get("label")), 128) or None
    if "remark" in payload:
        fields["remark"] = _clip(_s(payload.get("remark")), 512) or None
    if "annotationJson" in payload or "annotation_json" in payload:
        raw = payload.get("annotationJson", payload.get("annotation_json"))
        boxes: list[dict[str, Any]] = []
        if raw is not None and raw != "":
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except Exception as exc:  # noqa: BLE001
                    raise bad_param(f"annotationJson 不是合法 JSON：{exc}") from exc
            boxes = _parse_boxes_from_obj(raw)
        fields["annotation_json"] = _json_dump(boxes)
        fields["box_count"] = len(boxes)
        fields["labels"] = _labels_csv(boxes)
        if boxes:
            ann_path = _logical_path("samples", "annotations", f"{sample_id}.json")
            fields["annotation_path"] = ann_path
            try:
                vb.put_blob(
                    vb.OWNER_SAMPLE, sample_id, vb.KIND_ANNOTATION,
                    json.dumps(boxes, ensure_ascii=False).encode("utf-8"),
                    mime="application/json", filename=f"{sample_id}.json",
                )
            except Exception as exc:  # noqa: BLE001
                raise store_unavailable("归档库不可用，无法保存样本标注", detail=str(exc)) from exc
        else:
            # 显式清空标注时同步清除标注路径和 blob，避免 hasAnnotation 永久为 true。
            fields["annotation_path"] = None
            with contextlib.suppress(Exception):
                vb.delete_blob(vb.OWNER_SAMPLE, sample_id, vb.KIND_ANNOTATION)
    if not fields:
        return before
    fields["updated_by"] = actor
    fields["updated_at"] = _now_s()
    fields["version"] = cur_version + 1
    sets = ", ".join(f"{k} = %s" for k in fields)
    try:
        affected = dao_base.execute(
            f"UPDATE jac_vision_sample SET {sets} WHERE sample_id = %s AND version = %s",
            list(fields.values()) + [sample_id, cur_version],
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法更新样本", detail=str(exc)) from exc
    if not affected:
        raise conflict("样本已被其他人修改，请刷新后重试",
                       detail={"version": cur_version})
    _audit(entity_type="vision_sample", entity_id=sample_id, action="update",
           before=before, after=fields, actor=actor, role=role)
    clear_all()
    return get_sample(sample_id)


def delete_sample(sample_id: str, *, actor: str = "anonymous", role: str = "anonymous",
                  purge: bool = False) -> dict[str, Any]:
    row = _sample_row(sample_id)
    if not row:
        raise not_found(f"样本 {sample_id} 不存在")
    if purge:
        if _s(role) not in ("sysadmin", "admin"):
            raise role_denied("只有系统管理员可以彻底删除样本",
                              detail={"role": role, "allowed": ["sysadmin"]})
        try:
            dao_base.execute("DELETE FROM jac_vision_sample WHERE sample_id = %s", (sample_id,))
        except Exception as exc:  # noqa: BLE001
            raise store_unavailable("归档库不可用，无法彻底删除样本", detail=str(exc)) from exc
        with contextlib.suppress(Exception):
            vb.delete_blobs(vb.OWNER_SAMPLE, sample_id)
        for key in ("stored_path", "annotation_path"):
            stored = _s(row.get(key))
            if stored and not stored.startswith("db://"):
                with contextlib.suppress(Exception):
                    vs.remove_file(stored)
        _audit(entity_type="vision_sample", entity_id=sample_id, action="purge",
               before={"filename": _s(row.get("filename"))}, actor=actor, role=role)
        clear_all()
        return {"sampleId": sample_id, "purged": True}
    if _int(row.get("is_deleted")):
        return get_sample(sample_id)
    ts = _now_s()
    try:
        dao_base.execute(
            "UPDATE jac_vision_sample SET is_deleted = 1, deleted_by = %s, deleted_at = %s, "
            "updated_by = %s, updated_at = %s, version = version + 1 WHERE sample_id = %s",
            (actor, ts, actor, ts, sample_id),
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法删除样本", detail=str(exc)) from exc
    _audit(entity_type="vision_sample", entity_id=sample_id, action="delete",
           before={"isDeleted": False}, after={"isDeleted": True}, actor=actor, role=role)
    clear_all()
    return get_sample(sample_id)


def restore_sample(sample_id: str, *, actor: str = "anonymous", role: str = "anonymous") -> dict[str, Any]:
    row = _sample_row(sample_id)
    if not row:
        raise not_found(f"样本 {sample_id} 不存在")
    if not _int(row.get("is_deleted")):
        return get_sample(sample_id)
    ts = _now_s()
    try:
        dao_base.execute(
            "UPDATE jac_vision_sample SET is_deleted = 0, deleted_by = NULL, deleted_at = NULL, "
            "updated_by = %s, updated_at = %s, version = version + 1 WHERE sample_id = %s",
            (actor, ts, sample_id),
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法恢复样本", detail=str(exc)) from exc
    _audit(entity_type="vision_sample", entity_id=sample_id, action="restore",
           before={"isDeleted": True}, after={"isDeleted": False}, actor=actor, role=role)
    clear_all()
    return get_sample(sample_id)


def purge_sample(sample_id: str, *, actor: str = "anonymous", role: str = "anonymous") -> dict[str, Any]:
    """兼容入口：等价于 ``delete_sample(..., purge=True)``（仅 admin）。"""
    return delete_sample(sample_id, actor=actor, role=role, purge=True)


def get_sample_file_bytes(sample_id: str,
                          kind: str = "image") -> tuple[bytes, str, str]:
    """读取样本图片/标注文件字节：优先数据库 blob，兼容旧磁盘路径。

    返回 ``(data, filename, mime)``。
    """
    try:
        row = _sample_row(sample_id)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取样本", detail=str(exc)) from exc
    if not row:
        raise not_found(f"样本 {sample_id} 不存在")
    want_ann = _s(kind).lower() == "annotation"
    stored = _s(row.get("annotation_path")) if want_ann else _s(row.get("stored_path"))
    blob_kind = vb.KIND_ANNOTATION if want_ann else vb.KIND_IMAGE
    blob = vb.get_blob(vb.OWNER_SAMPLE, sample_id, blob_kind)
    if blob:
        if want_ann:
            name = Path(stored).name if stored else f"{sample_id}.json"
        else:
            name = _s(row.get("filename")) or f"{sample_id}.img"
        return blob["data"], name, blob["mime"] or vb.guess_mime(name, blob["data"])
    if not stored:
        raise not_found("标注文件不存在" if want_ann else "样本图片不存在")
    data = _read_legacy_file(stored)
    if data is None:
        raise not_found("标注文件不存在或已丢失" if want_ann else "样本图片不存在或已丢失")
    if want_ann:
        name = Path(stored).name
    else:
        name = _s(row.get("filename")) or Path(stored).name
    return data, name, vb.guess_mime(name, data)

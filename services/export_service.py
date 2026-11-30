# -*- coding: utf-8 -*-
"""导出服务 —— 把取数结果落成 CSV 批次，并提供清单 / 下载 / 清理。

## 目录约定（沿用已有技能的产物布局）

::

    data/exports/20261124-141522-glue-cpk/
        Pack_GlueData.csv          # UTF-8 BOM，Excel 直接打开不乱码
        Pack_GlueData.meta.json    # 列名 / 行数 / sha256 / 生成 SQL
        manifest.json              # 本批次的文件清单

``skills/fmg-mes-csv-export`` 早就在写这个布局，这不是新造的第二套。本模块只
把它**HTTP 化**，并在 manifest 里**增量**补充 ``batch`` / ``tag`` / ``created_at``
三个字段（旧批次没有这些键也照样能列出来）。

## 为什么导出不走 ``data_service.query``

``query`` 返回的是**已序列化**的 dict（``decimal`` → ``float``）。CSV 是要拿去
做二次计算和对外交付的，``decimal(18,6)`` 的扭矩一旦转 float 就丢了精度。
所以这里走 ``raw_query`` 拿原始 tuple，直接交给 ``dbkit.write_csv``。

## 批次号即目录名

批次号 = ``<YYYYmmdd-HHMMSS>[-tag]``，也就是目录名。所有路径操作都先过
:func:`_batch_dir` 的白名单校验，杜绝 ``../..`` 穿越。
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Any, Sequence

from core import paths
from core.api_errors import ApiError, ErrorCode

__all__ = [
    "EXPORT_ROOT",
    "MAX_ITEMS",
    "create_batch",
    "list_batches",
    "batch_detail",
    "resolve_file",
    "delete_batch",
    "create_single",
]

EXPORT_ROOT = paths.EXPORT_DIR

#: 一个批次最多几份 CSV。再多应该拆批次，否则下载页会变成文件列表地狱。
MAX_ITEMS = 20

#: 批次号/文件名允许的字符（保留中文，禁止 ``/`` ``\`` ``..``）。
_SAFE_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff]+$")


def _safe_segment(value: str, *, what: str) -> str:
    text = (value or "").strip()
    if not text or not _SAFE_RE.match(text) or ".." in text:
        raise ApiError(
            ErrorCode.PATH_FORBIDDEN,
            f"非法的{what}：{value!r}",
            hint="只允许字母、数字、点、下划线、连字符与中文",
        )
    return text


def _batch_dir(batch_id: str, *, must_exist: bool = True) -> Path:
    """批次号 → 目录，并校验它确实位于 ``data/exports`` 之下。"""
    safe = _safe_segment(batch_id, what="批次号")
    target = (EXPORT_ROOT / safe).resolve()
    try:
        target.relative_to(EXPORT_ROOT.resolve())
    except ValueError:  # pragma: no cover - 已被 _safe_segment 拦住
        raise ApiError(ErrorCode.PATH_FORBIDDEN, "批次目录越界", detail=str(target)) from None
    if must_exist and not target.is_dir():
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"批次不存在：{batch_id}",
            hint="GET /api/v1/exports 可列出全部批次",
        )
    return target


def _rel(path: Path) -> str:
    """给前端的相对路径（``data/exports/<batch>/<file>``）。"""
    try:
        return str(path.resolve().relative_to(paths.PROJECT_ROOT))
    except ValueError:  # pragma: no cover - 导出根一定在项目内
        return path.name


def _download_url(batch_id: str, filename: str) -> str:
    return f"/api/v1/exports/{batch_id}/files/{filename}"


def _write_manifest(dir_path: Path, batch_id: str, tag: str) -> dict[str, Any]:
    """读-改-写 ``manifest.json``，保持与 csv-export 技能兼容的形状。"""
    path = dir_path / "manifest.json"
    manifest: dict[str, Any] = {"dir": str(dir_path), "files": []}
    if path.is_file():
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {"dir": str(dir_path), "files": []}
    manifest.setdefault("files", [])
    # 增量补三个字段：旧批次重新写入时才补，不覆盖已有值
    manifest["batch"] = manifest.get("batch") or batch_id
    manifest["tag"] = manifest.get("tag") or tag
    manifest["created_at"] = manifest.get("created_at") or _stamp(dir_path.name)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def _stamp(name: str) -> str:
    """从 ``20261124-141522-tag`` 里还原 ISO 时间；认不出就给空串。"""
    match = re.match(r"^(\d{8})-(\d{6})", name or "")
    if not match:
        return ""
    date, clock = match.groups()
    return f"{date[:4]}-{date[4:6]}-{date[6:]}T{clock[:2]}:{clock[2:4]}:{clock[4:]}"


def _append_file_entry(dir_path: Path, entry: dict[str, Any]) -> None:
    """把一份 CSV 追加进 manifest（与 ``csv_export._update_manifest`` 同形状）。"""
    path = dir_path / "manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {"dir": str(dir_path), "files": []}
    data.setdefault("files", []).append(entry)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _run_item(item: dict[str, Any], *, default_max_rows: int) -> tuple[str, str, Any]:
    """执行一个导出项，返回 ``(csv 名, SQL, QueryResult)``。"""
    from services import data_service

    name = str(item.get("name") or "").strip()
    sql = str(item.get("sql") or "").strip()
    tool = str(item.get("tool") or "").strip()

    if tool and not sql:
        from services import tool_service

        try:
            generated = tool_service.invoke_tool(tool, dict(item.get("args") or {}))
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError(
                ErrorCode.BAD_PARAM,
                f"生成器执行失败：{tool}",
                detail=f"{type(exc).__name__}: {exc}",
            ) from exc
        statements = data_service.split_bundle(str(generated))
        if not statements:
            raise ApiError(
                ErrorCode.UNPROCESSABLE,
                f"生成器 {tool} 没有返回可执行 SQL",
                detail=str(generated)[:2000],
            )
        # 一个生成器可能给出多条语句，导出取第一条（要导出全部分别建导出项）
        sql = statements[0]

    if not sql:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "导出项缺少 sql 或 tool",
            hint='例如 {"name":"glue","sql":"SELECT TOP 100 * FROM Pack_GlueData"}',
        )

    max_rows = int(item.get("max_rows") or default_max_rows)
    _, result, _ = data_service.raw_query(sql, max_rows=max_rows)

    if not name:
        name = Path(re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff]+", "_", sql[:60])).name or "query"
    safe_name = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "-", name).strip(".-") or "query"
    if not safe_name.lower().endswith(".csv"):
        safe_name += ".csv"
    return safe_name, sql, result


def create_batch(
    items: Sequence[dict[str, Any]],
    *,
    tag: str = "",
    max_rows: int = 20000,
    raise_on_error: bool = False,
) -> dict[str, Any]:
    """执行一批导出项，落成 ``data/exports/<stamp>[-tag]/`` 并返回清单。

    逐项容错：某项失败（列名写错 / 超时）不影响其它项落盘，失败原因随该项返回。
    只要有一份成功，批次目录就保留 —— 前端能看到「4/5 成功」而不是整批白跑。

    ``raise_on_error=True`` 供**单文件**入口用：只有一项时「哪项失败」不重要，
    「为什么失败」才重要 —— 把 403（写操作被守卫拦住）/ 400（列名错）原样抛出，
    不要退化成 422「整批导出全部失败」这种查不出原因的兜底错误。
    """
    if not items:
        raise ApiError(ErrorCode.BAD_PARAM, "items 不能为空", hint="至少给一个 {name, sql} 项")
    if len(items) > MAX_ITEMS:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"单个批次最多 {MAX_ITEMS} 份文件",
            hint="请拆成多个批次",
        )

    from services import data_service

    safe_tag = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "-", (tag or "").strip()).strip(".-")
    dir_path = data_service.kernel().new_export_dir(safe_tag)
    batch_id = dir_path.name

    written: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    total_rows = 0

    for index, item in enumerate(items, start=1):
        label = str(item.get("name") or f"item{index}")
        try:
            filename, sql, result = _run_item(item, default_max_rows=max_rows)
        except ApiError as exc:
            if raise_on_error:
                shutil.rmtree(dir_path, ignore_errors=True)
                raise
            failed.append(
                {
                    "name": label,
                    "error": exc.message,
                    "hint": exc.hint,
                    "detail": exc.detail,
                }
            )
            continue
        except Exception as exc:  # pragma: no cover - 兜底，别让整批 500
            failed.append({"name": label, "error": f"{type(exc).__name__}: {exc}"})
            continue

        # 同名文件加序号，避免后者覆盖前者（覆盖会让「批次清单」与磁盘不一致）
        target = dir_path / filename
        if target.exists():
            target = dir_path / f"{target.stem}-{index}{target.suffix}"

        try:
            meta = data_service.kernel().write_csv(
                result.headers,
                result.rows,
                target,
                sql=sql,
                table=str(item.get("table") or ""),
                extra={"batch": batch_id, "source": item.get("tool") or "sql"},
            )
        except OSError as exc:
            failed.append({"name": label, "error": f"写入失败：{exc}"})
            continue

        total_rows += int(meta["rows"])
        entry = {
            "name": label,
            "csv": Path(meta["csv"]).name,
            "rows": meta["rows"],
            "columns": len(meta["columns"]),
            "column_names": meta["columns"],
            "bytes": meta["bytes"],
            "sha256": meta["sha256"],
            "table": meta.get("table", ""),
            "generated_at": meta["generated_at"],
            "truncated": bool(getattr(result, "truncated", False)),
            "download_url": _download_url(batch_id, Path(meta["csv"]).name),
            "path": _rel(Path(meta["csv"])),
        }
        _append_file_entry(dir_path, entry)
        written.append(entry)

    if not written:
        # 一份都没成：删掉空目录，别在 data/exports 里留垃圾
        shutil.rmtree(dir_path, ignore_errors=True)
        raise ApiError(
            ErrorCode.UNPROCESSABLE,
            "整批导出全部失败",
            hint="检查每项的 SQL 与表名",
            detail={"failed": failed},
        )

    manifest = _write_manifest(dir_path, batch_id, safe_tag)
    return {
        "batch": batch_id,
        "tag": safe_tag,
        "created_at": manifest.get("created_at", ""),
        "dir": _rel(dir_path),
        "file_count": len(written),
        "failed_count": len(failed),
        "total_rows": total_rows,
        "files": written,
        "failed": failed,
    }


def create_single(sql: str, *, tag: str = "", filename: str = "", max_rows: int = 20000) -> dict[str, Any]:
    """一条 SQL → 一份 CSV 的便捷入口（``POST /data/export``）。"""
    return create_batch(
        [{"name": filename or tag or "export", "sql": sql, "max_rows": max_rows}],
        tag=tag,
        max_rows=max_rows,
        raise_on_error=True,
    )


def _read_manifest(dir_path: Path) -> dict[str, Any]:
    path = dir_path / "manifest.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def list_batches(*, limit: int = 50) -> list[dict[str, Any]]:
    """列出导出批次（最新在前）。没有 manifest 的历史目录也列出来，标 ``legacy``。"""
    if not EXPORT_ROOT.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for dir_path in sorted(EXPORT_ROOT.iterdir(), reverse=True):
        if not dir_path.is_dir():
            continue
        manifest = _read_manifest(dir_path)
        files = manifest.get("files") or []
        csv_count = sum(1 for child in dir_path.glob("*.csv"))
        rows.append(
            {
                "batch": dir_path.name,
                "tag": manifest.get("tag", ""),
                "created_at": manifest.get("created_at") or _stamp(dir_path.name),
                "file_count": max(len(files), csv_count),
                "total_rows": sum(int(f.get("rows") or 0) for f in files),
                "total_bytes": sum(int(f.get("bytes") or 0) for f in files),
                "legacy": not bool(manifest.get("batch")),
                "dir": _rel(dir_path),
            }
        )
        if len(rows) >= limit:
            break
    return rows


def _public_manifest(batch_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """去掉绝对路径，补下载链接 —— 前端不需要知道服务器上的真实目录。"""
    files = []
    for entry in manifest.get("files") or []:
        item = dict(entry)
        csv_name = str(item.get("csv") or "")
        item.pop("dir", None)
        if csv_name:
            item["download_url"] = _download_url(batch_id, csv_name)
            item["path"] = f"data/exports/{batch_id}/{csv_name}"
        files.append(item)
    return {
        "batch": batch_id,
        "tag": manifest.get("tag", ""),
        "created_at": manifest.get("created_at") or _stamp(batch_id),
        "file_count": len(files),
        "total_rows": sum(int(f.get("rows") or 0) for f in files),
        "total_bytes": sum(int(f.get("bytes") or 0) for f in files),
        "files": files,
    }


def batch_detail(batch_id: str) -> dict[str, Any]:
    """单批次清单。没有 manifest 时按磁盘上的 CSV 现做一个只读视图。"""
    dir_path = _batch_dir(batch_id)
    manifest = _read_manifest(dir_path)
    if not manifest.get("files"):
        files = []
        for csv_path in sorted(dir_path.glob("*.csv")):
            meta = {}
            meta_path = csv_path.with_suffix(".meta.json")
            if meta_path.is_file():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    meta = {}
            files.append(
                {
                    "csv": csv_path.name,
                    "rows": meta.get("rows"),
                    "columns": len(meta.get("columns") or []),
                    "column_names": meta.get("columns") or [],
                    "bytes": csv_path.stat().st_size,
                    "sha256": meta.get("sha256", ""),
                    "table": meta.get("table", ""),
                    "generated_at": meta.get("generated_at", ""),
                }
            )
        manifest = {"dir": str(dir_path), "files": files}
    payload = _public_manifest(batch_id, manifest)
    payload["legacy"] = not bool(manifest.get("batch"))
    return payload


def resolve_file(batch_id: str, filename: str) -> Path:
    """批次内的文件名 → 绝对路径（越界/不存在都抛异常）。"""
    dir_path = _batch_dir(batch_id)
    safe = _safe_segment(filename, what="文件名")
    target = (dir_path / safe).resolve()
    try:
        target.relative_to(dir_path)
    except ValueError:
        raise ApiError(ErrorCode.PATH_FORBIDDEN, "文件路径越界", detail=str(target)) from None
    if not target.is_file():
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"文件不存在：{filename}",
            hint=f"GET /api/v1/exports/{batch_id} 可列出该批次的文件",
        )
    return target


def delete_batch(batch_id: str) -> dict[str, Any]:
    """删除整个批次目录。返回删掉的文件数与字节数（供操作日志展示）。"""
    dir_path = _batch_dir(batch_id)
    files = list(dir_path.rglob("*"))
    file_count = sum(1 for p in files if p.is_file())
    total_bytes = sum(p.stat().st_size for p in files if p.is_file())
    shutil.rmtree(dir_path)
    return {
        "batch": batch_id,
        "deleted_files": file_count,
        "freed_bytes": total_bytes,
        "deleted_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把旧磁盘上传/报告迁移到数据库文件表。

幂等：只处理 file_id 为空且 stored_path/md_path 非空的记录。
迁移前按新规则重新校验；不合规文件不写入数据库、不更新 file_id，
因此不会继续通过新接口下载。旧文件保留作人工核查。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dao import base as db  # noqa: E402
from services import file_store  # noqa: E402


def _old_path(raw: str) -> Path | None:
    text = str(raw or "").strip()
    if not text:
        return None
    p = Path(text)
    if not p.is_absolute():
        p = ROOT / p
    try:
        resolved = p.resolve(strict=True)
    except OSError:
        return None
    # 仅允许项目内旧数据目录，避免迁移脚本被诱导读取任意文件
    if not resolved.is_relative_to(ROOT):
        return None
    return resolved if resolved.is_file() else None


def migrate_attachments() -> dict[str, int]:
    out = {"migrated": 0, "failed": 0}
    rows = db.query(
        "SELECT attachment_id, stored_path FROM jac_attachment "
        "WHERE (file_id IS NULL OR file_id='') AND stored_path <> ''"
    )
    for row in rows:
        path = _old_path(row.get("stored_path"))
        if not path:
            out["failed"] += 1
            continue
        try:
            meta = file_store.store_path(path, purpose="attachment",
                                         filename=path.name.split("__", 1)[-1])
            db.execute(
                "UPDATE jac_attachment SET file_id=%s, stored_path='' WHERE attachment_id=%s",
                (meta["file_id"], row["attachment_id"]),
            )
            out["migrated"] += 1
        except Exception as exc:  # noqa: BLE001
            out["failed"] += 1
            print(f"[attachment] {row['attachment_id']} 跳过：{exc}")
    return out


def migrate_kb() -> dict[str, int]:
    out = {"migrated": 0, "failed": 0}
    rows = db.query(
        "SELECT doc_id, stored_path FROM jac_kb_document "
        "WHERE (file_id IS NULL OR file_id='') AND stored_path <> ''"
    )
    for row in rows:
        path = _old_path(row.get("stored_path"))
        if not path:
            out["failed"] += 1
            continue
        try:
            meta = file_store.store_path(path, purpose="kb",
                                         filename=path.name.split("__", 1)[-1])
            db.execute(
                "UPDATE jac_kb_document SET file_id=%s, stored_path='' WHERE doc_id=%s",
                (meta["file_id"], row["doc_id"]),
            )
            out["migrated"] += 1
        except Exception as exc:  # noqa: BLE001
            out["failed"] += 1
            print(f"[kb] {row['doc_id']} 跳过：{exc}")
    return out


def migrate_reports() -> dict[str, int]:
    out = {"migrated": 0, "failed": 0}
    rows = db.query(
        "SELECT id, md_path FROM jac_report "
        "WHERE (file_id IS NULL OR file_id='') AND md_path <> ''"
    )
    for row in rows:
        path = _old_path(row.get("md_path"))
        if not path:
            out["failed"] += 1
            continue
        try:
            meta = file_store.store_path(path, purpose="report", filename=path.name)
            db.execute(
                "UPDATE jac_report SET file_id=%s, md_path='', html_path=NULL WHERE id=%s",
                (meta["file_id"], int(row["id"])),
            )
            out["migrated"] += 1
        except Exception as exc:  # noqa: BLE001
            out["failed"] += 1
            print(f"[report] {row['id']} 跳过：{exc}")
    return out


def backfill_artifacts() -> int:
    """把会话消息里的旧报告 artifact（path）换成 reportId/fileId。"""
    rows = db.query("SELECT id, artifacts FROM jac_message WHERE artifacts IS NOT NULL", limit=100000)
    by_path: dict[str, dict] = {}
    for r in db.query("SELECT id, md_path, file_id FROM jac_report WHERE file_id <> ''"):
        if r.get("md_path"):
            by_path[str(r["md_path"])] = r
    changed = 0
    for row in rows:
        try:
            arts = json.loads(row.get("artifacts") or "[]")
        except Exception:
            continue
        if not isinstance(arts, list):
            continue
        dirty = False
        for art in arts:
            if not isinstance(art, dict):
                continue
            path = str(art.get("path") or "")
            rep = by_path.get(path)
            if rep:
                art["reportId"] = int(rep["id"])
                art["fileId"] = rep["file_id"]
                art.pop("path", None)
                dirty = True
        if dirty:
            db.execute("UPDATE jac_message SET artifacts=%s WHERE id=%s",
                       (json.dumps(arts, ensure_ascii=False), row["id"]))
            changed += 1
    return changed


def main() -> int:
    result = {
        "attachments": migrate_attachments(),
        "kb": migrate_kb(),
        "reports": migrate_reports(),
    }
    result["artifact_messages"] = backfill_artifacts()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

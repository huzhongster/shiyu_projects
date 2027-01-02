#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把视觉检测历史图片从旧本地目录回填到归档数据库（jac_vision_blob）。

背景
----
视觉检测原先把图片写在容器内 ``data/uploads/vision/...``，数据库只存相对路径。
换镜像/新建部署目录后旧文件不在新目录里，详情页就会报“原图加载失败”。

本脚本扫描 ``jac_vision_image`` / ``jac_vision_sample``，把本地仍存在的旧文件
写入 ``jac_vision_blob``（MySQL LONGBLOB / GaussDB BYTEA），之后接口优先读数据库。

用法
----
    python tools/migrate_vision_images_to_db.py --dry-run       # 只统计，不写库（默认）
    python tools/migrate_vision_images_to_db.py --apply         # 真正回填
    python tools/migrate_vision_images_to_db.py --env prod --apply
    python tools/migrate_vision_images_to_db.py --base-dir /opt/jac-paint-old --apply

``--base-dir`` 是旧部署根目录（其下应有 ``data/uploads/vision/...``）；
默认是当前项目根目录。已是 ``db://`` 的逻辑路径和已存在的 blob 会自动跳过。
旧文件如果已彻底丢失则无法恢复，只能重新上传。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _env_from_argv(argv: list[str]) -> str | None:
    for i, arg in enumerate(argv):
        if arg in ("--env", "-e") and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--env="):
            return arg.split("=", 1)[1].strip() or None
    return None


_ENV_FROM_ARGV = _env_from_argv(sys.argv[1:])


def _load_env() -> None:
    try:
        from core import config_env  # noqa: PLC0415

        config_env.bootstrap_environment(_ENV_FROM_ARGV)
    except Exception:  # noqa: BLE001 - 兜底读单个 .env
        path = ROOT / ".env"
        if path.is_file():
            for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value


_load_env()


def _resolve_legacy(base_dir: Path, stored: str) -> Path | None:
    raw = str(stored or "").strip()
    if not raw or raw.startswith("db://"):
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = base_dir / p
    return p


def _import_file(base_dir: Path, owner_type: str, owner_id: str, kind: str,
                 stored: str, filename: str, apply: bool, stats: dict[str, int],
                 errors: list[str]) -> None:
    from services import vision_blob as vb  # noqa: PLC0415

    try:
        if vb.has_blob(owner_type, owner_id, kind):
            stats["skipped"] += 1
            return
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{owner_type}/{owner_id}/{kind} 查询失败：{exc}")
        return

    path = _resolve_legacy(base_dir, stored)
    if path is None:
        stats["no_path"] += 1
        return
    if not path.is_file():
        stats["missing"] += 1
        return
    try:
        data = path.read_bytes()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{owner_type}/{owner_id}/{kind} 读取失败 {path}：{exc}")
        return
    if not data:
        stats["missing"] += 1
        return
    if not apply:
        stats["would_migrate"] += 1
        return
    try:
        vb.put_blob(owner_type, owner_id, kind, data,
                    mime=vb.guess_mime(filename or path.name, data),
                    filename=filename or path.name)
        stats["migrated"] += 1
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{owner_type}/{owner_id}/{kind} 写入失败：{exc}")


def run(base_dir: Path, apply: bool, only: str = "all") -> dict[str, Any]:
    from dao import base as dao_base  # noqa: PLC0415
    from services import vision_blob as vb  # noqa: PLC0415

    stats: dict[str, int] = {
        "migrated": 0, "would_migrate": 0, "skipped": 0,
        "missing": 0, "no_path": 0,
    }
    errors: list[str] = []
    if only in ("all", "task_image"):
        rows = dao_base.query(
            "SELECT image_id, filename, stored_path, annotated_path "
            "FROM jac_vision_image", limit=100000,
        )
        for row in rows:
            image_id = str(row.get("image_id") or "").strip()
            if not image_id:
                continue
            filename = str(row.get("filename") or "")
            _import_file(base_dir, vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ORIGINAL,
                         str(row.get("stored_path") or ""), filename,
                         apply, stats, errors)
            if str(row.get("annotated_path") or "").strip():
                _import_file(base_dir, vb.OWNER_TASK_IMAGE, image_id, vb.KIND_ANNOTATED,
                             str(row.get("annotated_path") or ""), f"{image_id}.png",
                             apply, stats, errors)
    if only in ("all", "sample"):
        rows = dao_base.query(
            "SELECT sample_id, filename, stored_path, annotation_path "
            "FROM jac_vision_sample", limit=100000,
        )
        for row in rows:
            sample_id = str(row.get("sample_id") or "").strip()
            if not sample_id:
                continue
            filename = str(row.get("filename") or "")
            _import_file(base_dir, vb.OWNER_SAMPLE, sample_id, vb.KIND_IMAGE,
                         str(row.get("stored_path") or ""), filename,
                         apply, stats, errors)
            ann = str(row.get("annotation_path") or "").strip()
            if ann:
                _import_file(base_dir, vb.OWNER_SAMPLE, sample_id, vb.KIND_ANNOTATION,
                             ann, Path(ann).name,
                             apply, stats, errors)
    return {"apply": apply, "base_dir": str(base_dir), "stats": stats, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="真正写入数据库；缺省只统计（dry-run）")
    parser.add_argument("--dry-run", action="store_true", help="显式 dry-run（默认行为）")
    parser.add_argument("--base-dir", default=str(ROOT), help="旧部署根目录（默认当前项目根）")
    parser.add_argument("--only", choices=("all", "task_image", "sample"), default="all")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--env", "-e", help="环境名 test/prod")
    args = parser.parse_args(argv)
    apply = bool(args.apply) and not bool(args.dry_run)
    try:
        result = run(Path(args.base_dir).resolve(), apply=apply, only=args.only)
    except Exception as exc:  # noqa: BLE001
        print(f"[fail] {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        st = result["stats"]
        mode = "APPLY" if apply else "DRY-RUN"
        print(f"[{mode}] base_dir={result['base_dir']}")
        print(f"  已回填={st['migrated']} 待回填(预演)={st['would_migrate']} "
              f"已有跳过={st['skipped']} 文件缺失={st['missing']} 无路径={st['no_path']}")
        if result["errors"]:
            print(f"  错误 {len(result['errors'])} 条：")
            for err in result["errors"][:20]:
                print(f"    - {err}")
        if not apply:
            print("  当前为预演模式，加 --apply 才会写入数据库。")
    return 0 if not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

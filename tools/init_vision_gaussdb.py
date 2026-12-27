#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立脚本：在 GaussDB 中创建视觉检测模块的库、Schema 和表。

特点：
  * 不依赖本项目任何其他文件，只需要安装 psycopg2：
        pip install psycopg2-binary
  * GaussDB 连接配置写死为生产值，直接执行即可。
  * 幂等：库/Schema/表/索引全部使用 IF NOT EXISTS，可重复执行，不会删除数据。
  * GaussDB 库必须为 M（MySQL）兼容模式，脚本会自动创建/校验。

用法：
    python tools/init_vision_gaussdb.py --dry-run   # 只打印 SQL 计划
    python tools/init_vision_gaussdb.py             # 生产建库建表
    python tools/init_vision_gaussdb.py --verify    # 只检查表和字段是否齐全
"""
from __future__ import annotations

import argparse
import sys
from typing import Sequence

# ═══════════════════════════════════════════════════════════════════════════
# 生产 GaussDB 连接配置（写死；换环境直接改这里）
# ═══════════════════════════════════════════════════════════════════════════
GAUSS_HOST = "10.120.35.2"
GAUSS_PORT = 8000
GAUSS_USER = "root"
GAUSS_PASSWORD = "Jqjt@2024"
GAUSS_DB = "jac_paint_agent"       # 生产 GaussDB 库名
GAUSS_ADMIN_DB = "postgres"        # 建库时连接的系统库
VISION_SCHEMA = "jac_paint_agent"  # 视觉表所在 schema
CONNECT_TIMEOUT = 15

# 视觉检测四张表 + 字段定义（GaussDB M 兼容模式）
VISION_DDL: list[str] = [
    f"CREATE SCHEMA IF NOT EXISTS {VISION_SCHEMA}",
    f"SET search_path TO {VISION_SCHEMA}, public",
    # ── jac_vision_task ──
    """CREATE TABLE IF NOT EXISTS jac_vision_task (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  task_id       VARCHAR(48)   NOT NULL,
  status        VARCHAR(16)   NOT NULL DEFAULT 'queued',
  total         INT           NOT NULL DEFAULT 0,
  done          INT           NOT NULL DEFAULT 0,
  ok_count      INT           NOT NULL DEFAULT 0,
  ng_count      INT           NOT NULL DEFAULT 0,
  failed_count  INT           NOT NULL DEFAULT 0,
  threshold     DECIMAL(5,4)  NOT NULL DEFAULT 0.5000,
  operator      VARCHAR(64)   NULL,
  error         VARCHAR(512)  NULL,
  created_at    TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  started_at    TIMESTAMP(3)  NULL,
  finished_at   TIMESTAMP(3)  NULL
)""",
    "COMMENT ON TABLE jac_vision_task IS '视觉检测批量任务'",
    "COMMENT ON COLUMN jac_vision_task.task_id IS '任务编号 VT-YYYYMMDD-NNNN'",
    "COMMENT ON COLUMN jac_vision_task.status IS 'queued/running/completed/partial/failed/cancelled'",
    "COMMENT ON COLUMN jac_vision_task.total IS '图片总数'",
    "COMMENT ON COLUMN jac_vision_task.done IS '已处理数'",
    "COMMENT ON COLUMN jac_vision_task.ok_count IS '判定 OK 数'",
    "COMMENT ON COLUMN jac_vision_task.ng_count IS '判定 NG 数'",
    "COMMENT ON COLUMN jac_vision_task.failed_count IS '失败数'",
    "COMMENT ON COLUMN jac_vision_task.threshold IS '置信度阈值'",
    "COMMENT ON COLUMN jac_vision_task.operator IS '操作人'",
    "COMMENT ON COLUMN jac_vision_task.error IS '任务级错误信息'",
    """CREATE UNIQUE INDEX jac_vision_task_uk_task_id
  ON jac_vision_task (task_id)""",
    """CREATE INDEX jac_vision_task_idx_status
  ON jac_vision_task (status)""",
    """CREATE INDEX jac_vision_task_idx_created
  ON jac_vision_task (created_at)""",
    # ── jac_vision_image ──
    """CREATE TABLE IF NOT EXISTS jac_vision_image (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  image_id        VARCHAR(48)   NOT NULL,
  task_id         VARCHAR(48)   NOT NULL,
  seq             INT           NOT NULL DEFAULT 0,
  filename        VARCHAR(255)  NOT NULL,
  stored_path     VARCHAR(512)  NOT NULL,
  annotated_path  VARCHAR(512)  NULL,
  annotated_error VARCHAR(512)  NULL,
  sha256          CHAR(64)      NULL,
  bytes           BIGINT        NOT NULL DEFAULT 0,
  width           INT           NULL,
  height          INT           NULL,
  status          VARCHAR(16)   NOT NULL DEFAULT 'queued',
  verdict         VARCHAR(8)    NULL,
  boxes_json      JSON          NULL,
  box_count       INT           NOT NULL DEFAULT 0,
  max_score       DECIMAL(6,4)  NULL,
  labels          VARCHAR(512)  NULL,
  cost_ms         INT           NULL,
  error           VARCHAR(512)  NULL,
  created_at      TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  finished_at     TIMESTAMP(3)  NULL
)""",
    "COMMENT ON TABLE jac_vision_image IS '视觉检测单图结果'",
    "COMMENT ON COLUMN jac_vision_image.image_id IS '图片记录编号'",
    "COMMENT ON COLUMN jac_vision_image.task_id IS '所属任务编号'",
    "COMMENT ON COLUMN jac_vision_image.seq IS '任务内序号'",
    "COMMENT ON COLUMN jac_vision_image.filename IS '原始文件名'",
    "COMMENT ON COLUMN jac_vision_image.stored_path IS '原图相对项目根路径'",
    "COMMENT ON COLUMN jac_vision_image.annotated_path IS '标注图相对项目根路径'",
    "COMMENT ON COLUMN jac_vision_image.annotated_error IS '标注图生成失败原因'",
    "COMMENT ON COLUMN jac_vision_image.sha256 IS '原图 SHA-256'",
    "COMMENT ON COLUMN jac_vision_image.bytes IS '文件字节数'",
    "COMMENT ON COLUMN jac_vision_image.width IS '图片宽'",
    "COMMENT ON COLUMN jac_vision_image.height IS '图片高'",
    "COMMENT ON COLUMN jac_vision_image.status IS 'queued/running/success/failed'",
    "COMMENT ON COLUMN jac_vision_image.verdict IS 'OK / NG'",
    "COMMENT ON COLUMN jac_vision_image.boxes_json IS '检测框列表'",
    "COMMENT ON COLUMN jac_vision_image.box_count IS '检测框数'",
    "COMMENT ON COLUMN jac_vision_image.max_score IS '最高置信度'",
    "COMMENT ON COLUMN jac_vision_image.labels IS '标签 CSV'",
    "COMMENT ON COLUMN jac_vision_image.cost_ms IS '推理耗时毫秒'",
    "COMMENT ON COLUMN jac_vision_image.error IS '单图错误信息'",
    """CREATE UNIQUE INDEX jac_vision_image_uk_image_id
  ON jac_vision_image (image_id)""",
    """CREATE INDEX jac_vision_image_idx_task
  ON jac_vision_image (task_id, seq)""",
    """CREATE INDEX jac_vision_image_idx_status
  ON jac_vision_image (status)""",
    """CREATE INDEX jac_vision_image_idx_verdict
  ON jac_vision_image (verdict)""",
    # ── jac_vision_sample ──
    """CREATE TABLE IF NOT EXISTS jac_vision_sample (
  id               BIGINT AUTO_INCREMENT PRIMARY KEY,
  sample_id        VARCHAR(48)   NOT NULL,
  sample_type      VARCHAR(8)    NOT NULL,
  label            VARCHAR(128)  NULL,
  filename         VARCHAR(255)  NOT NULL,
  stored_path      VARCHAR(512)  NOT NULL,
  annotation_path  VARCHAR(512)  NULL,
  annotation_json  JSON          NULL,
  box_count        INT           NOT NULL DEFAULT 0,
  labels           VARCHAR(512)  NULL,
  sha256           CHAR(64)      NULL,
  bytes            BIGINT        NOT NULL DEFAULT 0,
  width            INT           NULL,
  height           INT           NULL,
  batch_id         VARCHAR(48)   NULL,
  source           VARCHAR(32)   NOT NULL DEFAULT 'upload',
  remark           VARCHAR(512)  NULL,
  is_deleted       SMALLINT      NOT NULL DEFAULT 0,
  version          INT           NOT NULL DEFAULT 1,
  created_by       VARCHAR(64)   NULL,
  updated_by       VARCHAR(64)   NULL,
  created_at       TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at       TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  deleted_by       VARCHAR(64)   NULL,
  deleted_at       TIMESTAMP(3)  NULL
)""",
    "COMMENT ON TABLE jac_vision_sample IS '视觉异常检测训练样本'",
    "COMMENT ON COLUMN jac_vision_sample.sample_id IS '样本编号'",
    "COMMENT ON COLUMN jac_vision_sample.sample_type IS 'normal / abnormal'",
    "COMMENT ON COLUMN jac_vision_sample.label IS '缺陷或类别标签'",
    "COMMENT ON COLUMN jac_vision_sample.filename IS '原始文件名'",
    "COMMENT ON COLUMN jac_vision_sample.stored_path IS '图片相对项目根路径'",
    "COMMENT ON COLUMN jac_vision_sample.annotation_path IS '标注文件相对项目根路径'",
    "COMMENT ON COLUMN jac_vision_sample.annotation_json IS '归一化后的标注框'",
    "COMMENT ON COLUMN jac_vision_sample.box_count IS '标注框数'",
    "COMMENT ON COLUMN jac_vision_sample.labels IS '标签 CSV'",
    "COMMENT ON COLUMN jac_vision_sample.sha256 IS '图片 SHA-256'",
    "COMMENT ON COLUMN jac_vision_sample.bytes IS '图片字节数'",
    "COMMENT ON COLUMN jac_vision_sample.width IS '图片宽'",
    "COMMENT ON COLUMN jac_vision_sample.height IS '图片高'",
    "COMMENT ON COLUMN jac_vision_sample.batch_id IS '上传批次号'",
    "COMMENT ON COLUMN jac_vision_sample.source IS '来源'",
    "COMMENT ON COLUMN jac_vision_sample.remark IS '备注'",
    "COMMENT ON COLUMN jac_vision_sample.is_deleted IS '1 = 软删'",
    "COMMENT ON COLUMN jac_vision_sample.version IS '乐观版本号'",
    """CREATE UNIQUE INDEX jac_vision_sample_uk_sample_id
  ON jac_vision_sample (sample_id)""",
    """CREATE INDEX jac_vision_sample_idx_type_deleted
  ON jac_vision_sample (sample_type, is_deleted)""",
    """CREATE INDEX jac_vision_sample_idx_label
  ON jac_vision_sample (label)""",
    """CREATE INDEX jac_vision_sample_idx_batch
  ON jac_vision_sample (batch_id)""",
    """CREATE INDEX jac_vision_sample_idx_created
  ON jac_vision_sample (created_at)""",
    """CREATE INDEX jac_vision_sample_idx_sha256
  ON jac_vision_sample (sha256)""",
    # ── jac_vision_blob ──
    """CREATE TABLE IF NOT EXISTS jac_vision_blob (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  owner_type  VARCHAR(16)   NOT NULL,
  owner_id    VARCHAR(48)   NOT NULL,
  kind        VARCHAR(16)   NOT NULL,
  mime        VARCHAR(64)   NOT NULL DEFAULT 'application/octet-stream',
  bytes       BIGINT        NOT NULL DEFAULT 0,
  sha256      CHAR(64)      NULL,
  data        LONGTEXT      NOT NULL,
  created_at  TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at  TIMESTAMP(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
)""",
    "COMMENT ON TABLE jac_vision_blob IS '视觉检测图片/附件存储（Base64）'",
    "COMMENT ON COLUMN jac_vision_blob.owner_type IS '归属类型：task_image / sample'",
    "COMMENT ON COLUMN jac_vision_blob.owner_id IS '归属编号：image_id 或 sample_id'",
    "COMMENT ON COLUMN jac_vision_blob.kind IS '内容类型：original/annotated/image/annotation'",
    "COMMENT ON COLUMN jac_vision_blob.mime IS 'MIME 类型'",
    "COMMENT ON COLUMN jac_vision_blob.bytes IS '内容字节数'",
    "COMMENT ON COLUMN jac_vision_blob.sha256 IS '内容 SHA-256'",
    "COMMENT ON COLUMN jac_vision_blob.data IS 'Base64 编码内容'",
    """CREATE UNIQUE INDEX jac_vision_blob_uk_owner_kind
  ON jac_vision_blob (owner_type, owner_id, kind)""",
    """CREATE INDEX jac_vision_blob_idx_owner
  ON jac_vision_blob (owner_id)""",
]

# 用于 --verify 的期望表 / 字段
EXPECTED_TABLES: dict[str, list[str]] = {
    "jac_vision_task": [
        "id", "task_id", "status", "total", "done", "ok_count", "ng_count",
        "failed_count", "threshold", "operator", "error", "created_at",
        "started_at", "finished_at",
    ],
    "jac_vision_image": [
        "id", "image_id", "task_id", "seq", "filename", "stored_path",
        "annotated_path", "annotated_error", "sha256", "bytes", "width",
        "height", "status", "verdict", "boxes_json", "box_count", "max_score",
        "labels", "cost_ms", "error", "created_at", "finished_at",
    ],
    "jac_vision_sample": [
        "id", "sample_id", "sample_type", "label", "filename", "stored_path",
        "annotation_path", "annotation_json", "box_count", "labels", "sha256",
        "bytes", "width", "height", "batch_id", "source", "remark",
        "is_deleted", "version", "created_by", "updated_by", "created_at",
        "updated_at", "deleted_by", "deleted_at",
    ],
    "jac_vision_blob": [
        "id", "owner_type", "owner_id", "kind", "mime", "bytes", "sha256",
        "data", "created_at", "updated_at",
    ],
}


def log(msg: str = "") -> None:
    print(msg, flush=True)


def _require_psycopg2():
    try:
        import psycopg2  # noqa: PLC0415
    except ImportError as exc:
        raise SystemExit(
            "缺少 psycopg2，请先安装：pip install psycopg2-binary\n"
            f"（原始错误：{exc}）"
        ) from exc
    return psycopg2


def connect(psycopg2, database: str):
    conn = psycopg2.connect(
        host=GAUSS_HOST,
        port=GAUSS_PORT,
        user=GAUSS_USER,
        password=GAUSS_PASSWORD,
        dbname=database,
        connect_timeout=CONNECT_TIMEOUT,
        client_encoding="UTF8",
    )
    conn.autocommit = True
    return conn


def ensure_m_database(psycopg2) -> None:
    """目标库不存在则创建 M 兼容库；存在则校验必须是 M 兼容模式。"""
    conn = connect(psycopg2, GAUSS_ADMIN_DB)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT datcompatibility FROM pg_database WHERE datname = %s",
            (GAUSS_DB,),
        )
        row = cur.fetchone()
        if row:
            compat = str(row[0] or "").upper()
            log(f"目标库已存在：{GAUSS_DB}（DBCOMPATIBILITY={compat or '未声明'}）")
            if compat and compat != "M":
                raise SystemExit(
                    f"目标库 {GAUSS_DB} 是 {compat} 兼容模式，本项目需要 M（MySQL）"
                    "兼容模式。\n请换库名，或确认无用后手工 DROP 再重建：\n"
                    f"  CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem;"
                )
            return

        last: Exception | None = None
        for stmt in (
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M' TEMPLATE=templatem",
            f"CREATE DATABASE {GAUSS_DB} DBCOMPATIBILITY='M'",
        ):
            try:
                cur.execute(stmt)
                log(f"✓ 已创建目标库 {GAUSS_DB}（M 兼容）")
                return
            except Exception as exc:  # noqa: BLE001 - 依次降级尝试
                last = exc
                log(f"  · 建库失败，降级重试：{exc}")
        raise SystemExit(f"创建目标库 {GAUSS_DB} 失败：{last}")
    finally:
        conn.close()


def _is_index_stmt(stmt: str) -> bool:
    upper = stmt.lstrip().upper()
    return upper.startswith("CREATE INDEX ") or upper.startswith("CREATE UNIQUE INDEX ")


def _index_name(stmt: str) -> str:
    """从 CREATE [UNIQUE] INDEX <name> ... 中截取索引名。"""
    parts = stmt.strip().split()
    if not parts:
        return ""
    if parts[0].upper() == "CREATE" and parts[1].upper() == "UNIQUE":
        return parts[3].strip('`"')
    return parts[2].strip('`"')


def _index_exists(cur, name: str) -> bool:
    """GaussDB 不支持 CREATE INDEX IF NOT EXISTS，改为先查 pg_indexes。"""
    try:
        cur.execute(
            "SELECT 1 FROM pg_indexes WHERE schemaname = %s AND indexname = %s LIMIT 1",
            (VISION_SCHEMA, name),
        )
        return cur.fetchone() is not None
    except Exception:  # noqa: BLE001 - 目录不可用时退回直接执行并靠报错判断
        return False


def _execute_create_table(cur, stmt: str) -> tuple[bool, str]:
    """建表；jac_vision_blob.data 为大文本列，按兼容性降级尝试。"""
    if "jac_vision_blob" not in stmt:
        cur.execute(stmt)
        return True, ""

    last_msg = ""
    for col_type in ("LONGTEXT", "TEXT", "CLOB"):
        candidate = stmt.replace("LONGTEXT", col_type)
        try:
            cur.execute(candidate)
            if col_type != "LONGTEXT":
                log(f"  · jac_vision_blob.data 类型降级为 {col_type}")
            return True, ""
        except Exception as exc:  # noqa: BLE001 - 尝试下一种兼容类型
            code = getattr(exc, "pgcode", "") or ""
            last_msg = f"[{code}] {str(exc).strip().replace(chr(10), ' ')}"
    return False, last_msg


def run_ddl(psycopg2) -> int:
    log("\n=== 建库 ===")
    ensure_m_database(psycopg2)

    log("\n=== 建 Schema / 表 / 索引 ===")
    conn = connect(psycopg2, GAUSS_DB)
    failed = 0
    try:
        cur = conn.cursor()
        for idx, stmt in enumerate(VISION_DDL, 1):
            first_line = stmt.splitlines()[0]
            try:
                if _is_index_stmt(stmt):
                    name = _index_name(stmt)
                    if name and _index_exists(cur, name):
                        log(f"  · 索引已存在，跳过：{name}")
                        continue
                    try:
                        cur.execute(stmt)
                    except Exception as exc:  # noqa: BLE001 - 并发/已存在时忽略
                        if "already exists" in str(exc).lower():
                            log(f"  · 索引已存在，跳过：{name}")
                            continue
                        raise
                    continue
                if stmt.lstrip().upper().startswith("CREATE TABLE"):
                    ok, err = _execute_create_table(cur, stmt)
                    if not ok:
                        failed += 1
                        log(f"  ✗ 第 {idx} 条执行失败 {err}")
                        log(f"    SQL：{first_line}")
                        continue
                    continue
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001
                code = getattr(exc, "pgcode", "") or ""
                msg = str(exc).strip().replace("\n", " ")
                log(f"  ✗ 第 {idx} 条执行失败 [{code}] {msg}")
                log(f"    SQL：{first_line}")
                failed += 1
        if not failed:
            log(f"  ✓ 视觉检测 DDL 全部执行成功（{len(VISION_DDL)} 条）")
    finally:
        conn.close()
    return failed


def verify(psycopg2) -> int:
    """只读检查视觉表与字段是否齐全。"""
    conn = connect(psycopg2, GAUSS_DB)
    bad = 0
    try:
        cur = conn.cursor()
        log("\n=== 表 / 字段检查 ===")
        for table, expected_cols in EXPECTED_TABLES.items():
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s",
                (VISION_SCHEMA, table),
            )
            existing = {str(r[0]) for r in cur.fetchall()}
            if not existing:
                log(f"  ✗ 表不存在：{VISION_SCHEMA}.{table}")
                bad += 1
                continue
            missing = [c for c in expected_cols if c not in existing]
            if missing:
                log(f"  ✗ {VISION_SCHEMA}.{table} 缺字段：{', '.join(missing)}")
                bad += 1
            else:
                log(f"  ✓ {VISION_SCHEMA}.{table}（{len(expected_cols)} 个字段齐全）")
        if bad:
            log(f"\n检查完成：{bad} 张表存在问题")
        else:
            log("\n检查完成：4 张视觉表及字段全部齐全")
        return 1 if bad else 0
    finally:
        conn.close()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="在 GaussDB 中创建视觉检测模块的库、Schema、表和字段（配置写死）",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="只打印将要执行的 SQL，不连接数据库")
    p.add_argument("--verify", action="store_true",
                   help="只检查视觉表和字段是否齐全，不建表")
    args = p.parse_args(argv)
    if args.dry_run and args.verify:
        p.error("--dry-run 与 --verify 只能二选一")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)

    if args.dry_run:
        log(f"目标库：{GAUSS_DB} @ {GAUSS_HOST}:{GAUSS_PORT}")
        log(f"视觉 Schema：{VISION_SCHEMA}")
        log(f"待执行 SQL：{len(VISION_DDL)} 条\n")
        for i, stmt in enumerate(VISION_DDL, 1):
            first = stmt.splitlines()[0]
            log(f"{i:02d}. {first}")
        return 0

    psycopg2 = _require_psycopg2()
    if args.verify:
        return verify(psycopg2)

    log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
    try:
        failed = run_ddl(psycopg2)
        if failed:
            log(f"\n完成，但有 {failed} 条 SQL 执行失败，请根据上面的报错处理。")
            return 1
        return verify(psycopg2)
    except KeyboardInterrupt:
        log("\n已中断")
        return 130
    except Exception as exc:  # noqa: BLE001
        name = type(exc).__name__
        if name in ("OperationalError", "InterfaceError"):
            code = getattr(exc, "pgcode", "") or ""
            msg = str(exc).strip().replace("\n", " ")
            log(f"\n连接 GaussDB 失败：[{code}] {msg}")
            log(f"目标：{GAUSS_USER}@{GAUSS_HOST}:{GAUSS_PORT} / {GAUSS_DB}")
            log("排查：本机到目标端口是否放通（telnet 10.120.35.2 8000）、口令是否正确。")
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())

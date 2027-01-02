#!/usr/bin/env python3
"""上下游系统 8 接口例行采集 CLI。

用法：
    python upstream_etl.py --once                  # 单次执行全部 8 个接口
    python upstream_etl.py --once --api srm_process_param
    python upstream_etl.py --once --start "2026-12-01 00:00:00" --end "2026-12-01 01:00:00"
    python upstream_etl.py --once --dry-run
    python upstream_etl.py --init-schema
    python upstream_etl.py --verify-schema
"""
from __future__ import annotations

import argparse
import fcntl
import logging
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import client as client_mod  # noqa: E402
from src import config as config_mod  # noqa: E402
from src import db, schema_init, sync  # noqa: E402

LOG_DIR = ROOT / "logs"
DEFAULT_LOG_FILE = LOG_DIR / "upstream_etl.log"


def setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(formatter)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(formatter)
    root.addHandler(fh)
    root.addHandler(sh)


def acquire_lock():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = LOG_DIR / "upstream_etl.lock"
    fh = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    fh.write(f"pid={datetime.now().isoformat()}\n")
    fh.flush()
    return fh


def select_apis(cfg, keys: str | None) -> list[dict]:
    if not keys:
        return list(cfg.apis)
    wanted = [k.strip() for k in keys.split(",") if k.strip()]
    out = []
    for key in wanted:
        out.append(cfg.api(key))
    return out


def print_dry_run(cfg, apis, now: datetime, start, end) -> None:
    print(f"[dry-run] base_url={cfg.base_url or '(未配置 JAC_UPSTREAM_API_BASE_URL)'} schema={cfg.schema}")
    for api in apis:
        last_end = None
        try:
            window = sync.build_window(api, last_end, now, cfg, start=start, end=end)
        except Exception as exc:
            print(f"[dry-run] {api['key']}: 时间窗口错误 {exc}")
            continue
        token_env = api.get("token_env", "")
        token_ok = "已配置" if (cfg.raw and _has_token(api)) else f"未配置({token_env})"
        print(
            f"[dry-run] {api['key']:<28} table={api['table']:<30} "
            f"window={window['start_str']} ~ {window['end_str']} "
            f"body={api['body_style']} resp={api['resp_style']} token={token_ok}"
        )
    print("[dry-run] 未连接数据库、未调用接口；实际运行时首次窗口按 initial_backfill_days 计算。")


def _has_token(api) -> bool:
    import os

    per_api = f"JAC_UPSTREAM_TOKEN_{api['key'].upper()}"
    if os.environ.get(per_api):
        return True
    group_env = api.get("token_env", "")
    return bool(group_env and os.environ.get(group_env))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="上下游系统 8 接口例行采集")
    parser.add_argument("--once", action="store_true", help="单次执行采集后退出（由 cron/systemd 每 20 分钟触发）")
    parser.add_argument("--api", help="仅同步指定接口 key，多个用逗号分隔")
    parser.add_argument("--start", help="手动指定开始时间（YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS）")
    parser.add_argument("--end", help="手动指定结束时间（须与 --start 同时提供）")
    parser.add_argument("--dry-run", action="store_true", help="只打印配置与计划时间窗口，不连库、不调用接口")
    parser.add_argument("--env", help="用于加载 .env.<env>（默认取 JAC_ENV）")
    parser.add_argument("--init-schema", action="store_true", help="执行建表脚本")
    parser.add_argument("--verify-schema", action="store_true", help="检查 10 张表是否存在")
    parser.add_argument("--log-file", default=str(DEFAULT_LOG_FILE), help="日志文件路径")
    args = parser.parse_args(argv)

    if not (args.once or args.dry_run or args.init_schema or args.verify_schema):
        parser.print_help()
        return 0
    if (args.start is None) != (args.end is None):
        parser.error("--start 与 --end 必须同时提供")

    log_file = Path(args.log_file)
    setup_logging(log_file)
    log = logging.getLogger("upstream_etl.cli")

    try:
        cfg = config_mod.load_config(env=args.env)
    except Exception as exc:
        log.error("[配置错误] %s", exc)
        return 2
    log.info(
        "[启动] env=%s dotenv=%s schema=%s log=%s",
        args.env or "default", cfg.dotenv_files, cfg.schema, log_file,
    )

    if args.dry_run:
        try:
            apis = select_apis(cfg, args.api)
        except Exception as exc:
            log.error("[配置错误] %s", exc)
            return 2
        print_dry_run(cfg, apis, datetime.now().replace(microsecond=0), args.start, args.end)
        return 0

    lock = acquire_lock()
    if lock is None:
        log.warning("[锁冲突] 已有 upstream_etl 实例在运行，本次跳过")
        return 0

    conn = None
    try:
        try:
            db_params = cfg.db_params()
        except Exception as exc:
            log.error("[配置错误] %s", exc)
            return 2
        try:
            conn = db.connect(db_params)
        except Exception as exc:
            log.error("[数据库连接失败] host=%s db=%s err=%s", db_params.get("host"), db_params.get("dbname"), exc)
            return 2

        if args.init_schema:
            executed = schema_init.init_schema(conn, cfg.schema)
            print(f"[ok] 建表完成 schema={cfg.schema} 语句数={len(executed)}")
            return 0

        if args.verify_schema:
            status = schema_init.verify_schema(conn, cfg.schema)
            ok = True
            for table, exists in status.items():
                print(f"[{'ok' if exists else '缺失'}] {cfg.schema}.{table}")
                ok = ok and exists
            return 0 if ok else 1

        try:
            apis = select_apis(cfg, args.api)
        except Exception as exc:
            log.error("[配置错误] %s", exc)
            return 2

        client = client_mod.UpstreamClient(
            base_url=cfg.base_url,
            timeout_seconds=cfg.timeout_seconds,
            max_retries=cfg.max_retries,
            backoff_base=cfg.backoff_base,
            backoff_max=cfg.backoff_max,
        )
        now = datetime.now().replace(microsecond=0)
        log.info(
            "[开始] batch=%s apis=%d schema=%s base_url=%s start=%s end=%s api_keys=%s",
            now.strftime("%Y%m%d%H%M%S"), len(apis), cfg.schema, cfg.base_url or "(未配置)",
            args.start or "(水位/回补)", args.end or "(水位/回补)", [a["key"] for a in apis],
        )
        for api in apis:
            log.info(
                "[计划] key=%s table=%s path=%s time_format=%s page_size=%s token=%s",
                api["key"], api["table"], api["path"], api.get("time_format"),
                api.get("page_size"), "已配置" if _has_token(api) else f"未配置({api.get('token_env')})",
            )
        results = sync.run_sync(conn, cfg, client, apis, now, start=args.start, end=args.end)

        failed = 0
        for r in results:
            if r["status"] != "SUCCESS":
                failed += 1
            print(
                f"[{r['status']}] {r['key']:<28} window={r.get('window_start')}~{r.get('window_end')} "
                f"pages={r.get('pages')} fetched={r.get('fetched')} inserted={r.get('inserted')} "
                f"duplicated={r.get('duplicated')} elapsed_ms={r.get('elapsed_ms')}"
                + (f" error={r.get('error')}" if r.get("error") else "")
            )
        log.info("[结束] 总数=%d 成功=%d 失败=%d", len(results), len(results) - failed, failed)
        return 0 if failed == 0 else 1
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            lock.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())

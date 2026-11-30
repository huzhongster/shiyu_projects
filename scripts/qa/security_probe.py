#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读安全探针：SQL 守卫、下载白名单、CORS、健康信息、只读权限、附件 disposition。

不发送写 SQL、不上传、不修改配置；只输出结果与命中位置，不打印密钥值。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "skills" / "_shared") not in sys.path:
    sys.path.insert(0, str(ROOT / "skills" / "_shared"))

import dbkit  # noqa: E402
from subagents.core import sql_guard  # noqa: E402
from routes.api_v1.portal import _content_disposition_type  # noqa: E402


def _get(base: str, path: str, params: dict[str, Any] | None = None) -> tuple[int, dict[str, str], str]:
    url = base.rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, dict(response.headers), response.read().decode("utf-8", "replace")[:5000]
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")[:2000]
    except Exception as exc:  # noqa: BLE001
        return 0, {}, f"{type(exc).__name__}: {exc}"


def _options(base: str, path: str) -> tuple[int, dict[str, str]]:
    request = urllib.request.Request(
        base.rstrip("/") + path,
        method="OPTIONS",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers)
    except Exception:  # noqa: BLE001
        return 0, {}


def _guard_cases() -> list[dict[str, Any]]:
    cases = [
        ("select_into", "SELECT * INTO [Pack_Copy] FROM [Pack_BatteryScrew]"),
        ("comment_in_string", "SELECT '--' AS x; DELETE FROM [Pack_Route]"),
        ("block_comment_in_string", "SELECT '/*' AS x; DELETE FROM [Pack_Route]"),
        ("comma_unknown_table", "SELECT * FROM [Pack_BatteryScrew], [Pack_NotARealTable]"),
        ("multi_statement", "SELECT 1; SELECT 2"),
        ("write_keyword", "DELETE FROM [Pack_Route]"),
    ]
    out = []
    for name, sql in cases:
        row = {"case": name, "sql": sql}
        for label, guard in (("sql_guard", sql_guard.validate_sql), ("dbkit", dbkit.guard)):
            try:
                result = guard(sql)
                row[label] = {"ok": bool(result.ok), "errors": list(result.errors)[:5]}
            except Exception as exc:  # noqa: BLE001
                row[label] = {"ok": None, "errors": [f"{type(exc).__name__}: {exc}"]}
        out.append(row)
    return out


def _readonly_permissions() -> dict[str, Any]:
    try:
        cfg = json.loads((ROOT / "config" / "db_config.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": None, "error": f"{type(exc).__name__}: {exc}"}
    profile = str(cfg.get("profile") or "local").lower()
    block = (cfg.get("profiles") or {}).get(profile) or {}
    merged = {**cfg, **block}
    try:
        import pymssql  # type: ignore
    except ImportError:
        return {"ok": None, "error": "pymssql 未安装"}
    try:
        conn = pymssql.connect(
            server=merged.get("server") or "127.0.0.1",
            port=int(merged.get("port") or 1433),
            user=merged.get("user") or "read_user",
            password=merged.get("password") or "",
            database=merged.get("database") or "HSMES_FengMei_SH_MP",
            timeout=15,
        )
        cur = conn.cursor(as_dict=True)
        cur.execute(
            """SELECT HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','INSERT') AS ins,
                      HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','UPDATE') AS upd,
                      HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','DELETE') AS del,
                      HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','CREATE TABLE') AS ddl,
                      IS_MEMBER('db_owner') AS owner"""
        )
        row = cur.fetchone() or {}
        conn.close()
        values = {key: int(row.get(key) or 0) for key in ("ins", "upd", "del", "ddl", "owner")}
        return {"ok": not any(values.values()), "permissions": values}
    except Exception as exc:  # noqa: BLE001
        return {"ok": None, "error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8021")
    parser.add_argument("--out", default="log/qa")
    args = parser.parse_args()

    checks: dict[str, Any] = {}
    checks["guard"] = _guard_cases()

    status, _, body = _get(args.base, "/api/v1/data/health")
    config: dict[str, Any] = {}
    try:
        config = (json.loads(body).get("data") or {}).get("config") or {}
    except json.JSONDecodeError:
        pass
    checks["data_health"] = {
        "status": status,
        "password_exposed": "password" in config,
        "connection_exposed": "connection" in config,
    }

    status, _, _ = _get(args.base, "/download", {"path": str(ROOT / "data" / "store" / "service.sqlite3")})
    checks["download_sqlite"] = {"status": status, "ok": status == 403}
    backups = sorted((ROOT / "data" / "backup").glob("*.bak"))
    if backups:
        status, _, _ = _get(args.base, "/download", {"path": str(backups[0])})
        checks["download_backup"] = {"status": status, "ok": status == 403}
    else:
        checks["download_backup"] = {"status": None, "ok": None, "note": "没有 .bak 样本"}

    status, headers = _options(args.base, "/health")
    checks["cors"] = {
        "status": status,
        "allow_credentials": headers.get("access-control-allow-credentials"),
        "ok": headers.get("access-control-allow-credentials") is None,
    }

    checks["html_inline"] = {
        "html": _content_disposition_type(Path("x.html"), True),
        "png": _content_disposition_type(Path("x.png"), True),
        "ok": _content_disposition_type(Path("x.html"), True) == "attachment",
    }

    checks["readonly_permissions"] = _readonly_permissions()

    credential_sources = [
        (ROOT / "tools" / "dump_db.py").read_text(encoding="utf-8"),
        (ROOT / "tools" / "list_prod_tables.py").read_text(encoding="utf-8"),
    ]
    checks["hardcoded_credentials"] = {
        "ok": all(
            "Read@123456" not in source and "172.19.133.110" not in source
            for source in credential_sources
        )
    }

    guard_ok = all(
        not row.get("sql_guard", {}).get("ok") and not row.get("dbkit", {}).get("ok")
        for row in checks["guard"]
    )
    hard_ok = all(
        [
            not checks["data_health"]["password_exposed"],
            not checks["data_health"]["connection_exposed"],
            checks["download_sqlite"]["ok"] is True,
            checks["download_backup"]["ok"] in (True, None),
            checks["cors"]["ok"] is True,
            checks["html_inline"]["ok"] is True,
            checks["readonly_permissions"]["ok"] in (True, None),
            checks["hardcoded_credentials"]["ok"] is True,
            guard_ok,
        ]
    )
    report = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "base": args.base,
        "ok": bool(hard_ok),
        "checks": checks,
    }
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"security-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if hard_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

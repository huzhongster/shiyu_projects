# -*- coding: utf-8 -*-
"""数据服务 —— 把「只读取数」包装成**结构化**结果，供前端直接渲染。

## 为什么需要这一层

在本次改动之前，项目里所有带数据的 HTTP 接口返回的都是**文本**：

* ``/api/v1/trace/pack``、``/api/v1/queries/oee`` → SQL 文本（连执行都没有）
* 工具层（``run_readonly_sql`` 等）→ Markdown 表格字符串

前端因此没法画图、没法排序、没法分页，只能把字符串原样贴出来。这一层把
「执行器返回的 tuple + headers」转成 ``{columns, column_types, rows}``，
让所有页面都能拿结构化数据。

## 复用而非重写

真正干活的是两个既有实现，本模块**不重新实现**取数逻辑：

* ``skills/_shared/dbkit.py`` —— 只读守卫 + 连接 + ``QueryResult``（含 latency/driver）
* ``subagents/core/tooling.py`` —— ``build_*`` 系列的 fenced SQL 提取

``dbkit`` 是 ``skills/_shared`` 下的**扁平模块**（不是包），必须先把它所在目录
置入 ``sys.path``。这件事只在本模块的一处做，别在其它地方再插一次。
"""
from __future__ import annotations

import re
import sys
import time
from typing import Any, Iterable, Sequence

from core import paths
from core.api_errors import ApiError, ErrorCode
from core.serialization import result_payload

__all__ = [
    "MAX_ROWS_DEFAULT",
    "MAX_ROWS_CAP",
    "ensure_shared_path",
    "available",
    "kernel",
    "raw_query",
    "query",
    "split_bundle",
    "run_bundle",
    "run_tool_bundle",
    "profile_columns",
    "sample",
    "table_columns",
]

MAX_ROWS_DEFAULT = 1000
MAX_ROWS_CAP = 20000

#: 一批 bundle 里最多执行多少条语句，防止一个生成器返回上百条把库打满。
MAX_BUNDLE_STATEMENTS = 30

#: ``build_*`` 工具返回的 fenced 代码块：```sql ... ``` 或 ``` ... ```
_FENCE_RE = re.compile(r"```(?:sql)?[ \t]*\r?\n(.*?)```", re.S | re.I)


def ensure_shared_path() -> None:
    """把 ``skills/_shared`` 置入 ``sys.path``（幂等）。"""
    shared = str(paths.SKILL_SHARED_DIR)
    if shared not in sys.path:
        sys.path.insert(0, shared)


def _dbkit() -> Any:
    """延迟导入 ``dbkit``。

    延迟是必要的：``core.paths`` 只把仓库根置入 ``sys.path``，而 ``dbkit`` 住在
    ``skills/_shared`` 下。导入本模块时若环境没装驱动也不该失败 —— 只有真正要
    取数时才需要它。
    """
    ensure_shared_path()
    try:
        import dbkit  # noqa: PLC0415 - 必须在路径置入之后
    except ImportError as exc:  # pragma: no cover - 路径问题属于环境故障
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "取数内核不可用（skills/_shared/dbkit.py 导入失败）",
            hint="确认仓库完整，且 skills/_shared 目录存在",
            detail=str(exc),
        ) from exc
    return dbkit


def kernel() -> Any:
    """公开的取数内核（``dbkit`` 模块本身）。

    导出层需要 ``write_csv`` / ``new_export_dir``，它们与取数共用同一套配置与
    连接参数，所以别去另找一个入口。
    """
    return _dbkit()


def available() -> dict[str, Any]:
    """数据库可用性探针（**不含口令/连接串**），供 ``/data/health`` 与降级提示用。"""
    kit = _dbkit()
    return {
        "configured": kit.has_db(),
        "drivers": kit.drivers(),
        "reason": kit.reason_unavailable(),
        "config": {
            key: value
            for key, value in kit.db_config().items()
            if key not in {"password", "connection"}
        },
    }


def _raise_unavailable(detail: str) -> None:
    raise ApiError(
        ErrorCode.STORE_UNAVAILABLE,
        "数据库不可用",
        hint="检查 /health?deep=1 的 db 段，或确认 config/db_config.json 的口令",
        detail=detail,
    )


def raw_query(sql: str, *, max_rows: int = MAX_ROWS_DEFAULT) -> tuple[Any, Any, Any]:
    """执行一条只读 SELECT，返回 ``(dbkit, QueryResult, guard)`` —— **原始值**。

    单独暴露给导出层用：CSV 里 ``decimal(18,6)`` 的扭矩不能先转 float 再写盘
    （会丢精度），所以导出走这里拿原始 tuple，而不是走 :func:`query` 的序列化结果。
    守卫与错误映射和 :func:`query` 完全一致。
    """
    kit = _dbkit()
    text = (sql or "").strip()
    if not text:
        raise ApiError(ErrorCode.BAD_PARAM, "SQL 为空", hint="传一条 SELECT 或 WITH")

    check = kit.guard(text)
    if not check.ok:
        raise ApiError(
            ErrorCode.SQL_FORBIDDEN,
            "SQL 未通过只读守卫",
            hint="只允许单条 SELECT / WITH；表名必须存在于字典中",
            detail={"errors": check.errors, "warnings": check.warnings},
        )

    limit = max(1, min(int(max_rows or MAX_ROWS_DEFAULT), MAX_ROWS_CAP))
    try:
        result = kit.query(text, max_rows=limit)
    except Exception as exc:  # DbNotAvailable 及其它连接异常
        _raise_unavailable(f"{type(exc).__name__}: {exc}")

    if not result.ok:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "查询执行失败",
            hint="检查列名/表名与 WHERE 条件；可用 /api/v1/catalog/tables/{table} 查真实列",
            detail={"message": result.message, "warnings": check.warnings},
        )
    return kit, result, check


def query(
    sql: str,
    *,
    max_rows: int = MAX_ROWS_DEFAULT,
    title: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """执行一条只读 SELECT，返回结构化结果。

    失败分三类，映射到不同的错误码（前端据此决定是提示改 SQL 还是提示环境问题）：

    * 守卫拒绝 → 403 ``SQL_FORBIDDEN``（SQL 不合规，可修）
    * 执行报错 → 400 ``BAD_PARAM``（列名写错之类，可修）
    * 环境不可用 → 503 ``STORE_UNAVAILABLE``（不是用户的问题）
    """
    _, result, check = raw_query(sql, max_rows=max_rows)
    return result_payload(
        result.headers,
        result.rows,
        truncated=result.truncated,
        latency_ms=result.latency_ms,
        driver=result.driver,
        title=title or None,
        warnings=check.warnings,
        sql=(sql or "").strip(),
        **extra,
    )


def split_bundle(text: str) -> list[str]:
    """把 ``build_*`` 工具返回的 Markdown 拆成可执行语句列表。

    生成器的一个 fenced 代码块里可能有多条 SELECT（不同用途的独立清单），
    ``check_fenced_sql`` 也是按 ``;`` 逐条校验的 —— 这里保持同一语义。
    没有 fenced 块时，退化为「整段文本按 ``;`` 拆」。
    """
    blocks = _FENCE_RE.findall(text or "")
    if not blocks:
        blocks = [text or ""]
    statements: list[str] = []
    for block in blocks:
        for chunk in block.split(";"):
            statement = chunk.strip()
            if statement and not statement.startswith("--"):
                statements.append(statement)
    # 去掉纯注释行之后剩下的才算语句
    cleaned: list[str] = []
    for statement in statements:
        body = "\n".join(
            line for line in statement.splitlines() if not line.strip().startswith("--")
        ).strip()
        if body:
            cleaned.append(body)
    return cleaned


def run_bundle(
    statements: Sequence[str],
    *,
    max_rows: int = MAX_ROWS_DEFAULT,
    stop_on_error: bool = False,
) -> dict[str, Any]:
    """依次执行一批语句，逐条返回结果或错误，**一条失败不影响其余**。

    「部分成功」是这类批量接口的常态（某个子查询的列名可能被字典版本漂移影响），
    所以默认 ``stop_on_error=False``，并把失败原因随该条语句一起返回，
    让前端能显示「3/5 条成功」而不是整页报错。
    """
    items: list[dict[str, Any]] = []
    total_rows = 0
    started = time.time()
    for index, statement in enumerate(statements, start=1):
        if index > MAX_BUNDLE_STATEMENTS:
            items.append(
                {
                    "index": index,
                    "ok": False,
                    "error": f"超过单批上限 {MAX_BUNDLE_STATEMENTS} 条，已忽略",
                    "sql": statement,
                }
            )
            continue
        try:
            payload = query(statement, max_rows=max_rows)
        except ApiError as exc:
            items.append(
                {
                    "index": index,
                    "ok": False,
                    "error": exc.message,
                    "hint": exc.hint,
                    "detail": exc.detail,
                    "sql": statement,
                }
            )
            if stop_on_error:
                break
            continue
        total_rows += int(payload["row_count"])
        items.append({"index": index, "ok": True, **payload})
        if stop_on_error and not payload["row_count"]:
            break

    ok_count = sum(1 for item in items if item.get("ok"))
    return {
        "statements": items,
        "statement_count": len(items),
        "ok_count": ok_count,
        "failed_count": len(items) - ok_count,
        "total_rows": total_rows,
        "elapsed_ms": int((time.time() - started) * 1000),
    }


def run_tool_bundle(
    tool_name: str,
    args: dict[str, Any] | None = None,
    *,
    max_rows: int = MAX_ROWS_DEFAULT,
    stop_on_error: bool = False,
) -> dict[str, Any]:
    """调用一个 ``build_*`` 生成器，提取其中的 SQL 并**真正执行**。

    这是把 54 个「只会拼 SQL」的工具变成 54 个「能出数据」的接口的那一步。
    """
    from services import tool_service  # 局部导入避免循环

    try:
        generated = tool_service.invoke_tool(tool_name, args or {})
    except ApiError:
        raise
    except Exception as exc:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"生成器执行失败：{tool_name}",
            hint="GET /api/v1/tools 查看参数；POST /api/v1/tools/{name} 可先看它生成的 SQL",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc

    if not isinstance(generated, str):
        generated = str(generated)
    statements = split_bundle(generated)
    if not statements:
        raise ApiError(
            ErrorCode.UNPROCESSABLE,
            f"生成器 {tool_name} 没有返回任何可执行 SQL",
            hint="先用 POST /api/v1/tools/{name} 看原始输出",
            detail=generated[:2000],
        )
    result = run_bundle(statements, max_rows=max_rows, stop_on_error=stop_on_error)
    result["tool"] = tool_name
    result["args"] = args or {}
    result["generated_chars"] = len(generated)
    return result


def table_columns(table: str) -> list[dict[str, Any]]:
    """字典里的列元信息（离线，不连库）。表不存在时抛 400。"""
    kit = _dbkit()
    try:
        return kit.columns(table)
    except SystemExit as exc:  # dbkit 用 SystemExit 表示「表不存在」
        raise ApiError(
            ErrorCode.UNKNOWN_TABLE,
            f"未知表：{table}",
            hint="GET /api/v1/catalog/tables 可列出全部 92 张表",
            detail=str(exc),
        ) from None


def profile_columns(
    sql: str,
    *,
    max_rows: int = MAX_ROWS_CAP,
    top_values: int = 5,
) -> dict[str, Any]:
    """跑一条查询并做逐列画像（非空率/去重数/是否常量/数值范围）。

    直接复用 ``dbkit.column_profile`` —— 「常量列」与「全空列」是数据源根本没
    采集的强信号，不能让调用方把这些列当成真实的 0。
    """
    kit = _dbkit()
    payload = query(sql, max_rows=max_rows)
    rows = [[record[col] for col in payload["columns"]] for record in payload["rows"]]
    profile = kit.column_profile(payload["columns"], rows)
    for item in profile:
        item["top_values"] = item.get("top_values", [])[:top_values]
    constants = [item["column"] for item in profile if item.get("constant")]
    empty = [item["column"] for item in profile if item.get("all_null")]
    return {
        "row_count": payload["row_count"],
        "truncated": payload["truncated"],
        "latency_ms": payload["latency_ms"],
        "driver": payload["driver"],
        "columns": profile,
        "constant_columns": constants,
        "all_null_columns": empty,
        "sql": payload["sql"],
    }


def sample(table: str, n: int = 20, *, order_by: str = "") -> dict[str, Any]:
    """取一张表的样本行 + 列元信息（前端「看一眼数据长什么样」）。"""
    kit = _dbkit()
    limit = max(1, min(int(n or 20), 500))
    try:
        result = kit.sample(table, n=limit, order_by=order_by)
    except SystemExit as exc:
        raise ApiError(
            ErrorCode.UNKNOWN_TABLE,
            f"未知表：{table}",
            hint="GET /api/v1/catalog/tables 可列出全部 92 张表",
            detail=str(exc),
        ) from None
    except Exception as exc:
        _raise_unavailable(f"{type(exc).__name__}: {exc}")

    if not result.ok:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "取样失败",
            detail={"message": result.message},
        )
    payload = result_payload(
        result.headers,
        result.rows,
        truncated=result.truncated,
        latency_ms=result.latency_ms,
        driver=result.driver,
        table=table,
    )
    try:
        payload["table_meta"] = {
            "table": table,
            "is_log_table": kit.is_log_table(table),
            "columns": kit.columns(table),
            "numeric_columns": kit.numeric_columns(table),
            "time_columns": kit.time_columns(table),
        }
    except SystemExit:
        payload["table_meta"] = {"table": table, "columns": []}
    return payload

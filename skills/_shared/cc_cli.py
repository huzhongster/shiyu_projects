# -*- coding: utf-8 -*-
"""所有 cc-* 技能脚本共用的命令行脚手架（格式化 / 落盘 / 参数）。

存在的意义是把「表格怎么排版、CSV 注释怎么写、JSON 怎么序列化、结果落到哪」
这类重复代码收在一处，避免 9 个技能里的 30 多个脚本各写一份，各错各的。

典型用法::

    from cc_cli import add_format_args, emit, die, note

    ap = argparse.ArgumentParser(...)
    add_format_args(ap)
    args = ap.parse_args()
    emit(rows, HEADERS, fmt=args.fmt, out=args.out,
         title="点位列表", notes=["时间窗：2026-08-01"])
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

FORMATS = ("md", "csv", "json", "table")


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------
def add_format_args(ap: argparse.ArgumentParser, *, default: str = "md",
                    extra: Sequence[str] = ()) -> None:
    """加 ``--fmt`` / ``--out``。``extra`` 用于追加技能私有的输出格式（如 flux）。"""
    ap.add_argument("--fmt", choices=tuple(FORMATS) + tuple(extra), default=default,
                    help=f"输出格式，默认 {default}")
    ap.add_argument("--out", metavar="PATH",
                    help="结果写入文件（默认打印到标准输出；相对路径按当前目录解析）")


def add_window_args(ap: argparse.ArgumentParser, *,
                    required: bool = False) -> None:
    g = ap.add_argument_group("时间窗")
    g.add_argument("--start", metavar="T", required=required,
                   help="起始时间：-24h / 2026-08-01 / '2026-08-01 08:00:00' / RFC3339")
    g.add_argument("--stop", metavar="T",
                   help="结束时间（默认现在；本项目数据在 2026-08-01，通常要显式给）")


# ---------------------------------------------------------------------------
# 值归一化
# ---------------------------------------------------------------------------
def jsonable(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Path):
        return str(v)
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    return v


def cell(v: Any) -> str:
    """Markdown 单元格安全文本：空值补 —、转义竖线、压掉换行。"""
    if v is None or v == "":
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        s = f"{v:.6g}"
        return s
    s = str(v)
    return s.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def fmt_num(v: Any, digits: int = 4) -> str:
    if v is None or v == "":
        return "—"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return f"{f:.{digits}g}"


def fmt_pct(v: Any, digits: int = 1) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return str(v)


def truncate(s: Any, width: int = 60) -> str:
    t = str(s or "")
    return t if len(t) <= width else t[: width - 1] + "…"


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------
def _render_md(rows: List[Sequence[Any]], headers: Sequence[str],
               title: Optional[str], notes: Sequence[str]) -> str:
    out: List[str] = []
    if title:
        out += [f"## {title}", ""]
    out.append("| " + " | ".join(cell(h) for h in headers) + " |")
    out.append("|" + "|".join(["---"] * len(headers)) + "|")
    if not rows:
        out.append("| " + " | ".join(["—"] * len(headers)) + " |")
    for r in rows:
        out.append("| " + " | ".join(cell(c) for c in r) + " |")
    if notes:
        out.append("")
        for n in notes:
            out.append(f"> {n}")
    return "\n".join(out) + "\n"


def _render_plain(rows: List[Sequence[Any]], headers: Sequence[str],
                  title: Optional[str], notes: Sequence[str]) -> str:
    cols = [str(h) for h in headers]
    body = [[cell(c) for c in r] for r in rows]
    widths = [len(c) for c in cols]
    for r in body:
        for i, c in enumerate(r):
            if i < len(widths):
                widths[i] = max(widths[i], len(c))
    lines: List[str] = []
    if title:
        lines += [title, "=" * min(len(title) * 2, 80), ""]
    lines.append("  ".join(cols[i].ljust(widths[i]) for i in range(len(cols))).rstrip())
    lines.append("  ".join("-" * widths[i] for i in range(len(cols))))
    for r in body:
        lines.append("  ".join(r[i].ljust(widths[i])
                               if i < len(r) else "".ljust(widths[i])
                               for i in range(len(cols))).rstrip())
    if notes:
        lines.append("")
        for n in notes:
            lines.append(f"# {n}")
    return "\n".join(lines) + "\n"


def _render_csv(rows: List[Sequence[Any]], headers: Sequence[str],
                title: Optional[str], notes: Sequence[str]) -> str:
    import io

    buf = io.StringIO()
    if title:
        buf.write(f"# {title}\n")
    for n in notes:
        buf.write(f"# {n}\n")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([str(h) for h in headers])
    for r in rows:
        w.writerow(["" if c is None else c for c in r])
    return buf.getvalue()


def render(rows: Iterable[Sequence[Any]], headers: Sequence[str], *,
           fmt: str = "md", title: Optional[str] = None,
           notes: Optional[Sequence[str]] = None) -> str:
    rows_l = [list(r) for r in rows]
    notes_l = list(notes or [])
    if fmt == "json":
        payload: Dict[str, Any] = {}
        if title:
            payload["title"] = title
        if notes_l:
            payload["notes"] = notes_l
        payload["count"] = len(rows_l)
        payload["rows"] = [dict(zip(headers, [jsonable(c) for c in r])) for r in rows_l]
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if fmt == "csv":
        return _render_csv(rows_l, headers, title, notes_l)
    if fmt == "table":
        return _render_plain(rows_l, headers, title, notes_l)
    return _render_md(rows_l, headers, title, notes_l)


def emit(rows: Iterable[Sequence[Any]], headers: Sequence[str], *,
         fmt: str = "md", out: Optional[str] = None,
         title: Optional[str] = None,
         notes: Optional[Sequence[str]] = None) -> Optional[Path]:
    """渲染并输出；``out`` 非空时写文件并回显路径到 stderr，返回 Path。"""
    text = render(rows, headers, fmt=fmt, title=title, notes=notes)
    if out:
        p = Path(out).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"[written] {p}", file=sys.stderr)
        return p
    sys.stdout.write(text)
    return None


def emit_object(obj: Any, *, fmt: str = "json", out: Optional[str] = None,
                title: Optional[str] = None) -> Optional[Path]:
    """输出单个对象（详情类结果，如点位全部字段）。"""
    if fmt == "json":
        text = json.dumps(jsonable(obj), ensure_ascii=False, indent=2) + "\n"
    elif fmt == "md":
        lines: List[str] = []
        if title:
            lines += [f"## {title}", ""]
        for k, v in obj.items():
            if isinstance(v, (dict, list, tuple)):
                lines.append(f"- **{k}**：")
                for sub in _flatten(v):
                    lines.append(f"  - {sub}")
            else:
                lines.append(f"- **{k}**：{cell(v)}")
        text = "\n".join(lines) + "\n"
    else:  # csv / table → 转成两列表
        rows = [[k, cell(v)] for k, v in obj.items()]
        return emit(rows, ["字段", "值"], fmt=fmt, out=out, title=title)
    if out:
        p = Path(out).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"[written] {p}", file=sys.stderr)
        return p
    sys.stdout.write(text)
    return None


def _flatten(v: Any, prefix: str = "") -> List[str]:
    out: List[str] = []
    if isinstance(v, dict):
        for k, x in v.items():
            if isinstance(x, (dict, list, tuple)):
                out.extend(_flatten(x, prefix=f"{k}."))
            else:
                out.append(f"{prefix}{k} = {cell(x)}")
    elif isinstance(v, (list, tuple)):
        if all(not isinstance(x, (dict, list, tuple)) for x in v):
            body = ", ".join(cell(x) for x in v) if v else "—"
            out.append(f"{prefix}[] = {body}")
        for i, x in enumerate(v):
            out.extend(_flatten(x, prefix=f"{prefix}[{i}]."))
    else:
        out.append(f"{prefix} = {cell(v)}")
    return out


# ---------------------------------------------------------------------------
# 输出约定
# ---------------------------------------------------------------------------
def note(text: str) -> None:
    """提示信息一律走 stderr，避免污染 stdout 的表格/JSON。"""
    print(f"[note] {text}", file=sys.stderr)


def warn(text: str) -> None:
    print(f"[WARN] {text}", file=sys.stderr)


def die(text: str, code: int = 2) -> "None":
    print(f"[ERROR] {text}", file=sys.stderr)
    raise SystemExit(code)


__all__ = [
    "FORMATS", "add_format_args", "add_window_args",
    "jsonable", "cell", "fmt_num", "fmt_pct", "truncate",
    "render", "emit", "emit_object",
    "note", "warn", "die",
]

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工艺文档解析内核：读 frontmatter、切章节、抽控制计划条目、抽工艺卡参数行。

为什么不用 PyYAML
-----------------
技能层的脚本一律**只依赖标准库**（同 `cc_stats.py` 的理由：技能会被 deepagents 在
受限环境里调用，不该因为一个 YAML 包缺失就整体不可用）。本仓的文档 frontmatter
全是 ``key: "value"`` 的扁平行，手写解析足够且更可控。

两种文档结构
------------
**控制计划**（`03-控制计划-DE09`、`控制计划-V09`、`控制计划-宝马G78`）::

    #### 220 / 压铸

    - **零件／过程编号**：220
    - **产品／过程规范／公差**：110±30mm
    ...

**工艺卡**（`04-1`、`04-2`、`04-6`）：四栏并排的表格::

    | 参数序号 | 参数名称 | 标准值 | 特性符号 |
    | 2 | 压射位置1 | 110±30mm |  |

两种都要抽，因为同一个参数（如 `压射位置1`）在控制计划里是「产品/过程规范」，
在工艺卡里是「标准值」，答案应当一致 —— 不一致就是 D 系列缺陷。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

# 与其余技能的内核一致：把 skills/_shared 挂上 sys.path，后续才能 import cc_cli 等
_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

#: frontmatter 定界（与 deepagents / 本仓 loader 同一套规则）
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)

#: 控制计划条目的字段行
BULLET_RE = re.compile(r"^- \*\*(?P<key>[^*]+?)\*\*\s*[：:]\s*(?P<val>.*?)\s*$")

#: 章节标题
HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>.*?)\s*$")

#: 「#### 220 / 压铸」这种条目标题
ITEM_HEAD_RE = re.compile(r"^####\s+(?P<proc>\S+)\s*/\s*(?P<name>.+?)\s*$")

#: 数字
_NUM = r"[-+]?\d+(?:\.\d+)?"

#: 带允差的标称值：110±30mm
_PM_RE = re.compile(rf"^(?P<nom>{_NUM})\s*(?:±|\+/-)\s*(?P<tol>{_NUM})\s*(?P<unit>.*)$")

#: 区间值：180-250bar / 1-4S
_RANGE_RE = re.compile(rf"^(?P<lo>{_NUM})\s*[~～\-]\s*(?P<hi>{_NUM})\s*(?P<unit>.*)$")

#: 单边限：密度≥2.63g/cm³ / K≤0.5（允许前面带量名）
_OP_RE = re.compile(
    rf"^(?P<prefix>[^≥≤<>=]*?)(?P<op>[≥≤<>]=?)(?P<val>{_NUM})\s*(?P<unit>.*)$"
)

#: 裸数值：999
_BARE_RE = re.compile(rf"^(?P<val>{_NUM})\s*(?P<unit>.*)$")


# ---------------------------------------------------------------------------
# 基础读取
# ---------------------------------------------------------------------------
def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _unquote(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def parse_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """返回 ``(meta, body)``；没有 frontmatter 时 ``meta`` 为空字典。"""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    meta: Dict[str, str] = {}
    for line in m.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in " \t":          # 嵌套结构不展开（本仓文档没有）
            continue
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        meta[key.strip()] = _unquote(val)
    return meta, text[m.end():]


def load(path: Path) -> Dict[str, Any]:
    """读一份文档 → ``{path, meta, body, lines}``。"""
    text = read_text(path)
    meta, body = parse_frontmatter(text)
    return {"path": path, "meta": meta, "body": body, "lines": text.splitlines()}


# ---------------------------------------------------------------------------
# 章节
# ---------------------------------------------------------------------------
def split_sections(lines: List[str]) -> List[Dict[str, Any]]:
    """按 1~3 级标题切段，返回 ``[{level, title, start, end}]``（行号 1-based）。"""
    out: List[Dict[str, Any]] = []
    for i, line in enumerate(lines, 1):
        m = HEADING_RE.match(line)
        if not m:
            continue
        level = len(m.group("hashes"))
        if level > 3:
            continue
        out.append({"level": level, "title": m.group("title").strip(),
                    "start": i, "end": len(lines)})
    for prev, nxt in zip(out, out[1:]):
        prev["end"] = nxt["start"] - 1
    return out


def section_of(sections: Iterable[Dict[str, Any]], line_no: int) -> str:
    """某一行所在的最近 2 级章节标题。"""
    best = ""
    for sec in sections:
        if sec["level"] <= 2 and sec["start"] <= line_no <= sec["end"]:
            best = sec["title"]
    return best


# ---------------------------------------------------------------------------
# 表格
# ---------------------------------------------------------------------------
def _cells(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _is_separator(cells: List[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells)


def iter_tables(lines: List[str]) -> List[Dict[str, Any]]:
    """抽出所有 Markdown 表格 → ``[{start, end, header, rows}]``（行号 1-based）。"""
    out: List[Dict[str, Any]] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.lstrip().startswith("|"):
            i += 1
            continue
        j = i
        block: List[str] = []
        while j < n and lines[j].lstrip().startswith("|"):
            block.append(lines[j])
            j += 1
        if len(block) >= 2:
            header = _cells(block[0])
            sep = _cells(block[1])
            if _is_separator(sep):
                rows = [_cells(b) for b in block[2:] if not _is_separator(_cells(b))]
                out.append({"start": i + 1, "end": j, "header": header, "rows": rows})
        i = j
    return out


# ---------------------------------------------------------------------------
# 控制计划条目
# ---------------------------------------------------------------------------
def iter_control_items(path: Path, *, only_control: bool = True) -> List[Dict[str, Any]]:
    """抽 ``#### 工序号 / 工序名`` + 字段列表 形式的控制计划条目。

    ``only_control=False`` 时不过滤 PFMEA 块，供 `doc_lint.py` 查“缺字段”用。
    """
    doc = load(path)
    lines = doc["lines"]
    sections = split_sections(lines)
    items: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    for i, line in enumerate(lines, 1):
        m = ITEM_HEAD_RE.match(line)
        if m:
            if cur:
                items.append(cur)
            cur = {"heading": line[5:].strip(), "proc": m.group("proc"),
                   "name": m.group("name").strip(), "line": i, "fields": {}}
            continue
        if line.startswith("#"):        # 遇到别的标题就收口
            if cur and not line.startswith("#### "):
                items.append(cur)
                cur = None
            continue
        if cur is None:
            continue
        bm = BULLET_RE.match(line)
        if bm:
            cur["fields"][bm.group("key").strip()] = bm.group("val").strip()
    if cur:
        items.append(cur)

    # PFMEA 等文档也用 `#### 220 / 标题` 开头，但字段完全不同（潜在失效模式 / RPN …）。
    # 只保留“确实是控制计划条目”的块，否则 --process 会混进大量 PFMEA 行。
    if only_control:
        items = [it for it in items if is_control_item(it["fields"])]

    for it in items:
        f = it["fields"]
        it["section"] = section_of(sections, it["line"])
        it["featureKind"] = "产品" if "产品特性" in f else ("过程" if "过程特性" in f else "")
        it["feature"] = f.get("产品特性") or f.get("过程特性") or ""
        it["spec"] = f.get("产品／过程规范／公差", "")
    return items


#: 控制计划条目里会用到的字段别名（不同版本表格列名略有差异）
FIELD_ALIASES = {
    "proc": ("零件／过程编号", "零件/过程编号", "过程编号"),
    "processName": ("过程名称／操作描述", "过程名称/操作描述"),
    "machine": ("机器、装置、夹具、工装", "机器、装置、夹具与工装"),
    "featureNo": ("特性编号",),
    "spec": ("产品／过程规范／公差", "产品/过程规范/公差"),
    "method": ("评价测量技术",),
    "sampleSize": ("样本容量",),
    "frequency": ("样本频率",),
    "control": ("控制方法",),
    "reaction": ("反应计划",),
    "owner": ("责任人",),
    "special": ("特殊特性分类",),
}


def field(fields: Dict[str, str], key: str) -> str:
    """按别名取值。"""
    for name in FIELD_ALIASES.get(key, (key,)):
        if fields.get(name):
            return fields[name]
    return ""


def is_control_item(fields: Dict[str, str]) -> bool:
    """判断一个 ``####`` 块是不是控制计划条目（而不是 PFMEA 条目）。

    指纹：有「产品／过程规范／公差」，或者同时有「特性编号」与「过程特性/产品特性」。
    """
    if field(fields, "spec"):
        return True
    has_feature = bool(fields.get("过程特性") or fields.get("产品特性"))
    return has_feature and bool(field(fields, "featureNo"))


# ---------------------------------------------------------------------------
# 工艺卡参数行
# ---------------------------------------------------------------------------
#: 参数表表头里必须出现的列名（压铸工艺卡的标形状：参数序号 / 参数名称 / 标准值 / 特性符号）
_PARAM_COLS = ("参数名称", "标准值")

#: 别的工艺卡（整形 / 冷却水 / 喷涂）用的“值列”表头特征
_VALUE_HINTS = ("标准值", "设定值", "开度范围", "范围", "值")

#: 这些列不是参数名，不能拿来当值列的左邻（注意不能放「编号」：镶块编号 是参数名）
_NOT_NAME_HINTS = ("序号", "备注", "公差", "符号", "日期")


def _is_value_col(h: str) -> bool:
    return any(x in h for x in _VALUE_HINTS)


def _is_name_col(h: str) -> bool:
    return not _is_value_col(h) and not any(x in h for x in _NOT_NAME_HINTS)


def iter_param_rows(path: Path) -> List[Dict[str, Any]]:
    """抽工艺卡参数表的行 → ``[{section, seq, name, value, symbol, line}]``。

    两种形状都吃：

    1. **标形状**：表头同时含「参数名称」和「标准值」（04-1/04-2 压铸工艺卡）；
    2. **通用形状**：值列（标准值 / 设定值 / 开度范围 …）的左邻列就是参数名列
       （04-6 的 `参数｜设定值`、`序号｜镶块编号｜标准值`，04-3 的
       `点位一｜开度范围｜点位二｜开度范围 …` 循环成对）。

    其余表（文档信息、量具、图名）不会被吃进来；结构化不了的（如 04-5 温度场
    的 `喷雾前/喷雾后/公差`）留空，由 `doc_lint.py` 报出来。
    """
    doc = load(path)
    lines = doc["lines"]
    sections = split_sections(lines)
    out: List[Dict[str, Any]] = []
    for tbl in iter_tables(lines):
        header = tbl["header"]
        sec = section_of(sections, tbl["start"])
        strict = all(any(col in h for h in header) for col in _PARAM_COLS)
        if strict:
            pairs = [(next((k for k, h in enumerate(header) if "参数名称" in h), 0),
                      next((k for k, h in enumerate(header) if "标准值" in h), 1))]
            seq_col = next((k for k, h in enumerate(header) if "序号" in h), None)
            sym_col = next((k for k, h in enumerate(header) if "特性符号" in h), None)
        else:
            pairs = [(k - 1, k) for k, h in enumerate(header)
                     if k and _is_value_col(h) and _is_name_col(header[k - 1])]
            seq_col = next((k for k, h in enumerate(header) if "序号" in h), None)
            sym_col = next((k for k, h in enumerate(header) if "特性符号" in h), None)
        if not pairs:
            continue
        for r_i, row in enumerate(tbl["rows"]):
            def get(k: Optional[int]) -> str:
                if k is None or k >= len(row):
                    return ""
                return row[k]
            for name_col, val_col in pairs:
                name = get(name_col).strip()
                if not name or name.startswith("**") or set(name) <= {"-", ":", " "}:
                    continue                # 栏内小标题（**压射参数**）或分隔行
                out.append({
                    "section": sec,
                    "seq": get(seq_col),
                    "name": name,
                    "value": get(val_col),
                    "symbol": get(sym_col),
                    "line": tbl["start"] + 2 + r_i,
                })
    return out


# ---------------------------------------------------------------------------
# 数值解析
# ---------------------------------------------------------------------------
def _clean_unit(unit: str) -> str:
    return unit.replace("@", "").strip().strip("，,。;；")


def parse_limit(raw: str) -> Dict[str, Any]:
    """把一条「规范／公差」文本解析成结构化限值。

    返回 ``{kind, raw, op, value, tol, low, high, unit}``，``kind`` 取：

    * ``nominal`` —— ``110±30mm``
    * ``range``   —— ``180-250bar`` / ``1-4S``
    * ``upper``   —— ``K≤0.5``
    * ``lower``   —— ``密度≥2.63g/cm³``
    * ``exact``   —— ``999``（无单位也归这里）
    * ``text``    —— 判不了（``1/80~160浓度1.1~1.6``、``目视``、``无浮渣``）

    **保守优先**：只要文本里有多个互不相容的数字，就落 ``text``，绝不猜。
    """
    out: Dict[str, Any] = {"raw": (raw or "").strip(), "kind": "text", "op": None,
                           "value": None, "tol": None, "low": None, "high": None,
                           "unit": "", "quantity": ""}
    s = (raw or "").strip()
    if not s:
        return out
    s = s.replace(" ", "")

    m = _PM_RE.match(s)
    if m:
        nom = float(m.group("nom"))
        tol = float(m.group("tol"))
        out.update(kind="nominal", value=nom, tol=tol,
                   low=nom - tol, high=nom + tol, unit=_clean_unit(m.group("unit")))
        return out

    # 单边限：必须“恰好一个数字 + 恰好一个比较符”，否则（如
    # “密度≥2.63，密度当量≤1.5%”）宁可判 text，也不能只取前半句
    ops = re.findall(r"[≥≤<>]", s)
    nums = re.findall(_NUM, s)
    if len(ops) == 1 and len(nums) == 1:
        m = _OP_RE.match(s)
        if m:
            op = m.group("op")
            val = float(m.group("val"))
            unit = _clean_unit(m.group("unit"))
            out.update(quantity=m.group("prefix").strip("：:，,"),
                       unit=unit, value=val)
            if op in ("≤", "<=", "<"):
                out.update(kind="upper", op="<=" if op in ("≤", "<=") else "<",
                           high=val)
            else:
                out.update(kind="lower", op=">=" if op in ("≥", ">=") else ">",
                           low=val)
            return out

    m = _RANGE_RE.match(s)
    if m:
        lo, hi = float(m.group("lo")), float(m.group("hi"))
        out.update(kind="range", low=lo, high=hi,
                   value=(lo + hi) / 2.0, unit=_clean_unit(m.group("unit")))
        return out

    # 只有「一个数字 + 单位」才当 exact；出现两个及以上数字一律判 text
    if len(nums) == 1:
        m = _BARE_RE.match(s)
        if m:
            out.update(kind="exact", value=float(m.group("val")),
                       low=float(m.group("val")), high=float(m.group("val")),
                       unit=_clean_unit(m.group("unit")))
            return out
    return out


def iter_limits(path: Path) -> List[Dict[str, Any]]:
    """把一份文档里所有可解析的限值摊平，带上出处。"""
    out: List[Dict[str, Any]] = []
    for it in iter_control_items(path):
        lim = parse_limit(it["spec"])
        out.append({"source": "controlPlan", "section": it["section"],
                    "process": it["proc"], "name": it["feature"], "line": it["line"],
                    **lim})
    for row in iter_param_rows(path):
        lim = parse_limit(row["value"])
        out.append({"source": "processCard", "section": row["section"],
                    "process": row["seq"], "name": row["name"], "line": row["line"],
                    **lim})
    return out


def doc_meta(path: Path) -> Dict[str, Any]:
    """文档身份：编号、版本、产品、日期。"""
    meta = load(path)["meta"]
    return {
        "docNo": meta.get("doc_no", ""),
        "version": meta.get("version", ""),
        "product": meta.get("product", ""),
        "updated": meta.get("updated", ""),
        "title": meta.get("title", ""),
        "category": meta.get("doc_category", ""),
    }


def iter_records(path: Path) -> List[Dict[str, Any]]:
    """把一份文档摊平成「参数/特性 → 规范值」统一记录。

    控制计划条目与工艺卡参数行产出**同一套字段**，这样查表和跨文档对照都只需一套逻辑：

    ``doc / docNo / kind / process / processName / name / raw / limit / method /
    special / sample / freq / line``

    其中 ``kind`` 是「控制计划」或「工艺卡」，``limit`` 是 :func:`parse_limit` 的结果。
    """
    meta = doc_meta(path)
    out: List[Dict[str, Any]] = []
    for it in iter_control_items(path):
        out.append({
            "doc": "", "docNo": meta["docNo"], "kind": "控制计划",
            "process": field(it["fields"], "proc") or it["proc"],
            "processName": field(it["fields"], "processName") or it["name"],
            "name": it["feature"], "raw": it["spec"],
            "limit": parse_limit(it["spec"]),
            "method": field(it["fields"], "method"),
            "special": field(it["fields"], "special"),
            "sample": field(it["fields"], "sampleSize"),
            "freq": field(it["fields"], "frequency"),
            "line": it["line"],
        })
    for row in iter_param_rows(path):
        out.append({
            "doc": "", "docNo": meta["docNo"], "kind": "工艺卡",
            "process": row["seq"], "processName": row["section"],
            "name": row["name"], "raw": row["value"],
            "limit": parse_limit(row["value"]),
            "method": "", "special": row["symbol"],
            "sample": "", "freq": "",
            "line": row["line"],
        })
    return out

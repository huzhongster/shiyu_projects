"""供应商身份归一（code / name / supplier_id 三种入口 → 统一 supplier_code）。"""
from __future__ import annotations

import re
from typing import Any, Iterable

_WS = re.compile(r"\s+")


def norm_code(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip().upper()
    if not s or s in {"NONE", "NULL", "-"}:
        return None
    return s


def norm_name(value: Any) -> str | None:
    if value is None:
        return None
    s = _WS.sub("", str(value).strip())
    return s or None


class SupplierResolver:
    """从数据行里学习 code↔name、supplier_id→code 映射，并解析每行的供应商键。

    - 优先直接 ``supplier_code``；
    - 缺失时按 ``supplier_name`` 反查；
    - 仍缺失时按 ``supplier_id`` 查 SRM 过程参数里的 supplier_id→supplier_code；
    - 都失败时保留为 ``unresolved:<label>``，不让数据丢失，同时计入 unresolved。
    """

    def __init__(self) -> None:
        self._code_by_name: dict[str, str] = {}
        self._name_by_code: dict[str, str] = {}
        self._code_by_sid: dict[str, str] = {}
        self.unresolved: dict[str, int] = {}

    def learn(self, code: Any = None, name: Any = None, supplier_id: Any = None) -> None:
        c = norm_code(code)
        n = norm_name(name)
        sid = str(supplier_id).strip() if supplier_id not in (None, "") else None
        if c and n:
            self._code_by_name.setdefault(n, c)
            self._name_by_code.setdefault(c, str(name).strip())
        if c and sid:
            self._code_by_sid.setdefault(sid, c)

    def learn_rows(self, rows: Iterable[dict[str, Any]]) -> None:
        for row in rows:
            self.learn(
                code=row.get("supplier_code"),
                name=row.get("supplier_name"),
                supplier_id=row.get("supplier_id"),
            )

    def name_for(self, code: Any) -> str | None:
        c = norm_code(code)
        return self._name_by_code.get(c) if c else None

    def resolve(self, row: dict[str, Any], *, table: str = "") -> tuple[str | None, str | None]:
        """返回 (supplier_code, display_name)。完全无法识别时返回 (unresolved 键, 名称或 None)。"""
        c = norm_code(row.get("supplier_code"))
        n_raw = row.get("supplier_name")
        n = str(n_raw).strip() if n_raw not in (None, "") else None
        if not c:
            nn = norm_name(n_raw)
            if nn and nn in self._code_by_name:
                c = self._code_by_name[nn]
        if not c and row.get("supplier_id") not in (None, ""):
            c = self._code_by_sid.get(str(row.get("supplier_id")).strip())
        if c:
            return c, self._name_by_code.get(c) or n
        label = n or (f"id={row.get('supplier_id')}" if row.get("supplier_id") not in (None, "") else "unknown")
        key = f"unresolved:{label}"
        self.unresolved[f"{table}:{label}"] = self.unresolved.get(f"{table}:{label}", 0) + 1
        return key, n

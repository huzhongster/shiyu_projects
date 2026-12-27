# -*- coding: utf-8 -*-
"""services.warning_domains —— 预警工单按业务域分表映射。

- 涂装工艺/设备/点位：``jac_warning_ticket`` / ``jac_warning_action``（现有主流程）
- 车门拧紧：``jac_tightening_warning_ticket`` / ``jac_tightening_warning_action``
- 供应商质量：``jac_supplier_warning_ticket`` / ``jac_supplier_warning_action``
- 整改超期：``jac_rectify_warning_ticket`` / ``jac_rectify_warning_action``
"""
from __future__ import annotations

from typing import Any

__all__ = [
    "PAINT_KINDS",
    "DOMAINS",
    "PIPELINE_DOMAIN",
    "domain_for_kind",
    "tables_for_kind",
    "tables_for_domain",
    "biz_type_for_domain",
    "domain_for_biz_type",
    "is_paint_kind",
    "all_ticket_tables",
]

PAINT_KINDS = ("spc", "cpk", "equipment", "ts_limit", "ts_anomaly")
SUPPLIER_KINDS = ("supplier", "supplier_spc")

DOMAINS: dict[str, dict[str, Any]] = {
    "paint": {
        "ticket_table": "jac_warning_ticket",
        "action_table": "jac_warning_action",
        "biz_type": "warning_ticket",
        "kinds": PAINT_KINDS,
        "label": "涂装工艺/设备/点位",
    },
    "tightening": {
        "ticket_table": "jac_tightening_warning_ticket",
        "action_table": "jac_tightening_warning_action",
        "biz_type": "tightening_warning_ticket",
        "kinds": ("tightening_spc",),
        "label": "车门拧紧",
    },
    "supplier": {
        "ticket_table": "jac_supplier_warning_ticket",
        "action_table": "jac_supplier_warning_action",
        "biz_type": "supplier_warning_ticket",
        "kinds": SUPPLIER_KINDS,
        "label": "供应商质量",
    },
    "rectify": {
        "ticket_table": "jac_rectify_warning_ticket",
        "action_table": "jac_rectify_warning_action",
        "biz_type": "rectify_warning_ticket",
        "kinds": ("rectify",),
        "label": "整改超期",
    },
}

PIPELINE_DOMAIN = "paint"


def _text(value: Any) -> str:
    return str(value or "").strip()


def domain_for_kind(kind: Any) -> str | None:
    key = _text(kind)
    for name, cfg in DOMAINS.items():
        if key in cfg["kinds"]:
            return name
    return None


def tables_for_kind(kind: Any) -> tuple[str, str] | None:
    name = domain_for_kind(kind)
    if not name:
        return None
    cfg = DOMAINS[name]
    return str(cfg["ticket_table"]), str(cfg["action_table"])


def tables_for_domain(domain: Any) -> tuple[str, str]:
    name = _text(domain).lower() or PIPELINE_DOMAIN
    cfg = DOMAINS.get(name) or DOMAINS[PIPELINE_DOMAIN]
    return str(cfg["ticket_table"]), str(cfg["action_table"])


def biz_type_for_domain(domain: Any) -> str:
    name = _text(domain).lower() or PIPELINE_DOMAIN
    cfg = DOMAINS.get(name) or DOMAINS[PIPELINE_DOMAIN]
    return str(cfg["biz_type"])


def domain_for_biz_type(biz_type: Any) -> str:
    key = _text(biz_type)
    for name, cfg in DOMAINS.items():
        if cfg["biz_type"] == key:
            return name
    return PIPELINE_DOMAIN


def is_paint_kind(kind: Any) -> bool:
    return _text(kind) in PAINT_KINDS


def all_ticket_tables() -> tuple[str, ...]:
    return tuple(str(cfg["ticket_table"]) for cfg in DOMAINS.values())

# -*- coding: utf-8 -*-
"""用例注册表。"""
from __future__ import annotations

from ..models import CaseSpec
from .api import API_CASE, API_SMOKE_CASE, NYI_CASE
from .auth import AUTH_CAPTCHA_CASE, AUTH_CASE, AUTH_PERMISSIONS_CASE
from .db import DB_CASE
from .env import ENV_CASE
from .func import (
    FUNC_EQUIPMENT, FUNC_IQC, FUNC_KNOWLEDGE, FUNC_RECTIFY,
    FUNC_SPC, FUNC_SUPPLIER,
)
from .perf import PERF_CASE
from .security import (
    AUDIT_CASE, RES_POLICY_CASE, SEC_CASE, SEC_CORS_CASE,
    SEC_FILE_CASE, SEC_LEAK_CASE, SEC_TRANSPORT_CASE,
)
from .write import WRITE_FMEA, WRITE_RECTIFY


def all_cases() -> list[CaseSpec]:
    specs = [
        ENV_CASE, DB_CASE, AUTH_CASE, AUTH_PERMISSIONS_CASE, AUTH_CAPTCHA_CASE,
        FUNC_SPC, FUNC_IQC, FUNC_SUPPLIER, FUNC_EQUIPMENT,
        FUNC_KNOWLEDGE, FUNC_RECTIFY,
        API_CASE, API_SMOKE_CASE, SEC_CASE, SEC_TRANSPORT_CASE,
        SEC_LEAK_CASE, SEC_CORS_CASE, SEC_FILE_CASE,
        AUDIT_CASE, RES_POLICY_CASE, NYI_CASE, PERF_CASE,
        WRITE_RECTIFY, WRITE_FMEA,
    ]
    seen: set[str] = set()
    for spec in specs:
        if spec.id in seen:
            raise RuntimeError(f"用例编号重复：{spec.id}")
        if spec.run is None:
            raise RuntimeError(f"用例 {spec.id} 未绑定执行函数")
        seen.add(spec.id)
    return specs

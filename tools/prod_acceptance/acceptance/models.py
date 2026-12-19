# -*- coding: utf-8 -*-
"""用例、检查项和结果模型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

PASS = "pass"
FAIL = "fail"
BLOCKED = "blocked"
SKIP = "skip"
NOT_DELIVERED = "not_delivered"

VERDICT_LABELS = {
    PASS: "通过",
    FAIL: "失败",
    BLOCKED: "阻塞",
    SKIP: "不适用",
    NOT_DELIVERED: "未交付",
}

SEVERITY_LABELS = {
    1: "1-致命",
    2: "2-严重",
    3: "3-一般",
    4: "4-轻微",
    5: "5-建议",
}

SEVERITY_PRIORITY = {1: "高", 2: "高", 3: "中", 4: "低", 5: "低"}

CATEGORY_LABELS = {
    "functional": "功能测试",
    "performance": "性能测试",
    "security": "安全性测试",
}

CATEGORY_SECTIONS = {
    "functional": "6.1",
    "performance": "6.2",
    "security": "6.3",
}


@dataclass(frozen=True)
class CaseSpec:
    """用例元数据。run 由注册表填充，元数据可直接进入测试报告。"""

    id: str
    name: str
    module: str
    l1: str
    l2: str
    point: str
    test_content: str
    section: str
    profiles: tuple[str, ...]
    endpoints: tuple[str, ...] = ()
    read_only: bool = True
    max_requests: int = 80
    description: str = ""
    run: Callable[..., Any] | None = None
    category: str = "functional"
    t04_section: str = ""
    c02_item: str = ""
    standard_requirement: str = ""
    priority: str = "中"

    def resolved_section(self) -> str:
        return self.t04_section or CATEGORY_SECTIONS.get(self.category, "6.1")


@dataclass
class Check:
    name: str
    status: str
    expected: str = ""
    actual: str = ""
    detail: str = ""
    severity: int = 3
    category: str = "functional"
    standard: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "expected": self.expected,
            "actual": self.actual,
            "detail": self.detail,
            "severity": self.severity,
            "severityLabel": SEVERITY_LABELS.get(self.severity, str(self.severity)),
            "category": self.category,
            "standard": self.standard,
        }


@dataclass
class Outcome:
    checks: list[Check] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    verdict_override: str | None = None
    blocked_reason: str = ""


@dataclass
class CaseResult:
    spec: CaseSpec
    verdict: str
    checks: list[Check]
    evidence: dict[str, Any]
    metrics: dict[str, Any]
    notes: list[str]
    started_at: str
    duration_ms: int
    error: str = ""
    defect_id: str = ""
    severity: int | None = None
    cleanup_errors: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.verdict == PASS

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.spec.id,
            "name": self.spec.name,
            "module": self.spec.module,
            "l1": self.spec.l1,
            "l2": self.spec.l2,
            "point": self.spec.point,
            "testContent": self.spec.test_content,
            "section": self.spec.section,
            "category": self.spec.category,
            "categoryLabel": CATEGORY_LABELS.get(self.spec.category, self.spec.category),
            "t04Section": self.spec.resolved_section(),
            "c02Item": self.spec.c02_item,
            "standardRequirement": self.spec.standard_requirement,
            "priority": self.spec.priority,
            "verdict": self.verdict,
            "verdictLabel": VERDICT_LABELS.get(self.verdict, self.verdict),
            "severity": self.severity,
            "severityLabel": SEVERITY_LABELS.get(self.severity, "") if self.severity else "",
            "defectId": self.defect_id,
            "startedAt": self.started_at,
            "durationMs": self.duration_ms,
            "checks": [c.to_dict() for c in self.checks],
            "evidence": self.evidence,
            "metrics": self.metrics,
            "notes": self.notes,
            "cleanupErrors": self.cleanup_errors,
            "error": self.error,
        }


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

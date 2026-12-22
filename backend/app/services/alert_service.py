"""告警扫描服务。

把 ``alert_rules`` 里的规则套用到某个项目（或全部项目）的关键节点数据上，
并以「upsert + 生命周期收敛」的方式写入 ``alert_items`` 表：

- 命中且已存在  → 刷新内容 / ``last_seen_at``，若此前已解决则重新置为「未处理」
- 命中但不存在  → 新建，``status='未处理'``
- 本次未命中且状态为「未处理」→ 置为「已解决」并记录 ``resolved_at``
- 状态为「已忽略」的行永不覆盖、也不自动收敛（人工干预优先）
- ``rule_code IS NULL`` 的历史硬编码行按一次性清理删除

服务本身不调度、不读系统时钟（``today`` 可注入），便于测试与回溯。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.i18n import tmsg
from app.db.models import AlertItem, utcnow
from app.i18n import Translator
from app.repositories.repositories import (
    AlertRepository, AuditRepository, DeliverableRepository, GateRepository,
    MemberRepository, ProjectRepository, TaskRepository,
)
from app.services.alert_rules import AlertCandidate, RuleContext, RULES

STATUS_OPEN = "未处理"
STATUS_IGNORED = "已忽略"
STATUS_RESOLVED = "已解决"


@dataclass
class ScanResult:
    project_ids: list[int] = field(default_factory=list)
    created: int = 0
    updated: int = 0
    resolved: int = 0
    reopened: int = 0
    cleaned: int = 0
    total_active: int = 0
    scanned_at: datetime | None = None
    by_severity: dict[str, int] = field(default_factory=dict)
    candidates: list[AlertCandidate] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "project_ids": self.project_ids,
            "created": self.created,
            "updated": self.updated,
            "resolved": self.resolved,
            "reopened": self.reopened,
            "cleaned": self.cleaned,
            "total_active": self.total_active,
            "scanned_at": (self.scanned_at or datetime.now(timezone.utc)).isoformat(),
            "by_severity": self.by_severity,
        }


class AlertScanService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.settings = get_settings()
        self.tr = Translator(db)
        self.projects = ProjectRepository(db)
        self.tasks = TaskRepository(db)
        self.deliverables = DeliverableRepository(db)
        self.gates = GateRepository(db)
        self.members = MemberRepository(db)
        self.alerts = AlertRepository(db)
        self.audit = AuditRepository(db)

    # ------------------------------------------------------------ 上下文
    def build_context(self, project, today: date) -> RuleContext:
        pid = project.id
        return RuleContext(
            today=today,
            due_soon_days=self.settings.alert_due_soon_days,
            grace_days=self.settings.alert_overdue_grace_days,
            project=project,
            tasks=self.tasks.list(pid),
            gates=self.gates.list(pid),
            deliverables=self.deliverables.list(pid),
            milestones=self.projects.milestones(pid),
            trackers=self.projects.milestones_tracker(pid),
            members=self.members.all(),
            en=self.tr.localizer(),
        )

    def evaluate(self, ctx: RuleContext) -> list[AlertCandidate]:
        """跑全部规则，按指纹去重（同一指纹取排序权重更靠前的一条）。"""
        seen: dict[str, AlertCandidate] = {}
        for rule in RULES:
            for cand in rule(ctx):
                key = cand.fingerprint
                prev = seen.get(key)
                if prev is None or cand.sort_order < prev.sort_order:
                    seen[key] = cand
        return sorted(seen.values(), key=lambda c: (c.sort_order, c.rule_code))

    # ------------------------------------------------------------ 扫描
    def scan(
        self,
        project_id: int | None = None,
        *,
        today: date | None = None,
        dry_run: bool = False,
        actor: str = "system",
    ) -> ScanResult:
        day = today or date.today()
        now = datetime.now(timezone.utc)
        result = ScanResult(scanned_at=now)

        if project_id is None:
            projects = list(self.db.scalars(_project_select()).all())
            if not projects:
                default = self.projects.get_default()
                projects = [default] if default else []
        else:
            p = self.projects.get(project_id)
            projects = [p] if p else []
        if not projects:
            return result

        for project in projects:
            result.project_ids.append(project.id)
            ctx = self.build_context(project, day)
            candidates = self.evaluate(ctx)
            result.candidates.extend(candidates)

            existing = self.alerts.fingerprints(project.id)
            hit: set[str] = set()

            for cand in candidates:
                fp = cand.fingerprint
                hit.add(fp)
                row = existing.get(fp)
                if row is None:
                    result.created += 1
                    if dry_run:
                        continue
                    self.db.add(
                        AlertItem(
                            project_id=project.id,
                            track=cand.track,
                            title=cand.title[:160],
                            detail=cand.detail,
                            title_en=cand.title_en[:160] or None,
                            detail_en=cand.detail_en[:255] or None,
                            level=cand.severity,
                            severity=cand.severity,
                            sort_order=cand.sort_order,
                            fingerprint=fp[:160],
                            rule_code=cand.rule_code,
                            source_type=cand.source_type,
                            source_ref=cand.source_ref,
                            node_date=cand.node_date,
                            days_delta=cand.days_delta,
                            owner_role=cand.owner_role,
                            status=STATUS_OPEN,
                            first_seen_at=now,
                            last_seen_at=now,
                        )
                    )
                    continue

                if row.status == STATUS_IGNORED:
                    # 人工忽略优先：只刷新最后出现时间，不覆盖内容与状态
                    if not dry_run:
                        row.last_seen_at = now
                        row.days_delta = cand.days_delta
                    result.updated += 1
                    continue

                if row.status == STATUS_RESOLVED:
                    result.reopened += 1
                    if not dry_run:
                        row.status = STATUS_OPEN
                        row.resolved_at = None
                else:
                    result.updated += 1

                if not dry_run:
                    row.track = cand.track
                    row.title = cand.title[:160]
                    row.detail = cand.detail
                    row.title_en = cand.title_en[:160] or None
                    row.detail_en = cand.detail_en[:255] or None
                    row.level = cand.severity
                    row.severity = cand.severity
                    row.sort_order = cand.sort_order
                    row.rule_code = cand.rule_code
                    row.source_type = cand.source_type
                    row.source_ref = cand.source_ref
                    row.node_date = cand.node_date
                    row.days_delta = cand.days_delta
                    row.owner_role = cand.owner_role
                    row.last_seen_at = now
                    if row.first_seen_at is None:
                        row.first_seen_at = now

            # 收敛：本次未命中且处于「未处理」的旧告警标记为已解决
            for fp, row in existing.items():
                if fp in hit or row.status != STATUS_OPEN:
                    continue
                result.resolved += 1
                if not dry_run:
                    row.status = STATUS_RESOLVED
                    row.resolved_at = now

            # 一次性清理历史硬编码告警（无 rule_code）
            legacy = self.alerts.legacy_rows(project.id)
            if legacy:
                result.cleaned += len(legacy)
                if not dry_run:
                    for row in legacy:
                        self.db.delete(row)

            if not dry_run:
                self.db.flush()
                result.total_active += self.alerts.count(project.id)

        if not dry_run:
            self.db.commit()

        counts: dict[str, int] = {}
        for cand in result.candidates:
            counts[cand.severity] = counts.get(cand.severity, 0) + 1
        result.by_severity = counts
        return result

    # ------------------------------------------------------------ 人工操作
    def acknowledge(self, alert_id: int, *, status: str, operator: str) -> AlertItem:
        """人工设置告警状态（未处理 / 已忽略 / 已解决）。"""
        from app.core.errors import NotFoundError, ValidationError

        if status not in (STATUS_OPEN, STATUS_IGNORED, STATUS_RESOLVED):
            raise ValidationError(tmsg("error.validation.alertStatusOption"))
        row = self.alerts.get(alert_id)
        if row is None:
            raise NotFoundError(tmsg("error.notFound.alert"))
        row.status = status
        row.resolved_at = utcnow() if status == STATUS_RESOLVED else None
        self.audit.log(
            actor=operator,
            action="alert_ack",
            target=row.fingerprint or str(row.id),
            detail=f"{row.title[:80]} -> {status}",
        )
        self.db.commit()
        return row

    def summary(self, project_id: int) -> dict:
        return {
            "active": self.alerts.count(project_id),
            "open": self.alerts.count(project_id, status=STATUS_OPEN),
            "ignored": self.alerts.count(project_id, status=STATUS_IGNORED),
            "resolved": self.alerts.count(project_id, status=STATUS_RESOLVED),
            "by_severity": self.alerts.group_counts(project_id, AlertItem.severity),
            "by_track": self.alerts.group_counts(project_id, AlertItem.track),
            "by_rule": self.alerts.group_counts(project_id, AlertItem.rule_code),
        }


def _project_select():
    from sqlalchemy import select

    from app.db.models import Project

    return select(Project).order_by(Project.id)

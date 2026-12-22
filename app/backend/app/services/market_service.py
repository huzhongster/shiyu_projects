"""技能市场服务：列表、搜索、统计、安装/卸载。

安装与卸载都是幂等的：重复安装返回 changed=False 而不是报错，
并发下靠 (user_id, skill_id) 唯一约束兜底。

安装/卸载同时驱动生效层（ActivationService）：装了就落盘、卸了就清干净。
生效失败只记日志并降级返回，绝不让"文件没写成功"把安装记录也一起回滚。
"""
from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import NotInstalledError, SkillNotFoundError
from app.core.logging import get_logger
from app.repositories import InstallationRepository, SkillRepository, UserRepository
from app.schemas import (
    CategoryStat,
    PriorityStat,
    SkillListResponse,
    SkillPublic,
    StatsResponse,
)
from app.services.activation_service import ActivationService

logger = get_logger("skillhub.market")


class MarketService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.skills = SkillRepository(db)
        self.installations = InstallationRepository(db)
        self.users = UserRepository(db)

    # ── 查询 ────────────────────────────────────────────────────────────
    def list_skills(
        self,
        *,
        user_id: int | None,
        q: str | None = None,
        category: str | None = None,
        priority: str | None = None,
        scope: str = "all",
        offset: int = 0,
        limit: int = 60,
        sort: str = "sequence",
    ) -> SkillListResponse:
        rows, total = self.skills.list_filtered(
            user_id=user_id,
            q=q,
            category=category,
            priority=priority,
            scope=scope,
            offset=offset,
            limit=limit,
            sort=sort,
        )
        installed_ids = self.skills.installed_skill_ids(user_id) if user_id else set()
        items = [self._to_public(s, s.id in installed_ids) for s in rows]
        return SkillListResponse(
            total=total, returned=len(items), offset=offset, limit=limit, items=items
        )

    def get_skill(self, slug: str, *, user_id: int | None) -> SkillPublic:
        skill = self.skills.get_by_slug(slug)
        if skill is None:
            raise SkillNotFoundError(f"技能 {slug} 不存在")
        installed = (
            bool(user_id) and self.installations.exists(user_id, skill.id)  # type: ignore[arg-type]
        )
        return self._to_public(skill, installed)

    def list_installed(self, *, user_id: int, limit: int = 200) -> list[SkillPublic]:
        rows = self.installations.list_skills(user_id, limit=limit)
        return [self._to_public(s, True) for s in rows]

    def stats(self, *, user_id: int | None) -> StatsResponse:
        metric_total, root_total = self.skills.totals()
        cats = self.skills.category_stats(user_id=user_id)
        prios = self.skills.priority_stats()
        installed_count = self.installations.count(user_id) if user_id else 0

        return StatsResponse(
            total_skills=self.skills.count(),
            total_categories=len(cats),
            total_metrics=metric_total,
            total_root_causes=root_total,
            installed_by_me=installed_count,
            registered_users=self.users.count(),
            categories=[
                CategoryStat(key=k, label=label, total=t, installed=i)
                for k, label, t, i in cats
            ],
            priorities=[
                PriorityStat(priority=p, total=c) for p, c in sorted(prios.items())
            ],
        )

    # ── 变更 ────────────────────────────────────────────────────────────
    def install(self, *, user_id: int, slug: str) -> tuple[bool, int, dict]:
        """返回 (changed, installed_total, activation)。

        幂等：已安装则 changed=False，但仍重新物化一次生效目录，
        这样「生效目录被手工删掉」的情况能靠再点一次安装自愈。
        """
        skill = self._require_skill(slug)
        changed = False
        if not self.installations.exists(user_id, skill.id):
            try:
                self.installations.add(user_id, skill.id)
                self.db.commit()
                changed = True
            except IntegrityError:
                # 并发重复插入：唯一约束生效，视作已安装
                self.db.rollback()
        activation = self._activate(user_id, skill, changed=changed)
        return changed, self.installations.count(user_id), activation

    def uninstall(self, *, user_id: int, slug: str) -> tuple[bool, int, dict]:
        skill = self._require_skill(slug)
        removed = self.installations.remove(user_id, skill.id)
        if not removed:
            raise NotInstalledError(f"技能 {slug} 尚未安装，无需卸载")
        self.db.commit()
        activation = self._deactivate(user_id, skill.slug)
        return True, self.installations.count(user_id), activation

    def install_all(self, *, user_id: int) -> tuple[int, int, int, dict]:
        """返回 (installed, skipped, installed_total, activation)。"""
        all_skills = _all_skills(self.skills)
        all_ids = [s.id for s in all_skills]
        existing = self.skills.installed_skill_ids(user_id)
        skipped = len(existing & set(all_ids))
        added = self.installations.add_many_skipping_existing(user_id, all_ids)
        self.db.commit()
        logger.info(
            "批量安装",
            extra={"extra_fields": {"user_id": user_id, "installed": added, "skipped": skipped}},
        )
        # 批量场景一次性同步，避免 55 次重复写索引
        activation = self._sync(user_id, all_skills)
        return added, skipped, self.installations.count(user_id), activation

    def uninstall_all(self, *, user_id: int) -> tuple[int, int, dict]:
        removed = self.installations.remove_all(user_id)
        self.db.commit()
        logger.info(
            "清空已安装", extra={"extra_fields": {"user_id": user_id, "removed": removed}}
        )
        return removed, 0, self._purge(user_id)

    # ── 生效层：失败一律降级为告警，绝不回滚安装记录 ──────────────────────
    def _activate(self, user_id: int, skill, *, changed: bool) -> dict:
        try:
            entry = ActivationService(self.db).activate(user_id=user_id, skill=skill)
            entry["changed"] = changed
            return entry
        except BaseException as exc:  # noqa: BLE001 - 见 _activation_failure
            return self._activation_failure(exc, slug=skill.slug)

    def _deactivate(self, user_id: int, slug: str) -> dict:
        try:
            return ActivationService(self.db).deactivate(user_id=user_id, slug=slug)
        except BaseException as exc:  # noqa: BLE001
            return self._activation_failure(exc, slug=slug)

    def _sync(self, user_id: int, skills) -> dict:
        try:
            return ActivationService(self.db).sync(user_id=user_id, skills=skills)
        except BaseException as exc:  # noqa: BLE001
            return self._activation_failure(exc)

    def _purge(self, user_id: int) -> dict:
        try:
            res = ActivationService(self.db).purge(user_id=user_id)
            return {
                "ok": bool(res.get("ok")),
                "purged": int(res.get("removed") or 0),
                "active_count": 0,
            }
        except BaseException as exc:  # noqa: BLE001
            return self._activation_failure(exc)

    @staticmethod
    def _activation_failure(exc: BaseException, slug: str | None = None) -> dict:
        """把生效层异常转成响应体里的一段告警。

        刻意捕获 BaseException 而不是 Exception：宿主运行环境可能在批量删除
        超限时抛 SystemExit（继承自 BaseException），漏接会直接终止服务进程。
        安装记录已经在库里，落盘失败只是"技能暂时没生效"，不该升级成故障。
        """
        logger.error(
            "技能生效失败（安装记录不受影响）",
            extra={"extra_fields": {"slug": slug, "reason": f"{type(exc).__name__}: {exc}"}},
        )
        payload: dict = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if slug:
            payload["slug"] = slug
        return payload

    # ── 内部 ────────────────────────────────────────────────────────────
    def _require_skill(self, slug: str):
        skill = self.skills.get_by_slug(slug)
        if skill is None:
            raise SkillNotFoundError(f"技能 {slug} 不存在")
        return skill

    @staticmethod
    def _to_public(skill, installed: bool) -> SkillPublic:
        return SkillPublic(
            id=skill.id,
            slug=skill.slug,
            display_name=skill.display_name,
            category=skill.category,
            category_label=skill.category_label,
            priority=skill.priority,
            scene=skill.scene,
            capability=skill.capability,
            value=skill.value,
            acceptance=skill.acceptance,
            default_table=skill.default_table,
            metric_count=skill.metric_count,
            root_cause_count=skill.root_cause_count,
            data_sources=skill.datasource_list,
            installed=installed,
        )


def _all_skills(repo: SkillRepository):
    from sqlalchemy import select

    from app.models import Skill

    return list(repo.db.scalars(select(Skill).order_by(Skill.sequence.asc())))

"""仓储层：只负责数据存取，不含业务规则。

放这里的好处是服务层可以针对仓储做单测，不必拉起数据库。
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload

from app.models import AppSetting, Installation, RefreshToken, Skill, User


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class UserRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(func.lower(User.email) == email.strip().lower())
        return self.db.scalars(stmt).first()

    def create(self, *, email: str, display_name: str, password_hash: str, role: str = "user") -> User:
        user = User(
            email=email.strip().lower(),
            display_name=display_name.strip(),
            password_hash=password_hash,
            role=role,
        )
        self.db.add(user)
        self.db.flush()
        return user

    def touch_login(self, user: User) -> None:
        user.last_login_at = datetime.now(timezone.utc)
        self.db.flush()

    def count(self) -> int:
        return int(self.db.scalar(select(func.count(User.id))) or 0)


class RefreshTokenRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create(
        self,
        *,
        user_id: int,
        token_hash: str,
        expires_at: datetime,
        user_agent: str | None = None,
        client_ip: str | None = None,
    ) -> RefreshToken:
        token = RefreshToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
            user_agent=(user_agent or "")[:255] or None,
            client_ip=(client_ip or "")[:64] or None,
        )
        self.db.add(token)
        self.db.flush()
        return token

    def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        return self.db.scalars(stmt).first()

    def revoke(self, token: RefreshToken) -> None:
        token.revoked_at = datetime.now(timezone.utc)
        self.db.flush()

    def revoke_all_for_user(self, user_id: int) -> int:
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        )
        tokens = list(self.db.scalars(stmt))
        now = datetime.now(timezone.utc)
        for t in tokens:
            t.revoked_at = now
        self.db.flush()
        return len(tokens)

    def purge_expired(self, user_id: int | None = None) -> int:
        """清理已过期或已撤销的令牌，避免表无限增长。"""
        now = datetime.now(timezone.utc)
        stmt = delete(RefreshToken).where(
            (RefreshToken.expires_at < now) | (RefreshToken.revoked_at.is_not(None))
        )
        if user_id is not None:
            stmt = stmt.where(RefreshToken.user_id == user_id)
        result = self.db.execute(stmt)
        return int(result.rowcount or 0)


class SkillRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def count(self) -> int:
        return int(self.db.scalar(select(func.count(Skill.id))) or 0)

    def get_by_slug(self, slug: str) -> Skill | None:
        return self.db.scalars(select(Skill).where(Skill.slug == slug)).first()

    def get_by_id(self, skill_id: int) -> Skill | None:
        return self.db.get(Skill, skill_id)

    def all_slugs(self) -> set[str]:
        return set(self.db.scalars(select(Skill.slug)).all())

    def upsert_many(self, records: Sequence[dict]) -> tuple[int, int]:
        """按 slug 幂等写入。返回 (created, updated)。"""
        existing = {s.slug: s for s in self.db.scalars(select(Skill)).all()}
        created = updated = 0
        for rec in records:
            slug = rec["slug"]
            current = existing.get(slug)
            if current is None:
                self.db.add(Skill(**rec))
                created += 1
            else:
                for key, value in rec.items():
                    if key != "slug":
                        setattr(current, key, value)
                updated += 1
        self.db.flush()
        return created, updated

    def list_filtered(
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
    ) -> tuple[list[Skill], int]:
        installed_ids = self.installed_skill_ids(user_id) if user_id else set()

        stmt = select(Skill)
        count_stmt = select(func.count(Skill.id))

        if q:
            like = f"%{q.strip().lower()}%"
            cond = func.lower(Skill.display_name).like(like) | func.lower(
                Skill.slug
            ).like(like) | func.lower(Skill.scene).like(like) | func.lower(
                Skill.capability
            ).like(like) | func.lower(Skill.value).like(like) | func.lower(
                Skill.category_label
            ).like(like)
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        if category:
            stmt = stmt.where(Skill.category_label == category)
            count_stmt = count_stmt.where(Skill.category_label == category)

        if priority:
            stmt = stmt.where(Skill.priority == priority)
            count_stmt = count_stmt.where(Skill.priority == priority)

        if scope == "installed":
            if not installed_ids:
                return [], 0
            stmt = stmt.where(Skill.id.in_(installed_ids))
            count_stmt = count_stmt.where(Skill.id.in_(installed_ids))
        elif scope == "available":
            if installed_ids:
                stmt = stmt.where(Skill.id.notin_(installed_ids))
                count_stmt = count_stmt.where(Skill.id.notin_(installed_ids))

        total = int(self.db.scalar(count_stmt) or 0)

        order_map = {
            "sequence": (Skill.sequence.asc(), Skill.id.asc()),
            "name": (Skill.display_name.asc(),),
            "priority": (Skill.priority.asc(), Skill.sequence.asc()),
            "metrics": (Skill.metric_count.desc(), Skill.sequence.asc()),
        }
        stmt = stmt.order_by(*order_map.get(sort, order_map["sequence"]))
        rows = list(self.db.scalars(stmt.offset(max(offset, 0)).limit(max(min(limit, 200), 1))))
        return rows, total

    def category_stats(self, *, user_id: int | None) -> list[tuple[str, str, int, int]]:
        installed_ids = self.installed_skill_ids(user_id) if user_id else set()
        stmt = (
            select(Skill.category, Skill.category_label, func.count(Skill.id))
            .group_by(Skill.category, Skill.category_label)
            .order_by(Skill.category.asc())
        )
        out: list[tuple[str, str, int, int]] = []
        for key, label, total in self.db.execute(stmt).all():
            per_cat_installed = int(
                self.db.scalar(
                    select(func.count(Skill.id)).where(
                        Skill.category == key, Skill.id.in_(installed_ids or {-1})
                    )
                )
                or 0
            )
            out.append((key, label, int(total), per_cat_installed))
        return out

    def priority_stats(self) -> dict[str, int]:
        stmt = select(Skill.priority, func.count(Skill.id)).group_by(Skill.priority)
        return {p: int(c) for p, c in self.db.execute(stmt).all()}

    def totals(self) -> tuple[int, int]:
        row = self.db.execute(
            select(func.coalesce(func.sum(Skill.metric_count), 0), func.coalesce(func.sum(Skill.root_cause_count), 0))
        ).one()
        return int(row[0]), int(row[1])

    def installed_skill_ids(self, user_id: int) -> set[int]:
        stmt = select(Installation.skill_id).where(Installation.user_id == user_id)
        return set(self.db.scalars(stmt).all())


class InstallationRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def exists(self, user_id: int, skill_id: int) -> bool:
        stmt = select(Installation.id).where(
            Installation.user_id == user_id, Installation.skill_id == skill_id
        )
        return self.db.scalar(stmt) is not None

    def add(self, user_id: int, skill_id: int) -> Installation:
        row = Installation(user_id=user_id, skill_id=skill_id)
        self.db.add(row)
        self.db.flush()
        return row

    def remove(self, user_id: int, skill_id: int) -> int:
        result = self.db.execute(
            delete(Installation).where(
                Installation.user_id == user_id, Installation.skill_id == skill_id
            )
        )
        return int(result.rowcount or 0)

    def add_many_skipping_existing(self, user_id: int, skill_ids: Sequence[int]) -> int:
        existing = set(
            self.db.scalars(
                select(Installation.skill_id).where(Installation.user_id == user_id)
            ).all()
        )
        added = 0
        for sid in skill_ids:
            if sid not in existing:
                self.db.add(Installation(user_id=user_id, skill_id=sid))
                added += 1
        self.db.flush()
        return added

    def remove_all(self, user_id: int) -> int:
        result = self.db.execute(delete(Installation).where(Installation.user_id == user_id))
        return int(result.rowcount or 0)

    def count(self, user_id: int) -> int:
        return int(
            self.db.scalar(
                select(func.count(Installation.id)).where(Installation.user_id == user_id)
            )
            or 0
        )

    def list_skills(self, user_id: int, *, limit: int = 200) -> list[Skill]:
        stmt = (
            select(Skill)
            .join(Installation, Installation.skill_id == Skill.id)
            .where(Installation.user_id == user_id)
            .options(joinedload(Skill.installations))
            .order_by(Installation.installed_at.desc())
            .limit(max(min(limit, 500), 1))
        )
        return list(self.db.scalars(stmt).unique().all())


class AppSettingRepository:
    """运行时配置覆盖表。键不存在即代表"用 .env 默认值"。"""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, key: str) -> str | None:
        row = self.db.get(AppSetting, key)
        return row.value if row is not None else None

    def get_many(self, keys: Sequence[str]) -> dict[str, str]:
        if not keys:
            return {}
        stmt = select(AppSetting).where(AppSetting.key.in_(list(keys)))
        return {row.key: row.value for row in self.db.scalars(stmt).all()}

    def set(self, key: str, value: str) -> None:
        row = self.db.get(AppSetting, key)
        if row is None:
            self.db.add(AppSetting(key=key, value=value))
        else:
            row.value = value
        self.db.flush()

    def delete(self, key: str) -> int:
        result = self.db.execute(delete(AppSetting).where(AppSetting.key == key))
        return int(result.rowcount or 0)

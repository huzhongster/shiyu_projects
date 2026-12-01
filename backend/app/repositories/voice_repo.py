"""语音报工（AI-011~022）仓储。"""

from __future__ import annotations

from sqlalchemy import select

from app.models.voice import VoiceConfig, VoiceLog
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class VoiceLogRepo(BaseRepository):
    model = VoiceLog
    entity = "语音报工记录"
    spec = SearchSpec(
        model=VoiceLog,
        filters={
            "id": "id",
            "status": "status",
            "degraded": "degraded",
            "reporterId": "reporter_id",
            "matchedWoId": "matched_wo_id",
            "matchedTaskId": "matched_task_id",
            "source": "source",
            "hasReport": "report_id",
            "proxyFlag": "proxy_flag",
        },
        sorts={"createdAt": "created_at", "confidence": "confidence",
               "status": "status"},
        keyword_columns=("raw_text", "normalized_text", "reporter_name"),
        default_sort=("-id",),
        date_columns=("created_at",),
    )


class VoiceConfigRepo(BaseRepository):
    model = VoiceConfig
    entity = "语音配置"
    soft_delete_enabled = False
    data_scoped = False

    async def current(self) -> VoiceConfig | None:
        stmt = (
            select(VoiceConfig)
            .where(VoiceConfig.tenant_id == self.tenant_id)
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()


__all__ = ["VoiceLogRepo", "VoiceConfigRepo"]

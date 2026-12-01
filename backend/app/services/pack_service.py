"""配置包：导出 / 预检 / 安装 / 差异（F-PLT-006 / BR-PLT-070..075）。

配置包把「一个租户调好的自定义配置」变成可分发的资产：

- 导出：抓取字段、校验规则、打印模板、自定义事件、看板、计价方案、术语别名，
  脱敏后生成 ``manifest`` + ``payload``，并计算 checksum；
- 预检：对比包内默认值与当前租户实际值，输出三方视图
  ``packDefault`` / ``tenantOverride`` / ``effective``；
- 安装：``SKIP_EXISTING``（只装缺失）/ ``OVERWRITE``（覆盖），逐条留
  ``config_override`` 溯源，整单一个 ``PackImportJob`` 记录。

安全约束：
- 定制健康度 > 60 分禁止导出（BR-PLT-071）；
- 包内容脱敏：手机号、邮箱、身份证打码，租户/操作人主键全部剔除；
- 平台版本不匹配时只告警不阻断（``semver`` 主版本不同时要求人工确认）。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from typing import Any, Mapping

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.config import CustomEvent, CustomField, PrintTemplate, ValidateRule
from app.models.master import PayScheme
from app.models.platform import (
    ConfigOverride,
    Pack,
    PackImportJob,
    PackVersion,
    TermAlias,
    TenantPack,
)
from app.models.report import Dashboard
from app.services.base import BaseService, get
from app.services.health_service import HealthService

#: 平台版本（与前端/后端发布版本保持一致）
PLATFORM_VERSION = "1.0.0"

#: 不随包分发的列（主键、租户、审计、软删、乐观锁）
DENY_COLUMNS = frozenset({
    "id", "tenant_id", "created_at", "created_by", "updated_at", "updated_by",
    "is_deleted", "deleted_at", "deleted_by", "version",
})

#: 参与打包的资产类型
ASSETS: dict[str, type] = {
    "customField": CustomField,
    "validateRule": ValidateRule,
    "printTemplate": PrintTemplate,
    "customEvent": CustomEvent,
    "dashboard": Dashboard,
    "payScheme": PayScheme,
    "termAlias": TermAlias,
}

#: 资产类型 -> 匹配键（用于安装时判断「已存在」）
MATCH_KEYS: dict[str, tuple[str, ...]] = {
    "customField": ("entity", "field_key"),
    "validateRule": ("code",),
    "printTemplate": ("code",),
    "customEvent": ("code",),
    "dashboard": ("code",),
    "payScheme": ("code",),
    "termAlias": ("entity", "field_key"),
}

#: 安装模式
INSTALL_MODES = ("SKIP_EXISTING", "OVERWRITE")

_PHONE = re.compile(r"1[3-9]\d{9}")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ID_CARD = re.compile(r"\d{17}[\dXx]")


def _mask(value: str) -> str:
    return _PHONE.sub("***", _EMAIL.sub("***", _ID_CARD.sub("***", value)))


def _scrub(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return value
    if isinstance(value, str):
        return _mask(value)
    if isinstance(value, Mapping):
        return {str(key): _scrub(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(item, depth + 1) for item in value]
    return value


def _semver(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(text or "0").split("."):
        digits = "".join(char for char in chunk if char.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _dump(row: Any, model: type) -> dict[str, Any]:
    mapper = sa_inspect(model)
    data: dict[str, Any] = {}
    for column in mapper.columns:
        name = column.key
        if name in DENY_COLUMNS:
            continue
        value = getattr(row, name, None)
        if isinstance(value, dt.datetime):
            value = value.strftime("%Y-%m-%d %H:%M:%S")
        elif isinstance(value, dt.date):
            value = value.strftime("%Y-%m-%d")
        elif hasattr(value, "as_tuple"):  # Decimal
            value = str(value)
        data[name] = _scrub(value)
    return data


class PackService(BaseService):
    """配置包全生命周期。"""

    # ------------------------------------------------------------------ 读
    async def list_packs(self) -> dict[str, Any]:
        stmt = select(Pack).order_by(Pack.id.desc())
        rows = (await self.session.execute(stmt)).scalars().all()
        return {
            "list": [
                {
                    "id": row.id,
                    "code": row.code,
                    "name": row.name,
                    "industryCode": row.industry_code,
                    "status": row.status,
                    "latestVersion": row.latest_version,
                    "platformVersion": row.platform_version,
                    "remark": row.remark,
                }
                for row in rows
            ],
            "total": len(rows),
        }

    async def detail(self, pack_id: int) -> dict[str, Any]:
        pack = await self._pack(pack_id)
        stmt = (
            select(PackVersion)
            .where(PackVersion.pack_id == pack.id)
            .order_by(PackVersion.id.desc())
        )
        versions = (await self.session.execute(stmt)).scalars().all()
        return {
            "id": pack.id,
            "code": pack.code,
            "name": pack.name,
            "industryCode": pack.industry_code,
            "status": pack.status,
            "latestVersion": pack.latest_version,
            "platformVersion": pack.platform_version,
            "remark": pack.remark,
            "versions": [
                {
                    "version": row.version,
                    "healthScore": row.health_score,
                    "checksum": row.checksum,
                    "note": row.note,
                    "createdAt": row.created_at.strftime("%Y-%m-%d %H:%M:%S")
                    if row.created_at else None,
                    "counts": (row.manifest or {}).get("counts", {}),
                }
                for row in versions
            ],
        }

    async def _pack(self, pack_id: int) -> Pack:
        pack = await self.session.get(Pack, pack_id)
        if pack is None:
            raise AppError(ErrorCode.NOT_FOUND, "配置包不存在")
        return pack

    async def _version(self, pack_id: int, version: str | None) -> PackVersion:
        pack = await self._pack(pack_id)
        target = (version or pack.latest_version or "").strip()
        row = (
            await self.session.execute(
                select(PackVersion)
                .where(
                    PackVersion.pack_id == pack.id,
                    PackVersion.version == target,
                )
                .limit(1)
            )
        ).scalars().first()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND, f"配置包版本 {target} 不存在")
        return row

    # ------------------------------------------------------------------ 导出
    async def _collect(self) -> dict[str, list[dict[str, Any]]]:
        assets: dict[str, list[dict[str, Any]]] = {}
        for key, model in ASSETS.items():
            stmt = select(model)
            if hasattr(model, "tenant_id"):
                stmt = stmt.where(model.tenant_id == self.tenant_id)
            if hasattr(model, "is_deleted"):
                stmt = stmt.where(model.is_deleted == 0)
            rows = (await self.session.execute(stmt.order_by(model.id.asc()))).scalars().all()
            assets[key] = [_dump(row, model) for row in rows]
        return assets

    @transactional
    async def export_pack(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        code = str(get(payload, "code") or "").strip()
        name = str(get(payload, "name") or "").strip()
        if not code or not name:
            raise AppError(ErrorCode.MISSING_PARAM, "配置包编码与名称不能为空")
        health = await HealthService(self.session).assert_exportable()
        assets = await self._collect()
        counts = {key: len(value) for key, value in assets.items()}
        if not any(counts.values()):
            raise AppError(ErrorCode.RULE_VIOLATION, "当前租户没有可导出的自定义配置")
        version = str(get(payload, "version") or "1.0.0").strip()
        manifest = {
            "code": code,
            "name": name,
            "version": version,
            "platformVersion": PLATFORM_VERSION,
            "industryCode": str(get(payload, "industryCode") or "") or None,
            "exportedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "counts": counts,
            "healthScore": health["score"],
            "tier": health["tier"],
        }
        body = json.dumps({"manifest": manifest, "assets": assets},
                          ensure_ascii=False, sort_keys=True, default=str)
        checksum = hashlib.sha256(body.encode("utf-8")).hexdigest()

        pack = (
            await self.session.execute(
                select(Pack)
                .where(Pack.code == code)
                .limit(1)
            )
        ).scalars().first()
        if pack is None:
            pack = Pack(
                code=code,
                name=name,
                industry_code=manifest["industryCode"],
                status="PUBLISHED",
                latest_version=version,
                source_tenant_id=self.tenant_id,
                platform_version=PLATFORM_VERSION,
                created_by=self.user_id,
                remark=str(get(payload, "remark") or "")[:500] or None,
            )
            self.session.add(pack)
            await self.session.flush()
        else:
            pack.name = name
            pack.latest_version = version
            pack.industry_code = manifest["industryCode"]
            pack.status = "PUBLISHED"

        row = PackVersion(
            pack_id=pack.id,
            version=version,
            manifest=manifest,
            payload=assets,
            checksum=checksum,
            health_score=int(round(health["score"])),
            note=str(get(payload, "note") or "")[:500] or None,
            file_key=f"packs/{code}/{version}.json",
        )
        self.session.add(row)
        await self.session.flush()
        return {
            "packId": pack.id,
            "code": code,
            "version": version,
            "checksum": checksum,
            "counts": counts,
            "healthScore": health["score"],
            "tier": health["tier"],
            "downloadUrl": f"/api/v1/packs/{pack.id}/versions/{version}/payload",
        }

    async def payload(self, pack_id: int, version: str | None = None) -> dict[str, Any]:
        row = await self._version(pack_id, version)
        return {
            "manifest": row.manifest,
            "assets": row.payload,
            "checksum": row.checksum,
        }

    # ------------------------------------------------------------------ 预检
    async def _existing_map(self, key: str, model: type) -> dict[tuple, Any]:
        stmt = select(model)
        if hasattr(model, "tenant_id"):
            stmt = stmt.where(model.tenant_id == self.tenant_id)
        if hasattr(model, "is_deleted"):
            stmt = stmt.where(model.is_deleted == 0)
        rows = (await self.session.execute(stmt)).scalars().all()
        match = MATCH_KEYS[key]
        out: dict[tuple, Any] = {}
        for row in rows:
            out[tuple(str(getattr(row, attr, "") or "").strip() for attr in match)] = row
        return out

    async def preflight(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        pack_id = int(get(payload, "packId") or 0)
        version = await self._version(pack_id, get(payload, "version"))
        assets = version.payload or {}
        items: list[dict[str, Any]] = []
        summary = {"create": 0, "update": 0, "same": 0, "conflict": 0}
        match_map: dict[str, tuple[str, ...]] = MATCH_KEYS
        for key, rows in assets.items():
            model = ASSETS.get(key)
            if model is None:
                continue
            existing = await self._existing_map(key, model)
            for row in rows:
                match_key = tuple(
                    str(row.get(attr) or "").strip() for attr in match_map[key]
                )
                current = existing.get(match_key)
                label = " / ".join(str(part) for part in match_key if part)
                if current is None:
                    summary["create"] += 1
                    items.append({
                        "assetType": key, "key": label, "action": "CREATE",
                        "packDefault": row, "tenantOverride": None,
                        "effective": row,
                    })
                    continue
                diffs = {}
                for attr, value in row.items():
                    current_value = getattr(current, attr, None)
                    if current_value is None:
                        current_value = None
                    elif hasattr(current_value, "as_tuple"):
                        current_value = str(current_value)
                    if str(current_value) != str(value):
                        diffs[attr] = {"packDefault": value,
                                       "tenantOverride": current_value}
                if not diffs:
                    summary["same"] += 1
                    items.append({
                        "assetType": key, "key": label, "action": "SAME",
                        "packDefault": row, "tenantOverride": None,
                        "effective": row,
                    })
                else:
                    summary["update"] += 1
                    summary["conflict"] += 1
                    items.append({
                        "assetType": key, "key": label, "action": "CONFLICT",
                        "packDefault": row,
                        "tenantOverride": diffs,
                        "effective": None,
                    })
        platform_ok = _semver(version.manifest.get("platformVersion", PLATFORM_VERSION))[0] \
            == _semver(PLATFORM_VERSION)[0]
        return {
            "packId": pack_id,
            "version": version.version,
            "checksum": version.checksum,
            "platformVersion": version.manifest.get("platformVersion"),
            "currentPlatformVersion": PLATFORM_VERSION,
            "platformCompatible": platform_ok,
            "summary": summary,
            "list": items[:500],
            "total": len(items),
        }

    # ------------------------------------------------------------------ 安装
    @transactional
    async def install(self, pack_id: int, payload: Mapping[str, Any]) -> dict[str, Any]:
        version = await self._version(pack_id, get(payload, "version"))
        mode = str(get(payload, "mode") or "SKIP_EXISTING").strip().upper()
        if mode not in INSTALL_MODES:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"安装模式 {mode} 不合法",
                detail={"field": "mode", "allowed": list(INSTALL_MODES)},
            )
        keep_existing = 1 if get(payload, "keepExisting", True) else 0
        assets = version.payload or {}
        job = PackImportJob(
            tenant_id=self.tenant_id,
            job_no=await self._job_no(),
            pack_id=pack_id,
            version=version.version,
            mode=mode,
            status="RUNNING",
            keep_existing=keep_existing,
            summary={},
            conflicts=[],
        )
        self.session.add(job)
        await self.session.flush()

        created = updated = skipped = 0
        conflicts: list[dict[str, Any]] = []
        for key, rows in assets.items():
            model = ASSETS.get(key)
            if model is None:
                continue
            existing = await self._existing_map(key, model)
            for row in rows:
                values = dict(row)
                match_key = tuple(
                    str(values.get(attr) or "").strip() for attr in MATCH_KEYS[key]
                )
                current = existing.get(match_key)
                if current is None:
                    obj = model(tenant_id=self.tenant_id,
                                **{k: v for k, v in values.items()
                                   if k in {c.key for c in sa_inspect(model).columns}})
                    self.session.add(obj)
                    created += 1
                    continue
                if mode == "SKIP_EXISTING" and keep_existing:
                    skipped += 1
                    continue
                for attr, value in values.items():
                    if attr in DENY_COLUMNS:
                        continue
                    if attr not in {c.key for c in sa_inspect(model).columns}:
                        continue
                    previous = getattr(current, attr, None)
                    if str(previous) == str(value):
                        continue
                    setattr(current, attr, value)
                    self.session.add(ConfigOverride(
                        tenant_id=self.tenant_id,
                        module=key,
                        biz_key=" / ".join(match_key),
                        field_key=attr,
                        pack_default=str(value),
                        tenant_override=str(previous),
                        source_pack_id=pack_id,
                        source_version=version.version,
                    ))
                updated += 1
                conflicts.append({
                    "assetType": key, "key": " / ".join(match_key),
                    "action": "OVERWRITE",
                })
        await self.session.flush()

        tenant_pack = (
            await self.session.execute(
                select(TenantPack)
                .where(TenantPack.tenant_id == self.tenant_id,
                       TenantPack.pack_id == pack_id,
                       TenantPack.version == version.version)
                .limit(1)
            )
        ).scalars().first()
        if tenant_pack is None:
            self.session.add(TenantPack(
                tenant_id=self.tenant_id,
                pack_id=pack_id,
                version=version.version,
                installed_at=dt.datetime.now(),
                installed_by=self.user_id,
                mode=mode,
                status="INSTALLED",
            ))
        else:
            tenant_pack.installed_at = dt.datetime.now()
            tenant_pack.installed_by = self.user_id
            tenant_pack.mode = mode
            tenant_pack.status = "INSTALLED"

        job.status = "DONE"
        job.summary = {
            "created": created, "updated": updated, "skipped": skipped,
            "conflict": len(conflicts),
        }
        job.conflicts = conflicts[:200]
        job.message = f"新增 {created}，更新 {updated}，跳过 {skipped}"
        await self.session.flush()
        return {
            "jobId": job.id,
            "jobNo": job.job_no,
            "packId": pack_id,
            "version": version.version,
            "mode": mode,
            "status": job.status,
            "summary": job.summary,
            "message": job.message,
        }

    async def _job_no(self) -> str:
        stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
        count = (
            await self.session.execute(
                select(PackImportJob.id).where(PackImportJob.tenant_id == self.tenant_id)
            )
        ).all()
        return f"PKG{stamp}{len(count) + 1:04d}"

    async def jobs(self, limit: int = 20) -> dict[str, Any]:
        stmt = (
            select(PackImportJob)
            .where(PackImportJob.tenant_id == self.tenant_id)
            .order_by(PackImportJob.id.desc())
            .limit(limit)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return {
            "list": [
                {
                    "id": row.id,
                    "jobNo": row.job_no,
                    "packId": row.pack_id,
                    "version": row.version,
                    "mode": row.mode,
                    "status": row.status,
                    "summary": row.summary,
                    "message": row.message,
                }
                for row in rows
            ],
            "total": len(rows),
        }

    async def installed(self) -> dict[str, Any]:
        stmt = select(TenantPack).where(TenantPack.tenant_id == self.tenant_id)
        rows = (await self.session.execute(stmt)).scalars().all()
        return {
            "list": [
                {
                    "packId": row.pack_id,
                    "version": row.version,
                    "mode": row.mode,
                    "status": row.status,
                    "installedAt": row.installed_at.strftime("%Y-%m-%d %H:%M:%S")
                    if row.installed_at else None,
                }
                for row in rows
            ],
            "total": len(rows),
        }

    async def overrides(self, module: str | None = None) -> dict[str, Any]:
        stmt = select(ConfigOverride).where(
            ConfigOverride.tenant_id == self.tenant_id,
        )
        if module:
            stmt = stmt.where(ConfigOverride.module == module)
        rows = (await self.session.execute(
            stmt.order_by(ConfigOverride.id.desc()).limit(500)
        )).scalars().all()
        return {
            "list": [
                {
                    "id": row.id,
                    "module": row.module,
                    "bizKey": row.biz_key,
                    "fieldKey": row.field_key,
                    "packDefault": row.pack_default,
                    "tenantOverride": row.tenant_override,
                    "effective": row.tenant_override or row.pack_default,
                    "sourcePackId": row.source_pack_id,
                    "sourceVersion": row.source_version,
                }
                for row in rows
            ],
            "total": len(rows),
        }

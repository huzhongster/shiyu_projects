"""自定义配置接口：自定义字段、布局、校验规则、打印模板、事件、视图、
筛选方案、移动端卡片与编码规则。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.config_service import ConfigService
from app.services.field_storage_service import FieldStorageService

router = APIRouter(prefix="/config", tags=["自定义配置"], route_class=EnvelopeRoute)

view = require_any("config:view")
create = require_all("config:create")
edit = require_all("config:update")
remove = require_all("config:delete")


def _svc(session: AsyncSession) -> ConfigService:
    return ConfigService(session)


def _storage(session: AsyncSession) -> FieldStorageService:
    return FieldStorageService(session)


# ------------------------------------------------------------ 自定义字段
@router.get("/custom-fields", summary="自定义字段列表")
async def custom_fields(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).custom_fields(dict(request.query_params))


@router.get("/custom-fields/active", summary="实体启用字段")
async def active_fields(entity: str, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).active_fields(entity)


@router.post("/custom-fields", summary="新增自定义字段")
async def create_custom_field(payload: dict, session: AsyncSession = Depends(get_db),
                              ctx=Depends(create)):
    result = await _svc(session).create_custom_field(payload)
    await session.commit()
    return result


@router.put("/custom-fields/{field_id}", summary="修改自定义字段")
async def update_custom_field(field_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _svc(session).update_custom_field(field_id, payload)
    await session.commit()
    return result


@router.delete("/custom-fields/{field_id}", summary="删除自定义字段")
async def delete_custom_field(field_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(remove)):
    result = await _svc(session).delete_custom_field(field_id)
    await session.commit()
    return result


@router.post("/custom-fields/batch-delete", summary="批量删除自定义字段")
async def batch_delete_fields(payload: dict, session: AsyncSession = Depends(get_db),
                              ctx=Depends(remove)):
    result = await _svc(session).batch_delete_fields(payload)
    await session.commit()
    return result


# ------------------------------------------------------------ 布局
@router.get("/layouts", summary="详情页布局")
async def layouts(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).layouts(dict(request.query_params))


@router.post("/layouts", summary="保存布局")
async def save_layout(payload: dict, session: AsyncSession = Depends(get_db),
                      ctx=Depends(require_any("config:create", "config:update"))):
    result = await _svc(session).save_layout(payload)
    await session.commit()
    return result


@router.delete("/layouts/{layout_id}", summary="删除布局")
async def delete_layout(layout_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(remove)):
    result = await _svc(session).delete_layout(layout_id)
    await session.commit()
    return result


# ------------------------------------------------------------ 校验规则
@router.get("/validate-rules", summary="校验规则列表")
async def validate_rules(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).validate_rules(dict(request.query_params))


@router.post("/validate-rules", summary="新增校验规则")
async def create_validate_rule(payload: dict, session: AsyncSession = Depends(get_db),
                               ctx=Depends(create)):
    result = await _svc(session).create_validate_rule(payload)
    await session.commit()
    return result


@router.put("/validate-rules/{rule_id}", summary="修改校验规则")
async def update_validate_rule(rule_id: int, payload: dict,
                               session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _svc(session).update_validate_rule(rule_id, payload)
    await session.commit()
    return result


@router.delete("/validate-rules/{rule_id}", summary="删除校验规则")
async def delete_validate_rule(rule_id: int, session: AsyncSession = Depends(get_db),
                               ctx=Depends(remove)):
    result = await _svc(session).delete_validate_rule(rule_id)
    await session.commit()
    return result


# ------------------------------------------------------------ 打印模板
@router.get("/print-templates", summary="打印模板列表")
async def print_templates(request: Request, session: AsyncSession = Depends(get_db),
                          ctx=Depends(view)):
    return await _svc(session).print_templates(dict(request.query_params))


@router.get("/print-templates/{template_id}", summary="打印模板详情")
async def print_template_detail(template_id: int, session: AsyncSession = Depends(get_db),
                                ctx=Depends(view)):
    return await _svc(session).print_template_detail(template_id)


@router.post("/print-templates", summary="保存打印模板")
async def save_print_template(payload: dict, session: AsyncSession = Depends(get_db),
                              ctx=Depends(require_any("config:create", "config:update"))):
    result = await _svc(session).save_print_template(payload)
    await session.commit()
    return result


@router.delete("/print-templates/{template_id}", summary="删除打印模板")
async def delete_print_template(template_id: int, session: AsyncSession = Depends(get_db),
                                ctx=Depends(remove)):
    result = await _svc(session).delete_print_template(template_id)
    await session.commit()
    return result


# ------------------------------------------------------------ 自定义事件
@router.get("/custom-events", summary="自定义事件列表")
async def custom_events(request: Request, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _svc(session).custom_events(dict(request.query_params))


@router.post("/custom-events", summary="保存自定义事件")
async def save_custom_event(payload: dict, session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_any("config:create", "config:update"))):
    result = await _svc(session).save_custom_event(payload)
    await session.commit()
    return result


@router.delete("/custom-events/{event_id}", summary="删除自定义事件")
async def delete_custom_event(event_id: int, session: AsyncSession = Depends(get_db),
                              ctx=Depends(remove)):
    result = await _svc(session).delete_custom_event(event_id)
    await session.commit()
    return result


@router.get("/custom-events/logs", summary="事件触发日志")
async def event_logs(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _svc(session).event_logs_page(dict(request.query_params))


# ------------------------------------------------------------ 视图与筛选
@router.get("/views", summary="列表视图列表")
async def views(request: Request, session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).views(dict(request.query_params))


@router.post("/views", summary="保存列表视图")
async def save_view(payload: dict, session: AsyncSession = Depends(get_db),
                    ctx=Depends(require_any("config:create", "config:update"))):
    result = await _svc(session).save_view(payload)
    await session.commit()
    return result


@router.delete("/views/{view_id}", summary="删除列表视图")
async def delete_view(view_id: int, session: AsyncSession = Depends(get_db),
                      ctx=Depends(remove)):
    result = await _svc(session).delete_view(view_id)
    await session.commit()
    return result


@router.get("/filter-schemes", summary="筛选方案列表")
async def filter_schemes(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).filter_schemes(dict(request.query_params))


@router.post("/filter-schemes", summary="保存筛选方案")
async def save_filter_scheme(payload: dict, session: AsyncSession = Depends(get_db),
                             ctx=Depends(require_any("config:create", "config:update"))):
    result = await _svc(session).save_filter_scheme(payload)
    await session.commit()
    return result


@router.delete("/filter-schemes/{scheme_id}", summary="删除筛选方案")
async def delete_filter_scheme(scheme_id: int, session: AsyncSession = Depends(get_db),
                               ctx=Depends(remove)):
    result = await _svc(session).delete_filter_scheme(scheme_id)
    await session.commit()
    return result


# ------------------------------------------------------------ 移动端卡片
@router.get("/mobile-cards", summary="移动端卡片配置")
async def mobile_cards(entity: str | None = None, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    return await _svc(session).mobile_cards(entity)


@router.post("/mobile-cards", summary="保存移动端卡片配置")
async def save_mobile_card(payload: dict, session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_any("config:create", "config:update"))):
    result = await _svc(session).save_mobile_card(payload)
    await session.commit()
    return result


# ------------------------------------------------------------ 编码规则
@router.get("/number-rules", summary="编码规则列表")
async def number_rules(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).number_rules()


@router.post("/number-rules", summary="保存编码规则")
async def save_number_rule(payload: dict, session: AsyncSession = Depends(get_db),
                           ctx=Depends(require_any("config:create", "config:update"))):
    result = await _svc(session).save_number_rule(payload)
    await session.commit()
    return result


@router.get("/number-rules/preview", summary="编码预览")
async def preview_number(rule_key: str = "work_order", session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).preview_number(rule_key)


# ------------------------------------------------------------ 字段存储分层
@router.get("/fields/storage", summary="字段分层与配额概览")
async def field_storage(entity: str | None = None, session: AsyncSession = Depends(get_db),
                        ctx=Depends(view)):
    return await _storage(session).overview(entity)


@router.get("/field-meta", summary="字段存储元数据")
async def field_meta(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _storage(session).meta_list(dict(request.query_params))


@router.put("/custom-fields/{field_id}/layer", summary="声明字段用途并分层")
async def declare_field_layer(field_id: int, payload: dict,
                              session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _storage(session).declare(field_id, payload)
    await session.commit()
    return result


@router.post("/custom-fields/{field_id}/promote", summary="升列到热层")
async def promote_field(field_id: int, session: AsyncSession = Depends(get_db),
                        ctx=Depends(edit)):
    result = await _storage(session).promote(field_id)
    await session.commit()
    return result


@router.post("/custom-fields/{field_id}/demote", summary="降级字段分层")
async def demote_field(field_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(edit)):
    result = await _storage(session).demote(field_id, payload)
    await session.commit()
    return result


@router.get("/field-migrate-jobs", summary="升列任务列表")
async def field_migrate_jobs(request: Request, session: AsyncSession = Depends(get_db),
                            ctx=Depends(view)):
    return await _storage(session).jobs(dict(request.query_params))


@router.post("/field-migrate-jobs/run", summary="推进升列任务")
async def run_field_migrate_jobs(payload: dict | None = None,
                                 session: AsyncSession = Depends(get_db),
                                 ctx=Depends(require_any("config:update", "system:update"))):
    result = await _storage(session).run_jobs(int((payload or {}).get("limit", 20)))
    await session.commit()
    return result


@router.get("/field-values/{entity}/{biz_id}", summary="读取自定义字段值")
async def field_values(entity: str, biz_id: int, session: AsyncSession = Depends(get_db),
                       ctx=Depends(view)):
    values = await _storage(session).values(entity, biz_id)
    return {"entity": entity, "bizId": biz_id, "values": values}


@router.put("/field-values/{entity}/{biz_id}", summary="写入自定义字段值")
async def save_field_values(entity: str, biz_id: int, payload: dict,
                            session: AsyncSession = Depends(get_db),
                            ctx=Depends(require_any("config:update", "master:update"))):
    result = await _storage(session).save_values(entity, biz_id, payload)
    await session.commit()
    return result


@router.get("/report-dimensions", summary="报表可用维度（按存储层）")
async def report_dimensions(entity: str, session: AsyncSession = Depends(get_db),
                            ctx=Depends(view)):
    return await _storage(session).report_dimensions(entity)


# ------------------------------------------------------------ 日粒度预聚合
@router.get("/report-agg", summary="日粒度预聚合查询")
async def report_agg(request: Request, session: AsyncSession = Depends(get_db),
                     ctx=Depends(view)):
    return await _storage(session).daily_agg(dict(request.query_params))


@router.post("/report-agg/refresh", summary="刷新日粒度预聚合")
async def refresh_report_agg(payload: dict | None = None,
                             session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    result = await _storage(session).refresh_daily(payload)
    await session.commit()
    return result

"""语音报工/报异常接口（AI-011~023）：语音识别、解析、确认、日志与配置。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_all, require_any
from app.api.envelope import EnvelopeRoute
from app.services.voice_service import VoiceService

router = APIRouter(prefix="/voice", tags=["语音报工"], route_class=EnvelopeRoute)

view = require_any("voice:view", "voice:report")
report = require_all("voice:report")
config = require_all("voice:config")

#: 单次录音上限（字节）。60 秒 16k/16bit 单声道约 1.9MB，留足余量
MAX_AUDIO_BYTES = 8 * 1024 * 1024


def _svc(session: AsyncSession) -> VoiceService:
    return VoiceService(session)


# ------------------------------------------------------------------ 字典
@router.get("/meta", summary="语音报工字典")
async def voice_meta(session: AsyncSession = Depends(get_db), ctx=Depends(view)):
    return await _svc(session).meta()


# ------------------------------------------------------------------ 语音识别（ASR）
@router.post("/transcribe", summary="语音识别为文本（失败自动降级为手输）")
async def voice_transcribe(
    file: UploadFile = File(..., description="录音文件（webm/wav/mp3/pcm）"),
    mode: str = Form("REPORT"),
    format: str = Form(""),
    sampleRate: int = Form(16000),
    durationMs: int | None = Form(None),
    source: str = Form("MOBILE"),
    session: AsyncSession = Depends(get_db),
    ctx=Depends(report),
):
    audio = await file.read()
    if len(audio) > MAX_AUDIO_BYTES:
        from app.core.errors import AppError, ErrorCode

        raise AppError(ErrorCode.FILE_INVALID, "录音文件过大，请缩短录音时长")
    result = await _svc(session).transcribe(
        audio=audio,
        fmt=format or "",
        filename=file.filename or "",
        content_type=file.content_type or "",
        mode=mode,
        source=source,
    )
    await session.commit()
    result["durationMs"] = durationMs or result.get("durationMs")
    return result


# ------------------------------------------------------------------ 解析与确认
@router.post("/parse", summary="语音解析为报工/报异常草稿")
async def voice_parse(payload: dict, session: AsyncSession = Depends(get_db),
                      ctx=Depends(report)):
    result = await _svc(session).parse(payload)
    await session.commit()
    return result


@router.post("/logs/{log_id}/confirm", summary="确认语音报工")
async def voice_confirm(log_id: int, payload: dict | None = None,
                        session: AsyncSession = Depends(get_db), ctx=Depends(report)):
    result = await _svc(session).confirm(log_id, payload or {})
    await session.commit()
    return result


@router.post("/logs/{log_id}/anomaly-confirm", summary="确认语音报异常，生成安灯单")
async def voice_anomaly_confirm(log_id: int, payload: dict | None = None,
                                session: AsyncSession = Depends(get_db),
                                ctx=Depends(report)):
    result = await _svc(session).anomaly_confirm(log_id, payload or {})
    await session.commit()
    return result


@router.get("/knowledge/suggest", summary="异常知识推荐（历史上这毛病怎么修的）")
async def voice_knowledge_suggest(request: Request,
                                  session: AsyncSession = Depends(get_db),
                                  ctx=Depends(view)):
    return await _svc(session).knowledge_suggest(dict(request.query_params))


@router.post("/logs/{log_id}/cancel", summary="取消语音报工")
async def voice_cancel(log_id: int, payload: dict | None = None,
                       session: AsyncSession = Depends(get_db), ctx=Depends(report)):
    result = await _svc(session).cancel(log_id, payload or {})
    await session.commit()
    return result


# ------------------------------------------------------------------ 日志
@router.get("/logs", summary="语音报工日志")
async def voice_log_page(request: Request, session: AsyncSession = Depends(get_db),
                         ctx=Depends(view)):
    return await _svc(session).page(dict(request.query_params))


@router.get("/logs/{log_id}", summary="语音报工日志详情")
async def voice_log_detail(log_id: int, session: AsyncSession = Depends(get_db),
                           ctx=Depends(view)):
    return await _svc(session).detail(log_id)


@router.get("/stats", summary="语音报工统计")
async def voice_stats(request: Request, session: AsyncSession = Depends(get_db),
                      ctx=Depends(view)):
    return await _svc(session).stats(dict(request.query_params))


# ------------------------------------------------------------------ 配置
@router.get("/config", summary="语音报工配置")
async def voice_config_get(session: AsyncSession = Depends(get_db), ctx=Depends(config)):
    return await _svc(session).config_view()


@router.put("/config", summary="保存语音报工配置")
async def voice_config_save(payload: dict, session: AsyncSession = Depends(get_db),
                            ctx=Depends(config)):
    result = await _svc(session).config_save(payload)
    await session.commit()
    return result

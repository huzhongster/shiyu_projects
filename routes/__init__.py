# -*- coding: utf-8 -*-
"""routes — HTTP 路由层（FastAPI APIRouter 集合）。

与 deepagent_plc/routes 同名同构，仅保留本项目需要的模块：

    chat_routes.py            /chat  /chat/stream（11 类 SSE 事件，无 interrupt）
    conversation_routes.py    /conversations 会话历史增删查导
    chat_portal_routes.py     /api/portal/status  /api/chat/upload  /api/chat/files/{id}
    ts_routes.py              /api/ts/* 时序取数（替代源项目的 seat_line_routes）
    quality_routes.py         /api/quality/* 能力指数 / SPC / 规格限
    usage_routes.py           /api/usage/* token 用量
    ai_efficiency_routes.py   /api/ai-efficiency/* 人效价值
    system_routes.py          /health  /download  /recommended_questions

**不迁移**的源模块及原因：

    enrich_utils.py           派生「订单/采购/交期」展示字段，本项目无对应业务
    foam_line / threshold / ontology* / production / supply /
    document / trace / user_admin *_routes.py   业务域不在本项目范围内

分层约定：``routes`` 只做 HTTP 外壳（解析、状态码、响应拼装），
文件系统语义在 ``core.attachments`` / ``core.artifacts``，
业务计算在 ``quality_control``，取数在 ``core.ts_source``。
依赖方向单向：``routes → core / quality_control``，禁止反向 import。

路由清单（实盘校验见 ``server.app.routes``）：

    会话     GET  /conversations
             GET  /conversations/{tid}
             GET  /conversations/{tid}/export
             DELETE /conversations/{tid}
             POST /conversations/batch-delete
    门户     GET  /api/portal/status
             GET  /api/portal/storage
             POST /api/chat/upload
             GET  /api/chat/files/{file_id}
             DELETE /api/chat/files/{file_id}
    时序     /api/ts/*      （13 个）
    质量     /api/quality/* （20 个）
    系统     GET /health   GET /download
"""

__all__: list[str] = []

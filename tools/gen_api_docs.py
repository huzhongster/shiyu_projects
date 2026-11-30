# -*- coding: utf-8 -*-
"""把 FastAPI 的 OpenAPI 渲染成**给前端看的接口参考**。

为什么生成而不是手写：接口是代码里的事实，手写文档一定会漂移。本脚本从
``server.app.openapi()`` 取路径/参数/请求体，再叠加两张人工维护的表：

* ``RESPONSE`` —— 每个端点 ``data`` 的形状（FastAPI 不知道，因为路由返回
  ``dict[str, Any]``）；
* ``FAULTS`` —— 该端点会出现的错误码组合（同样推不出来）。

漏写任何一项都会让 ``--check`` 失败，所以「新增接口忘了写文档」是**红的**，
不是悄悄少一段。

用法::

    python tools/gen_api_docs.py            # 生成 docs/api-reference.md + docs/openapi.json
    python tools/gen_api_docs.py --check    # 只校验是否与代码同步（CI / pytest 用）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 允许从任意目录执行
    sys.path.insert(0, str(ROOT))

DOCS = ROOT / "docs"
REFERENCE_FILE = DOCS / "api-reference.md"
SPEC_FILE = DOCS / "openapi.json"

HTTP_METHODS = {"get", "post", "put", "delete", "patch"}

#: 分组顺序 = 前端的使用顺序：先拿元信息，再对话/取数，最后才是给人看的 Markdown。
TAGS: list[tuple[str, str, str]] = [
    ("system", "系统", "健康检查、元信息、文件下载"),
    ("chat", "对话（SSE）", "流式问答与会话记录"),
    ("data", "取数与画像", "只读取数、批量执行、列画像、采样、单表导出"),
    ("catalog", "表清单（JSON）", "结构化表清单；质量中心用它挑表"),
    ("exports", "导出批次", "CSV 批次的查询与下载"),
    ("quality", "规范限与过程能力", "Cpk/Ppk、SPC 控制图、规格覆盖率"),
    ("conversations", "会话历史", "列表、详情、重命名、导出、删除"),
    ("portal", "附件", "上传、限额、列表、下载、清理"),
    ("usage", "用量", "请求量、token、耗时、成本"),
    ("efficiency", "人效", "等效工时与价值估算"),
    ("usage-v2", "Agent 用量（长城同名）", "`{success, data}` 信封；日/周/月/自定义 + 审计 + 计费规则"),
    ("ai-efficiency", "AI 人效（长城同名）", "`{success, data}` 信封；KPI、趋势、维度、明细、溯源、核算参数"),
    ("live", "产线实时", "双锚时钟 + 工位/设备/事件快照，前端定时轮询；口径全部在服务端"),
    ("plan", "生产计划达成", "工单/工位双维度达成、瓶颈识别、未到期风险外推；计划量口径可选工单或定额"),
    ("downtime", "停机智能分析", "计划/非计划双口径、时长分桶、Pareto、重复故障、改善建议与状态账本"),
    ("inspect", "例行化巡检中心", "Cron 计划与调度、执行台账、告警闭环（确认/静默/派单/闭环）、邮件短信通知自检"),
    ("analysis", "分析 SQL 生成（Markdown）", "**返回 Markdown 文本**：OEE、追溯、FPY、脚手架、DDL 影响面"),
    ("tools", "确定性工具", "58 个工具的统一调用入口"),
    ("skills", "技能", "30 个 MES 技能的目录与执行"),
    ("ts", "产线时序", "`/api/ts/*`：工位与点位、原始/聚合曲线、统计、可统计性体检"),
    ("oee", "OEE 与停机", "`/api/oee/*`：三要素、门禁解锁、损失树、停机事件与 MTBF"),
]

#: 时序点位对象的完整形状。``/api/ts`` 与 ``/api/quality`` 好几处共用，抽出来
#: 单独一份，免得同一个形状在 RESPONSE 里抄三遍还抄歪。
_POINT_SHAPE = (
    "{deviceId, deviceName, param, paramCode, propertyName, category, "
    "physicalQuantity, dataType, valueMode, semantics, aggregation, decimals, unit, "
    "lsl, usl, target, limitSource, meaning, dataQuality, usableForStatistics, "
    "has_spec, has_both_limits, has_target, limit_class, limit_class_label, "
    "requires_review, acceptance_allowed, spec_source, spec_source_label, "
    "guard:{skip,code,reason,hint}, limits:{lsl,usl,target,unit}, spec, "
    "stats:{count,n,min,max,mean,firstTs,lastTs,firstTsMs,lastTsMs,intervalP50Ms,"
    "unit}, source:{table,column,timeColumn,timeJoin}, rowCount, samples:[…]}"
)

#: 每个端点 ``data`` 的形状。``list<…>`` 表示 data 本身就是数组。
RESPONSE: dict[tuple[str, str], str] = {
    # ── 系统 ──────────────────────────────────────────────────────────
    # 注意：``GET /`` 是 include_in_schema=False 的服务索引，不在 OpenAPI 里，
    # 所以这里也不列（想冒烟测试直接 curl 根路径即可）。
    ("GET", "/health"): (
        "**裸对象，无信封** `{ok, service, time, uptime_s, agent:{ready}, "
        "llm:{model,configured}, db:{server,port,user,database,schema,configured,"
        "password_source}, skills, cache:{entries,live}}`；`deep=1` 时 `db.probe` 带探活结果"
    ),
    ("GET", "/download"): "文件流（`FileResponse`），根目录限定在 reports/output/uploads/data/tmp",
    # 下面三个根路径是**历史别名**，形状与 /api/v1/* 不同（外面多包了一层 {total, items}），
    # 新代码统一用 /api/v1/meta、/api/v1/skills、/api/v1/subagents。
    ("GET", "/meta"): "**历史别名**（建议改用 `/api/v1/meta`）`{service, llm, subagents, subagent_load_errors, tools, tables, endpoints}`",
    ("GET", "/skills"): "**历史别名**（建议改用 `/api/v1/skills`，那里返回数组）`{total, executable, items:[{name, executable, entry, description}]}`",
    ("GET", "/subagents"): "**历史别名**（建议改用 `/api/v1/subagents`，那里返回数组）`{total, items:[{name, description, tools, middleware, skills}]}`",
    ("GET", "/api/v1/meta"): "`{service, llm:{model,base_url,configured,temperature,max_tokens}, subagents, subagent_load_errors, tools, tables, endpoints}`",
    ("GET", "/api/v1/subagents"): "`list<{name, description, tools:[str], middleware:[str], skills:[str]}>` + `meta.total`",
    # ── 平台总览看板 ──────────────────────────────────────────────────
    ("GET", "/api/v1/dashboard/overview"): (
        "`{generated_at, window:{days,start,end,previous,comparable}, "
        "data_span:{first,last,days}, "
        "kpis:[{key:output|uph|yield|rework, value, unit, prev, delta:{diff,ratio}, better, tone, comparable, note}], "
        "oee:{quality:{status,value,proxy,reason}, time:{status,value,proxy,note,slots_used,slots_total,reason}, "
        "performance:{status,value,reason}, composite:{status,value,reason}}, "
        "sections:{trend:{status,rows,has_data}, stations_ng:{status,rows,min_sample}, "
        "stations_cycle:{status,rows}, stations_gap:{status,rows,proxy,window_minutes,shift_hours}, "
        "wip:{status,rows}}, "
        "platform:{tables,tools,subagents,skills}, degraded:[{section,code,message,hint}]}` "
        "+ `meta{window, cache_seconds}`；数值缺失一律 `null`（不返回 0 冒充）"
    ),
    # ── 产线实时 ──────────────────────────────────────────────────────
    ("GET", "/api/v1/live/snapshot"): (
        "`{anchor:{mode,at,source,db_now,latest_data_at,data_lag_seconds,"
        "window_lag_seconds,is_stale,candidates:[{key,at}]}, "
        "window:{minutes,start,end,buckets,bucket_minutes}, "
        "kpis:{steps,packs,ng,ng_rate,avg_cycle_s,p90_cycle_s,crossings,"
        "done_packs,wip_packs,rework_packs,ng_packs,stations_total,"
        "stations_active,devices_total,devices_online,devices_offline,devices_auto}, "
        "stations:[{code,name,devices,devices_offline,devices_auto,steps,ng,"
        "ng_rate,packs,processes,avg_cycle_s,p90_cycle_s,crossings,last_step_at,"
        "last_cross_at,last_step_age_s,last_cross_age_s,idle_minutes,"
        "level:offline|idle|sparse|normal|busy}], "
        "devices:[{code,station,work_station,outline,auto,mes_control,model,at,"
        "age_s,state:online|offline}], "
        "events:[{kind:step|ng|call,at,station,pack,code,name,result,cycle_s,"
        "exec,attempt,call_type,caller}], "
        "series:{labels,steps,ng,avg_cycle_s}, "
        "degraded:[{section,code,message,hint}], parts:[str]}` "
        "+ `meta{anchor, window, parts, cache_seconds}`；`parts` 未包含的段落"
        "整段省略，对应 KPI 为 `null`"
    ),
    ("GET", "/api/v1/live/stations/{code}"): (
        "`{anchor:{…同快照}, window:{…}, "
        "station:{code,name,devices,devices_offline,devices_auto,steps,ng,ng_rate,"
        "packs,processes,avg_cycle_s,p90_cycle_s,crossings,last_step_at,"
        "last_cross_at,last_step_age_s,last_cross_age_s,idle_minutes,level}, "
        "kpis:{steps,packs,ng,ng_rate,avg_cycle_s,p90_cycle_s,crossings,processes,"
        "last_cross_age_s,devices,devices_offline}, "
        "devices:[{…同快照}], "
        "processes:[{code,name,steps,ng,ng_rate,avg_cycle_s}], "
        "series:{labels,steps,ng,avg_cycle_s}, "
        "recent:[{at,pack,code,name,result,cycle_s,exec,attempt}], degraded:[…]}`"
    ),
    # ── 对话 ──────────────────────────────────────────────────────────
    ("POST", "/chat/stream"): "`text/event-stream`：每条 `data: {type, …}`，事件类型见《前端对接指南》§5",
    ("POST", "/chat"): "`{thread_id, text, usage, elapsed_ms, attachments:[附件 DTO], artifacts:[报告产物], report_warning}`（非流式，调试用）",
    ("GET", "/chat/health"): "`{ready, model, error, sessions}`（**裸对象，无信封**）；`ready=false` 不影喍其他接口",
    ("GET", "/chat/sessions"): "`{total, items:[{thread_id, records, bytes, updated_at}]}`（**裸对象**）",
    ("GET", "/chat/sessions/{thread_id}"): "`{thread_id, records:[原始 JSONL 行]}`（**裸对象**）",
    # ── 取数 ──────────────────────────────────────────────────────────
    ("GET", "/api/v1/data/health"): "`{configured, drivers:[str], reason, config:{server,port,user,database,schema,connection,timeout}}`（**不含口令**）",
    ("POST", "/api/v1/data/query"): "结果集 `{columns, column_types, rows, row_count, truncated, latency_ms, driver, title, warnings, sql}` + `meta{row_count,truncated}`",
    ("POST", "/api/v1/data/bundle"): "`{statements:[结果集 | {index, ok:false, sql, error}], statement_count, ok_count, failed_count, total_rows, elapsed_ms}`",
    ("POST", "/api/v1/data/profile"): "`{row_count, truncated, latency_ms, driver, columns:[{column, non_null, null_ratio, distinct, constant, all_null, top_values, min, max, mean}], constant_columns, all_null_columns, sql}`",
    ("GET", "/api/v1/data/sample/{table}"): "结果集 + `table_meta:{table, comment, domain, business_key, primary_keys, column_count}`",
    ("POST", "/api/v1/data/export"): "导出条目 `{name, csv, rows, columns, column_names, bytes, sha256, table, generated_at, truncated, download_url, path}` + `meta.batch`",
    # ── 表清单（质量中心选表）───────────────────────────────────────
    ("GET", "/api/v1/catalog/tables"): "`list<{table, comment, domain, domain_label, column_count, primary_keys, business_key, is_log}>` + `meta{total,prefix,domain,keyword}`",
    # ── 导出批次 ──────────────────────────────────────────────────────
    ("POST", "/api/v1/exports"): "批次 `{batch, tag, created_at, dir, file_count, failed_count, total_rows, files:[导出条目], failed:[{name, sql, error}]}`",
    ("GET", "/api/v1/exports"): "`list<{batch, tag, created_at, file_count, total_rows, total_bytes, legacy, dir}>` + `meta.total`",
    ("GET", "/api/v1/exports/{batch}"): "单批次清单（同上，含 `files:[导出条目]` 与 `dir`）",
    ("GET", "/api/v1/exports/{batch}/files/{filename}"): "文件流 `text/csv`，带 `Content-Disposition`（文件名可能是中文）",
    ("DELETE", "/api/v1/exports/{batch}"): "`{batch, deleted_files, freed_bytes, deleted_at}`",
    # ── 质量 ──────────────────────────────────────────────────────────
    ("GET", "/api/v1/quality/specifications"): "`list<{table, column, lsl, usl, target, unit, note, source, updated_at}>` + `meta{total,revision,updated_at,path}`",
    ("GET", "/api/v1/quality/specifications/coverage"): "`{tables:[{table, comment, numeric_columns, covered, ratio, missing_columns}], table_count, numeric_columns, covered, ratio, spec_items, revision}`",
    ("GET", "/api/v1/quality/specifications/history"): "`list<{revision, action, table, column, at, source, before, after}>` + `meta{total,page,size,revision,path}`",
    ("GET", "/api/v1/quality/specifications/{table}/{column}"): "单条规范限（同列表项）",
    ("POST", "/api/v1/quality/specifications"): "`{item:{…}, revision, action, before}`",
    ("PUT", "/api/v1/quality/specifications/{table}/{column}"): "`{item:{…}, revision, action, before}`",
    ("DELETE", "/api/v1/quality/specifications/{table}/{column}"): "`{item, revision, action:\"delete\", before}`",
    ("POST", "/api/v1/quality/capability"): "`{table, column, status, spec:{lsl,usl,target,source,revision,unit,note}, overall:{n,mean,min,max,stdev,pstdev,cp,cpk,pp,ppk,ooc,ooc_ppm,grade,advice,cpk_ppk_gap,warnings}, groups:[…], group_by, row_count, truncated, driver, sql, message}` + `meta.status`",
    ("GET", "/api/v1/quality/capability/dashboard"): "`list<能力快照>` + `meta{total,page,size,weakest,snapshots}`",
    ("GET", "/api/v1/quality/capability/trend/{table}/{column}"): "`{table, column, status, message, points:[{at, n, cpk, ppk, spec_changed, …}], count, stale_points, current_spec, note}`",
    ("GET", "/api/v1/quality/spc/{table}/{column}"): "`{table, column, chart:\"I-MR\", status, message, n, center, sigma, mr_bar, ucl, lcl, points:[{index,value,ts,mr}], violations:[…], violation_count, row_count, truncated, sql}`",
    ("POST", "/api/v1/quality/spc/{table}/{column}"): "同 `GET` 版（条件放在请求体里）",
    ("GET", "/api/v1/quality/spc/history/{table}/{column}"): "控制图历史快照（结构与能力趋势一致）",
    ("GET", "/api/v1/quality/overview"): "`{generated_at, spec:{items,revision,numeric_columns,covered,ratio}, capability:{snapshots,columns_tracked,columns_ok,weakest}, uncovered_tables:[…]}`",
    ("GET", "/api/v1/quality/ops/overview"): "`{window, eol:{packs,fpy,finalYield,retestRate,firstNg}, screw:{points,pointFirstPass,pointFinalPass,packFirstPass,firstNgPacks}, welding:{packs,pointNgRate,finalNgPackRate,finalNgPacks}, glue:{packs,ngRate,specMismatch}, quality:{empty}}`",
    ("GET", "/api/v1/quality/ops/eol"): "`{window, filters, kpis:{tests,packs,firstOk,firstNg,finalOk,finalNg,retestPacks,ngTests,fpy,finalYield,retestRate}, trend:[…], ngByProgram:[…], ngByProduct:[…], ngByWorkOrder:[…], recentNg:[…], recovery, quality}`",
    ("GET", "/api/v1/quality/ops/screw"): "`{window, filters, kpis:{rows,packs,positions,ngRows,points,firstNgPoints,finalNgPoints,firstNgPacks,finalNgPacks,pointFirstPass,pointFinalPass,packFirstPass}, byStation:[…], byPosition:[…], retryDistribution:[…], parameterStats:{ok,ng}, quality}`",
    ("GET", "/api/v1/quality/ops/welding"): "`{window, filters, kpis:{tests,packs,ok,ng,unknown,points,finalNgPoints,firstNgPacks,finalNgPacks,pointNgRate,finalNgPackRate}, parameterStats:{outerPower,defocus,speed,gasFlow}, riskPacks:[…], coverage, quality}`",
    ("GET", "/api/v1/quality/ops/glue"): "`{window, filters, kpis, parameters:{GlueVolume,GlueWidth,GlueRatio,GlueSpeed}, byStation:[…], specChecks:[…], specMismatch, quality}`",
    ("POST", "/api/v1/quality/snapshots/purge"): "`{keep_days, cutoff, dry_run, candidates, deleted}`",
    # ── 会话 ──────────────────────────────────────────────────────────
    ("GET", "/api/v1/conversations"): "`list<{thread_id, title, title_source, preview, last_role, turns, messages, bytes, attachments, updated_at}>` + `meta{total,page,size,offset}`",
    ("GET", "/api/v1/conversations/{thread_id}"): "`{thread_id, messages:[{ts, role, content, failed, extras}], count, total, limit, offset, turns, answers, failed_answers, attachments, attachment_bytes, created_at, updated_at}`",
    ("PUT", "/api/v1/conversations/{thread_id}"): "`{thread_id, title, title_source}`（`title_source` 为 `user`/`auto`；传空串 = 恢复自动取首句）",
    ("GET", "/api/v1/conversations/{thread_id}/stats"): "`{thread_id, turns, messages, answers, failed_answers, attachments, attachment_bytes, created_at, updated_at}`",
    ("GET", "/api/v1/conversations/{thread_id}/trace"): "`{thread_id, count, turns:[{ts, question, failed, ok, version, model, elapsed_ms, chars, usage:{input_tokens,output_tokens,total_tokens}, error:{code,message,hint}|null, heartbeats, truncated, steps:[{step_id, kind:llm|tool|subagent, label, name, node, state:running|done, start_ms, duration_ms, args, preview, ok, interrupted}]}]}` + `meta{thread_id,turns}`",
    ("GET", "/api/v1/conversations/{thread_id}/export"): "`{thread_id, markdown, chars, filename, stats:{…}}` + `meta{thread_id,chars}`",
    ("POST", "/api/v1/conversations/batch-delete"): "`{deleted:[thread_id], missing:[thread_id], count}`",
    ("DELETE", "/api/v1/conversations/{thread_id}"): "`{thread_id, deleted}`",
    # ── 附件 ──────────────────────────────────────────────────────────
    ("POST", "/api/v1/portal/upload"): "`{thread_id, saved:[附件记录], skipped:[{name, code, message, hint}]}` + `meta.total_bytes`；附件记录含 `{file_id, name, stored_name, kind:document|image, format, mime, size, bytes, status, parseStatus, pages, sheets, rows, chars, summaryLine, error, previewUrl, preview, duplicated}`",
    ("GET", "/api/v1/portal/limits"): "`{max_file_bytes, max_image_bytes, max_files_per_request, max_images_per_request, max_documents_per_request, max_total_bytes, max_chars_per_file, max_chars_total, max_preview_chars, retention_days, ttl_days, inline_chars, inline_total_chars, inline_table_rows, inline_sheets, pdf_vision_enabled, pdf_vision_pages, docx_images_enabled, docx_image_max, docx_image_min_bytes, allowed_extensions, rejected_with_hint, upload_root, limits_file, multipart_available}`",
    ("GET", "/api/v1/portal/files"): "`list<附件记录>` + `meta{total,thread_id,total_bytes}`；记录含 `{file_id, name, stored_name, kind, format, mime, size, bytes, sha256, status, parseStatus, pages, sheets, rows, chars, summaryLine, summary, error, previewUrl, created_at, path}`",
    ("GET", "/api/v1/portal/files/{thread_id}/{stored_name}"): "文件流；`inline=true` 时用 `Content-Disposition: inline`（图片预览），否则 `attachment`",
    ("DELETE", "/api/v1/portal/files/{thread_id}/{stored_name}"): "`{thread_id, stored_name, freed_bytes, meta_removed}`",
    ("POST", "/api/v1/portal/prune"): "`{keep_days, cutoff, dry_run, candidates, deleted, freed_bytes, items:[…]}`",
    # ── 用量 ──────────────────────────────────────────────────────────
    ("GET", "/api/v1/usage/summary"): "`{days, thread_id, totals:{requests,ok_requests,failed_requests,threads,prompt_tokens,completion_tokens,total_tokens,elapsed_ms,tool_calls,llm_calls,answer_chars,success_rate,tokens_per_request}, latency:{avg_ms,p95_ms,max_ms}, by_model, by_kind, daily}`",
    ("GET", "/api/v1/usage/trend"): "`list<{bucket, requests, ok_requests, total_tokens, elapsed_ms, tool_calls}>` + `meta{granularity,days,thread_id}`",
    ("GET", "/api/v1/usage/requests"): "`list<用量明细行>` + `meta{total,page,size}`",
    ("GET", "/api/v1/usage/pricing"): "`{currency, unit, models:{name:{input,output}}, default:{input,output}, configured, path, hint}`",
    ("GET", "/api/v1/usage/cost"): "`{days, currency, configured, models:[{model, prompts, completions, cost}], total_cost, hint}`（未配单价时 `total_cost=null`）",
    ("POST", "/api/v1/usage/purge"): "`{keep_days, cutoff, dry_run, candidates, deleted}`",
    # ── 人效 ──────────────────────────────────────────────────────────
    ("GET", "/api/v1/efficiency/summary"): "`{days, requests, ok_requests, active_threads, requests_per_day, total_tokens, tokens_per_request, tool_calls_per_request, llm_calls_per_request, success_rate, latency, ai_minutes, saved_minutes, saved_hours, saved_value, currency, leverage, leverage_note, assumptions, disclaimer}`",
    ("GET", "/api/v1/efficiency/threads"): "`list<{thread_id, requests, ok_requests, total_tokens, saved_minutes, saved_value, last_at}>` + `meta{total,page,size,days,currency,assumptions}`",
    ("GET", "/api/v1/efficiency/hourly"): "`{days, points:[{hour, requests, ok_requests, total_tokens}], peak_hour, peak_requests, note}`",
    # ── 长城同名接口（阶段 F）：外层是 {success, data}，不是 {code, data, message} ──
    ("GET", "/api/usage/summary"): (
        "`{success, data:{requests, ok_count, failed_count, llm_calls, tool_calls, "
        "prompt_tokens, completion_tokens, total_tokens, cache_hit_tokens, elapsed_ms, "
        "cost, avg_elapsed_ms, success_rate, currency, days}, start_date, end_date}`"
    ),
    ("GET", "/api/usage/daily"): "`{success, data:[{period, requests, ok_count, failed_count, llm_calls, tool_calls, prompt_tokens, completion_tokens, total_tokens, cache_hit_tokens, elapsed_ms, cost, avg_elapsed_ms, success_rate}], start_date, end_date, granularity, currency}`",
    ("GET", "/api/usage/weekly"): "同 `/api/usage/daily`，`granularity=week`（ISO 周，`2026-W45`），默认窗口 56 天",
    ("GET", "/api/usage/monthly"): "同 `/api/usage/daily`，`granularity=month`（`2026-11`），默认窗口 365 天",
    ("GET", "/api/usage/custom"): "同 `/api/usage/daily`；`granularity=day|week|month`，非法值回退 `day`",
    ("GET", "/api/usage/requests"): (
        "`{success, data:[{id, created_at, thread_id, request_id, endpoint, kind, model, "
        "intent, username, status, ok, error, elapsed_ms, llm_calls, tool_calls, "
        "prompt_tokens, completion_tokens, total_tokens, cache_hit_tokens, cost, pricing_key}], "
        "total, page, page_size, pages, entrypoints, start_date, end_date}`"
    ),
    ("GET", "/api/usage/pricing"): (
        "`{success, data:{currency, unit, models:[{model, input, output, cache_hit, is_default}], "
        "default:{input, output, cache_hit}, note}}`；`is_default=true` 那行是兼容行，不是真模型"
    ),
    ("GET", "/api/ai-efficiency/summary"): (
        "`{success, data:{event_count, total_elapsed_ms, total_saved_hours, total_saved_value, "
        "avg_multiplier}, start_date, end_date, days, currency, disclaimer}`"
    ),
    ("GET", "/api/ai-efficiency/overview"): "同 `summary`，`data` 额外多 `enabled`、`event_total`、`sources:[{key,label,event_count,total_saved_hours,total_saved_value}]`",
    ("GET", "/api/ai-efficiency/timeline"): "`{success, data:[{period, event_count, total_elapsed_ms, total_saved_hours, total_saved_value, avg_multiplier}], granularity, start_date, end_date, days, currency, disclaimer}`",
    ("GET", "/api/ai-efficiency/by-intent"): "`{success, data:[{key, label, event_count, total_elapsed_ms, total_saved_hours, total_saved_value, avg_multiplier}], dimension:'intent', …meta}`，按节省工时倒序；`key=unknown` 的 `label` 是不可分类",
    ("GET", "/api/ai-efficiency/by-skill"): "同 `by-intent`，`dimension:'skill'`，`label` 即技能名",
    ("GET", "/api/ai-efficiency/by-source"): "同 `by-intent`，`dimension:'source'`，`label` 为 对话/报告/技能调用",
    ("GET", "/api/ai-efficiency/by-user"): "`{success, data:[{user_id:0, username:'匿名用户', is_anonymous:true, event_count, total_saved_hours, total_saved_value, avg_multiplier}], anonymous:true, …meta}`；华翔无用户体系，至多一行",
    ("GET", "/api/ai-efficiency/records"): (
        "`{success, items:[…], data:[…], total, page, page_size, pages, …meta}`"
        "（`items` 与 `data` 同内容，长城两代页面各读一个）；行含 `id, event_id, source_type, "
        "user_id, username, is_anonymous, endpoint, intent, skill_name, thread_id, request_id, "
        "ai_elapsed_ms, multiplier, multiplier_key, hourly_rate, saved_hours, saved_value, "
        "currency, capped, status, metadata, created_at`"
    ),
    ("GET", "/api/ai-efficiency/conversation/{thread_id}"): "`{success, data:{thread_id, event_count, ai_elapsed_ms, saved_hours, saved_value, avg_multiplier, currency, records:[…]}, disclaimer}`；只取主记录，不与技能级明细相加",
    ("GET", "/api/ai-efficiency/config"): (
        "`{success, enabled, data:{enabled, currency, default_multiplier, min_elapsed_ms, "
        "max_saved_hours, default_hourly_rate, by_intent, by_skill, by_endpoint, "
        "intent_hourly_rates, skill_whitelist, skill_blacklist, aggregation, intents, disclaimer}}`"
    ),
    # ── 分析（Markdown）──────────────────────────────────────────────
    ("GET", "/api/v1/queries/oee"): "**string（Markdown）**：多段带编号的 SQL + `meta.range`",
    ("GET", "/api/v1/queries/dashboard"): "**string（Markdown）**",
    ("GET", "/api/v1/queries/integration"): "**string（Markdown）**",
    ("POST", "/api/v1/trace/pack"): "**string（Markdown）**：多步 SQL",
    ("POST", "/api/v1/trace/module"): "**string（Markdown）**：多步 SQL",
    ("POST", "/api/v1/quality/fpy"): "**string（Markdown）**：FPY SQL",
    ("POST", "/api/v1/scaffold/entity"): "**string（Markdown 代码块）**：实体类源码",
    ("POST", "/api/v1/ddl/impact"): "**string（Markdown）**：影响面清单",
    ("POST", "/api/v1/ddl/migration"): "**string（Markdown 代码块）**：迁移脚本骨架 + `meta.warning`",
    # ── 工具 / 技能 ───────────────────────────────────────────────────
    ("GET", "/api/v1/tools"): "`list<{name, summary, args:[{name, description, required, default}]}>` + `meta.total`",
    ("GET", "/api/v1/tools/{name}"): "`{name, description, args:[…]}`",
    ("POST", "/api/v1/tools/{name}"): "工具原生返回（**string 或 dict 都可能**，按 `GET /tools/{name}` 的说明取用）+ `meta.tool`",
    ("GET", "/api/v1/skills"): "`list<{name, executable, entry, description}>` + `meta{total,executable}`",
    ("POST", "/api/v1/skills/{name}/run"): "`{ok, kind, duration_ms, stdout, stderr, message}`",
    # ── 产线时序 /api/ts/*（对齐长城 api/diecast.ts 的 13 个 GET）────────
    # 这一族**不套信封**：裸对象直接给页面（长城的 unwrapData 只在 data 是对象
    # 时才下钻，裸对象和 {data:{…}} 都能吃，这里选少一层）。
    # 参数用 start/end；`/api/oee/*` 用的是 start/stop —— 两套都要支持，别统一。
    ("GET", "/api/ts/config"): (
        "**裸对象** `{line:{code,name,workshop,timezone,dayAnchorHour,taktSeconds,"
        "shifts:[{code,name,startMinutes,endMinutes,start,end}]}, deviceGranularity, "
        "generatedAt, devices:[{deviceId,deviceName,deviceKind,…}], "
        "limits:{maxRows,defaultRows}, windows:[str], configPath}`"
    ),
    ("GET", "/api/ts/line"): (
        "`{code,name,workshop,timezone,dayAnchorHour,taktSeconds,shifts:[{…}]}`；"
        "`live=1` 时追加 `devices:[{…同 /api/ts/devices}]`"
    ),
    ("GET", "/api/ts/range"): (
        "`{first,last,rows,devices:{<deviceId>:{first,last,rows}},now,ttl_seconds}`"
        "（全库真实有数的范围，OEE 页首屏用它定窗口；服务端缓存 60s）"
    ),
    ("GET", "/api/ts/devices"): (
        "`{devices:[{deviceId,deviceName,deviceKind,deviceKindName,vendor,"
        "workstationCode,lineCode,workshop,pointCount,rowCount,tsdbSeries}], "
        "summary:{device_count,point_count,row_count}, line:{…同 /api/ts/line}}`"
    ),
    ("GET", "/api/ts/devices/{device_id}"): (
        "`{deviceId,deviceName,deviceKind,deviceKindName,vendor,workstationCode,"
        "lineCode,workshop,pointCount,rowCount,tsdbSeries,note,equipment:[…],"
        "processes:[…],line:{…},points:[" + _POINT_SHAPE + ",…]}`"
    ),
    ("GET", "/api/ts/devices/{device_id}/points"): (
        "`{deviceId,deviceName,points:[" + _POINT_SHAPE + ",…], "
        "summary:{point_count,analyzable_point_count,shown,row_count}}`"
    ),
    ("GET", "/api/ts/devices/{device_id}/points/{param}"): (
        "单个点位对象（形状见 `GET …/points` 的 `points[]`）+ `samples:[{ts,ts_ms,"
        "value,t,v}]`（最近 20 个读数）"
    ),
    ("GET", "/api/ts/devices/{device_id}/data"): (
        "`{deviceId, series:{<param>:{unit, points:[{t,v}], n}}, start, stop, "
        "n}`；`n` 是所有点位行数之和，`limit` 上限 20000（每个点位各自受限）"
    ),
    ("GET", "/api/ts/devices/{device_id}/latest"): (
        "`{deviceId, latest:{<param>:{t,v,unit}|null}, at}`；区间内没有读数时该"
        "点位为 `null`（**不是 0**）"
    ),
    ("GET", "/api/ts/devices/{device_id}/aggregate"): (
        "`{deviceId, window, fn, start, stop, series:{<param>:{unit, points:[{t,v,n}], n}}}`"
        "；`window` 形如 `-1h` / `-30min` / `-1d`，`fn` 取 avg/min/max/sum/count/last"
    ),
    ("GET", "/api/ts/devices/{device_id}/stats"): (
        "`{deviceId, start, stop, stats:{<param>:{count,n,min,max,mean,firstTs,"
        "lastTs,firstTsMs,lastTsMs,intervalP50Ms,unit}}}`；取不到数时该点位是全 "
        "`null` 的 `_empty_stats()` 而不是缺键"
    ),
    ("GET", "/api/ts/devices/{device_id}/samples"): (
        "`{deviceId, param, unit, profile, samples:[{ts,ts_ms,value,t,v[,raw]}], n, "
        "summary:{n,count,mean,min,max,stdev,unit,first,last}, "
        "analysis:{status,center,sigma,mr_bar,ucl,lcl}, start, stop}`；"
        "`profile=spc` 会把相邻重复值合并（控制图用），`with_values=1` 才带 `raw`"
    ),
    ("GET", "/api/ts/devices/{device_id}/readiness"): (
        "`{deviceId, param, status, usable, n, skip, reason, hint, summary:{…同 "
        "samples 的 summary}}`；`skip=true` 表示这个点位**不该进统计**（"
        "`reason`/`hint` 是给人看的原因与建议）"
    ),
    # ── 质量中心 /api/quality/*（长城「质量检测 / 过程控制」页用）────────
    # 同样是裸对象；只有页面直接读 `res.success` 的那几个带 `success`。
    ("GET", "/api/quality/overview"): (
        "`{success, line:{…}, device_count, point_count, analyzable_point_count, "
        "spec_configured, spec_coverage, devices:[{device_id,device_name,"
        "point_count,analyzable_point_count,spec_configured,spec_coverage,…}], "
        "capability_snapshot_count, note}`"
    ),
    ("GET", "/api/quality/specifications"): (
        "`{items:[{device_id,param,metric_field,property_name,table,column,lsl,usl,"
        "target,unit,enabled,limit_class,limit_class_label,requires_review,"
        "acceptance_allowed,has_spec,has_both_limits,source,source_type,remark,"
        "material_batch,drawing_no,note,revision,updated_at}], total, page, "
        "page_size, total_pages, revision}`；`revision` 是**整表修订号**，"
        "任何写操作 +1（前端据此判断要不要重拉）"
    ),
    ("GET", "/api/quality/specifications/coverage"): (
        "`{success, devices:[{device_id,device_name,point_count,"
        "analyzable_point_count,spec_configured,spec_coverage,limit_class_counts}]"
        ", totals:{…}}`"
    ),
    ("GET", "/api/quality/specifications/{device_id}/{metric}"): (
        "规范限记录（形状同 `GET /api/quality/specifications` 的 `items[]`）；"
        "`raw=1` 时只回 `{device_id,metric_field,lsl,usl,target,unit,enabled,limit_class}`"
    ),
    ("POST", "/api/quality/specifications"): (
        "`{item:{…同规范限记录}, revision, action:create|update, before}`；"
        "`before=null` 表示新建"
    ),
    ("PUT", "/api/quality/specifications/{device_id}/{metric}"): (
        "`{item:{…}, revision, action:update|create, before:{…}|null}`"
    ),
    ("DELETE", "/api/quality/specifications/{device_id}/{metric}"): (
        "`{deleted:{…被删掉的记录}|null, revision}`"
    ),
    ("POST", "/api/quality/specifications/bootstrap"): (
        "**默认 `dry_run=true`**，只预览不落库：`{dry_run, candidates:[{device_id,"
        "metric_field,lsl,usl,target,sample_size,basis,note}], total, applied, "
        "revision, note}`"
    ),
    ("GET", "/api/quality/storage"): (
        "`{success, spec_ledger:{path,exists,size_bytes,revision,rows}, "
        "snapshots:{path,rows,latest}, device_map:{path,devices,points}}` —— "
        "「数据底座」页用它展示账本落盘情况"
    ),
    ("GET", "/api/quality/spc/rules"): (
        "`{success, chart_types:[{key,label,description}], sigma_method, "
        "items:[{code,name,short,description,chart_types,severity}], total}`"
        "（判异规则目录：`WE1…WE8` + `B1…B4`）"
    ),
    ("GET", "/api/quality/spc/chart-data/{device_id}/{metric}"): (
        "`{success, device_id, param, metric_field, chart_type, chart_kind, source, "
        "window:{start,end,n}, n, n_raw, subgroup_size, acf1, center, cl, sigma, "
        "sigma_method, mr_bar, ucl, lcl, k, lsl, usl, target, spec:{…}, "
        "points:[{…}], violations:[{code,name,index,at,value,severity,description,"
        "hint}], violation_count, status, caveats:[str]}`"
    ),
    ("GET", "/api/quality/spc/control-limits/{device_id}/{metric}"): (
        "同上但 `violations` 恒为 `[]` —— 只算控制限、不做判异（图上画中心线和 "
        "UCL/LCL 用）"
    ),
    ("GET", "/api/quality/spc/describe/{device_id}/{metric}"): (
        "`{success, device_id, param, metric_field, table, column, unit, status, n, "
        "window:{…}, requirement:{lsl,usl,target,has_spec,has_both_limits,"
        "has_target,limit_class,limit_class_label,requires_review,"
        "acceptance_allowed,unit}, stats:{…同 samples 的 summary}}`"
    ),
    ("GET", "/api/quality/spc/history/{device_id}/{metric}"): (
        "`{success, device_id, metric_field, items:[{…一次判异计算的留痕}], total}`"
    ),
    ("POST", "/api/quality/spc/calculate/{device_id}/{metric}"): (
        "与 `GET …/chart-data` 同形（多一层 `persisted`），参数走 **query**："
        "`chart_type` / `window` / `start` / `end` / `persist`"
    ),
    ("GET", "/api/quality/capability/dashboard"): (
        "`{success, index_type, phase, items:[{device_id,metric_field,cpk_value,"
        "capability_level,capability_level_label,sample_size,status,spec_source,…}], "
        "total, status_counts:{<status>:n}, snapshot_count}`"
    ),
    ("GET", "/api/quality/capability/index/{device_id}/{metric}"): (
        "`{success, device_id, param, metric_field, table, column, index_type, phase, "
        "status, cp_value, cpk_value, cpu_value, cpl_value, pp_value, ppk_value, "
        "cpm_value, cm_value, cmk_value, mean_value, sigma_value, sigma_short, "
        "sigma_long, sigma_method, lsl, usl, target, spec_source, spec_has_spec, "
        "limit_class, limit_class_label, acceptance_allowed, capability_level, "
        "capability_level_label, sample_size, window_start, window_end, "
        "reference_only, suggested_limits:{lsl,usl,target,basis,acceptance_allowed,"
        "note}, caveats:[str], note}`"
    ),
    ("POST", "/api/quality/capability/calculate/{device_id}/{metric}"): (
        "同上（算完默认 `persist=true` 落一条快照）；`material_batch`/`operator_id` "
        "只做留痕，会原样回显"
    ),
    ("POST", "/api/quality/capability/calculate-all"): (
        "`{success, index_type, phase, window, items:[{device_id,metric_field,status,"
        "cpk_value,cp_value,ppk_value,n}], total, errors:[{device_id,param,error}]}`"
        " —— 逐点位算，**一个点位炸了不影响其它点位**（进 `errors`）"
    ),
    ("GET", "/api/quality/capability/distribution/{device_id}/{metric}"): (
        "`{success, device_id, metric_field, index_type, status, window:{start,end,"
        "n,window_fallback}, spec:{…}, distribution:{histogram,fit,normality,stats}, "
        "capability:{cp,cpk,cpu,cpl,pp,ppk,ppu,ppl,cpm,cm,cmk,mean,sigma_short,"
        "sigma_long,sigma_mr,sigma_method_short,sigma_method_long,sigma_degraded,"
        "sigma_note,subgroup_size,n_subgroups,n,level,level_label,grade,computable,"
        "caveats,checks,confidence,short_term,status,cmk_acceptance,cmk_verdict,"
        "verdict_allowed}, lsl, usl, target}`"
    ),
    ("GET", "/api/quality/capability/trend/{device_id}/{metric}"): (
        "`{success, device_id, metric_field, index_type, phase, points:[{at,"
        "cpk_value,…}], items:[{…快照行}], total, start, stop}`"
    ),
    ("GET", "/api/quality/capability/point-profile/{device_id}/{metric}"): (
        "`{success, device_id, param, metric_field, point:{…点位对象}, window:{…}, "
        "spec, requirement:{…}, capability:{…}, capability_cmk:{…}, distribution:{…}, "
        "control_limits:{…}, out_of_spec:{…}, suggested_limits:{…}, series:[{t,v}], "
        "series_stride, notes:[str], violations:[str]}` —— 单点位的「一页看全」"
        "聚合（过程控制页的详情抽屉用）"
    ),
    # ── OEE 与停机 /api/oee/*（长城「OEE 与停机」页用）───────────────
    # 注意参数是 start/stop（不是 /api/ts 的 start/end）。
    ("GET", "/api/oee/readiness"): (
        "`{oee:{composite,availability,performance,quality}, elements:[{key,label,"
        "actual,theoretical,value,unit,measured,gap_reason,gap_hint}], "
        "availability:{…}, lossTree:{…}, downtime:{…}, window:{start,stop,hours}, "
        "device, source, caveats:[str], staleWarning, prepare:{…}, production:{…}}`"
    ),
    ("GET", "/api/oee/gap"): (
        "`{kpi, requirements:[{component,key,label,required,actual,unit,satisfied,"
        "hint}], satisfied:[str], unlock:[str], blocking_components:{…}}`"
        "（`kpi=oee|availability|performance|quality`，解释「为什么 OEE 算不出来/"
        "为什么没达标」）"
    ),
    ("GET", "/api/oee/unlock"): (
        "`{oeeAllowed, reason, elements:[{key,label,value,measured,gap_reason,"
        "gap_hint}], order:[str], orderNote, note}`"
    ),
    ("GET", "/api/oee/loss-tree"): (
        "`{ok, nodes:[{code,label,hours,share,quantified,source,children:[…]}], "
        "groups:[…], quantifiedCount, attributedCount, quantifiedHours, coverage, "
        "source, caveat}`；`coverage` 是**可归因时长占比**，低于 1 时"
        "`caveat` 必须显示 —— 别把覆盖不全的损失树当成 100% 的解释"
    ),
    ("GET", "/api/oee/downtime/summary"): (
        "`{source, sourceRequested, sourceFallback, device, deviceName, param, "
        "medianCycleSec, totals:{count,downSec,downHours,share}, quality:{…}, "
        "prepare:{…}, sources:[{…}], mtbf:{mtbfSec,mttrSec,…}, impact:{…}, "
        "lossTree:{…}, window:{…}}`"
    ),
    ("GET", "/api/oee/downtime/events"): (
        "`{source, sourceRequested, sourceFallback, device, deviceName, param, "
        "medianCycleSec, events:[{start,end,startAt,endAt,durationSec,durationMin,"
        "kind,reason,source}], totals:{…}, quality:{…}, prepare:{…}, sources:[…], "
        "truncated, note}`"
    ),
    ("GET", "/api/oee/downtime/mtbf"): (
        "`{ok, count, downSec, runSec, windowSec, mtbfSec, mttrSec, mtbfHours, "
        "mttrMin, source, confidence, device}`；`confidence` 为 `low` 时样本太少，"
        "只做参考"
    ),
    # ── 生产计划达成 /api/v1/plan/* ───────────────────────────────
    ("GET", "/api/v1/plan/board"): (
        "`{anchor:{at,source,db_now,latest_data_at,lag_seconds,lag_text,is_stale}, "
        "window:{start,stop,seconds,days,hours,label,defaultDays}, "
        "scope:{station,stationName,planBasis,parts,productiveSeconds,productiveText,"
        "dayCount,workMinutesPerDay,orderCount,woPacks,flowNext}, caliber:{stationNaming,"
        "items:[{key,label,formula,source,note}],planBasis,productiveWindow,shiftDefinition}, "
        "gates:[{id,name,status,statusText,source,sourceText,value,proxyValue,formula,"
        "needs,have,missing,unlock,caveats}], caveats:[str], degraded:[{section,code,message,hint}], "
        "kpis:{attainment:{value,producedQty,goodQty,requiredQty,ngQty,qualityOrderCount,orderCount,text}, "
        "progress:{orderCode,qtyProgress,timeProgress,producedQty,goodQty,requiredQty,healthy}, "
        "shortfall:{value,unit,orderCount}, "
        "onTimeClose:{value,onTime,due,avgOverdueMinutes,text}, "
        "takt:{lineSeconds,theorySeconds,attainment,requiredSeconds,text}}, "
        "trend:[{day,requiredQty,producedQty,goodQty,ngQty,attainment,shortfallQty,unplannedSec,plannedSec}], "
        "stations:[{station,stationName,planQty,planDerived,planBasis,planFormula, "
        "gapComparable,quotaSeconds,quotaShare,processCount,actualPacks,procPacks,gapQty, "
        "loadVariance,procRows,ngRows,ngRate,runSeconds,runText,idleRatio,idleText, "
        "taktSeconds,taktTheory,taktAttainment,packsIn,packsOut,crossPassRate, "
        "flowPassRate,flowNextPacks,unplannedDownSec,plannedDownSec,downEvents, "
        "firstAt,lastAt}], bottleneck:{station,stationName,taktSeconds,nextTaktSeconds, "
        "imbalance,lossPacks,note}, risk:{counts:{high,mid,low,overdue,onTime,done,unknown}, "
        "openCount,items:[…],overdue:[…],model,caveats}, orders:[…], split:{total, "
        "downtime,scrap,material,basis,method,reconcile}, capacityLoss:{downtimePacks, "
        "scrapPacks,totalPacks,taktSeconds,note}}` + `meta{anchor,window,scope,cache_seconds}`；"
        "`plan_basis=takt` 时 `gapComparable=false`、`gapQty=null`（四站定额相同，分摊不自洽）"
    ),
    ("GET", "/api/v1/plan/orders"): (
        "`list<{orderCode,orderType,orderTypeLabel,customerPartNo,planStart,planEnd,requiredQty, "
        "producedQty,mesQty,productionQty,productionSource,productionSourceLabel,qualityKnown,qtyMismatch, "
        "goodQty,ngQty,shortfallQty,attainment,qtyProgress,timeProgress,actualStart,actualEnd, "
        "overdueMinutes,onTime,orderStatus,planner,stationPacks,bottleneckTakt, "
        "risk:{level,phase,reason,projectedEnd,delayMinutes,…}}>` + "
        "`meta{total,page,size,anchor,window}`"
    ),
    ("GET", "/api/v1/plan/caliber"): (
        "`{stationNaming:{source,differs:[{code,dbName,docName}],note,names:{code:name}}, "
        "items:[{key,label,formula,source,note}], planBasis:{wo,takt}, productiveWindow, "
        "shiftDefinition:{shifts,workMinutesPerDay,dayAnchorHour,note}}`（静态字典，无 DB 访问）"
    ),
    # ── 停机智能分析 /api/v1/downtime/* ────────────────────────────
    ("GET", "/api/v1/downtime/board"): (
        "`{anchor, window, scope:{station,stationName,parts,eventCount,unplannedEvents, "
        "plannedEvents,productiveSeconds,productiveText,dayCount,callCount}, "
        "dataSources:{alarmTable,alarmRows,callTable,callRows,available,note}, "
        "kpis:{totalEvents,unplannedEvents,plannedEvents,totalSeconds,totalText, "
        "unplannedSeconds,unplannedText,unplannedShare,mergedSeconds,mergedText, "
        "mergedUnplannedSeconds,mergedUnplannedShare,overlapSeconds,overlapShare, "
        "plannedSeconds,plannedShare,productiveSeconds,dayCount,lossPacks,taktSeconds, "
        "mttrSeconds,mttrMedianSeconds,mtbfHours,eventsPerDay,callCount,callPerKPack, "
        "callAlignedRate}, classification:{source,version,plannedCodes,planned, "
        "disclaimer,measured,unplannedHint,notes}, buckets:[{key,name,count,sec,secText,share}], "
        "pareto:{byCode,byGroup,byStation,byHour,byKind,bySeverity} "
        "每个都是 `[{key,name,events,sec,secText,share,cumulative}]`（**未截断**，Σ 等于 totalSeconds）， "
        "stations:[{station,stationName,unplannedSec,unplannedText,events,mttrSeconds, "
        "mttrText,lossPacks,topCode,topCodeName,topShare,mergedSec,share,mtbfHours}], "
        "repeat:{items:[{station,code,name,group,groupName,severity,severityText,count, "
        "sec,secText,avgGapHours,minGapHours,firstAt,lastAt,rule}],count,rule}, "
        "trend:[{prodDay,unplannedSec,plannedSec,events,unplannedShare}], "
        "eventsPreview:[…], caliber:{classification,items:[{key,label,formula,source,note}]}, "
        "gates:[…], caveats:[str], degraded:[…]}`"
    ),
    ("GET", "/api/v1/downtime/events"): (
        "`list<{startAt,endAt,station,code,name,group,groupName,kind,severity,severityText, "
        "bucket,bucketName,sec,secText,rawSec,prodDay,hour}>` + "
        "`meta{total,page,size,anchor,window}`；按 sec 降序"
    ),
    ("GET", "/api/v1/downtime/advice"): (
        "`{anchor, window, scope:{station,anchorMode,taktSeconds,adviceCount}, "
        "items:[{id,rule,title,detail,severity,severityText,priority,station,stationName, "
        "code,codeName,metric:{label,value,text}, evidence:[{label,value}], actions:[str], "
        "expected:{basis,savedSec,savedText,savedPacks,note}, owner, status,statusText, "
        "note,updatedAt,tracked}], summary:{count,bySeverity,byStatus,trackedCount, "
        "potentialSavedSec,potentialSavedText,potentialSavedPacks,nettedNote}, "
        "store:{revision,updatedAt,tracked,counts,countsText,path}, "
        "caliber:{rules:[{id,name,trigger,saveRatio}],note}, caveats:[str], degraded:[…]}`"
    ),
    ("GET", "/api/v1/downtime/advice/history"): (
        "`list<{at,by,id,title,before:{status,note},after:{status,note},revision}>` + `meta{total}`"
    ),
    ("POST", "/api/v1/downtime/advice/{advice_id}/status"): (
        "`{id,title,status,statusText,owner,note,updatedAt,changed,revision}`"
    ),
    ("POST", "/api/v1/downtime/advice/{advice_id}/review"): (
        "`{id,title,status,statusText,owner,note,updatedAt,changed,revision}`（与 /status 同形，"
        "但允许「状态不变、只改结论/责任人」）"
    ),
    # ── 例行化巡检中心 /api/v1/inspect/* ──────────────────────────
    ("GET", "/api/v1/inspect/overview"): (
        "`{serverTime, timezone, scheduler:{enabled,running,timezone,workers,syncSeconds,"
        "startedAt,error,jobCount,jobs:[{jobId,taskId,name,nextRunAt}],nextRunAt}, "
        "tasks:{total,enabled,paused,kinds,invalidCron:[str]}, "
        "lastRun:{runId,taskId,kind,kindName,trigger,scheduledAt,startedAt,finishedAt,"
        "elapsedMs,status,scanned,hits,newHits,resolved,notified,error,meta}, "
        "nextRun:{taskId,name,at}, runs24h:{hours,since,total,ok,failed,skipped,hits,newHits}, "
        "alarms:{total,pending,byStatus,byLevel,byKind,latestSeen}, "
        "trend:[{date,runs,failed,hits,newHits}]}` + `meta{scheduler, generated_at}`"
    ),
    ("GET", "/api/v1/inspect/scheduler"): (
        "`{enabled,running,timezone,workers,syncSeconds,startedAt,error,jobCount,"
        "jobs:[{jobId,taskId,name,nextRunAt}],nextRunAt}`；`running=false` 时看 `error`"
    ),
    ("GET", "/api/v1/inspect/plans"): (
        "`{items:[{taskId,kind,kindName,name,cron,cronValid,enabled,params:{…},"
        "lastRunAt,lastStatus,lastHits,lastError,nextRunAt,revision,createdAt,updatedAt}], "
        "total, enabled, kinds:[{kind,name}]}` —— `nextRunAt` 优先取调度器注册表算出的"
        "真实时间，未启动调度器时退化为 cron 推算"
    ),
    ("GET", "/api/v1/inspect/plans/{task_id}"): (
        "`{taskId,kind,kindName,name,cron,cronValid,enabled,params,lastRunAt,lastStatus,"
        "lastHits,lastError,nextRunAt,revision,createdAt,updatedAt}`"
    ),
    ("PATCH", "/api/v1/inspect/plans/{task_id}"): (
        "同上（改完的完整计划）+ `meta.scheduler` 为重新挂载结果"
        "`{registered,added,removed,skipped,running}`"
    ),
    ("POST", "/api/v1/inspect/plans/{task_id}/run"): (
        "成功：`{status:\"ok\", taskId, kind, trigger, scheduledAt, runId, scanned, hits, "
        "newHits, resolved, notified, alarmIds:[str], meta:{levels:{红灯,判异,预警},"
        "violationsWritten, resolved, notified, notifyFailed, suppressed, watermarkFrom, "
        "note, scanned, channels:[str]}}`；`dry_run=1`：`{status:\"dry-run\", dryRun:true, "
        "taskId, kind, trigger, scheduledAt, scanned, hits, findings:[…], note, elapsedMs}`"
        "（零写入）；同槽位重复调用：`{status:\"skipped\", taskId, kind, note}`"
    ),
    ("POST", "/api/v1/inspect/run-all"): (
        "`{items:[…同 /plans/{id}/run 的单条结果], total, ok, skipped, failed, dry, "
        "kinds:[str]}`；`ok+skipped+failed+dry == total`"
    ),
    ("GET", "/api/v1/inspect/runs"): (
        "`list<{runId,taskId,kind,kindName,trigger,scheduledAt,startedAt,finishedAt,"
        "elapsedMs,status,scanned,hits,newHits,resolved,notified,error,meta}>` + "
        "`meta{total,page,size,pages,statuses}`；按 `scheduled_at` 降序"
    ),
    ("GET", "/api/v1/inspect/runs/latest"): (
        "`{items:[…同上，每条计划一行], total}`；`total` 是本轮有执行的计划数"
    ),
    ("GET", "/api/v1/inspect/runs/{run_id}"): (
        "`{runId,taskId,kind,kindName,trigger,scheduledAt,startedAt,finishedAt,elapsedMs,"
        "status,scanned,hits,newHits,resolved,notified,error,meta, alarms:[…告警行]}`"
    ),
    ("GET", "/api/v1/inspect/alarms"): (
        "`list<{alarmId,fingerprint,kind,kindName,level,status,source,subject,title,detail,"
        "metric,value,threshold,unit,ruleCode,ruleName,bucket,occurCount,firstSeenAt,"
        "lastSeenAt,ackBy,ackAt,ackNote,muteUntil,muteBy,rectifyNo,dispatchDept,"
        "dispatchPerson,dispatchMeasure,planFinish,dispatchedAt,closedAt,closedBy,"
        "closeNote,autoResolved,notifyCount,lastNotifyAt,nextStatuses:[str],payload}>` + "
        "`meta{total,page,size,pages,stats:{total,pending,byStatus,byLevel,byKind,"
        "latestSeen,generatedAt}}`；按等级 → 最近命中时间降序"
    ),
    ("GET", "/api/v1/inspect/alarms/stats"): (
        "`{total,pending,byStatus:{待处理,已确认,已静默,已派单,已闭环},byLevel:{红灯,判异,"
        "预警},byKind:{…},latestSeen,generatedAt}`"
    ),
    ("GET", "/api/v1/inspect/alarms/{alarm_id}"): (
        "告警行 + `actions:[{id,alarmId,taskId,action,operator,note,at,meta}]` 流转时间线"
    ),
    ("GET", "/api/v1/inspect/alarms/{alarm_id}/actions"): (
        "`list<{id,alarmId,taskId,action,operator,note,at,meta}>` + `meta.total`；只增不改"
    ),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/ack"): (
        "改完的完整告警行（`status=已确认`、`ackBy`/`ackAt`/`ackNote` 已填、`nextStatuses` 已收缩）"
    ),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/mute"): (
        "改完的完整告警行（`status=已静默`、`muteUntil`/`muteBy` 已填）；`minutes=0` 表示立即解除"
    ),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/dispatch"): (
        "改完的完整告警行（`status=已派单`、`rectifyNo=RW-INS-xxxxxxxx`、`dispatchDept`/"
        "`dispatchPerson`/`dispatchMeasure`/`planFinish`/`dispatchedAt`）；同一告警重复派单复用同一个号"
    ),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/close"): (
        "改完的完整告警行（`status=已闭环`、`closedBy`/`closedAt`/`closeNote`、`nextStatuses=[]`）"
    ),
    ("GET", "/api/v1/inspect/notify/channels"): (
        "`{enabled,dedupeMinutes,maxPerRun,channels:[{channel,name,enabled,ready,reason,"
        "minLevel,kinds:[str],recipients:[str],cc:[str]}],routes:[{kind,channels:[str],"
        "min_level}],ready}`；`ready=false` 的 `reason` 直接展示给运维，不含任何密钥"
    ),
    ("POST", "/api/v1/inspect/notify/test"): (
        "`{channel,sent,ready,reason,to:[str],elapsedMs,note}`；`sent=false` 时 `reason` 说明是"
        "凭据缺失还是发送失败"
    ),
}

#: 该端点**会**出现的错误码（OpenAPI 推不出来，手写）。没列出的端点只有通用 40001/50001。
FAULTS: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/live/snapshot"): "`503 · 50301` 数据库不可用（5 张表的最新业务时间一个都取不到）",
    ("GET", "/api/v1/live/stations/{code}"): "`400 · 40001` 工位号不合法（只允许字母/数字/`_`/`-`，最长 32）；`404 · 40401` 该工位窗口内没有任何工序、过站与设备记录",
    ("POST", "/api/v1/data/query"): "`403 · 40301` 写操作/危险关键字；`400 · 40001` 表列不存在（`error.hint` 指路 catalog）",
    ("POST", "/api/v1/data/bundle"): "`400 · 40001` 既没给 `tool` 也没给 `sqls`",
    ("POST", "/api/v1/data/profile"): "`403 · 40301`；`400 · 40001` SQL 执行失败",
    ("POST", "/api/v1/data/export"): "`403 · 40301` SQL 未通过只读守卫；`400 · 40001` 语句执行失败",
    ("GET", "/api/v1/data/sample/{table}"): "`400 · 40003` 表名不在字典里",
    ("POST", "/api/v1/exports"): "`400 · 40001` 每一项都失败",
    ("GET", "/api/v1/exports/{batch}"): "`404 · 40401` 批次不存在",
    ("GET", "/api/v1/exports/{batch}/files/{filename}"): "`404 · 40401`；`403 · 40302` 路径越界",
    ("DELETE", "/api/v1/exports/{batch}"): "`404 · 40401` 批次不存在",
    ("GET", "/api/v1/conversations/{thread_id}"): "`404 · 40401` 会话不存在",
    ("PUT", "/api/v1/conversations/{thread_id}"): "`404 · 40401` 会话未命名前不能改名",
    ("GET", "/api/v1/conversations/{thread_id}/stats"): "`404 · 40401`",
    ("GET", "/api/v1/conversations/{thread_id}/trace"): "`404 · 40401` 会话不存在；老会话无轨迹时返回 `count=0`（不是错）",
    ("GET", "/api/v1/conversations/{thread_id}/export"): "`404 · 40401`",
    ("DELETE", "/api/v1/conversations/{thread_id}"): "`404 · 40401`",
    ("POST", "/api/v1/conversations/batch-delete"): "`422 · 40001` `thread_ids` 为空",
    ("POST", "/api/v1/portal/upload"): "`400 · 40001` 一个文件都没通过（全部进 `skipped`）；`501 · 50101` 环境缺 `python-multipart`",
    ("GET", "/api/v1/portal/files/{thread_id}/{stored_name}"): "`404 · 40401` 附件不存在",
    ("DELETE", "/api/v1/portal/files/{thread_id}/{stored_name}"): "`404 · 40401` 附件不存在",
    ("GET", "/api/v1/quality/specifications/{table}/{column}"): "`404 · 40401` 没配过限值",
    ("POST", "/api/v1/quality/specifications"): "`400 · 40001` 上下限都为空 / `lsl>=usl` / `target` 不在区间内",
    ("PUT", "/api/v1/quality/specifications/{table}/{column}"): "`400 · 40001`；`404 · 40401` 原来没配过",
    ("DELETE", "/api/v1/quality/specifications/{table}/{column}"): "`404 · 40401`",
    ("POST", "/api/v1/quality/capability"): "`400 · 40003/40004` 表或列不存在；`400 · 40001` 未配限值且请求也没给",
    ("GET", "/api/v1/quality/spc/{table}/{column}"): "`400 · 40003/40004`；无数据时返回 200 + `status=not_analyzable`",
    ("POST", "/api/v1/skills/{name}/run"): "`400 · 40005` 技能不存在",
    ("POST", "/api/v1/tools/{name}"): "`400 · 40001` 实参名不认识（多传一个就报）；`400 · 40003/40004` 表列不存在",
    ("POST", "/chat/stream"): "`503 · 50302` 未配 LLM key（流内以 `error` 事件下发）",
    ("GET", "/api/v1/plan/board"): "`400 · 40001` `plan_basis` 不是 wo/takt，或 `parts` 里有未知段落",
    ("GET", "/api/v1/downtime/events"): "`400 · 40001` `kind` 不是 planned/unplanned，或 `severity` 不是 critical/high/mid/low/unknown",
    ("POST", "/api/v1/downtime/advice/{advice_id}/status"): "`400 · 40001` 建议 id 为空 / 状态值不认识 / **非法状态跳转**（`error.hint` 列出允许的下一状态）",
    ("POST", "/api/v1/downtime/advice/{advice_id}/review"): "`400 · 40001` 同 /status；状态没变但改了结论时返回 200 + `changed=true`",
    ("GET", "/api/v1/inspect/plans/{task_id}"): "`404 · 40401` 计划不存在（`error.hint` 指向 `/plans`）",
    ("PATCH", "/api/v1/inspect/plans/{task_id}"): (
        "`404 · 40401` 计划不存在；`400 · 40001` cron 不是 5 段 / 字段值非法"
        "（日历合法性写库前真解析，不等到调度时才炸）；`params` 不是 JSON 对象"
    ),
    ("POST", "/api/v1/inspect/plans/{task_id}/run"): "`404 · 40401` 计划不存在",
    ("POST", "/api/v1/inspect/run-all"): "`400 · 40001` `kinds` 里有未知巡检种类（`error.hint` 列出 6 个可选值）",
    ("GET", "/api/v1/inspect/runs/{run_id}"): "`404 · 40401` 运行记录不存在",
    ("GET", "/api/v1/inspect/alarms/{alarm_id}"): "`404 · 40401` 告警不存在",
    ("GET", "/api/v1/inspect/alarms/{alarm_id}/actions"): "`404 · 40401` 告警不存在",
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/ack"): (
        "`404 · 40401`；`409 · 40901` **非法状态跳转**（已闭环是终态，`error.hint` 列出允许的下一状态）"
    ),
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/mute"): "`404 · 40401`；`400 · 40001` 静默时长不在 0~43200；`409 · 40901` 非法状态跳转",
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/dispatch"): "`404 · 40401`；`400 · 40001` 未指定责任人 `person`；`409 · 40901` 非法状态跳转",
    ("POST", "/api/v1/inspect/alarms/{alarm_id}/close"): "`404 · 40401`；`409 · 40901` 已经闭环还再关一次",
    ("GET", "/api/v1/inspect/notify/channels"): "`503 · 50301` 本地账本不可读时通道自检仍返回 200，`ready=false` + `reason`（不报错）",
    ("POST", "/api/v1/inspect/notify/test"): "`400 · 40001` `channel` 不是 email/sms/webhook；发不出去仍是 200 + `sent=false` + `reason`（自检不是发信成功保证）",
}

#: 需要额外提醒的端点。
NOTES: dict[tuple[str, str], str] = {
    ("GET", "/api/v1/live/snapshot"): (
        "**先看 `anchor.is_stale`**：`true` 表示业务数据落后数据库时钟超过 15 分钟，"
        "页面必须把「数据时刻」和「第 N 次刷新」一起显示，否则用户会把冻结的历史当成"
        "实时。服务端有 1.5s 单飞缓存，前端最短 3s 轮询，不要低于 1s（每轮 5 条 SQL，"
        "每条一个新连接）。"
    ),
    ("GET", "/api/v1/live/stations/{code}"): (
        "口径与 `/live/snapshot` 完全一致（同一批 SQL 构造器），同窗口下两边的 `steps`"
        "必定相等。`p90_cycle_s` 用最近秩法、不插值，样本少时等于最大值。"
    ),
    ("POST", "/api/v1/data/query"): "只允许单条 `SELECT`/`WITH`；`max_rows` 上限 20000，超出截断并置 `truncated=true`。",
    ("POST", "/api/v1/data/profile"): "画像会**全量取数**（默认 `max_rows=20000`），对大表请先用 `where` 收窄。",
    ("POST", "/api/v1/data/export"): "落盘在 `data/exports/<批次>/`，返回的 `download_url` 可直接拼到后端地址后下载。",
    ("POST", "/api/v1/quality/capability"): (
        "**算不出来不是错误**：`status` 为 `spec_missing`/`insufficient_samples`/`constant_column`/"
        "`not_analyzable` 时仍是 HTTP 200，前端画「暂无能力」而不是弹错误。"
    ),
    ("GET", "/api/v1/quality/capability/dashboard"): "`data` 是数组，`meta.weakest` 是 Cpk 最低的几条，用于「先治哪个」卡片。",
    ("POST", "/api/v1/portal/upload"): "单文件失败**不拖垮整批**：格式/大小不合规进 `skipped[]`（带 `hint`），**解析失败也会落盘**并返回 `parseStatus=failed`。支持 `.csv/.tsv/.txt/.md/.log/.sql/.xlsx/.xls/.pdf/.docx/.pptx/.ppt/.json/.html` 与图片 `.png/.jpg/.jpeg/.webp/.bmp/.gif`；图片走视觉模型转文字，扫描件 PDF 自动渲染文字层缺失页走视觉识别，docx 内嵌图片自动抽取后走视觉识别；xlsx 默认摘要 3 个 sheet × 20 行，完整数据由 `attachment_read` 按行读取。文档默认单文件 100MB、图片 10MB，单请求总大小 200MB；单次最多 10 张图片 + 10 个文档（总数 20），**超出配额的个体会进 `skipped`，不会让整批失败**；同名文件会自动加 `-2/-3` 后缀保存。",
    ("GET", "/api/v1/portal/limits"): "上传前先拉这个接口做前端校验：`allowed_extensions` 就是 `<input accept>` 的来源（别在前端另写一份），`rejected_with_hint` 可直接展示成「请转成 .docx」；图片限额看 `max_image_bytes`。",
    ("GET", "/api/v1/usage/cost"): "单价为空时 `cost`/`total_cost` 为 `null` 且 `configured=false` —— **不要显示 0 元**，那是在编数。",
    ("GET", "/api/v1/efficiency/summary"): "`saved_*` 是估算值，务必把 `assumptions` 一起展示，否则数字经不起质询。",
    ("POST", "/api/v1/ddl/migration"): "脚本仅用于评审，**禁止直接在生产库执行**（`meta.warning` 同此意）。",
    ("GET", "/chat/sessions/{thread_id}"): "比 `/api/v1/conversations/{thread_id}` 更底层（原始 JSONL 行）；前端渲染对话优先用后者。",
    ("GET", "/api/v1/plan/board"): (
        "**先看 `anchor.is_stale`**：演示数据是冻结的（最新业务时间停在 2026-11-25），"
        "`anchor=auto` 会把窗口平移到数据末尾，`anchor=now` 会看到空页面。"
        "**工位计划量是派生量**：库里只有工单级 `RequiredQty`，工位级是「每包过四站」的推论；"
        "`plan_basis=takt` 时四站定额都是 700 s，分摊出来是四个相同数字，所以 "
        "`gapComparable=false` 且 `gapQty=null`，前端必须显示 `—`。"
    ),
    ("GET", "/api/v1/downtime/board"): (
        "**两个分母都要显示**：`unplannedSeconds` 是逐条累加（Pareto 需逐条归因），"
        "`mergedUnplannedSeconds` 是区间并集（与 `/api/oee/downtime/summary` 对齐）。"
        "本数据集重叠报警约 25%，两者相差明显，只给一个会被质疑。"
        "**计划/非计划是声明的**：库里没有这个字段，分类写在 "
        "`conf/downtime_classification.json`，`caliber.classification.disclaimer` 必须原样展示。"
    ),
    ("GET", "/api/v1/downtime/advice"): (
        "建议由 8 条固定规则现算（阈值在 `services/advice_engine.py` 顶部），"
        "**不是模型输出**；`expected.savedSec` 是「按某压缩比例能省多少」的情景测算，"
        "且多条建议可能指向同一段停机，**不能相加**（`summary.nettedNote` 同此意）。"
        "状态存 `conf/improvement_advices.json`，换窗口重算不会丢。"
    ),
    ("GET", "/api/v1/inspect/overview"): (
        "三个页面共用的头部 KPI。**先看 `scheduler.running`**：`false` 时 `nextRunAt` 只是"
        "cron 推算值，不代表真会执行（`scheduler.error` 说明原因）。"
        "`lastRun.status=skipped` 是**正常**的：同一 cron 槽位只跑一次，手工点了两次就会看到它。"
    ),
    ("GET", "/api/v1/inspect/scheduler"): (
        "`running=false` 且 `error` 为空 = 被 `INSPECT_SCHEDULER=0` 关掉，或是 pytest 进程内"
        "（`is_enabled()` 恒为 False）。**不要用这个接口判断「巡检有没有在跑」**："
        "已经注册的 job 在容器重启后仍然按 cron 触发的前提是进程活着，看 `startedAt` 更可靠。"
    ),
    ("PATCH", "/api/v1/inspect/plans/{task_id}"): (
        "改完立刻重挂 job（不等 60s 对账），`revision` 自增 —— 调度器靠它发现「计划变了」。"
        "`params` 是**整份替换**不是深合并，前端要回传完整对象。"
    ),
    ("POST", "/api/v1/inspect/plans/{task_id}/run"): (
        "**幂等键是 `(task_id, scheduled_at)`**，手动跑和 cron 跑各占一个槽；同一槽内"
        "重复调用返回 `status=skipped`，**不重复写告警、不重复发通知**（页面要把它当成功处理）。"
        "`dry_run=1` 零写入：不占槽位、不落库、不发通知，只返回 `findings`，适合改完参数先预览。"
    ),
    ("GET", "/api/v1/inspect/alarms"): (
        "**巡检只更新观测列**（`occur_count`/`last_seen_at`/`value`），**绝不覆盖人工状态**"
        "（`status`/`ack_*`/`mute_*`/`rectify_no`/`closed_*`）。所以一轮重扫之后，「已确认」"
        "的告警还是「已确认」，只是 `occur_count` +1。`nextStatuses` 是后端给的状态机出口，"
        "前端按钮直接照着渲染，不要自己写一份。"
    ),
    ("GET", "/api/v1/inspect/notify/channels"): (
        "**配置分两层**：业务路由在 `conf/notify_channels.json`（谁收、什么等级起发），"
        "凭据在 `config/notify_config.json` 或 `NOTIFY_*` 环境变量（不进仓库）。"
        "`ready=false` 的 `reason` 是给运维看的下一步动作，前端原样展示即可。"
        "**静默优先级高于通道**：告警一旦「已静默」或 `mute_until` 未到期，邮件和短信一起不发。"
    ),
    ("POST", "/api/v1/inspect/notify/test"): (
        "自检**绕过**通道的「启用」开关（只校验凭据与收件人），所以可以「先配好再打开」。"
        "发送失败不会抛出 5xx，而是 200 + `sent=false` + `reason`，避免前端把自检失败"
        "当成服务挂了。"
    ),
}

ERROR_SCENARIOS: dict[int, str] = {
    40001: "参数缺失/类型不符、未知工具或实参、`keyword` 为空、业务前置条件不满足",
    40002: "时间不是 `YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM:SS`",
    40003: "表名不在数据字典里",
    40004: "列名不在该表里",
    40005: "技能不存在",
    40006: "子代理不存在",
    40101: "未认证（当前版本未启用鉴权，预留）",
    40301: "SQL 不是只读 SELECT、含写操作或危险关键字",
    40302: "下载路径越界（试图跳出允许的根目录）",
    40401: "资源不存在：表/列/会话/批次/附件",
    40901: "资源冲突（同名重复创建）",
    42201: "SOP-only 技能被要求直接执行",
    42901: "限流（预留）",
    50001: "未捕获异常，日志里有堆栈",
    50101: "依赖缺失（如未装 `python-multipart` 时的上传）",
    50301: "本地账本（`data/store/service.sqlite3`）不可写",
    50302: "未配置 LLM key，对话不可用（确定性接口不受影响）",
}


# ── 渲染工具 ────────────────────────────────────────────────────────────
def _deref(schema: Any, spec: dict[str, Any]) -> dict[str, Any]:
    """展开 ``$ref``（只追随一层层引用，不递归展开子属性）。"""
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema and seen < 10:
        schema = spec["components"]["schemas"][schema["$ref"].split("/")[-1]]
        seen += 1
    return schema if isinstance(schema, dict) else {}


def _type_name(schema: Any, spec: dict[str, Any]) -> str:
    schema = _deref(schema, spec)
    if "anyOf" in schema:
        parts = [_type_name(item, spec) for item in schema["anyOf"]]
        # 去掉重复的 null 分支
        uniq: list[str] = []
        for part in parts:
            if part not in uniq:
                uniq.append(part)
        return " | ".join(uniq)
    if "enum" in schema:
        values = "、".join(str(item) for item in schema["enum"])
        return f"enum({values})"
    kind = schema.get("type", "")
    if kind == "array":
        return f"array<{_type_name(schema.get('items', {}), spec)}>"
    if kind == "object" and not schema.get("properties"):
        return "object"
    if kind:
        return kind
    return "any"


def _cell(text: Any) -> str:
    """表格单元格转义：``|`` 会断列，换行会断行。"""
    return str(text).replace("|", "\\|").replace("\n", " ").strip() or "—"


def _default_text(schema: dict[str, Any]) -> str:
    if "default" not in schema:
        return "—"
    value = schema["default"]
    if value is None:
        return "`null`"
    if isinstance(value, bool):
        return f"`{str(value).lower()}`"
    if isinstance(value, str):
        return f"`{value}`" if value else "`\"\"`"
    return f"`{value}`"


def _flatten_body(schema: Any, spec: dict[str, Any], prefix: str = "", depth: int = 0) -> list[list[str]]:
    """把请求体 schema 拍平成表格行（对象里的对象用 ``a.b``，数组用 ``items[].``）。"""
    schema = _deref(schema, spec)
    rows: list[list[str]] = []
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    for name, raw in props.items():
        sub = _deref(raw, spec)
        if sub.get("type") == "array":
            item = _deref(sub.get("items", {}), spec)
            if item.get("properties") and depth < 2:
                rows.append(
                    [
                        f"`{prefix}{name}[]`",
                        _type_name(item, spec),
                        "是" if name in required else "否",
                        _default_text(sub),
                        _cell(sub.get("description", "")),
                    ]
                )
                rows.extend(_flatten_body(item, spec, prefix=f"{prefix}{name}[].", depth=depth + 1))
                continue
        if sub.get("properties") and depth < 2:
            rows.append(
                [
                    f"`{prefix}{name}`",
                    "object",
                    "是" if name in required else "否",
                    _default_text(sub),
                    _cell(sub.get("description", "")),
                ]
            )
            rows.extend(_flatten_body(sub, spec, prefix=f"{prefix}{name}.", depth=depth + 1))
            continue
        rows.append(
            [
                f"`{prefix}{name}`",
                _type_name(sub, spec),
                "是" if name in required else "否",
                _default_text(sub),
                _cell(sub.get("description", "")),
            ]
        )
    return rows


def _table(header: Iterable[str], rows: Iterable[Iterable[Any]]) -> list[str]:
    header = list(header)
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(_cell(cell) for cell in row) + " |")
    return lines


def _is_markdown_endpoint(shape: str) -> bool:
    return "Markdown" in shape


def _render_operation(method: str, path: str, op: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    key = (method.upper(), path)
    summary = op.get("summary") or ""
    out: list[str] = [f"#### `{method.upper()} {path}`" + (f" · {summary}" if summary else "")]
    description = (op.get("description") or "").strip()
    if description:
        out.extend(["", description])
    note = NOTES.get(key)
    if note:
        out.extend(["", f"> {note}"])

    params = op.get("parameters") or []
    if params:
        rows = []
        for param in params:
            schema = _deref(param.get("schema", {}), spec)
            rows.append(
                [
                    f"`{param['name']}`",
                    param.get("in", ""),
                    _type_name(schema, spec),
                    "是" if param.get("required") else "否",
                    _default_text(schema),
                    _cell(param.get("description") or schema.get("description", "")),
                ]
            )
        out.extend(["", *_table(["参数", "位置", "类型", "必填", "默认", "说明"], rows)])

    body = op.get("requestBody") or {}
    for content_type, media in (body.get("content") or {}).items():
        rows = _flatten_body(media.get("schema", {}), spec)
        if rows:
            out.extend(
                [
                    "",
                    f"**请求体** `{content_type}`" + ("" if body.get("required", True) else "（可选）"),
                    "",
                    *_table(["字段", "类型", "必填", "默认", "说明"], rows),
                ]
            )
        elif content_type.startswith("multipart/"):
            out.extend(["", f"**请求体** `{content_type}`（文件字段，见下方表格）"])

    shape = RESPONSE[key]
    out.extend(["", f"**成功** `200` · `data`：", "", f"> {shape}"])
    faults = FAULTS.get(key)
    if faults:
        out.extend(["", f"**失败**：{faults}"])
    elif not _is_markdown_endpoint(shape):
        out.extend(["", "**失败**：`400 · 40001` 参数问题；`500 · 50001` 内部错误"])
    out.append("")
    return out


def render_reference(spec: dict[str, Any], version: str) -> str:
    ops: list[tuple[str, str, dict[str, Any]]] = []
    for path, item in spec["paths"].items():
        for method, op in item.items():
            if method in HTTP_METHODS:
                ops.append((method.upper(), path, op))

    known = {tag for tag, _, _ in TAGS}
    grouped: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for method, path, op in ops:
        tags = op.get("tags") or ["other"]
        tag = tags[0] if tags[0] in known else "other"
        grouped.setdefault(tag, []).append((method, path, op))

    lines: list[str] = []
    add = lines.append
    add("# 接口参考（自动生成）")
    add("")
    add(
        "> 本文件由 `tools/gen_api_docs.py` 从 FastAPI 的 OpenAPI **自动生成**，请勿手改。"
    )
    add("> 改接口后执行 `python tools/gen_api_docs.py` 重新生成；")
    add("> `pytest tests/test_docs_in_sync.py` 会校验文档与代码是否一致。")
    add("")
    add(f"- 服务版本：`{version}`")
    add(f"- 端点总数：**{len(ops)}**（其中 `/api/v1/*` 共 {len([1 for _, p, _ in ops if p.startswith('/api/v1')])} 个）")
    add("- 机器可读版本：[`openapi.json`](openapi.json)（可导入 Postman / Apifox / `openapi-typescript`）")
    add("- 面向人的联调说明与示例：[`frontend-guide.md`](frontend-guide.md)")
    add("")
    add("---")
    add("")
    add("## 通用约定")
    add("")
    add("### 统一信封")
    add("")
    add("```json")
    add('{ "code": 0, "message": "ok", "data": { }, "meta": { } }')
    add("```")
    add("")
    add("```json")
    add('{ "code": 40301, "message": "SQL 未通过只读守卫", "data": null,')
    add('  "error": { "code": 40301, "symbol": "SQL_FORBIDDEN",')
    add('             "message": "…", "hint": "…", "detail": "…" } }')
    add("```")
    add("")
    add("**`code == 0` 一定有 `data`；失败时 `data` 恒为 `null`，错误只在 `error` 里。**")
    add("HTTP 状态码与 `code` 并存：前端判 `code` 就够，运维看状态码。")
    add("")
    add("> 少数**裸对象**接口（`/health`、`/chat/health`、`/chat/sessions*`、`/`）不带信封，")
    add("> 已在各自小节标注；其余全部走信封。")
    add("")
    add("### 错误码")
    add("")
    lines.extend(_table(["code", "symbol", "HTTP", "含义"], _error_rows()))
    add("")
    add("### 分页与截断")
    add("")
    add("- 列表接口：`data` 是数组，总数/页码在 `meta`（`total`、`page`、`size`、`offset`）。")
    add("- 结果集接口：`data.rows` 是对象数组，`data.row_count` 是**真实返回行数**，")
    add("  `truncated=true` 表示「还有更多，但被 `max_rows` 截断了」。")
    add("- `max_rows` 默认 1000，上限 20000。")
    add("")
    add("### 两种返回形态")
    add("")
    add("| 形态 | 端点 | 前端怎么用 |")
    add("|---|---|---|")
    add("| **结构化 JSON** | `catalog` / `data` / `exports` / `quality` / `conversations` / `portal` / `usage` / `efficiency` | 直接绑表格、图表 |")
    add("| **Markdown 文本** | `analysis`（含 `/queries`、`/trace`、`/ddl`） | 用 `MarkdownView` 渲染，**不要**当数据解析 |")
    add("")
    add("### 结果集（`data` 的标准形状）")
    add("")
    add("```json")
    add('{ "columns": ["Torque", "Result"],')
    add('  "column_types": [{"name":"Torque","type":"number","nullable":true,"all_null":false},')
    add('                   {"name":"Result","type":"bool","nullable":false,"all_null":false}],')
    add('  "rows": [{"Torque": 9.98, "Result": true}],')
    add('  "row_count": 1, "truncated": false, "latency_ms": 12, "driver": "pymssql",')
    add('  "sql": "SELECT …" }')
    add("```")
    add("")
    add("`type` 只有 `number / bool / str / array / object / null` 六种。")
    add("整列无值时 `type=\"null\"` 且 `all_null=true` —— 「整列没值」和「整列是 0」必须能分开。")
    add("")
    add("---")
    add("")

    add("## 端点索引")
    add("")
    index_rows = []
    for tag, label, _ in TAGS:
        items = grouped.get(tag)
        if not items:
            continue
        index_rows.append([f"[{label}](#{tag})", str(len(items)), "、".join(sorted({m for m, _, _ in items}))])
    lines.extend(_table(["分组", "端点数", "方法"], index_rows))
    add("")

    for tag, label, blurb in TAGS:
        items = grouped.get(tag)
        if not items:
            continue
        anchor = f'<a id="{tag}"></a>'
        add(f"## {label} `{tag}`")
        add("")
        add(anchor)
        add(f"{blurb}　（{len(items)} 个端点）")
        add("")
        for method, path, op in sorted(items, key=lambda row: (row[1], row[0])):
            lines.extend(_render_operation(method, path, op, spec))
        add("---")
        add("")

    other = grouped.get("other")
    if other:
        add("## 其他")
        add("")
        for method, path, op in other:
            lines.extend(_render_operation(method, path, op, spec))
        add("")

    add("## 附录：端点清单（可复制）")
    add("")
    add("```text")
    for method, path, _ in sorted(ops, key=lambda row: (row[1], row[0])):
        add(f"{method:6} {path}")
    add("```")
    add("")
    return "\n".join(lines)


def _error_rows() -> list[list[str]]:
    from core.api_errors import ErrorCode, code_to_http

    rows = []
    for code in ErrorCode:
        if code == ErrorCode.OK:
            continue
        rows.append([str(int(code)), f"`{code.name}`", str(code_to_http(code)), ERROR_SCENARIOS.get(int(code), "")])
    rows.sort(key=lambda row: int(row[0]))  # 按数字码排序，别按 IntEnum 声明顺序
    return rows


# ── 入口 ────────────────────────────────────────────────────────────────
def build() -> tuple[str, str]:
    """返回 (reference_markdown, openapi_json)。纯函数，方便测试比对。"""
    import server

    spec = server.app.openapi()
    version = str(spec.get("info", {}).get("version", ""))
    reference = render_reference(spec, version)
    spec_text = json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return reference, spec_text


def check() -> list[str]:
    """校验磁盘上的文档是否与代码同步，返回问题列表（空 = 同步）。"""
    problems: list[str] = []
    import server

    spec = server.app.openapi()
    ops = {
        (method.upper(), path)
        for path, item in spec["paths"].items()
        for method in item
        if method in HTTP_METHODS
    }
    for key in sorted(ops - set(RESPONSE)):
        problems.append(f"缺 RESPONSE 形状：{key[0]} {key[1]}（在 tools/gen_api_docs.py 里补一行）")
    for key in sorted(set(RESPONSE) - ops):
        problems.append(f"RESPONSE 里有已不存在的端点：{key[0]} {key[1]}")
    for key in sorted(set(FAULTS) - ops):
        problems.append(f"FAULTS 里有已不存在的端点：{key[0]} {key[1]}")
    for key in sorted(set(NOTES) - ops):
        problems.append(f"NOTES 里有已不存在的端点：{key[0]} {key[1]}")

    reference, spec_text = build()
    if not REFERENCE_FILE.exists():
        problems.append(f"{REFERENCE_FILE.relative_to(ROOT)} 不存在，先跑 python tools/gen_api_docs.py")
    elif REFERENCE_FILE.read_text(encoding="utf-8") != reference:
        problems.append(f"{REFERENCE_FILE.relative_to(ROOT)} 与代码不同步，跑 python tools/gen_api_docs.py 重新生成")
    if not SPEC_FILE.exists():
        problems.append(f"{SPEC_FILE.relative_to(ROOT)} 不存在")
    elif SPEC_FILE.read_text(encoding="utf-8") != spec_text:
        problems.append(f"{SPEC_FILE.relative_to(ROOT)} 与代码不同步，跑 python tools/gen_api_docs.py 重新生成")
    return problems


def main(argv: list[str]) -> int:
    if "--check" in argv:
        problems = check()
        if problems:
            print("文档与代码不同步：", file=sys.stderr)
            for item in problems:
                print(f"  - {item}", file=sys.stderr)
            return 1
        print("文档与代码一致。")
        return 0

    reference, spec_text = build()
    DOCS.mkdir(parents=True, exist_ok=True)
    REFERENCE_FILE.write_text(reference, encoding="utf-8")
    SPEC_FILE.write_text(spec_text, encoding="utf-8")
    print(f"已生成 {REFERENCE_FILE.relative_to(ROOT)}（{len(reference.splitlines())} 行）")
    print(f"已生成 {SPEC_FILE.relative_to(ROOT)}")
    problems = check()
    if problems:
        print("注意：仍有问题——", file=sys.stderr)
        for item in problems:
            print(f"  - {item}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

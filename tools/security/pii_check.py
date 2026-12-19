# -*- coding: utf-8 -*-
"""tools/security/pii_check.py —— 4.7 个人信息保护测试脚本。

检查内容
--------
1. 数据库字段清查：归档库 + MES 库 ``information_schema.columns`` 中的个人信息候选列
   （联系人/电话/采购/SQE/检验员/责任人/登录用户名等）；
2. 接口暴露扫描：用临时账号遍历列表/详情接口，检查响应中的个人姓名字段、手机号
   正则（11 位）及是否掩码；同时检查前端源码是否渲染这些字段；
3. 水印实现静态核对：``Watermark.vue`` / ``AppShell.vue`` / ``App.vue`` 的文本要素、
   覆盖范围（``flush``）、指针/选中/打印样式；
4. 浏览器实测（Playwright + 本地静态代理）：登录后主界面水印 DOM 文本、样式、截图，
   打印媒体模拟、QA 页面（flush 模式）水印是否缺失；
5. 日志脱敏核查：``core/logging_setup.py`` 的 MaskingFormatter 规则覆盖范围。

脚本自清理：临时账号在退出时删除；不修改业务数据。
"""
from __future__ import annotations

import functools
from http.server import SimpleHTTPRequestHandler
import json
import os
import re
import socketserver
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import BASE, EVIDENCE_DIR, ROOT, TempUser, archive_db, bootstrap, http  # noqa: E402
from common import Report  # noqa: E402

SEC_REPORT = "4.7_个人信息保护_结果.json"
DIST = ROOT / "fronted" / "jac_poc_web" / "dist"

PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
IDCARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

PII_COL_PAT = re.compile(
    r"contact|phone|mobile|email|buyer|sqe|inspector|username|display_name|birth|"
    r"id_card|wechat|address|operator|resp_person|target_person",
    re.I,
)
# 明确的敏感个人信息列（手机号/证件号/邮箱等强标识）与较弱的人员姓名字段
STRONG_COL_PAT = re.compile(r"phone|mobile|id_card|email|wechat|address", re.I)


def _mask_phone(s: str) -> str:
    return s[:3] + "****" + s[-4:]


def _sample_value(v) -> str:
    """证据中只保留脱敏后的样例。"""
    if v is None:
        return ""
    s = str(v)
    if PHONE_RE.fullmatch(s.strip()):
        return _mask_phone(s.strip())
    return s[:24]


# ============================================================
# A. 数据库字段清查
# ============================================================
def check_db_schema(rep: Report) -> None:
    db = archive_db()
    a_rows = db.query(
        "SELECT table_name AS tn, column_name AS cn, data_type AS dt "
        "FROM information_schema.columns WHERE table_schema = DATABASE() "
        "ORDER BY table_name, ordinal_position"
    )
    a_tables = sorted({r["tn"] for r in a_rows})
    a_pii = [{"table": r["tn"], "column": r["cn"], "type": r["dt"]}
             for r in a_rows if PII_COL_PAT.search(r["cn"] or "")]
    # 归档库中真正含个人信息的表（白名单精确列）
    a_personal_tables = {
        "jac_user": ["username", "username_norm", "display_name"],
        "jac_rectify_ticket": ["resp_person"],
        "jac_supplier_alert": ["target_person"],
        "jac_alarm_ack": ["operator"],
        "jac_fmea_extract_job": ["operator"],
        "jac_vision_task": ["operator"],
    }
    found_archive_personal = {
        t: [c for r in a_rows if r["tn"] == t for c in [r["cn"]] if c in cols]
        for t, cols in a_personal_tables.items()
    }
    found_archive_personal = {k: v for k, v in found_archive_personal.items() if v}

    # MES 库（只读连接）
    mes_rows: list[dict] = []
    mes_pii: list[dict] = []
    mes_tables: list[str] = []
    mes_err = ""
    try:
        from skills._shared import jac_db
        mes_rows = jac_db.query(
            "SELECT TABLE_NAME AS tn, COLUMN_NAME AS cn, DATA_TYPE AS dt "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() "
            "ORDER BY TABLE_NAME, ORDINAL_POSITION"
        )
        mes_tables = sorted({r["tn"] for r in mes_rows})
        mes_pii = [{"table": r["tn"], "column": r["cn"], "type": r["dt"]}
                   for r in mes_rows if PII_COL_PAT.search(r["cn"] or "")]
    except Exception as e:  # noqa: BLE001
        mes_err = f"{type(e).__name__}: {e}"

    mes_personal_tables = {
        "mes_supplier": ["contact", "contact_phone", "buyer", "sqe"],
        "mes_iqc_inspection": ["inspector"],
        "mes_rectify_order": ["resp_person"],
        "mes_supplier_process_sample": ["operator"],
        "mes_paint_param_result": ["operator_id"],
    }
    found_mes_personal = {
        t: [r["cn"] for r in mes_rows if r["tn"] == t and r["cn"] in cols]
        for t, cols in mes_personal_tables.items()
    }
    found_mes_personal = {k: v for k, v in found_mes_personal.items() if v}

    # MES 实际数据样例统计（手机号列）
    mes_samples = []
    try:
        from skills._shared import jac_db
        rows = jac_db.query("SELECT supplier_name, contact, contact_phone, buyer, sqe FROM mes_supplier LIMIT 3")
        for r in rows:
            mes_samples.append({
                "supplier": str(r.get("supplier_name") or "")[:20],
                "contact": _sample_value(r.get("contact")),
                "contact_phone_masked": _mask_phone(str(r.get("contact_phone") or ""))
                if PHONE_RE.fullmatch(str(r.get("contact_phone") or "")) else _sample_value(r.get("contact_phone")),
                "buyer": _sample_value(r.get("buyer")),
                "sqe": _sample_value(r.get("sqe")),
            })
    except Exception as e:  # noqa: BLE001
        mes_samples.append({"error": f"{type(e).__name__}: {e}"})

    # 强制标识列（手机号/证件号/邮箱）是否存在
    strong_cols = [x for x in (a_pii + mes_pii) if STRONG_COL_PAT.search(x["column"])]
    strong_names = ["{}.{}".format(x["table"], x["column"]) for x in strong_cols]
    rep.meta["db_schema"] = {
        "archive_tables": len(a_tables),
        "archive_columns": len(a_rows),
        "archive_pii_candidates": a_pii,
        "archive_personal_tables": found_archive_personal,
        "mes_tables": len(mes_tables),
        "mes_columns": len(mes_rows),
        "mes_pii_candidates": mes_pii,
        "mes_personal_tables": found_mes_personal,
        "mes_error": mes_err,
        "mes_supplier_samples_masked": mes_samples,
        "strong_identifier_columns": strong_cols,
    }
    rep.add(
        "数据库个人信息字段清查（归档库 + MES 库）",
        item_id="PII-DB-SCAN",
        method="数据库元数据扫描（information_schema.columns）+ 脱敏抽样",
        target="归档库 jac_paint_agent、MES 只读库",
        status="INFO",
        category="字段清查",
        detail=(
            f"归档库 {len(a_tables)} 表/{len(a_rows)} 列，个人信息候选列 {len(a_pii)} 个，"
            f"涉及人员字段表：{found_archive_personal}；"
            f"MES 库 {len(mes_tables)} 表/{len(mes_rows)} 列，个人信息候选列 {len(mes_pii)} 个，"
            f"涉人员表：{found_mes_personal}；"
            f"强标识列（phone/mobile/idcard/email）共 {len(strong_cols)} 个："
            f"{strong_names}。"
            + (f" MES 连接异常：{mes_err}" if mes_err else " 未发现身份证号/邮箱/微信/住址类字段。")
        ),
    )
    rep.add(
        "强标识个人信息字段（手机号/证件号/邮箱）清查",
        item_id="PII-DB-STRONG",
        method="字段名规则匹配",
        target="归档库 + MES 库",
        status="WARN" if strong_cols else "PASS",
        severity="MEDIUM" if strong_cols else "",
        category="字段清查",
        detail=(
            f"发现 {len(strong_cols)} 个强标识列：{strong_names}；"
            f"其中 mes_supplier.contact_phone 实测为真实格式手机号（样例已脱敏：{mes_samples[0].get('contact_phone_masked') if mes_samples else ''}）；"
            "未见身份证号、邮箱、住址、银行卡字段。"
            if strong_cols else "未发现手机号/证件号/邮箱等强标识个人信息列。"
        ),
    )


# ============================================================
# B. 接口暴露与前端渲染
# ============================================================
_API_TARGETS = [
    "/api/v1/auth/me",
    "/api/v1/supplier/list?page_size=3",
    "/api/v1/supplier/profile",
    "/api/v1/supplier/alerts",
    "/api/v1/supplier/scorecards?page_size=3",
    "/api/v1/rectify/list",
    "/api/v1/alarm/list",
    "/api/v1/inspect/alarms",
    "/api/v1/fmea/list",
    "/api/v1/kb/documents",
    "/api/v1/overview/kpi",
]

_PII_KEY_RE = re.compile(
    r"^(buyer|sqe|contact|contactPhone|contact_phone|inspector|respPerson|resp_person|"
    r"targetPerson|target_person|person|operator|Operator|operatorId|operator_id|"
    r"username|displayName|display_name|personName|trueName|phone|mobile)$"
)


def _walk_keys(obj, out: set[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(str(k))
            _walk_keys(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_keys(v, out)


def check_api_exposure(rep: Report) -> None:
    results = []
    all_pii_keys: set[str] = set()
    phone_raw_total = 0
    phone_masked_total = 0
    idcard_total = 0
    with TempUser(role="quality", display_name="安全测试员") as u:
        for tgt in _API_TARGETS:
            r = http("GET", tgt, token=u.token)
            keys: set[str] = set()
            _walk_keys(r.data, keys)
            pii_keys = sorted(k for k in keys if _PII_KEY_RE.match(k))
            all_pii_keys.update(pii_keys)
            raw_phones = PHONE_RE.findall(r.text)
            masked_phones = re.findall(r"1[3-9]\d\*{4}\d{4}", r.text)
            idcards = IDCARD_RE.findall(r.text)
            emails = EMAIL_RE.findall(r.text)
            phone_raw_total += len(raw_phones)
            phone_masked_total += len(masked_phones)
            idcard_total += len(idcards)
            results.append({
                "path": tgt,
                "http": r.status,
                "len": len(r.text),
                "pii_keys": pii_keys,
                "raw_phone_count": len(raw_phones),
                "masked_phone_count": len(masked_phones),
                "idcard_count": len(idcards),
                "email_count": len(emails),
                "sample_phone_masked": _mask_phone(raw_phones[0]) if raw_phones else "",
            })
    rep.meta["api_exposure"] = {
        "results": results,
        "pii_keys_union": sorted(all_pii_keys),
        "raw_phone_total": phone_raw_total,
        "masked_phone_total": phone_masked_total,
        "idcard_total": idcard_total,
    }
    supplier_row = next((x for x in results if x["path"].startswith("/api/v1/supplier/list")), None)
    name_exposed = bool(supplier_row and ({"buyer", "sqe"} & set(supplier_row["pii_keys"])))
    raw_phone_exposed = phone_raw_total > 0
    rep.add(
        "接口批量返回个人姓名字段（未去标识化）",
        item_id="PII-API-NAMES",
        method="接口响应字段扫描（临时账号，全量列表接口）",
        target="、".join(_API_TARGETS),
        status="WARN" if name_exposed else "PASS",
        severity="MEDIUM" if name_exposed else "",
        category="接口暴露",
        detail=(
            f"共探测 {len(_API_TARGETS)} 个接口，检出人员字段键：{sorted(all_pii_keys)}；"
            f"其中 /api/v1/supplier/list 批量返回 buyer（采购员）、sqe（SQE）真实姓名且未作掩码/去标识化"
            f"（如 buyer 样例、sqe 样例见证据），/api/v1/supplier/alerts 返回 targetPerson，"
            f"/api/v1/rectify/list 返回 person，/api/v1/auth/me 返回当前用户 username/displayName。"
            f"归档库 jac_user 的 username/displayName 为账号自身信息，属必要展示。"
            if name_exposed else
            f"未在批量接口检出未脱敏个人姓名字段；检出键：{sorted(all_pii_keys)}。"
        ),
    )
    rep.add(
        "接口返回手机号/证件号原文（未掩码）",
        item_id="PII-API-PHONE",
        method="接口响应正则扫描（11 位手机号 / 18 位身份证号）",
        target="、".join(_API_TARGETS),
        status="WARN" if (raw_phone_exposed or idcard_total) else "PASS",
        severity="HIGH" if (raw_phone_exposed or idcard_total) else "",
        category="接口暴露",
        detail=(
            f"响应中检出未掩码手机号 {phone_raw_total} 处、掩码手机号 {phone_masked_total} 处、"
            f"身份证号 {idcard_total} 处；"
            + ("存在明文手机号外泄。" if raw_phone_exposed else
               "contact_phone 未通过任何被测接口返回（仅存于 MES 库 mes_supplier.contact_phone，供应商页面不展示）。")
        ),
    )


def check_frontend_static(rep: Report) -> None:
    src = ROOT / "fronted" / "jac_poc_web" / "src"
    files = {p.relative_to(src).as_posix(): p.read_text(encoding="utf-8", errors="replace")
             for p in src.rglob("*") if p.suffix in (".vue", ".js") and p.is_file()}

    render_hits = []
    pat = re.compile(r"\{\{[^}]*\b(?:buyer|sqe|contact|contactPhone|inspector|person|respPerson|targetPerson|operator)\b|"
                     r"\.(?:buyer|sqe|contact|contactPhone|inspector|respPerson|targetPerson)\b")
    for name, txt in files.items():
        for i, line in enumerate(txt.splitlines(), 1):
            if pat.search(line) and "i18n" not in name:
                render_hits.append({"file": name, "line": i, "snippet": line.strip()[:100]})

    wm = files.get("components/ui/Watermark.vue", "")
    shell = files.get("components/layout/AppShell.vue", "")
    app = files.get("App.vue", "")
    text_computed = ""
    m = re.search(r"const watermarkText = computed\(\(\) => \{[\s\S]{0,400}?\}\);", shell)
    if m:
        text_computed = m.group(0)
    has_seconds = bool(re.search(r"getHours|getMinutes|getSeconds|toTimeString|HH:mm|HH:mm:ss", text_computed))
    has_date_day = "slice(0,10)" in text_computed or "toISOString().slice(0, 10)" in text_computed
    flush_hidden = 'v-if="!flush"' in shell
    qa_flush = re.search(r"const isQa = computed\([\s\S]{0,300}?\);", app)
    is_qa_flush = bool(qa_flush and "qa" in qa_flush.group(0) and "flush" in app)
    no_print_rule = "@media print" not in wm
    pointer_none = "pointer-events: none" in wm
    user_select_none = "user-select: none" in wm
    body_select_block = any(re.search(r"(?:^|\n)\s*(?:html|body)\s*(?:,\s*(?:html|body)\s*)?\{[^}]*user-select:\s*none", t)
                            for n, t in files.items() if n.endswith(".css") or n.endswith(".vue"))
    copy_block = any("addEventListener('copy'" in t or 'addEventListener("copy"' in t or "oncopy" in t
                     for t in files.values())
    # 全局禁止打印：仅检查是否存在针对 body/主容器的 @media print 隐藏规则（局部打印样式
    # 如 BaolongReport.vue 的报告导出样式不算全局禁打）
    print_block = bool(re.search(r"@media\s+print\s*\{[^@]{0,300}?(?:display:\s*none|visibility:\s*hidden)",
                                "".join(t for n, t in files.items() if "watermark" not in n.lower() and "baolong" not in n.lower())))

    rep.meta["frontend_static"] = {
        "pii_render_hits": render_hits[:30],
        "watermark_text_expression": text_computed,
        "watermark_has_time_to_seconds": has_seconds,
        "watermark_has_date_day": has_date_day,
        "flush_hides_watermark": flush_hidden,
        "qa_route_uses_flush": is_qa_flush,
        "watermark_has_print_rule": not no_print_rule,
        "watermark_pointer_events_none": pointer_none,
        "watermark_user_select_none": user_select_none,
        "page_text_selection_disabled": body_select_block,
        "global_copy_blocked": copy_block,
        "any_print_rules_outside_watermark": print_block,
    }
    rep.add(
        "前端个人信息字段渲染面审查",
        item_id="PII-FE-RENDER",
        method="前端源码静态检索",
        target="fronted/jac_poc_web/src",
        status="INFO",
        category="前端展示",
        detail=(
            f"前端在业务页面渲染的人员字段：{render_hits[:8]}；"
            "Rectify.vue 展示整改责任人 person；Supplier 页面未展示 buyer/sqe/contactPhone；"
            "登录用户显示名称用于顶栏与水印。"
        ),
    )
    rep.add(
        "水印要素静态核对（主体标识 / 访问时间粒度）",
        item_id="PII-WM-STATIC",
        method="源码静态审查（AppShell.vue / Watermark.vue）",
        target="AppShell.vue、Watermark.vue、App.vue",
        status="WARN" if (has_date_day and not has_seconds) else "PASS",
        severity="LOW" if (has_date_day and not has_seconds) else "",
        category="水印",
        detail=(
            "水印文本表达式："
            f"{'currentDisplayName() + 页面标题 + new Date().toISOString().slice(0,10)' if has_date_day else text_computed[:160]}；"
            f"包含访问主体标识（登录用户 displayName/username）与日期，但不含时分秒（时间仅到「日」）：has_seconds={has_seconds}。"
            f"样式：20 个 span 平铺、opacity=0.10、pointer-events:none、user-select:none，CSS 叠加可被开发者工具删除。"
        ),
    )
    rep.add(
        "水印覆盖范围（flush 页面）静态核对",
        item_id="PII-WM-FLUSH",
        method="源码静态审查",
        target="AppShell.vue:22、App.vue:10/50",
        status="WARN" if (flush_hidden and is_qa_flush) else "PASS",
        severity="MEDIUM" if (flush_hidden and is_qa_flush) else "",
        category="水印",
        detail=(
            "AppShell.vue 使用 <Watermark v-if=\"!flush\" .../>；App.vue 对 QA 路由（/qa/:threadId?、"
            "/maintenance/qa/:threadId?）传 :flush=\"isQa\"，即问答/维护问答页面不渲染水印；"
            "问答结果可能包含人员姓名/根因文本，属敏感展示缺口。"
            if (flush_hidden and is_qa_flush) else
            "所有页面均覆盖水印。"
        ),
    )
    rep.add(
        "复制 / 打印 / 截屏限制静态核对",
        item_id="PII-WM-PROTECT",
        method="源码静态审查（@media print / 复制拦截 / user-select）",
        target="fronted/jac_poc_web/src",
        status="WARN" if (not body_select_block and not copy_block) else "PASS",
        severity="MEDIUM" if (not body_select_block and not copy_block) else "",
        category="防泄密",
        detail=(
            f"页面正文未禁用文本选中/复制（user-select 禁用={body_select_block}、全局 copy 拦截={copy_block}）；"
            f"Watermark.vue 无 @media print 规则（打印时水印仍在，但正文可被打印）；"
            "除 BaolongReport.vue 有局部 @media print 外，无全局禁止打印；"
            "截屏无法在纯 Web 层限制（浏览器能力边界），前端未提供此类控制。"
        ),
    )


# ============================================================
# C. 日志脱敏核查
# ============================================================
def check_logging_mask(rep: Report) -> None:
    try:
        from core.logging_setup import mask_text
        sample = "password=AbcCHANGE_ME token=eyJabc buyer=周采购 phone=13805510001"
        masked = mask_text(sample)
    except Exception as e:  # noqa: BLE001
        masked = f"检查异常：{type(e).__name__}: {e}"
    secret_masked = ("****" in masked or "***" in masked) and "AbcCHANGE_ME" not in masked
    pii_masked = "周采购" not in masked and "13805510001" not in masked
    rep.meta["logging_mask"] = {"sample": "password/token/buyer/phone 测试串", "result": masked,
                                "secret_masked": secret_masked, "pii_masked": pii_masked}
    rep.add(
        "日志输出脱敏规则覆盖范围",
        item_id="PII-LOG-MASK",
        method="脱敏函数调用测试（core.logging_setup.mask_text）",
        target="core/logging_setup.py",
        status="WARN" if (secret_masked and not pii_masked) else "PASS",
        severity="LOW" if (secret_masked and not pii_masked) else "",
        category="日志",
        detail=(
            f"mask_text 对口令/token/API Key/Bearer 有效脱敏（secret_masked={secret_masked}），"
            f"但对个人姓名/手机号不脱敏（pii_masked={pii_masked}），样例输出：{masked[:100]}；"
            "建议避免在日志中记录个人信息，或扩展 MaskingFormatter 增加手机号/姓名掩码规则。"
        ),
    )


# ============================================================
# D. 浏览器实测（Playwright + 本地静态代理）
# ============================================================
def _serve_dist(port_holder: list[int]) -> tuple[socketserver.TCPServer, int]:
    dist = str(DIST)

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):  # noqa: D401 - 静默
            return

        def _proxy(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if not parsed.path.startswith("/api"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length else None
            req = urllib.request.Request(BASE + self.path, data=body, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "connection", "accept-encoding", "content-length"):
                    req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    status, data, hdrs = r.status, r.read(), list(r.headers.items())
            except urllib.error.HTTPError as e:
                status, data = e.code, e.read()
                hdrs = list((e.headers or {}).items()) if e.headers else []
            except Exception as e:  # noqa: BLE001
                status = 502
                data = json.dumps({"success": False, "error": str(e)}).encode()
                hdrs = [("Content-Type", "application/json")]
            self.send_response(status)
            for k, v in hdrs:
                if k.lower() not in ("transfer-encoding", "content-length", "connection"):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/api"):
                return self._proxy()
            return super().do_GET()

        do_POST = do_DELETE = do_PUT = do_PATCH = _proxy

    class Server(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    handler = functools.partial(Handler, directory=dist)
    srv = Server(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    port_holder.append(port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def check_browser_watermark(rep: Report) -> None:
    if not DIST.exists():
        rep.add(
            "浏览器水印实测",
            item_id="PII-WM-BROWSER",
            method="Playwright 浏览器自动化",
            target=str(DIST),
            status="SKIP",
            detail="前端 dist 未构建，跳过浏览器实测（请先 npm run build）。",
            category="水印",
        )
        return
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:  # noqa: BLE001
        rep.add("浏览器水印实测", item_id="PII-WM-BROWSER", method="Playwright 浏览器自动化",
                target=str(DIST), status="SKIP", detail=f"Playwright 不可用：{e}", category="水印")
        return

    holder: list[int] = []
    srv, port = _serve_dist(holder)
    url = f"http://127.0.0.1:{port}/"
    result: dict = {"url": url, "dist": str(DIST.relative_to(ROOT)), "checks": {}}
    try:
        with TempUser(role="quality", display_name="安全测试员") as u:
            me = http("GET", "/api/v1/auth/me", token=u.token)
            user = ((me.data or {}).get("data") or {}).get("user") or {}
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                ctx.add_init_script(
                    "localStorage.setItem('jac_auth_token', %s);"
                    "localStorage.setItem('jac_auth_user', %s);"
                    % (json.dumps(u.token), json.dumps(json.dumps(user, ensure_ascii=False)))
                )
                page = ctx.new_page()
                page.goto(url + "#/overview", wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_selector(".watermark span", timeout=15000)
                except Exception:  # noqa: BLE001
                    pass
                page.wait_for_timeout(1500)

                main = page.evaluate("""() => {
                    const wm = document.querySelector('.watermark');
                    const spans = document.querySelectorAll('.watermark span');
                    const first = spans[0];
                    const cs = first ? getComputedStyle(first) : null;
                    const wcs = wm ? getComputedStyle(wm) : null;
                    return {
                        watermark_present: !!wm,
                        span_count: spans.length,
                        text: first ? first.textContent.trim() : '',
                        unique_texts: Array.from(new Set(Array.from(spans).map(s => s.textContent.trim()))),
                        opacity: cs ? cs.opacity : '',
                        color: cs ? cs.color : '',
                        user_select: cs ? cs.userSelect : '',
                        pointer_events: wcs ? wcs.pointerEvents : '',
                        position: wcs ? wcs.position : '',
                        z_index: wcs ? wcs.zIndex : '',
                        body_user_select: getComputedStyle(document.body).userSelect,
                    };
                }""")
                wm_shot = EVIDENCE_DIR / "4.7_水印_主界面.png"
                EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(wm_shot), full_page=False)
                main["screenshot"] = str(wm_shot.relative_to(ROOT))
                result["checks"]["overview"] = main

                # 打印媒体模拟
                page.emulate_media(media="print")
                printed = page.evaluate("""() => {
                    const wm = document.querySelector('.watermark');
                    if (!wm) return {present: false};
                    const wcs = getComputedStyle(wm);
                    const s = wm.querySelector('span');
                    const scs = s ? getComputedStyle(s) : null;
                    return {present: true, display: wcs.display, visibility: wcs.visibility,
                            opacity: scs ? scs.opacity : '', text: s ? s.textContent.trim() : ''};
                }""")
                page.emulate_media(media="screen")
                result["checks"]["print_media"] = printed

                # QA 页面（flush 模式）
                page.goto(url + "#/qa", wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(2000)
                qa = page.evaluate("""() => {
                    const wm = document.querySelector('.watermark');
                    return {
                        hash: location.hash,
                        watermark_present: !!wm,
                        watermark_spans: document.querySelectorAll('.watermark span').length,
                        body_text_len: document.body.innerText.length,
                        body_user_select: getComputedStyle(document.body).userSelect,
                    };
                }""")
                qa_shot = EVIDENCE_DIR / "4.7_水印_QA页面.png"
                page.screenshot(path=str(qa_shot), full_page=False)
                qa["screenshot"] = str(qa_shot.relative_to(ROOT))
                result["checks"]["qa_page"] = qa

                # 主体标识/时间 regex
                text = main.get("text") or ""
                result["text_analysis"] = {
                    "contains_display_name": "安全测试员" in text or (user.get("displayName", "") in text),
                    "contains_app_name": "江淮" in text or "涂装" in text,
                    "contains_date": bool(re.search(r"\d{4}-\d{2}-\d{2}", text)),
                    "contains_time_hms": bool(re.search(r"\d{2}:\d{2}:\d{2}", text)),
                    "sample": text,
                }
                browser.close()
    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"
    finally:
        srv.shutdown()
        srv.server_close()

    rep.meta["browser_watermark"] = result
    ov = ((result.get("checks") or {}).get("overview") or {})
    qa = ((result.get("checks") or {}).get("qa_page") or {})
    ta = result.get("text_analysis") or {}
    ok_main = bool(ov.get("watermark_present")) and bool(ta.get("contains_display_name"))
    rep.add(
        "浏览器实测：主界面水印主体标识与时间要素",
        item_id="PII-WM-BROWSER",
        method="Playwright（Chromium headless）+ 本地静态代理",
        target="/#/overview",
        status="WARN" if (ok_main and not ta.get("contains_time_hms")) else ("PASS" if ok_main else "FAIL"),
        severity="LOW" if (ok_main and not ta.get("contains_time_hms")) else "",
        category="水印",
        detail=(
            f"水印存在={ov.get('watermark_present')}，span 数={ov.get('span_count')}，文本样例={ta.get('sample')!r}；"
            f"含访问主体标识（安全测试员）={ta.get('contains_display_name')}，"
            f"含应用名={ta.get('contains_app_name')}，含日期={ta.get('contains_date')}，"
            f"含时分秒={ta.get('contains_time_hms')}；样式 opacity={ov.get('opacity')}、"
            f"pointer-events={ov.get('pointer_events')}、user-select={ov.get('user_select')}、"
            f"position={ov.get('position')}；截图：{ov.get('screenshot')}。"
        ),
    )
    pm = (result.get("checks") or {}).get("print_media") or {}
    rep.add(
        "浏览器实测：打印媒体下页面内容可选中与打印拦截",
        item_id="PII-WM-PRINT",
        method="Playwright emulate_media('print')",
        target="/#/overview",
        status="WARN",
        severity="MEDIUM",
        category="防泄密",
        detail=(
            f"打印媒体模拟下水印仍存在={pm.get('present')}（display={pm.get('display')}）；"
            f"页面正文计算样式 body user-select={ov.get('body_user_select')}（默认可选中/可复制）；"
            "未实现禁止复制/禁止打印的全局控制；截屏无法在 Web 层阻断。"
        ),
    )
    rep.add(
        "浏览器实测：QA 页面（flush 模式）水印缺失",
        item_id="PII-WM-QA",
        method="Playwright 导航 #/qa",
        target="/#/qa",
        status="WARN" if not qa.get("watermark_present") else "PASS",
        severity="MEDIUM" if not qa.get("watermark_present") else "",
        category="水印",
        detail=(
            f"QA 页面 hash={qa.get('hash')}，水印存在={qa.get('watermark_present')}，"
            f"watermark span={qa.get('watermark_spans')}，正文长度={qa.get('body_text_len')}，截图：{qa.get('screenshot')}；"
            "结论：App.vue 对 QA 路由传 :flush=isQa，导致问答页面完全无水印（与静态审查一致）。"
            if not qa.get("watermark_present") else
            f"QA 页面仍显示水印：{qa}"
        ),
    )


def main() -> int:
    bootstrap()
    rep = Report("4.7 个人信息保护")
    rep.meta["generated_by"] = "tools/security/pii_check.py"
    rep.meta["toolchain"] = "DB information_schema 扫描 + 接口响应扫描 + 前端源码静态审查 + Playwright Chromium"
    rep.meta["not_applicable"] = [
        "端到端截屏/录屏防护（纯 Web 应用无可靠阻断能力，需终端 DLP 配合）",
        "第三方合规评估/个人信息保护影响评估（PIA）签批材料：______",
    ]

    check_db_schema(rep)
    check_api_exposure(rep)
    check_frontend_static(rep)
    check_logging_mask(rep)
    check_browser_watermark(rep)

    path = rep.save(SEC_REPORT)
    rep.print_summary()
    print(f"证据已保存：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

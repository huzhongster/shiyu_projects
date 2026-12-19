# -*- coding: utf-8 -*-
"""services.kb_service —— PFMEA 文档知识库的落库、解析、分片与检索。

文档与分片复用已有的 ``jac_kb_document`` / ``jac_kb_chunk``（``db_schema/sql/kb.sql``），
文本解析复用 ``core.doc_parse.parse_file``，上传内容经 ``services.file_store``
校验后存入数据库 BLOB，不写磁盘路径。

本期只支持**文本型**文档（txt / md / csv / json / log / docx / xlsx / pdf），
不做 OCR 与向量检索；扫描 PDF 会以 ``parse_status='unsupported'`` 明确标记。
"""
from __future__ import annotations

import html
import re
import uuid
from pathlib import Path
from typing import Any

from core import attachment_runtime as rt
from core import doc_parse
from core.api_errors import bad_param, not_found, store_unavailable
from core.cache import clear_all
from dao import base as dao_base
from services import file_store
from routes.api_v1.envelope import fmt_time, now

__all__ = [
    "CATEGORIES",
    "ingest",
    "list_documents",
    "get_document",
    "parse_document",
    "chunk_document",
    "ensure_chunks",
    "get_chunks",
    "preview",
    "download_info",
    "search",
    "delete_document",
    "new_job_id",
]

CATEGORIES = ("工艺规范", "失效案例", "整改案例", "标准作业", "供应商资料", "未分类")

_TEXT_DOC_EXTS = (".txt", ".md", ".csv", ".json", ".log", ".docx", ".xlsx", ".pdf")

_DOC_COLS = (
    "doc_id, title, doc_type, category, version, sha256, bytes, file_id, "
    "parse_status, parse_msg, chunk_count, uploaded_by, uploaded_at, parsed_at"
)


def _s(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _now_s() -> str:
    return fmt_time(now())


def _iso(value: Any) -> str | None:
    text = fmt_time(value)
    return text or None


def _dto(row: dict[str, Any]) -> dict[str, Any]:
    doc_id = _s(row.get("doc_id"))
    return {
        "docId": doc_id,
        "title": _s(row.get("title")),
        "docType": _s(row.get("doc_type")),
        "category": _s(row.get("category")) or "未分类",
        "version": _s(row.get("version")) or "v1",
        "sha256": _s(row.get("sha256")),
        "bytes": int(row.get("bytes") or 0),
        "parseStatus": _s(row.get("parse_status")) or "pending",
        "parseMsg": _s(row.get("parse_msg")) or None,
        "chunkCount": int(row.get("chunk_count") or 0),
        "uploadedBy": _s(row.get("uploaded_by")) or None,
        "uploadedAt": _iso(row.get("uploaded_at")),
        "parsedAt": _iso(row.get("parsed_at")),
        "downloadUrl": f"/api/v1/kb/documents/{doc_id}/download" if doc_id else "",
    }


def _doc_row(doc_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        f"SELECT {_DOC_COLS} FROM jac_kb_document WHERE doc_id = %s",
        (_s(doc_id),),
    )


def _next_doc_id() -> str:
    day = fmt_time(now())[:10].replace("-", "")
    prefix = f"KB-{day}-"
    rows = dao_base.query(
        "SELECT doc_id FROM jac_kb_document WHERE doc_id LIKE %s",
        (prefix + "%",),
        limit=500,
    )
    biggest = 0
    for row in rows:
        m = re.fullmatch(rf"{re.escape(prefix)}(\d+)", _s(row.get("doc_id")))
        if m:
            biggest = max(biggest, int(m.group(1)))
    return f"{prefix}{biggest + 1:04d}"


def new_job_id() -> str:
    return "exj-" + uuid.uuid4().hex[:12]


def _drop_file(file_id: str) -> None:
    try:
        file_store.delete_file(file_id)
    except Exception:
        pass


# ============================================================
# 上传落库
# ============================================================
def ingest(
    meta: dict[str, Any],
    *,
    title: str | None = None,
    category: str = "未分类",
    version: str = "v1",
    operator: str = "anonymous",
) -> dict[str, Any]:
    """把 ``UploadSink.close()`` 的元信息写入 ``jac_kb_document``（按 sha256 幂等）。"""
    ext = _s(meta.get("ext")).lower()
    if ext not in _TEXT_DOC_EXTS:
        _drop_file(_s(meta.get("file_id")))
        raise bad_param(
            f"不支持的知识文档类型 {ext or '(无后缀)'}，本期仅支持文本型文档",
            detail={"allowed": list(_TEXT_DOC_EXTS)},
        )
    cat = _s(category) or "未分类"
    if cat not in CATEGORIES:
        raise bad_param(f"未知文档分类 {cat}", detail={"known": list(CATEGORIES)})
    sha = _s(meta.get("sha256"))
    try:
        existing = dao_base.query_one(
            f"SELECT {_DOC_COLS} FROM jac_kb_document WHERE sha256 = %s",
            (sha,),
        )
    except Exception as exc:  # noqa: BLE001
        _drop_file(_s(meta.get("file_id")))
        raise store_unavailable("归档库不可用，无法上传文档", detail=str(exc)) from exc
    if existing:
        _drop_file(_s(meta.get("file_id")))
        return {**_dto(existing), "duplicated": True}

    filename = _s(meta.get("filename")) or f"document{ext}"
    doc_id = _next_doc_id()
    doc_title = _s(title) or Path(filename).stem or doc_id
    if len(doc_title) > 255:
        doc_title = doc_title[:255]
    ver = _s(version) or "v1"
    ts = _now_s()
    sql = (
        "INSERT INTO jac_kb_document "
        "(doc_id, title, doc_type, category, version, sha256, bytes, file_id, stored_path, "
        " parse_status, parse_msg, chunk_count, uploaded_by, uploaded_at, parsed_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'','pending',NULL,0,%s,%s,NULL)"
    )
    try:
        dao_base.execute(
            sql,
            (
                doc_id, doc_title, ext.lstrip("."), cat, ver, sha,
                int(meta.get("bytes") or 0), _s(meta.get("file_id")),
                _s(operator) or "anonymous", ts,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        _drop_file(_s(meta.get("file_id")))
        raise store_unavailable("归档库不可用，无法上传文档", detail=str(exc)) from exc
    clear_all()
    row = _doc_row(doc_id)
    return {**_dto(row or {"doc_id": doc_id, "title": doc_title, "doc_type": ext.lstrip("."),
                           "category": cat, "version": ver, "sha256": sha,
                           "bytes": meta.get("bytes"), "parse_status": "pending",
                           "uploaded_by": operator, "uploaded_at": ts}),
            "duplicated": False}


# ============================================================
# 查询
# ============================================================
def list_documents(
    *,
    category: str | None = None,
    doc_type: str | None = None,
    parse_status: str | None = None,
    title: str | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    page_size: int = 20,
    role: str = "anonymous",
) -> tuple[list[dict[str, Any]], int]:
    """文档列表。``supplier`` 角色只可见供应商资料。"""
    try:
        rows = dao_base.query(
            f"SELECT {_DOC_COLS} FROM jac_kb_document ORDER BY uploaded_at DESC, id DESC",
            limit=2000,
        )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法读取文档列表", detail=str(exc)) from exc
    cats = {c.strip() for c in _s(category).split(",") if c.strip()}
    want_type = _s(doc_type).lower().lstrip(".")
    want_status = _s(parse_status).lower()
    kw = _s(title).lower()
    items: list[dict[str, Any]] = []
    for raw in rows:
        item = _dto(raw)
        if role == "supplier" and item["category"] != "供应商资料":
            continue
        if cats and item["category"] not in cats:
            continue
        if want_type and item["docType"].lower() != want_type:
            continue
        if want_status and item["parseStatus"].lower() != want_status:
            continue
        if kw and kw not in item["title"].lower():
            continue
        day = (item["uploadedAt"] or "")[:10]
        if start and day < _s(start)[:10]:
            continue
        if end and day > _s(end)[:10]:
            continue
        items.append(item)
    total = len(items)
    p = max(1, int(page or 1))
    size = max(1, min(int(page_size or 20), 200))
    return items[(p - 1) * size: p * size], total


def get_document(doc_id: str) -> dict[str, Any]:
    row = _doc_row(doc_id)
    if not row:
        raise not_found(f"文档 {doc_id} 不存在")
    out = _dto(row)
    meta = file_store.get_file(_s(row.get("file_id")), purpose="kb")
    out["filename"] = _s(meta.get("filename")) if meta else ""
    return out


# ============================================================
# 解析与分片
# ============================================================
def _update_doc(doc_id: str, **fields: Any) -> None:
    if not fields:
        return
    sets = ", ".join(f"{k} = %s" for k in fields)
    dao_base.execute(
        f"UPDATE jac_kb_document SET {sets} WHERE doc_id = %s",
        list(fields.values()) + [doc_id],
    )


def _parse(path: Path, ext: str) -> dict[str, Any]:
    cfg = rt.limits()
    parsed = doc_parse.parse_file(path, ext, cfg)
    if parsed.get("ok") and not _s(parsed.get("text")) and not parsed.get("tables"):
        parsed = dict(parsed)
        parsed["ok"] = False
        parsed["error"] = "文档没有可提取的文本层（疑似扫描件或空文档，本期不支持 OCR）"
        parsed["warnings"] = list(parsed.get("warnings") or []) + [
            "扫描件/无文本层：请先转换为可复制文本的 PDF 或 Word/Markdown 再上传"
        ]
    return parsed


def parse_document(doc_id: str, *, force: bool = False) -> dict[str, Any]:
    """解析文档；扫描件/缺依赖标记 ``unsupported``，其它错误标记 ``failed``。"""
    row = _doc_row(doc_id)
    if not row:
        raise not_found(f"文档 {doc_id} 不存在")
    status = _s(row.get("parse_status"))
    if not force and status in ("parsed", "chunked"):
        return {**get_document(doc_id), "reused": True}
    ext = "." + (_s(row.get("doc_type")) or "bin")
    try:
        with file_store.temporary_file(_s(row.get("file_id")), purpose="kb") as path:
            parsed = _parse(path, ext)
    except rt.AttachmentError as exc:
        raise not_found(f"文档文件不存在：{exc.reason}") from exc
    ts = _now_s()
    if not parsed.get("ok"):
        err = _s(parsed.get("error")) or "解析失败"
        warnings = " ".join(parsed.get("warnings") or [])
        unsupported = ("扫描" in err or "OCR" in err or "扫描" in warnings
                       or "依赖" in err or "未安装" in err)
        new_status = "unsupported" if unsupported else "failed"
        try:
            _update_doc(doc_id, parse_status=new_status, parse_msg=err[:500],
                        parsed_at=ts, chunk_count=0)
        except Exception as exc:  # noqa: BLE001
            raise store_unavailable("归档库不可用，无法更新解析状态", detail=str(exc)) from exc
        clear_all()
        return {**get_document(doc_id), "warning": warnings or None}
    try:
        _update_doc(doc_id, parse_status="parsed", parse_msg=None, parsed_at=ts)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法更新解析状态", detail=str(exc)) from exc
    clear_all()
    return {**get_document(doc_id), "chars": int(parsed.get("chars") or 0),
            "format": _s(parsed.get("format")),
            "warnings": parsed.get("warnings") or []}


def _section_path_from_heading(line: str) -> str | None:
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.startswith("#"):
        return stripped.lstrip("#").strip()[:500] or None
    m = re.match(r"^(第[一二三四五六七八九十百0-9]+[章节部分]|[0-9]+(?:\.[0-9]+){1,3})\s+\S", stripped)
    if m and len(stripped) <= 80:
        return stripped[:500]
    return None


def split_text_to_chunks(text: str, *, chunk_size: int = 800, overlap: int = 80) -> list[dict[str, Any]]:
    """按段落聚合切分，保留最近标题作为 ``section_path``。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return []
    chunk_size = max(200, min(int(chunk_size or 800), 2000))
    overlap = max(0, min(int(overlap or 0), min(400, chunk_size // 2)))
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    if len(blocks) <= 1:
        lines = [ln for ln in text.splitlines() if ln.strip()]
        blocks = lines or [text.strip()]

    chunks: list[dict[str, Any]] = []
    cur = ""
    section = ""
    for block in blocks:
        heading = _section_path_from_heading(block.splitlines()[0])
        if heading and len(block.splitlines()) == 1:
            section = heading
        candidate = f"{cur}\n\n{block}".strip() if cur else block
        if len(candidate) <= chunk_size:
            cur = candidate
            continue
        if cur:
            chunks.append({"section_path": section, "content": cur, "chars": len(cur)})
            tail = cur[-overlap:] if overlap else ""
            cur = (tail + "\n\n" + block).strip() if tail else block
        else:
            cur = block
        # 单个块仍超长：按硬窗口切
        while len(cur) > chunk_size * 2:
            piece = cur[:chunk_size]
            chunks.append({"section_path": section, "content": piece, "chars": len(piece)})
            cur = cur[max(0, chunk_size - overlap):]
    if cur.strip():
        chunks.append({"section_path": section, "content": cur.strip(), "chars": len(cur.strip())})
    return chunks


def chunk_document(
    doc_id: str,
    *,
    chunk_size: int = 800,
    overlap: int = 80,
    replace: bool = True,
) -> dict[str, Any]:
    """解析（必要时）并切分写入 ``jac_kb_chunk``。"""
    row = _doc_row(doc_id)
    if not row:
        raise not_found(f"文档 {doc_id} 不存在")
    ext = "." + (_s(row.get("doc_type")) or "bin")
    try:
        with file_store.temporary_file(_s(row.get("file_id")), purpose="kb") as path:
            parsed = _parse(path, ext)
    except rt.AttachmentError as exc:
        raise not_found(f"文档文件不存在：{exc.reason}") from exc
    if not parsed.get("ok"):
        msg = _s(parsed.get("error")) or "解析失败"
        raise bad_param(f"文档无法切分：{msg}")
    pieces = split_text_to_chunks(_s(parsed.get("text")), chunk_size=chunk_size, overlap=overlap)
    if not pieces:
        raise bad_param("文档没有可切分的文本内容")
    ts = _now_s()
    try:
        with dao_base.transaction() as cur:
            if replace:
                cur.execute("DELETE FROM jac_kb_chunk WHERE doc_id = %s", (doc_id,))
            # replace=False 时从现有最大 seq 之后追加
            base_seq = 0
            if not replace:
                cur.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM jac_kb_chunk WHERE doc_id = %s",
                            (doc_id,))
                found = cur.fetchone()
                base_seq = int((found or {}).get("m") or 0) if isinstance(found, dict) else 0
            for idx, piece in enumerate(pieces, start=base_seq + 1):
                cur.execute(
                    "INSERT INTO jac_kb_chunk "
                    "(doc_id, seq, section_path, content, chars, embedding, created_at) "
                    "VALUES (%s, %s, %s, %s, %s, NULL, %s)",
                    (doc_id, idx, piece["section_path"], piece["content"], piece["chars"], ts),
                )
            cur.execute(
                "UPDATE jac_kb_document SET parse_status = 'chunked', parse_msg = NULL, "
                "chunk_count = %s, parsed_at = %s WHERE doc_id = %s",
                (base_seq + len(pieces), ts, doc_id),
            )
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法保存分片", detail=str(exc)) from exc
    clear_all()
    return {**get_document(doc_id), "chunkSize": chunk_size, "overlap": overlap,
            "chunksWritten": len(pieces)}


def get_chunks(doc_id: str) -> list[dict[str, Any]]:
    rows = dao_base.query(
        "SELECT id, doc_id, seq, section_path, content, chars, created_at "
        "FROM jac_kb_chunk WHERE doc_id = %s ORDER BY seq",
        (_s(doc_id),),
        limit=5000,
    )
    return [
        {
            "id": r.get("id"),
            "docId": _s(r.get("doc_id")),
            "seq": int(r.get("seq") or 0),
            "sectionPath": _s(r.get("section_path")),
            "content": _s(r.get("content")),
            "chars": int(r.get("chars") or 0),
        }
        for r in rows
    ]


def ensure_chunks(doc_id: str, *, chunk_size: int = 800, overlap: int = 80) -> list[dict[str, Any]]:
    """确保文档已经切好分片：必要时自动 parse → chunk。"""
    doc = get_document(doc_id)
    chunks = get_chunks(doc_id) if doc["parseStatus"] == "chunked" else []
    if chunks:
        return chunks
    if doc["parseStatus"] in ("failed", "unsupported"):
        raise bad_param(f"文档 {doc_id} 解析状态为 {doc['parseStatus']}，无法抽取",
                        detail={"parseMsg": doc.get("parseMsg")})
    chunk_document(doc_id, chunk_size=chunk_size, overlap=overlap, replace=True)
    return get_chunks(doc_id)


# ============================================================
# 预览 / 下载 / 检索 / 删除
# ============================================================
def preview(
    doc_id: str,
    *,
    q: str | None = None,
    section: str | None = None,
    fmt: str = "html",
) -> dict[str, Any]:
    doc = get_document(doc_id)
    chunks = get_chunks(doc_id)
    want_section = _s(section)
    if want_section:
        chunks = [c for c in chunks if c["sectionPath"].startswith(want_section)]
    kw = _s(q)
    out_chunks: list[dict[str, Any]] = []
    for chunk in chunks:
        content = chunk["content"]
        if fmt == "text":
            if kw:
                content = re.sub(
                    re.escape(kw), lambda m: f"<em>{m.group(0)}</em>", content,
                    flags=re.IGNORECASE,
                )
                content = html.unescape(re.sub(r"</?em>", "", content))
        else:
            # 先转义正文，再只插入受控的 <em> 高亮，禁止上传内容注入 HTML/脚本
            escaped = html.escape(content)
            if kw:
                escaped_kw = html.escape(kw)
                escaped = re.sub(
                    re.escape(escaped_kw),
                    lambda m: f"<em>{m.group(0)}</em>",
                    escaped,
                    flags=re.IGNORECASE,
                )
            content = escaped.replace("\n", "<br>")
        out_chunks.append({**chunk, "content": content})
    return {
        "doc": doc,
        "format": "text" if fmt == "text" else "html",
        "sections": sorted({c["sectionPath"] for c in out_chunks if c["sectionPath"]}),
        "chunks": out_chunks,
        "text": "\n\n".join(c["content"] for c in out_chunks),
    }


def download_info(doc_id: str) -> dict[str, Any]:
    row = _doc_row(doc_id)
    if not row:
        raise not_found(f"文档 {doc_id} 不存在")
    fid = _s(row.get("file_id"))
    meta = file_store.get_file(fid, purpose="kb")
    if not meta:
        raise not_found(f"文档文件不存在：{doc_id}")
    return {
        "file_id": fid,
        "filename": _s(meta.get("filename")) or f"{doc_id}.{_s(row.get('doc_type'))}",
        "mime": _s(meta.get("mime")) or "application/octet-stream",
        "bytes": int(meta.get("bytes") or 0),
        "iter": file_store.iter_bytes(fid, purpose="kb"),
    }


def search(
    q: str,
    *,
    mode: str = "keyword",
    category: str | None = None,
    doc_id: str | None = None,
    top_k: int = 10,
    highlight: bool = True,
    role: str = "anonymous",
) -> dict[str, Any]:
    if _s(mode).lower() == "vector":
        raise bad_param("向量检索本期未实现（embedding 列为占位）",
                        hint="请使用 mode=keyword")
    kw = _s(q)
    if not kw:
        raise bad_param("q 不能为空")
    limit = max(1, min(int(top_k or 10), 50))
    sql = (
        "SELECT c.doc_id, c.seq, c.section_path, c.content, d.title, d.category "
        "FROM jac_kb_chunk c JOIN jac_kb_document d ON d.doc_id = c.doc_id "
        "WHERE c.content LIKE %s"
    )
    params: list[Any] = [f"%{kw}%"]
    if _s(doc_id):
        sql += " AND c.doc_id = %s"
        params.append(_s(doc_id))
    if _s(category):
        sql += " AND d.category = %s"
        params.append(_s(category))
    if role == "supplier":
        sql += " AND d.category = %s"
        params.append("供应商资料")
    sql += " ORDER BY c.doc_id, c.seq"
    try:
        rows = dao_base.query(sql, params, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法检索", detail=str(exc)) from exc
    hits: list[dict[str, Any]] = []
    for row in rows:
        content = _s(row.get("content"))
        snippet = content
        pos = content.lower().find(kw.lower())
        if pos > 80:
            snippet = "…" + content[pos - 80:]
        snippet = snippet[:400]
        if highlight:
            snippet = re.sub(
                re.escape(kw),
                lambda m: f"<em>{m.group(0)}</em>",
                snippet,
                flags=re.IGNORECASE,
            )
        hits.append({
            "docId": _s(row.get("doc_id")),
            "title": _s(row.get("title")),
            "category": _s(row.get("category")),
            "seq": int(row.get("seq") or 0),
            "sectionPath": _s(row.get("section_path")),
            "snippet": snippet,
        })
    return {"query": kw, "mode": "keyword", "total": len(hits), "hits": hits}


def delete_document(doc_id: str, *, actor: str = "anonymous") -> dict[str, Any]:
    row = _doc_row(doc_id)
    if not row:
        raise not_found(f"文档 {doc_id} 不存在")
    try:
        with dao_base.transaction() as cur:
            cur.execute("DELETE FROM jac_kb_chunk WHERE doc_id = %s", (doc_id,))
            cur.execute("DELETE FROM jac_kb_document WHERE doc_id = %s", (doc_id,))
    except Exception as exc:  # noqa: BLE001
        raise store_unavailable("归档库不可用，无法删除文档", detail=str(exc)) from exc
    _drop_file(_s(row.get("file_id")))
    clear_all()
    return {"docId": doc_id, "deleted": True, "deletedBy": actor}

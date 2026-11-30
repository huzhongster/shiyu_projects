# -*- coding: utf-8 -*-
"""core.artifacts — 工具输出解析、产物收集、会话目录清理与注入指令构建。

职责边界
--------
本模块只做四件事，**不含 Flux、不含统计、不碰路由**：

1. **工具输出归一化/解析** —— Agent 的工具返回可能是 dict / JSON 字符串 /
   包了一层的对象，统一摊平成 dict。
2. **产物收集** —— 把本轮会话真正落盘、且位于下载白名单内的文件整理成
   前端可渲染的产物卡片清单（带 ``/download`` 链接）。
3. **注入指令构建** —— 会话产物目录指令、附件双路径指令、语言指令。
4. **会话目录清理** —— 删除会话时连带清掉 ``log/output/{tid}/`` 与
   ``data/uploads/{tid}/``。

依赖方向
--------
``core.artifacts`` → ``core.paths`` / ``core.attachments``。
**不 import ``routes``**（源项目这里反向 import 了 ``routes.chat_portal_routes``，
形成环；本项目已把 resolve 逻辑下沉到 ``core.attachments``）。

路径白名单
----------
产物**只**收 ``DOWNLOAD_ROOTS`` 之内、后缀在 ``DOWNLOAD_ALLOWED_EXTS`` 之内、
非隐藏的文件 —— 否则模型在文本里随便提到一句 ``/etc/passwd`` 就会被当成产物
暴露出去。
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from core.attachments import cleanup_conversation_dirs as _cleanup_conversation_dirs
from core.paths import (
    DOWNLOAD_ALLOWED_EXTS,
    _artifact_kind,
    current_download_roots,
    current_project_root,
)

logger = logging.getLogger(__name__)

__all__ = [
    "normalize_tool_output",
    "is_safe_download_name",
    "extract_report_file_paths",
    "resolve_tool_output_path",
    "collect_artifacts",
    "build_workspace_directive",
    "build_attachments_directive",
    "resolve_request_attachments",
    "cleanup_conversation_dirs",
    "parse_tool_output",
    "build_language_instruction",
]

# 源项目的私有名在本项目里也保留一份别名，
# 便于 P4 的 chat_routes 直接沿用源项目写法、减少改名成本。
cleanup_conversation_dirs = _cleanup_conversation_dirs
_cleanup_dirs = _cleanup_conversation_dirs


# ============================================================
# 1. 工具输出归一化 / 解析
# ============================================================

def normalize_tool_output(output_raw: Any) -> Any:
    """把工具返回值摊平成 dict / str / 原样。

    兼容形态：dict 直接返回；str 去首尾空白；带 ``content/text/result/output``
    属性的对象取该属性递归；只剩 ``__dict__`` 的包装对象展开。
    """
    if output_raw is None:
        return None
    if isinstance(output_raw, dict):
        return output_raw
    if isinstance(output_raw, str):
        return output_raw.strip()
    for attr in ("content", "text", "result", "output"):
        if hasattr(output_raw, attr):
            return normalize_tool_output(getattr(output_raw, attr))
    if hasattr(output_raw, "__dict__"):
        data = getattr(output_raw, "__dict__", None)
        if isinstance(data, dict) and data:
            return data
    return output_raw


def parse_tool_output(output_raw: Any) -> Optional[dict]:
    """从工具输出里抠出第一个有意义的 JSON 对象。

    纯文本工具（``execute``/``bash``）会混着日志和 JSON 一起打印，所以这里
    扫**所有**平衡的 ``{...}`` 片段；优先返回含 ``md``/``pdf``/``result`` 键的
    那个（报告类契约），都不像就退回第一个能解析的。
    """
    output_raw = normalize_tool_output(output_raw)
    if output_raw is None:
        return None
    if isinstance(output_raw, dict):
        return output_raw
    if not isinstance(output_raw, str) or not output_raw:
        return None

    try:
        return json.loads(output_raw)
    except json.JSONDecodeError:
        pass

    candidates: List[dict] = []
    start = output_raw.find("{")
    while start != -1:
        depth = 0
        for idx in range(start, len(output_raw)):
            ch = output_raw[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        candidates.append(json.loads(output_raw[start:idx + 1]))
                    except json.JSONDecodeError:
                        pass
                    break
        start = output_raw.find("{", start + 1)

    if not candidates:
        return None
    for cand in candidates:
        if isinstance(cand, dict) and (cand.get("md") or cand.get("pdf") or "result" in cand):
            return cand
    return candidates[0]


# ============================================================
# 2. 产物路径提取
# ============================================================

def is_safe_download_name(name: str) -> bool:
    """过滤掉「看着像文件名、其实不是文件名」的 token。

    模型会把 SKILL.md 里的示例文本照抄出来（``report_{date}.pdf``、
    ``aps_plan_...pdf``），这类含 ``{`` ``}`` ``...`` 的一律拒收。
    """
    if not name:
        return False
    if "..." in name:
        return False
    if "{" in name or "}" in name:
        return False
    return Path(name).suffix.lower() in DOWNLOAD_ALLOWED_EXTS


# 产物路径 token 正则：后缀交替项按长度降序构造（``jpeg`` 写成 ``jpe?g``），
# 并排除括号与中英文标点 —— 否则「report.md（已完成）」会把括号注释一起吞掉。
_EXT_ALTERNATION = "|".join(
    e.lstrip(".").replace("jpeg", "jpe?g")
    for e in sorted(DOWNLOAD_ALLOWED_EXTS, key=len, reverse=True)
)
_REPORT_TOKEN_RE = re.compile(
    rf"[^\s'\"()<>|\[\]，。；：、！？（）【】「」『』《》]+\.(?:{_EXT_ALTERNATION})",
    re.IGNORECASE,
)


def extract_report_file_paths(text: Any) -> List[Path]:
    """从自由文本里提取**真实存在**的产物路径。

    兼容三种写法：绝对物理路径（可含 ``..``）、虚拟路径（``/log/output/x.md``
    映射到项目根）、相对路径（``log/output/x.md``）。

    只有「存在 + 在白名单根内 + 非隐藏文件」才会被收录，杜绝误报。
    """
    if not isinstance(text, str) or not text:
        return []
    roots = [r.resolve() for r in current_download_roots()]
    found: List[Path] = []
    seen: set[str] = set()
    for raw in _REPORT_TOKEN_RE.findall(text):
        tok = raw.rstrip(".,;:)]")
        if not tok:
            continue
        cand = Path(tok)
        p: Optional[Path] = None
        if tok.startswith("/"):
            resolved = cand.resolve()
            if any(resolved.is_relative_to(root) for root in roots) and resolved.is_file():
                p = resolved
            elif not tok.startswith("//"):
                p = (current_project_root() / tok.lstrip("/")).resolve()
        else:
            p = (current_project_root() / cand).resolve()
        if p is None:
            continue
        if not any(p.is_relative_to(root) for root in roots):
            continue
        if not p.is_file() or p.name.startswith("."):
            continue
        key = str(p)
        if key not in seen:
            seen.add(key)
            found.append(p)
    return found


def resolve_tool_output_path(raw: Any) -> Optional[Path]:
    """把工具 JSON 契约里的产物路径统一成物理 ``Path``（不校验存在性/白名单）。"""
    if raw is None:
        return None
    tok = str(raw).strip()
    if not tok or tok.startswith("{"):
        return None
    cand = Path(tok)
    if tok.startswith("/"):
        resolved = cand.resolve()
        if resolved.is_file():
            return resolved
        if not tok.startswith("//"):
            return (current_project_root() / tok.lstrip("/")).resolve()
        return None
    return (current_project_root() / cand).resolve()


# ============================================================
# 3. 产物收集
# ============================================================

def _primary_index(items: List[Dict[str, Any]]) -> Optional[int]:
    """选出「主报告」在 ``items`` 中的下标（没有则 ``None``）。

    优先级：``kind=='report'``（PDF）→ ``kind=='html'``（``finalize_report``
    的渲染稿）→ ``kind=='md'``。

    为什么不只看 ``kind=='report'``：PDF 依赖本机的 weasyprint 渲染器，
    没有渲染器的部署里永远选不出主报告，前端就只能显示一堆平级文件。
    HTML 渲染稿自带全套排版样式，浏览器可直接「打印/另存为 PDF」，
    在无 PDF 引擎时它就是合格的交付物。
    """
    for wanted in ("report", "html", "md"):
        for idx, item in enumerate(items):
            if item.get("kind") == wanted:
                return idx
    return None


def collect_artifacts(
    thread_id: str,
    base_url: str,
    t_start: float,
    tool_paths: Optional[List[Path]] = None,
    max_items: int = 50,
) -> List[Dict[str, Any]]:
    """收集本轮会话产生的产物清单（供前端渲染产物卡片）。

    两个来源合并去重：

    1. ``log/output/{thread_id}/`` 里**本次请求时间窗内**新增/修改的白名单文件
       （``mtime >= t_start - 2s``，容忍时钟抖动）；
    2. 工具输出里捕获的路径（JSON 契约 + 文本扫描）。

    每项：``{name, ext, kind, size, mtime, path, url, inline_url, is_primary}``。
    ``is_primary`` 标记主报告（见 ``_primary_index``），且主报告排在首位，
    其余按 ``(mtime, name)`` 升序。

    前端应只依据 ``path``（相对项目根）配合自己的下载接口取字节，
    **不要**直接打开 ``url`` —— ``url`` 里的 host 取自请求头，经开发代理
    （``changeOrigin: true``）时会变成 ``127.0.0.1:8020``，在远程浏览器里必然打不开。
    """
    roots = [r.resolve() for r in current_download_roots()]
    project_root = current_project_root().resolve()
    candidates: Dict[str, Path] = {}

    def _try_add(p: Optional[Path]) -> None:
        if p is None:
            return
        try:
            rp = p.resolve()
        except OSError:
            return
        if not rp.is_file() or rp.name.startswith("."):
            return
        if not any(rp.is_relative_to(root) for root in roots):
            return
        if rp.suffix.lower() not in DOWNLOAD_ALLOWED_EXTS:
            return
        candidates[str(rp)] = rp

    session_dir = project_root / "log" / "output" / thread_id
    if session_dir.is_dir():
        cutoff = t_start - 2.0
        for p in session_dir.rglob("*"):
            try:
                if p.is_file() and p.stat().st_mtime >= cutoff:
                    _try_add(p)
            except OSError:
                continue

    for p in (tool_paths or []):
        _try_add(p)

    items: List[Dict[str, Any]] = []
    for rp in candidates.values():
        try:
            rel = rp.relative_to(project_root).as_posix()
            st = rp.stat()
        except (ValueError, OSError):
            continue
        url = f"{base_url}/download?filename={quote(rel)}"
        items.append({
            "name": rp.name,
            "ext": rp.suffix.lower().lstrip("."),
            "kind": _artifact_kind(rp.suffix.lower()),
            "size": st.st_size,
            "mtime": int(st.st_mtime),
            "path": rel,
            "url": url,
            "inline_url": url + "&inline=1",
            "is_primary": False,
        })
    items.sort(key=lambda x: (x["mtime"], x["name"]))
    items = items[:max_items]

    # 标记主报告并置顶。截断之后再选，避免「主报告排在 max_items 之外」时选不到。
    primary = _primary_index(items)
    if primary is not None:
        items[primary]["is_primary"] = True
        items.insert(0, items.pop(primary))
    return items


# ============================================================
# 4. 注入指令
# ============================================================

def build_workspace_directive(thread_id: str) -> str:
    """会话产物目录隔离指令（拼到 input_messages 首部）。

    不注入这句的话，模型会把产物写到 ``/tmp`` 或技能脚本所在目录，
    既收不到产物卡片，也会污染仓库。
    """
    return (
        "[SYSTEM WORKSPACE DIRECTIVE]\n"
        f"本次会话产物目录：log/output/{thread_id}/ "
        f"（read_file 等文件工具使用虚拟路径 /log/output/{thread_id}/）\n"
        "本轮生成的所有文件（图表 PNG、数据 CSV、报告 MD 等）必须保存到该目录内：\n"
        "1. 技能脚本支持 --output_dir / --output / --output-dir 参数时，传入该目录；\n"
        "2. 脚本输出目录写死、无法通过参数指定时，脚本执行完成后必须把新生成的产物文件"
        "移动（mv）到该目录；\n"
        "3. 禁止把产物写入 /tmp、脚本所在目录或其他位置。\n"
        "该目录已在系统下载白名单内，用户可对其中文件进行下载与预览。\n"
        "\n"
        "[报告交付规则]\n"
        "1. 只要本轮产出了报告（Markdown 汇报稿），必须调用 "
        "finalize_report(md_path, title) 完成登记，否则用户看不到下载入口；\n"
        "2. 系统会在回复末尾自动展示产物卡片（含下载按钮），"
        "你**不需要**在正文里罗列所有文件的路径清单；\n"
        "3. 当用户明确要「下载 / 导出 / 发我 / 给我文件」时，可在正文里给出"
        "**相对链接** ``[下载报告](/download?filename=<产物相对路径>)``；\n"
        "4. 链接必须是 ``/download?filename=`` 开头的相对路径，"
        "禁止写 http://IP:端口 形式的绝对地址（部署域名会变，绝对地址必然失效）；\n"
        "5. 不要把整段 JSON 契约（如 {\"md\": ..., \"html\": ...}）抄进正文 —— "
        "系统已从工具输出里自动捕获产物。"
    )


def build_attachments_directive(attachments: List[Dict[str, Any]], thread_id: str) -> str:
    """上传附件指令：把「shell 相对路径」与「文件工具虚拟路径」两种形态说清楚。

    模型最容易犯的错是把 ``/data/uploads/x/y.csv`` 直接喂给技能脚本
    （脚本按 POSIX 绝对路径解析 → 找不到），所以两种路径必须并列给出。
    """
    lines = [
        "[SYSTEM ATTACHMENTS DIRECTIVE]",
        "[SYSTEM ATTACHMENT-FIRST DIRECTIVE]",
        "本轮有附件，附件解析内容已置于最前。",
        "0. 先判断问题能否由附件回答；能则由你直接回答。不要先调用 ts_query / "
        "ts_aggregate / ts_stats / capability_* / spc_* / rca 或 task 子 Agent。",
        "1. 需要更多行/表：attachment_read(attachment_id=..., selector=\"<sheet/表名>\", "
        "offset=0, limit=...)。offset 是文本行号，不是数据行号；按返回的 to_line 续读。",
        "2. 附件不足以回答时：明确说附件缺什么，并给出下一步要补的数据；"
        "不要编造，也不要为了补结论去跑无关技能。",
        "3. 只有用户明确要求查时序库/质量分析，或附件只是对照材料时，才走原技能/子 Agent；"
        "先写附件结论，再写系统数据结论，两者分开。",
        "4. 引用附件写成「附件 N（文件名）第 X 张表 / 第 Y 行」；图片写「附件 N 的图片描述」。",
        "",
        f"用户已上传 {len(attachments)} 个文件到会话目录 data/uploads/{thread_id}/：",
    ]
    for a in attachments:
        lines.append(
            f"- {a.get('name')}（{a.get('size', 0)} 字节）\n"
            f"  - 技能脚本/execute 使用相对路径：{a.get('path')}\n"
            f"  - read_file 等文件工具使用虚拟路径：{a.get('vpath')}"
        )
    lines.append(
        "调用技能脚本时请把上述路径作为输入参数传入（如 --csv/--input/--file）；"
        "需要查看内容时用 read_file 读取。不要自行复制或移动这些文件。"
    )
    return "\n".join(lines)


def build_language_instruction(language: Optional[str]) -> str:
    """语言指令。默认中文，``en-US`` 时强制全英文。"""
    lang = (language or "zh-CN").strip()
    if lang == "en-US":
        return (
            "[SYSTEM LANGUAGE INSTRUCTION] "
            "You MUST respond entirely in English. "
            "All output, including analysis reports, explanations, and recommendations, "
            "must be in English. Do NOT output any Chinese text."
        )
    return (
        "[SYSTEM LANGUAGE INSTRUCTION] "
        "你必须全程使用中文回复。"
        "所有输出（包括分析报告、解释说明、建议）都必须使用中文。"
        "不要输出英文文本。"
    )


def resolve_request_attachments(
    file_ids: Optional[List[str]],
    thread_id: str,
    user_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """把请求携带的附件从暂存区移入会话目录。

    **失败不阻断对话**：附件没搬成功最多是模型看不到文件，不该让整轮对话 500。
    出错只记 warning，返回已成功的部分。
    """
    if not file_ids:
        return []
    try:
        from core.attachments import resolve_attachments

        resolved, errors = resolve_attachments(list(file_ids), thread_id, user_id)
        if errors:
            logger.warning("附件解析部分失败 | thread_id=%s errors=%s", thread_id, errors)
        return resolved
    except Exception as exc:  # noqa: BLE001
        logger.warning("附件解析失败（忽略附件，继续对话）| thread_id=%s error=%s",
                       thread_id, exc)
        return []

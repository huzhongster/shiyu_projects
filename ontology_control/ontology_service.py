# -*- coding: utf-8 -*-
"""
本体知识层管理 — 业务服务层
============================
职责：
  - 文档解析：.xls（xlrd）/ .xlsx（openpyxl 适配器）→ 结构化知识库 draft（kb）
  - LLM 建模：对 draft 生成实体归一化/关系补全/分类修正建议（只建议，不直接写库）
  - 确认入库：draft(+AI 建议) → 批量写入 entities/rules/relationships（幂等 upsert）
  - 快照重建：从最新已确认文档重建 skills/ontology/data/pfmea_knowledge.json + .jsonld
  - 存量种子：启动时把 pfmea_knowledge.json 的 59 条规则幂等灌入数据库
  - 溯源查询：封装 pfmea_graph 的 backward/forward/by_step/top_rules/filter_layer
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("deepagent_plc.ontology_service")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS_DIR = _PROJECT_ROOT / "skills" / "ontology" / "scripts"

# 技能层依赖：统一经 core.skill_bridge（P1-5）
from core.skill_bridge import (  # noqa: E402
    build_jsonld,
    parse_workbook,
    parse_workbook_obj,
    pfmea_graph,
)

from core.config_manager import get_connection  # noqa: E402
from ontology_control import ontology_repo as repo  # noqa: E402

# ── LLM 配置（复用 alarm_tools 模式，避免循环导入 server.py）──
LLM_CONFIG_PATH = _PROJECT_ROOT / "config" / "llm_config.json"
_LLM_INSTANCE = None
_MODELING_PROMPT_PATH = _PROJECT_ROOT / "prompts" / "ontology_llm_modeling_prompt.md"

# 快照路径（与 pfmea_graph / parse_pfmea 默认输出一致）
SNAPSHOT_JSON = _SCRIPTS_DIR.parent / "data" / "pfmea_knowledge.json"
SNAPSHOT_JSONLD = _SCRIPTS_DIR.parent / "data" / "pfmea_knowledge.jsonld"

LAYER_ZH = pfmea_graph.LAYER_ZH


def load_llm_config() -> Dict[str, Any]:
    cfg: Dict[str, Any] = {}
    if LLM_CONFIG_PATH.exists():
        try:
            cfg = json.loads(LLM_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            logger.warning("加载 LLM 配置失败: %s", e)

    # 环境变量覆盖（Docker/云部署无需改动镜像内配置文件）
    _env_overrides = {
        "model": "LLM_MODEL",
        "base_url": "LLM_BASE_URL",
        "api_key": "LLM_API_KEY",
        "temperature": "LLM_TEMPERATURE",
        "max_tokens": "LLM_MAX_TOKENS",
    }
    for _key, _env in _env_overrides.items():
        _val = os.environ.get(_env)
        if not _val:
            continue
        if _key in ("temperature", "max_tokens"):
            try:
                cfg[_key] = float(_val) if _key == "temperature" else int(_val)
            except ValueError:
                logger.warning("LLM 环境变量 %s 值非法，忽略: %s", _env, _val)
        else:
            cfg[_key] = _val
    return cfg


def get_llm_instance():
    """模块级 LLM 单例（与 alarm_tools 一致：extra_body 关闭 thinking）。"""
    global _LLM_INSTANCE
    if _LLM_INSTANCE is not None:
        return _LLM_INSTANCE
    try:
        from langchain_openai import ChatOpenAI
    except Exception as e:  # noqa: BLE001
        logger.warning("无法导入 LangChain LLM 客户端: %s", e)
        return None
    cfg = load_llm_config()
    api_key = cfg.get("api_key")
    base_url = cfg.get("base_url")
    if not api_key:
        logger.warning("未配置 LLM api_key，建模建议不可用")
        return None
    try:
        _LLM_INSTANCE = ChatOpenAI(
            model=cfg.get("model", "deepseek-v4-flash"),
            api_key=api_key,
            base_url=base_url,
            temperature=cfg.get("temperature", 0.1),
            max_tokens=cfg.get("max_tokens", 4096),
            extra_body={"thinking": {"type": "disabled"}},
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("创建 LLM 实例失败: %s", e)
        return None
    return _LLM_INSTANCE


# ══════════════════════════════════════════════════════════════
# 一、文档解析（.xls / .xlsx）
# ══════════════════════════════════════════════════════════════
class _XlsxSheetAdapter:
    """把 openpyxl 工作表包装成 xlrd 兼容接口（cell_value(r, c) / nrows）。"""

    def __init__(self, ws):
        self._ws = ws

    @property
    def nrows(self) -> int:
        return self._ws.max_row

    def cell_value(self, r: int, c: int):
        v = self._ws.cell(row=r + 1, column=c + 1).value
        if v is None:
            return ""
        return v


class _XlsxWorkbookAdapter:
    """把 openpyxl 工作簿包装成 xlrd 兼容接口（nsheets / sheet_by_index）。"""

    def __init__(self, path: Path):
        from openpyxl import load_workbook

        wb = load_workbook(str(path), data_only=True)
        self._sheets = [_XlsxSheetAdapter(ws) for ws in wb.worksheets]

    @property
    def nsheets(self) -> int:
        return len(self._sheets)

    def sheet_by_index(self, i: int) -> _XlsxSheetAdapter:
        return self._sheets[i]


def parse_document_file(path: Path) -> Dict[str, Any]:
    """按扩展名分派解析：.xls→xlrd；.xlsx→openpyxl 适配器；其余抛 ValueError。"""
    suffix = path.suffix.lower()
    if suffix == ".xls":
        return parse_workbook(path)
    if suffix == ".xlsx":
        try:
            wb = _XlsxWorkbookAdapter(path)
        except ImportError:
            raise ValueError("解析 .xlsx 需要 openpyxl 库: pip install openpyxl")
        except Exception as e:  # noqa: BLE001
            logger.warning("打开 xlsx 失败: %s", e)
            raise ValueError(f"无法打开 .xlsx 文件: {e}")
        return parse_workbook_obj(wb)
    raise ValueError(f"不支持的文档格式: {suffix}（仅支持 .xls / .xlsx）")


def draft_summary(draft: Dict[str, Any]) -> Dict[str, Any]:
    """draft 的轻量统计（供前端展示 / LLM 提示词注入）。"""
    causes = draft.get("causes", [])
    rules = draft.get("rules", [])
    layer_counter = Counter(c.get("layer") for c in causes)
    return {
        "steps": len(draft.get("steps", [])),
        "variants": len(draft.get("variants", [])),
        "failureModes": len(draft.get("failureModes", [])),
        "causes": len(causes),
        "effects": len(draft.get("effects", [])),
        "rules": len(rules),
        "causeLayers": {LAYER_ZH.get(k, k): v for k, v in layer_counter.most_common()},
        "topRpnRules": sorted(rules, key=lambda r: -r["rpn"])[:5],
    }


# ══════════════════════════════════════════════════════════════
# 二、LLM 建模建议（只建议，不写库）
# ══════════════════════════════════════════════════════════════
def _extract_json(text: str) -> Dict[str, Any]:
    """从 LLM 输出中剥离 markdown 代码围栏后解析 JSON。"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("LLM 输出中未找到 JSON 对象")
    return json.loads(text[start : end + 1])


def _kb_prompt_payload(draft: Dict[str, Any]) -> str:
    """把 draft 压缩成提示词可注入的紧凑结构。"""
    payload = {
        "meta": draft.get("_meta", {}),
        "steps": [
            {"id": s["id"], "name": s["name"], "mappedStation": s.get("mappedStation")}
            for s in draft.get("steps", [])
        ],
        "failureModes": [
            {
                "id": f["id"], "step": f["step"], "name": f["name"],
                "mappedDefect": f.get("mappedDefect"), "class": f.get("class"),
                "rpn": f.get("rpn"),
            }
            for f in draft.get("failureModes", [])
        ],
        "causes": [
            {"id": c["id"], "name": c["name"], "layer": c.get("layer"),
             "layerZh": c.get("layerZh")}
            for c in draft.get("causes", [])
        ],
        "rules": [
            {"id": r["id"], "cause": r["cause"], "failureMode": r["failureMode"],
             "effect": r["effect"], "step": r["step"], "rpn": r["rpn"]}
            for r in draft.get("rules", [])
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=1)


def build_llm_modeling_suggestions(draft: Dict[str, Any]) -> Dict[str, Any]:
    """调用 LLM 生成建模建议（实体归一化/关系补全/分类修正），返回结构化 JSON。

    永不直接写库 —— 结果由前端预览后人工确认（confirm_to_db）才入库。
    """
    llm = get_llm_instance()
    if llm is None:
        raise RuntimeError("LLM 服务不可用（未配置 api_key 或依赖缺失）")

    prompt_path = _MODELING_PROMPT_PATH
    if not prompt_path.exists():
        raise RuntimeError(f"建模提示词文件缺失: {prompt_path}")
    template = prompt_path.read_text(encoding="utf-8")

    from langchain_core.messages import HumanMessage

    content = template + "\n\n# 输入文档解析结果\n```json\n" + _kb_prompt_payload(draft) + "\n```"
    try:
        resp = llm.invoke([HumanMessage(content=content)])
        raw = resp.content if isinstance(resp.content, str) else str(resp.content)
        parsed = _extract_json(raw)
    except Exception as e:  # noqa: BLE001
        logger.warning("LLM 建模调用失败: %s", e)
        raise RuntimeError(f"LLM 建模调用失败: {e}")

    # 结构规整 + 兜底字段
    for key in ("entityMappings", "relationshipSuggestions", "classificationFixes"):
        parsed.setdefault(key, [])
    parsed.setdefault("summary", "")
    return parsed


# ══════════════════════════════════════════════════════════════
# 三、确认入库（批量幂等写入）
# ══════════════════════════════════════════════════════════════
def _entity_from_step(s: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "entity_id": s["id"], "entity_type": "step", "name": s["name"],
        "name_en": None, "description": None,
        "properties": {"controlPlan": s.get("controlPlan", [])},
        "meta": {"mappedStation": s.get("mappedStation")},
        "source": "pfmea", "status": "confirmed", "doc_id": None,
    }


def _entity_from_variant(v: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "entity_id": v["id"], "entity_type": "variant", "name": v["name"],
        "name_en": None, "description": None,
        "properties": {"part": v.get("part"), "customerParts": v.get("customerParts", [])},
        "meta": {}, "source": "pfmea", "status": "confirmed", "doc_id": None,
    }


def _entity_from_fm(f: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "entity_id": f["id"], "entity_type": "failure_mode", "name": f["name"],
        "name_en": None, "description": None,
        "properties": {
            "step": f.get("step"), "function": f.get("function"),
            "effect": f.get("effect"), "sev": f.get("sev"), "occ": f.get("occ"),
            "detect": f.get("detect"), "rpn": f.get("rpn"), "class": f.get("class"),
            "specialClass": f.get("specialClass"), "variants": f.get("variants", []),
            "prevention": f.get("prevention"), "detection": f.get("detection"),
            "recommendedAction": f.get("recommendedAction"),
        },
        "meta": {"mappedDefect": f.get("mappedDefect"),
                 "causeLayerHint": f.get("causeLayerHint")},
        "source": "pfmea", "status": "confirmed", "doc_id": None,
    }


def _entity_from_cause(c: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "entity_id": c["id"], "entity_type": "cause", "name": c["name"],
        "name_en": None, "description": None,
        "properties": {"fm": c.get("fm"), "occ": c.get("occ")},
        "meta": {"layer": c.get("layer"), "layerZh": c.get("layerZh")},
        "source": "pfmea", "status": "confirmed", "doc_id": None,
    }


def _entity_from_effect(e: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "entity_id": e["id"], "entity_type": "effect", "name": e["name"],
        "name_en": None, "description": None,
        "properties": {"fm": e.get("fm")}, "meta": {},
        "source": "pfmea", "status": "confirmed", "doc_id": None,
    }


def _rule_row(r: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "rule_id": r["id"], "step": r.get("step"), "step_id": r.get("stepId"),
        "cause_id": r.get("causeId"), "cause": r.get("cause"),
        "failure_mode_id": r.get("failureModeId"), "failure_mode": r.get("failureMode"),
        "effect_id": r.get("effectId"), "effect": r.get("effect"),
        "sev": r.get("sev"), "occ": r.get("occ"), "detect": r.get("detect"),
        "class": r.get("class"), "variants": r.get("variants", []),
        "status": "confirmed", "doc_id": None,
    }


def _relationships_from_draft(draft: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从 draft 派生因果/空间/变体/映射关系（幂等 upsert 目标）。"""
    rels: List[Dict[str, Any]] = []
    seen = set()

    def add(source_id, predicate, target_id):
        key = (source_id, predicate, target_id)
        if key in seen:
            return
        seen.add(key)
        rels.append({
            "rel_id": f"REL-{source_id}-{predicate}-{target_id}",
            "source_id": source_id, "target_id": target_id,
            "predicate": predicate, "status": "confirmed", "doc_id": None,
        })

    fm_step = {}
    for f in draft.get("failureModes", []):
        fm_step[f["id"]] = f"STP-{f['step']}"
        # FM → 后果
        if f.get("effect"):
            add(f["id"], "resultsIn", f"EFF-{f['step']}")
        # FM → 缺陷映射（classify_defect 结果）
        if f.get("mappedDefect"):
            add(f["id"], "mappedToDefect", f["mappedDefect"])

    for c in draft.get("causes", []):
        add(c["id"], "causes", c["fm"])  # cause → FM

    for s in draft.get("steps", []):
        # FM occursAt step
        for f in draft.get("failureModes", []):
            if f["step"] == s["id"][4:]:
                add(f["id"], "occursAt", s["id"])
        # step → station 映射
        if s.get("mappedStation"):
            add(s["id"], "mappedToStation", s["mappedStation"])
        # step controlledBy 控制特性
        for cp in s.get("controlPlan", []):
            add(s["id"], "controlledBy", f"CP-{s['id'][4:]}-{cp.get('seq', 1)}")

    # FM appliesTo 变体
    for f in draft.get("failureModes", []):
        for v in f.get("variants", []):
            add(f["id"], "appliesTo", f"VAR-{v}")

    return rels


def _station_defect_entities(draft: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把 draft 中引用的工位（FSxx）与缺陷码（ERRxx）注册为 device/defect 实体。"""
    ents: List[Dict[str, Any]] = []
    seen = set()

    def add(entity_id, etype, name):
        if entity_id in seen:
            return
        seen.add(entity_id)
        ents.append({
            "entity_id": entity_id, "entity_type": etype, "name": name,
            "name_en": None, "description": None, "properties": {},
            "meta": {}, "source": "pfmea", "status": "pending", "doc_id": None,
        })

    for s in draft.get("steps", []):
        if s.get("mappedStation"):
            add(s["mappedStation"], "device", s["mappedStation"])
    for f in draft.get("failureModes", []):
        if f.get("mappedDefect"):
            add(f["mappedDefect"], "defect", f["mappedDefect"])
    return ents


def confirm_to_db(draft: Dict[str, Any], ai_modeling: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把 draft（+可选 AI 建议）批量写入数据库（幂等 upsert），返回写入统计。

    ai_modeling 当前仅用于返回统计说明 —— 建议由前端在预览中人工勾选后
    再以关系/实体 CRUD 方式单独应用；此处保证“LLM 永不直接写库”。
    """
    entities = [_entity_from_step(s) for s in draft.get("steps", [])]
    entities += [_entity_from_variant(v) for v in draft.get("variants", [])]
    entities += [_entity_from_fm(f) for f in draft.get("failureModes", [])]
    entities += [_entity_from_cause(c) for c in draft.get("causes", [])]
    entities += [_entity_from_effect(e) for e in draft.get("effects", [])]
    entities += _station_defect_entities(draft)

    rules = [_rule_row(r) for r in draft.get("rules", [])]
    relationships = _relationships_from_draft(draft)

    ok_ent = ok_rule = ok_rel = 0
    errs = []
    for e in entities:
        r = repo.upsert_entity(e)
        if r.get("success"):
            ok_ent += 1
        else:
            errs.append(r.get("error"))
    for rw in rules:
        r = repo.upsert_rule(rw)
        if r.get("success"):
            ok_rule += 1
        else:
            errs.append(r.get("error"))
    for rel in relationships:
        r = repo.upsert_relationship(rel)
        if r.get("success"):
            ok_rel += 1
        else:
            errs.append(r.get("error"))

    return {
        "success": not errs,
        "entities": ok_ent,
        "rules": ok_rule,
        "relationships": ok_rel,
        "ai_suggestions_applied": 0,
        "ai_modeling_note": (
            "AI 建议未自动写入；请通过 model-preview 预览后，在前端逐条确认"
            "（或调用关系/实体 CRUD 手动应用）。"
            if ai_modeling else None
        ),
        "errors": errs[:10],
    }


# ══════════════════════════════════════════════════════════════
# 四、快照重建 / 存量种子
# ══════════════════════════════════════════════════════════════
def rebuild_snapshots() -> Dict[str, Any]:
    """从最新已确认文档重建 JSON / JSON-LD 快照（降级自建库快照）。

    1) 优先取 ontology_documents 中最新 status='confirmed' 且 draft 非空的记录；
    2) 否则从 entities/rules 表拼装 kb。
    返回写入的文件与条数统计。
    """
    kb = None
    source = "none"
    rows, total = repo.list_documents(status="confirmed", page=1, page_size=1)
    if rows:
        doc = repo.get_document(rows[0]["doc_id"])
        if doc and doc.get("draft"):
            kb = doc["draft"]
            source = f"doc:{rows[0]['doc_id']}"

    if kb is None:
        kb = _kb_from_db()
        source = "db" if kb else "none"

    if kb is None:
        return {"success": False, "error": "没有任何已确认的本体数据可重建快照"}

    SNAPSHOT_JSON.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_JSON.write_text(json.dumps(kb, ensure_ascii=False, indent=1), encoding="utf-8")
    written = [str(SNAPSHOT_JSON)]

    jsonld = None
    try:
        jsonld = build_jsonld(kb)
        SNAPSHOT_JSONLD.write_text(
            json.dumps(jsonld, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        written.append(str(SNAPSHOT_JSONLD))
    except Exception as e:  # noqa: BLE001
        logger.warning("JSON-LD 重建失败（rdflib 不可用或数据异常）: %s", e)

    return {
        "success": True,
        "source": source,
        "written": written,
        "stats": draft_summary(kb),
    }


def _kb_from_db() -> Optional[Dict[str, Any]]:
    """从数据库实体/规则表拼装 kb（快照重建的兜底路径）。"""
    entities, _ = repo.list_entities(page=1, page_size=100000)
    rules, _ = repo.list_rules(page=1, page_size=100000)
    if not entities and not rules:
        return None
    by_id = {e["entity_id"]: e for e in entities}
    kb = {
        "_meta": {"generatedFrom": "db-rebuild", "note": "由 ontology 管理 API 重建"},
        "steps": [e for e in entities if e["entity_type"] == "step"],
        "variants": [e for e in entities if e["entity_type"] == "variant"],
        "failureModes": [e for e in entities if e["entity_type"] == "failure_mode"],
        "causes": [e for e in entities if e["entity_type"] == "cause"],
        "effects": [e for e in entities if e["entity_type"] == "effect"],
        "rules": [],
    }
    for r in rules:
        fm = by_id.get(r.get("failure_mode_id")) or {}
        kb["rules"].append({
            "id": r["rule_id"], "step": r.get("step"), "stepId": r.get("step_id"),
            "causeId": r.get("cause_id"), "cause": r.get("cause"),
            "failureModeId": r.get("failure_mode_id"), "failureMode": r.get("failure_mode"),
            "effectId": r.get("effect_id"), "effect": r.get("effect"),
            "sev": r.get("sev"), "occ": r.get("occ"), "detect": r.get("detect"),
            "rpn": r.get("rpn"), "class": r.get("class"),
            "variants": r.get("variants") or [],
        })
    # 实体行包装成 pfmea_graph 需要的键名（properties + meta 合并，meta 优先，丢弃 None）
    for key in ("steps", "variants", "failureModes", "causes", "effects"):
        kb[key] = [
            dict(
                e.get("properties") or {},
                **{k: v for k, v in (e.get("meta") or {}).items() if v is not None},
                id=e["entity_id"], name=e["name"],
            )
            for e in kb[key]
        ]
    return kb


def seed_from_json(path: Optional[Path] = None) -> Dict[str, Any]:
    """从 pfmea_knowledge.json 幂等灌入存量知识（实体 + 规则 + 关系）。

    用于启动初始化：已存在的数据会被 upsert 更新而非重复插入。
    """
    src = path or SNAPSHOT_JSON
    if not src.exists():
        return {"success": False, "error": f"快照文件不存在: {src}"}
    try:
        kb = json.loads(src.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error": f"快照解析失败: {e}"}

    return confirm_to_db(kb)


# ══════════════════════════════════════════════════════════════
# 五、PFMEA 溯源查询（复用 pfmea_graph，读快照 JSON）
# ══════════════════════════════════════════════════════════════
def load_kb() -> Dict[str, Any]:
    if SNAPSHOT_JSON.exists():
        try:
            return json.loads(SNAPSHOT_JSON.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            logger.warning("快照读取失败，尝试从 DB 重建: %s", e)
    kb = _kb_from_db()
    if kb is None:
        raise RuntimeError("知识库为空：请先导入并确认 PFMEA 文档（POST /api/ontology/import/documents）")
    return kb


def query_pfmea(kind: str, keyword: str = "", step: str = "",
                layer: str = "", n: int = 10, variants: Optional[List[str]] = None) -> Dict[str, Any]:
    """溯源查询统一入口。

    kind: backward/forward/steps/{step}/top/layers/filter_layer/stats/variants
    """
    kb = load_kb()
    result: Dict[str, Any] = {"kind": kind}

    if kind == "backward":
        result["items"] = pfmea_graph.backward(kb, keyword, variants=variants, limit=n)
        result["count"] = len(result["items"])
    elif kind == "forward":
        result["items"] = pfmea_graph.forward(kb, keyword, variants=variants, limit=n)
        result["count"] = len(result["items"])
    elif kind == "by_step":
        result["items"] = pfmea_graph.by_step(kb, step, variants=variants)
        result["count"] = len(result["items"])
    elif kind == "top":
        result["items"] = pfmea_graph.top_rules(kb, n=n, variants=variants)
        result["count"] = len(result["items"])
    elif kind == "filter_layer":
        result["items"] = pfmea_graph.filter_layer(kb, layer, variants=variants)
        result["count"] = len(result["items"])
        result["layer"] = layer
    elif kind == "stats":
        result["stats"] = draft_summary(kb)
        result["causeLayers"] = draft_summary(kb)["causeLayers"]
    elif kind == "variants":
        result["items"] = kb.get("variants", [])
        result["count"] = len(result["items"])
    elif kind == "steps":
        result["items"] = kb.get("steps", [])
        result["count"] = len(result["items"])
    else:
        raise ValueError(f"未知查询类型: {kind}")
    return result

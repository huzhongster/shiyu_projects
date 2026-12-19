# -*- coding: utf-8 -*-
"""从 PFMEA + Control Plan Excel 抽取本体实体关联规则与因果知识。

输入: skills/ontology/Rev_A_Updated_20170111.xls（K8 调角器产线 Process FMEA + Control Plan）
输出:
  data/pfmea_knowledge.json    结构化知识库（实体 + 因果规则 + 变体覆盖）
  data/pfmea_knowledge.jsonld  RDF 知识图谱（命名空间 pfmea:，独立于拓扑本体 seat:）
  --summary                   终端打印解析摘要

核心设计（实体↔关系↔因果规则）:
  ├─ 实体抽取（列→本体实例）
  │   ProcessStep      ← C00 过程步骤 (10R~60R, OP010, OP100/110, OP120, OP130)
  │   FailureMode      ← C02 潜在失效模式
  │   FailureCause     ← C06 潜在失效起因/机理（按硬件/参数/工况/运维 4 层分类）
  │   FailureEffect    ← C03 潜在失效后果
  │   ControlMeasure   ← C08 预防控制 / C09 探测控制
  │   ControlCharacteristic ← C19~C31 Control Plan 特性（产品/过程/规格/测量/反应计划）
  │   ProductVariant   ← 工作表名（3rd_IB/3rd_OB/2nd_60OB/2nd_60IB/2nd_40IB/2nd_40OB）
  ├─ 关系抽取（因果/空间/管控/变体）
  │   FailureCause ─causes→ FailureMode ─resultsIn→ FailureEffect   (核心因果链)
  │   FailureMode ─occursAt→ ProcessStep ─controlledBy→ ControlCharacteristic
  │   FailureMode ─preventedBy→ PreventionControl / detectedBy→ DetectionControl
  │   FailureMode ─appliesTo→ ProductVariant
  ├─ 因果规则（知识沉淀）
  │   Rule: IF cause@step THEN failureMode → effect   [S×O×D=RPN, class=CC/KCC/SC/KPC]
  └─ 与现有本体衔接（映射字段，可后续人工确认）
      ProcessStep.mappedToStation (FS01-FS11) / FailureMode.mappedDefect (ERR01-03)
      ControlCharacteristic.mappedField (field.* 测量字段)

用法:
  python parse_pfmea.py                # 解析 → 输出 JSON + JSON-LD
  python parse_pfmea.py --summary      # 追加打印摘要
  python parse_pfmea.py --out-dir data # 自定义输出目录
"""

import argparse
import json
import re
import sys
from collections import OrderedDict, defaultdict
from pathlib import Path

# ── 依赖: xlrd(解析 .xls) / rdflib(生成 JSON-LD)，均已在 shiyu 环境 ──
try:
    import xlrd
except ImportError:  # pragma: no cover
    xlrd = None

try:
    from rdflib import Graph, Literal, RDF, URIRef, XSD
    from rdflib.namespace import OWL

    RDFLIB_OK = True
except ImportError:  # pragma: no cover
    RDFLIB_OK = False

_SCRIPT_DIR = Path(__file__).resolve().parent
_DEFAULT_XLS = _SCRIPT_DIR.parent / "Rev_A_Updated_20170111.xls"
_DEFAULT_OUT = _SCRIPT_DIR.parent / "data"

# ── 命名空间 ──
PFMEA = "http://shiyu.local/pfmea/"
PFMEAID = "http://shiyu.local/pfmea/id/"
_PFMEA = URIRef(PFMEA) if RDFLIB_OK else PFMEA
_PFMEAID = URIRef(PFMEAID) if RDFLIB_OK else PFMEAID
SEATID = "http://shiyu.local/seat-line/id/"

# ── 子表元信息（工作表名 → 变体码/客户件号） ──
SHEET_META = {
    0: {"variant": "3rd_IB_LH_RH", "variant_zh": "三代 IB 内板 LH/RH", "part": "K8 IB LH/RH Recliner assy", "cust_parts": ["FC00AAS93942", "FC00AAS93925"]},
    1: {"variant": "3rd_OB_LH_RH", "variant_zh": "三代 OB 外板 LH/RH", "part": "K8 OB LH/RH Recliner assy", "cust_parts": ["FC00AAS93944", "FC00AAS93923"]},
    2: {"variant": "2nd_60OB_7P_5P", "variant_zh": "二代 60OB(7/5档)", "part": "K8 OB LH/RH Recliner assy", "cust_parts": ["FC00AAS95309", "FC00AAS94044"]},
    3: {"variant": "2nd_60IB", "variant_zh": "二代 60IB", "part": "K8 2nd 60IB", "cust_parts": ["FC00AAS95303"]},
    4: {"variant": "2nd_40IB", "variant_zh": "二代 40IB", "part": "K8 2nd 40IB", "cust_parts": ["FC00AAS95220"]},
    5: {"variant": "2nd_40OB_7P_5P", "variant_zh": "二代 40OB(7/5档)", "part": "40 OB Recliner Assembly - 7Pass", "cust_parts": ["FC00AAS95224", "FC00AAS94075"]},
}

# ── 过程步骤 → 现有拓扑工位映射建议（人工确认后启用） ──
STEP_STATION_MAP = {
    "10R": None,            # 来料接收（线外）
    "20R": None,            # 来料检测（线外）
    "30R": None,            # 散件存储（线外，对应 A03 原料料架仓储区）
    "40R": None,            # 生产准备（线外）
    "OP010": "FS11",        # 刻印二维码 → 激光打码&成品下线
    "OP100/110": "FS07",    # 激光焊接 → 总成补焊机器人工作站
    "OP120": "FS06",        # MAG 焊接/功能件装配 → 调角器压装+骨架合拼
    "OP130": "FS08",        # 功能测试 → 功能附件装配工位
    "50R": "A02",           # 围堵 → 返修隔离区
    "60R": None,            # 包装/入库/发运（线外）
}

# ── 失效模式 → 现有不良类型映射建议 ──
DEFECT_KEYWORDS = {
    "ERR01": ["焊接", "焊", "熔深", "气孔", "裂纹", "烧穿", "焊渣", "漏焊", "强度", "weld", "welding"],
    "ERR02": ["尺寸", "角度", "间隙", "位置", "公差", "gap", "angle", "spec", "position"],
    "ERR03": ["漏装", "缺失", "方向", "装配", "掉落", "锁", "扭矩", "功能", "打标", "miss", "release", "lever", "torque"],
}

# ── 因果变量分类：硬件/参数/工况/运维 4 层（对齐 root-cause-analysis 技能） ──
CAUSE_LAYER_KEYWORDS = {
    "hardware": ["磨损", "损坏", "故障", "污染", "不工作", "脏", "悬空", "变形", "老化", "损坏", "damage", "wear", "fault", "contaminat", "dirty", "break"],
    "parameter": ["参数", "程序", "电流", "电压", "设置", "压力", "parameter", "program", "setting", "current", "voltage", "pressure"],
    "condition": ["油脂", "油污", "杂质", "间隙", "超差", "来料", "热量", "温度", "grease", "gap", "tolerance", "heat", "spatter", "residue"],
    "operation": ["忘记", "漏装", "错误", "未及时", "操作", "员工", "作业员", "培训", "叉车", "FIFO", "forget", "miss", "mistake", "operator", "employee", "training"],
}
CAUSE_LAYER_LABEL = {
    "hardware": "硬件层", "parameter": "参数层", "condition": "工况层", "operation": "运维层",
}

# ── 列常量（FMEA 区） ──
COL = {
    "step": 0, "function": 1, "fm": 2, "effect": 3, "sev": 4, "cls": 5,
    "cause": 6, "occ": 7, "prevention": 8, "detection": 9, "detect": 10,
    "rpn": 11, "action": 12, "resp": 13, "action_result": 14,
    # Control Plan 区
    "cp_no": 19, "cp_name": 20, "cp_machine": 21, "cp_char_product": 22,
    "cp_char_process": 23, "cp_class": 25, "cp_spec": 26, "cp_method": 27,
    "cp_sample_size": 28, "cp_sample_freq": 29, "cp_control": 30, "cp_reaction": 31,
}

# ── 工具函数 ──
def norm(s) -> str:
    """归一化单元格文本：去空白/换行/编号前缀。"""
    if s is None:
        return ""
    if isinstance(s, float) and s.is_integer():
        s = str(int(s))
    s = str(s)
    s = re.sub(r"[\s\u3000]+", " ", s)  # 空白/全角空格 → 单空格
    s = re.sub(r"\s*([,，;；])\s*", r"\1 ", s)
    return s.strip()


def norm_key(s: str) -> str:
    """语义键：折叠中英文间空格 + 小写，用于跨表合并同一失效模式。"""
    if not s:
        return ""
    s = norm(s)
    # 中文字符与拉丁字符之间的空格去掉（"超差Back" vs "超差 Back"）
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[A-Za-z0-9(])", "", s)
    s = re.sub(r"(?<=[A-Za-z0-9)])\s+(?=[\u4e00-\u9fff])", "", s)
    return s.lower()


def split_causes(text: str):
    """拆分同一单元格内的多个原因（1. 2. 3. 或换行分隔）。"""
    if not text:
        return []
    parts = re.split(r"(?:\d+[\.、\)]\s*)|\n+|(?<=[。；;])\s*(?=[A-Z\u4e00-\u9fff])", text)
    out = []
    for p in parts:
        p = norm(p).strip(" .。;；")
        if p and p not in ("None", "NONE", "none") and len(p) > 1:
            out.append(p)
    return out


def classify_cause(cause: str) -> str:
    """按 4 层根因模型对原因做启发式分类。"""
    low = cause.lower()
    scores = {k: 0 for k in CAUSE_LAYER_KEYWORDS}
    for layer, kws in CAUSE_LAYER_KEYWORDS.items():
        for kw in kws:
            if kw in low or kw in cause:
                scores[layer] += 1
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "operation"


def slug_step(step: str) -> str:
    """OP100/110 → OP100110；10R → 10R。"""
    return re.sub(r"[/、\s]+", "", step)


def classify_defect(fm: str, effect: str) -> str:
    """失效模式 → 现有不良类型 ERR01-03 启发式映射。"""
    text = (fm + " " + effect).lower()
    for err, kws in DEFECT_KEYWORDS.items():
        if any(k.lower() in text for k in kws):
            return err
    return None


def to_num(v, default=None):
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return default


# ── 主解析 ──
def parse_workbook(path: Path):
    """解析 .xls 文件（xlrd），返回结构化知识库 kb。"""
    if xlrd is None:
        raise RuntimeError("需要 xlrd 库: pip install xlrd")
    wb = xlrd.open_workbook(str(path))
    return parse_workbook_obj(wb)


def parse_workbook_obj(wb):
    """解析已打开的工作簿对象，返回结构化知识库 kb。

    `wb` 只需提供 xlrd 兼容接口：
      - wb.nsheets
      - wb.sheet_by_index(i) → sheet（sheet.nrows / sheet.cell_value(r, c)）
    因此可传入 xlrd Workbook，也可传入 openpyxl 适配器（见 ontology_service._XlsxAdapter），
    使 .xls / .xlsx 两种格式共用同一套抽取逻辑。
    """

    # 两遍扫描: 先确定 (step, fm) 全局顺序 → 稳定 ID；再回填明细
    fm_order = []          # [(step, fm展示文本)]
    fm_index = {}          # (step, fm_key) -> idx
    step_order = []        # [step]
    cause_map = defaultdict(list)   # (step, fm_key) -> [cause...]
    effect_map = {}        # (step, fm_key) -> effect
    meta_map = {}          # (step, fm_key) -> {sev, cls, rpn, occ, detect, prevention, detection, action, sheets, effects}
    cp_map = {}            # step -> [cp records]

    for si in range(wb.nsheets):
        sh = wb.sheet_by_index(si)
        cur_step = None
        for r in range(12, sh.nrows):  # 数据从 R12 开始
            step = norm(sh.cell_value(r, COL["step"]))
            if step:
                cur_step = step
            if cur_step and cur_step not in step_order:
                step_order.append(cur_step)

            fm = norm(sh.cell_value(r, COL["fm"]))
            if not fm or not cur_step:
                continue
            fm_key = norm_key(fm)
            key = (cur_step, fm_key)
            if key not in fm_index:
                fm_index[key] = len(fm_order)
                fm_order.append((cur_step, fm))  # 保留首次出现的展示文本
                meta_map[key] = {"sev": None, "cls": "", "occ": None, "detect": None,
                                 "rpn": None, "prevention": "", "detection": "",
                                 "action": "", "sheets": [], "effects": {}}
            m = meta_map[key]
            m["sheets"].append(si)
            eff = norm(sh.cell_value(r, COL["effect"]))
            if eff:
                m["effects"][norm_key(eff)] = eff
            for k, col in (("sev", COL["sev"]), ("occ", COL["occ"]), ("detect", COL["detect"]), ("rpn", COL["rpn"])):
                v = to_num(sh.cell_value(r, col))
                if v is not None and m[k] is None:
                    m[k] = v
            cls = norm(sh.cell_value(r, COL["cls"]))
            if cls and cls not in ("None",):
                m["cls"] = cls
            prev = norm(sh.cell_value(r, COL["prevention"]))
            if prev and prev not in ("None",) and prev not in m["prevention"]:
                m["prevention"] = (m["prevention"] + "；" + prev).strip("；")
            det = norm(sh.cell_value(r, COL["detection"]))
            if det and det not in ("None",) and det not in m["detection"]:
                m["detection"] = (m["detection"] + "；" + det).strip("；")
            act = norm(sh.cell_value(r, COL["action"]))
            if act and act not in ("None", "NONE", "none") and act not in m["action"]:
                m["action"] = (m["action"] + "；" + act).strip("；")
            cause_text = norm(sh.cell_value(r, COL["cause"]))
            for c in split_causes(cause_text):
                ck = norm_key(c)
                if ck and ck not in [norm_key(x) for x in cause_map[key]]:
                    cause_map[key].append(c)

            # Control Plan 区
            cp_no = norm(sh.cell_value(r, COL["cp_no"]))
            if cp_no:
                cp = {
                    "no": cp_no,
                    "name": norm(sh.cell_value(r, COL["cp_name"])),
                    "machine": norm(sh.cell_value(r, COL["cp_machine"])),
                    "char_product": norm(sh.cell_value(r, COL["cp_char_product"])),
                    "char_process": norm(sh.cell_value(r, COL["cp_char_process"])),
                    "class": norm(sh.cell_value(r, COL["cp_class"])),
                    "spec": norm(sh.cell_value(r, COL["cp_spec"])),
                    "method": norm(sh.cell_value(r, COL["cp_method"])),
                    "sample_size": norm(sh.cell_value(r, COL["cp_sample_size"])),
                    "sample_freq": norm(sh.cell_value(r, COL["cp_sample_freq"])),
                    "control": norm(sh.cell_value(r, COL["cp_control"])),
                    "reaction": norm(sh.cell_value(r, COL["cp_reaction"])),
                }
                cp_map.setdefault(cur_step, []).append(cp)

    # ── 组装结构化知识库 ──
    steps = OrderedDict()
    for step in step_order:
        steps[step] = {
            "id": f"STP-{slug_step(step)}",
            "name": step,
            "mappedStation": STEP_STATION_MAP.get(step),
            "failureModes": [],
            "controlPlan": cp_map.get(step, []),
        }

    variants = OrderedDict()
    for si, meta in SHEET_META.items():
        variants[meta["variant"]] = {
            "id": f"VAR-{meta['variant']}",
            "sheet": si,
            "name": meta["variant_zh"],
            "part": meta["part"],
            "customerParts": meta["cust_parts"],
        }

    rules = []
    fm_entities = []
    cause_entities = []
    effect_entities = []

    for key, idx in sorted(fm_index.items(), key=lambda kv: kv[1]):
        step, fm = key
        m = meta_map[key]
        fm_id = f"FM-{slug_step(step)}-{idx + 1:02d}"
        effect = "；".join(m["effects"].values())
        eff_id = f"EFF-{slug_step(step)}-{idx + 1:02d}"
        sev = m["sev"] or 0
        occ = m["occ"] or 0
        det = m["detect"] or 0
        rpn = m["rpn"] or (sev * occ * det) or 0
        layer = classify_cause(" ".join(cause_map[key])) if cause_map[key] else None
        fm_entity = {
            "id": fm_id,
            "step": step,
            "function": "",
            "name": fm,
            "effect": effect,
            "sev": sev, "occ": occ, "detect": det, "rpn": rpn,
            "class": m["cls"],
            "specialClass": m["cls"] or None,
            "mappedDefect": classify_defect(fm, effect),
            "causeLayerHint": layer,
            "prevention": m["prevention"],
            "detection": m["detection"],
            "recommendedAction": m["action"],
            "variants": [SHEET_META[s]["variant"] for s in sorted(set(m["sheets"]))],
        }
        fm_entities.append(fm_entity)
        steps[step]["failureModes"].append(fm_id)
        effect_entities.append({"id": eff_id, "step": step, "fm": fm_id, "name": effect or fm})

        causes = []
        for ci, c in enumerate(cause_map[key]):
            cid = f"CAU-{slug_step(step)}-{idx + 1:02d}-{ci + 1:02d}"
            causes.append(cid)
            cause_entities.append({
                "id": cid, "step": step, "fm": fm_id, "name": c,
                "layer": classify_cause(c), "layerZh": CAUSE_LAYER_LABEL[classify_cause(c)],
                "occ": occ,
            })
        # 因果规则: cause → fm → effect
        for cid, c in zip(causes, cause_map[key]):
            rules.append({
                "id": f"RULE-{slug_step(step)}-{idx + 1:02d}-{cid.split('-')[-1]}",
                "step": step, "stepId": f"STP-{slug_step(step)}",
                "causeId": cid, "cause": c,
                "failureModeId": fm_id, "failureMode": fm,
                "effectId": eff_id, "effect": effect,
                "sev": sev, "occ": occ, "detect": det, "rpn": rpn,
                "class": m["cls"] or None,
                "variants": [SHEET_META[s]["variant"] for s in sorted(set(m["sheets"]))],
            })

    kb = {
        "_meta": {
            "source": "Rev_A_Updated_20170111.xls",
            "docType": "Process FMEA + Control Plan",
            "program": "K8",
            "customer": "GAC-FIAT",
            "docNos": {"FMEA": "FMEA-K4-0002", "CP": "CP-D2UX-0002"},
            "generatedBy": "parse_pfmea.py",
            "namespace": {"pfmea": PFMEA, "pfmeaid": PFMEAID, "seatid": SEATID},
        },
        "steps": list(steps.values()),
        "variants": list(variants.values()),
        "failureModes": fm_entities,
        "causes": cause_entities,
        "effects": effect_entities,
        "rules": rules,
    }
    return kb


# ── 生成 JSON-LD 图谱 ──
def build_jsonld(kb) -> dict:
    g = Graph()
    g.bind("pfmea", PFMEA)
    g.bind("pfmeaid", PFMEAID)
    g.bind("seatid", SEATID)
    g.bind("owl", OWL)

    def P(name):  # 谓词
        return _PFMEA + name

    # 类
    CLASSES = {
        "ProcessStep": "ProcessStep", "FailureMode": "FailureMode",
        "FailureCause": "FailureCause", "FailureEffect": "FailureEffect",
        "ProductVariant": "ProductVariant", "ControlCharacteristic": "ControlCharacteristic",
    }
    for k, c in CLASSES.items():
        g.add((_PFMEA + c, RDF.type, OWL.Class))
    g.add((_PFMEA + "causes", RDF.type, OWL.ObjectProperty))
    g.add((_PFMEA + "resultsIn", RDF.type, OWL.ObjectProperty))

    # 步骤
    for st in kb["steps"]:
        uri = _PFMEAID + st["id"]
        g.add((uri, RDF.type, _PFMEA + "ProcessStep"))
        g.add((uri, _PFMEA + "hasName", Literal(st["name"], lang="zh")))
        g.add((uri, _PFMEA + "hasStepCode", Literal(st["name"])))
        if st["mappedStation"]:
            g.add((uri, _PFMEA + "mappedToStation", URIRef(SEATID + st["mappedStation"])))

    # 变体
    for v in kb["variants"]:
        uri = _PFMEAID + v["id"]
        g.add((uri, RDF.type, _PFMEA + "ProductVariant"))
        g.add((uri, _PFMEA + "hasName", Literal(v["name"], lang="zh")))
        g.add((uri, _PFMEA + "hasPartNumber", Literal(v["part"])))
        for cp in v["customerParts"]:
            g.add((uri, _PFMEA + "hasCustomerPart", Literal(cp)))

    # 失效模式/原因/后果 + 因果链 + 变体覆盖
    fm_uri = {f["id"]: _PFMEAID + f["id"] for f in kb["failureModes"]}
    ca_uri = {c["id"]: _PFMEAID + c["id"] for c in kb["causes"]}
    ef_uri = {e["id"]: _PFMEAID + e["id"] for e in kb["effects"]}
    step_uri = {s["id"]: _PFMEAID + s["id"] for s in kb["steps"]}

    for f in kb["failureModes"]:
        uri = fm_uri[f["id"]]
        g.add((uri, RDF.type, _PFMEA + "FailureMode"))
        g.add((uri, _PFMEA + "hasName", Literal(f["name"], lang="zh")))
        g.add((uri, _PFMEA + "occursAt", step_uri[f"STP-{slug_step(f['step'])}"]))
        g.add((uri, _PFMEA + "hasSeverity", Literal(f["sev"], datatype=XSD.integer)))
        g.add((uri, _PFMEA + "hasOccurrence", Literal(f["occ"], datatype=XSD.integer)))
        g.add((uri, _PFMEA + "hasDetection", Literal(f["detect"], datatype=XSD.integer)))
        g.add((uri, _PFMEA + "hasRPN", Literal(f["rpn"], datatype=XSD.integer)))
        if f["specialClass"]:
            g.add((uri, _PFMEA + "specialClass", Literal(f["specialClass"])))
        if f["mappedDefect"]:
            g.add((uri, _PFMEA + "mappedToDefect", URIRef(SEATID + f["mappedDefect"])))
        for v in f["variants"]:
            g.add((uri, _PFMEA + "appliesTo", _PFMEAID + f"VAR-{v}"))

    for c in kb["causes"]:
        uri = ca_uri[c["id"]]
        g.add((uri, RDF.type, _PFMEA + "FailureCause"))
        g.add((uri, _PFMEA + "hasName", Literal(c["name"], lang="zh")))
        g.add((uri, _PFMEA + "causeLayer", Literal(c["layer"])))
        g.add((uri, _PFMEA + "causeLayerZh", Literal(c["layerZh"], lang="zh")))
        g.add((uri, _PFMEA + "causes", fm_uri[c["fm"]]))

    for e in kb["effects"]:
        uri = ef_uri[e["id"]]
        g.add((uri, RDF.type, _PFMEA + "FailureEffect"))
        g.add((uri, _PFMEA + "hasName", Literal(e["name"], lang="zh")))
        g.add((uri, _PFMEA + "resultsIn", fm_uri[e["fm"]]))  # fm → effect 由 resultsIn 表达

    # Control Plan 特性
    for st in kb["steps"]:
        st_uri = _PFMEAID + st["id"]
        for i, cp in enumerate(st["controlPlan"]):
            cid = f"CP-{slug_step(st['id'][4:])}-{i + 1:02d}"
            curi = _PFMEAID + cid
            g.add((curi, RDF.type, _PFMEA + "ControlCharacteristic"))
            g.add((st_uri, _PFMEA + "controlledBy", curi))
            for field, pred in (
                ("name", "hasCPName"), ("machine", "usesTooling"),
                ("char_product", "characteristicProduct"), ("char_process", "characteristicProcess"),
                ("class", "specialClass"), ("spec", "hasSpecification"),
                ("method", "hasMeasurementMethod"), ("sample_size", "sampleSize"),
                ("sample_freq", "sampleFrequency"), ("control", "controlMethod"),
                ("reaction", "hasReactionPlan"),
            ):
                v = cp.get(field)
                if v:
                    g.add((curi, _PFMEA + pred, Literal(v, lang="zh")))

    # 序列化 JSON-LD（平铺列表形式，与现有 seat_line_ontology.jsonld 一致）
    return json.loads(g.serialize(format="json-ld", indent=1))


def summary(kb) -> str:
    lines = []
    lines.append(f"步骤数: {len(kb['steps'])}")
    lines.append(f"变体数: {len(kb['variants'])}")
    lines.append(f"失效模式数: {len(kb['failureModes'])}")
    lines.append(f"失效原因数: {len(kb['causes'])}")
    lines.append(f"失效后果数: {len(kb['effects'])}")
    lines.append(f"因果规则数: {len(kb['rules'])}")
    from collections import Counter
    layers = Counter(c["layer"] for c in kb["causes"])
    lines.append("原因分层分布: " + ", ".join(f"{CAUSE_LAYER_LABEL[k]}={v}" for k, v in layers.most_common()))
    classes = Counter(r["class"] for r in kb["rules"] if r["class"])
    lines.append("特殊特性分布: " + ", ".join(f"{k}={v}" for k, v in classes.most_common()))
    top = sorted(kb["rules"], key=lambda r: r["rpn"], reverse=True)[:5]
    lines.append("RPN 最高 5 条规则:")
    for r in top:
        lines.append(f"  [{r['rpn']:>3}] {r['cause'][:36]} → {r['failureMode'][:36]} @ {r['step']}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="PFMEA Excel → 因果知识库 + JSON-LD 图谱")
    ap.add_argument("--xls", default=str(_DEFAULT_XLS))
    ap.add_argument("--out-dir", default=str(_DEFAULT_OUT))
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()

    kb = parse_workbook(Path(args.xls))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    (out / "pfmea_knowledge.json").write_text(
        json.dumps(kb, ensure_ascii=False, indent=1), encoding="utf-8")

    if RDFLIB_OK:
        (out / "pfmea_knowledge.jsonld").write_text(
            json.dumps(build_jsonld(kb), ensure_ascii=False, indent=1), encoding="utf-8")
        print("已输出: pfmea_knowledge.json / pfmea_knowledge.jsonld ->", out)
    else:
        print("已输出: pfmea_knowledge.json ->", out, "(rdflib 不可用，跳过 JSON-LD)")

    if args.summary:
        print("\n" + summary(kb))


if __name__ == "__main__":
    main()

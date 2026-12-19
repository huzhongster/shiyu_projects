#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
客户公司故障/设备数据分析统一入口 — 供 company-fault-analysis 技能调用

设计目标：
  原先安道拓（fault_tools）与海力（haili_tools）是两套近乎重复的实现，
  差异仅在于「客户公司 → 脚本集 / 默认数据 / 维度码」的映射。
  本模块用一个参数化入口 run_company_analysis(company, analysis_type) 统一二者，
  底层仍复用各公司已验证的分析实现，保证功能与产出完全一致。

维度码约定（保持向后兼容）：
  安道拓 adient : L0(全维度) L1-L6(专项)
  海力   haili  : H0(全维度) H1-H6(专项)

若未来接入新客户公司，只需在 COMPANY_REGISTRY 增加一条映射即可，
无需再新增独立工具或子Agent。
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent  # deepagent_plc/
DATA_DIR = PROJECT_ROOT / "data"  # /download 端点只从此目录读取文件

# ── MD→PDF 转换脚本 ──
MD2PDF_SCRIPT = PROJECT_ROOT / "skills" / "company-fault-analysis" / "scripts" / "md2pdf.py"

# ── 各维度 Markdown 输出路径（各公司 runner 内部的保存路径，仅供读取）──
ADIENT_DATA = PROJECT_ROOT / "skills" / "company-fault-analysis" / "adient" / "data"
HAILI_DATA = PROJECT_ROOT / "skills" / "company-fault-analysis" / "haili" / "data"

COMPANY_OUTPUT_FILES: dict[str, dict[str, Path]] = {
    "adient": {
        "L0": ADIENT_DATA / "故障分析报告.md",
        "L1": ADIENT_DATA / "工位深度分析.md",
        "L2": ADIENT_DATA / "报警关联分析.md",
        "L3": ADIENT_DATA / "时间模式分析.md",
        "L4": ADIENT_DATA / "可靠性分析.md",
        "L5": ADIENT_DATA / "报警分类分析.md",
        "L6": ADIENT_DATA / "PLC深度分析.md",
    },
    "haili": {
        "H0": HAILI_DATA / "海力故障分析报告.md",
        "H1": HAILI_DATA / "壳体压销分析报告.md",
        "H2": HAILI_DATA / "整机氦检分析报告.md",
        "H3": HAILI_DATA / "电机噪音分析报告.md",
        "H4": HAILI_DATA / "海力停机分级分析报告.md",
        "H5": HAILI_DATA / "海力质量缺陷分析报告.md",
        "H6": HAILI_DATA / "海力参数关联分析报告.md",
    },
}


# ── 客户公司注册表 ──────────────────────────────────────────
# 每个公司提供：
#   runner        : 实际执行分析并返回 Markdown 的函数
#   default_dim   : 未指定维度时使用的默认维度码
#   valid_dims    : 该公司支持的维度码集合
#   keyword       : 触发该公司分析的中文门控关键词
#   label         : 展示用名称
def _adient_runner(excel_path: str, analysis_type: str) -> str:
    from tools.fault_tools import run_fault_analysis as _run_fault
    return _run_fault(excel_path, analysis_type)


def _haili_runner(excel_path: str, analysis_type: str) -> str:
    from tools.haili_tools import run_haili_analysis as _run_haili
    return _run_haili(excel_path, analysis_type)


COMPANY_REGISTRY: dict[str, dict] = {
    "adient": {
        "runner": _adient_runner,
        "default_dim": "L0",
        "valid_dims": {"L0", "L1", "L2", "L3", "L4", "L5", "L6"},
        "keyword": "安道拓",
        "label": "安道拓（Adient）",
    },
    "haili": {
        "runner": _haili_runner,
        "default_dim": "H0",
        "valid_dims": {"H0", "H1", "H2", "H3", "H4", "H5", "H6"},
        "keyword": "海力",
        "label": "海力（Haili）",
    },
}

# 中文关键词 → 公司标识，便于按用户输入直接解析
KEYWORD_TO_COMPANY = {cfg["keyword"]: name for name, cfg in COMPANY_REGISTRY.items()}


def resolve_company(text: str) -> str | None:
    """根据文本中的门控关键词解析客户公司标识，未命中返回 None。"""
    if not text:
        return None
    for keyword, company in KEYWORD_TO_COMPANY.items():
        if keyword in text:
            return company
    return None


def run_company_analysis(
    company: str,
    analysis_type: str = "",
    excel_path: str = "",
) -> str:
    """运行指定客户公司的故障/设备数据分析，返回 Markdown 报告全文。

    这是所有客户公司专项分析的统一入口，替代原先的
    run_fault_analysis（安道拓）与 run_haili_analysis（海力）。

    Args:
        company: 客户公司标识，'adient'（安道拓）或 'haili'（海力）；
                 也接受中文关键词 '安道拓' / '海力'。
        analysis_type: 分析维度代号。安道拓 L0-L6，海力 H0-H6；
                       留空则使用该公司的默认全维度分析。
        excel_path: Excel 数据文件路径，留空则使用该公司默认数据。

    Returns:
        Markdown 格式的完整分析报告文本。
    """
    company_key = (company or "").strip().lower()
    # 兼容中文关键词传入
    if company_key not in COMPANY_REGISTRY:
        resolved = resolve_company(company or "")
        if resolved:
            company_key = resolved

    if company_key not in COMPANY_REGISTRY:
        supported = "、".join(
            f"{cfg['label']}={name}" for name, cfg in COMPANY_REGISTRY.items()
        )
        return (
            f"# ❌ 客户公司数据分析失败\n\n"
            f"**错误**：未知的客户公司标识 `{company}`。\n\n"
            f"当前支持：{supported}。"
        )

    cfg = COMPANY_REGISTRY[company_key]
    dim = (analysis_type or "").strip().upper()
    if dim not in cfg["valid_dims"]:
        dim = cfg["default_dim"]

    logger.info(
        "[company_analysis] company=%s(%s) dim=%s excel=%s",
        company_key, cfg["label"], dim, excel_path or "(默认)",
    )
    report = cfg["runner"](excel_path, dim)

    # ── 如果 runner 返回的是错误信息（以 # ❌ 开头），直接返回 ──
    if isinstance(report, str) and report.lstrip().startswith("# ❌"):
        return report

    # ── 将报告保存到 data/ 目录（/download 端点只从 data/ 读取文件）──
    # runner 已将 Markdown 保存到技能子目录（如 skills/.../adient/data/），
    # 但服务端 /download 端点只扫描 PROJECT_ROOT/data/，所以需要把报告
    # 复制/保存到 data/ 下，再转 PDF。
    from datetime import datetime as _dt
    date_tag = _dt.now().strftime("%Y%m%d")
    public_md = DATA_DIR / f"company_{company_key}_{dim}_{date_tag}.md"

    # 读取 runner 生成的 Markdown 内容，写入 data/
    runner_md_path = COMPANY_OUTPUT_FILES.get(company_key, {}).get(dim)
    if runner_md_path and runner_md_path.exists():
        md_content = runner_md_path.read_text(encoding="utf-8", errors="replace")
    else:
        # runner 可能没写文件直接返回了内容（兜底）
        md_content = report
    public_md.parent.mkdir(parents=True, exist_ok=True)
    public_md.write_text(md_content, encoding="utf-8")
    logger.info("[company_analysis] 报告已保存到 data/: %s", public_md)

    # ── MD→PDF 转换（输出到 data/ 同目录）──
    public_pdf = public_md.with_suffix(".pdf")
    try:
        conv = subprocess.run(
            [sys.executable, str(MD2PDF_SCRIPT), str(public_md), str(public_pdf)],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(PROJECT_ROOT),
        )
        if conv.returncode != 0:
            logger.warning("[company_analysis] MD→PDF 转换失败: %s", conv.stderr.strip())
        else:
            logger.info("[company_analysis] MD→PDF 转换成功: %s", public_pdf)
    except subprocess.TimeoutExpired:
        logger.warning("[company_analysis] MD→PDF 转换超时")
    except Exception as e:
        logger.exception("[company_analysis] MD→PDF 转换异常: %s", e)

    # ── 构造虚拟路径（相对于 PROJECT_ROOT，/download 端点只认 data/ 下的文件名）──
    try:
        virt_md = "/" + public_md.resolve().relative_to(PROJECT_ROOT).as_posix()
    except Exception:
        virt_md = str(public_md)

    virt_pdf = None
    if public_pdf.exists():
        try:
            virt_pdf = "/" + public_pdf.resolve().relative_to(PROJECT_ROOT).as_posix()
        except Exception:
            virt_pdf = str(public_pdf)

    # ── 在报告末尾追加下载链接（供 LLM 直接引用）──
    md_content += f"""

---

## 📥 报告下载

- 📄 **Markdown 报告**：`{virt_md}`
- 📕 **PDF 报告**：`{virt_pdf}`

> 提示：PDF 下载链接会自动显示在前端页面底部；你也可以直接使用上述路径。"""

    # ── 嵌入 JSON 元数据（HTML 注释格式，对 LLM 不可见）──
    # 服务端 _parse_tool_output 扫描 { } 块提取 md/pdf 键构造 /download 链接。
    metadata_json = json.dumps({
        "result": True,
        "company": company_key,
        "dimension": dim,
        "label": cfg["label"],
        "md": virt_md,
        "pdf": virt_pdf,
    }, ensure_ascii=False)

    return md_content + "\n\n<!-- REPORT_META\n" + metadata_json + "\n-->"

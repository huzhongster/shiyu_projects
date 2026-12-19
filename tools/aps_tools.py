#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
APS 智能排产统一工具入口 (L4 编排层) — 供 5 个 APS 技能调用
=============================================================
镜像 tools/company_analysis.py 的注册表分派模式：用一个参数化入口
run_aps_stage(stage, customer, ...) 统一驱动 5 个技能的 CLI，
通过 subprocess 执行对应 scripts/cli_*.py，读回产物摘要返回。

5 个阶段 (闭环)：
  forecast      需求预测      demand-forecast/scripts/cli_forecast.py
  capacity_load 产能仿真      capacity-simulation/scripts/cli_capacity.py
  plan          计划优化      plan-optimization/scripts/cli_optimize.py
  risk          风险校验      plan-risk-check/scripts/cli_risk.py
  reschedule    动态重排      dynamic-reschedule/scripts/cli_reschedule.py

新增阶段/技能只需在 STAGE_REGISTRY 加一行；跨客户复用由 APS_REGISTRY 承担。
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent  # deepagent_plc/
SKILLS_DIR = PROJECT_ROOT / "skills"
DATA_DIR = PROJECT_ROOT / "data"

# ── MD→PDF 转换脚本（共享增强版）──
MD2PDF_SCRIPT = SKILLS_DIR / "capacity-analysis" / "scripts" / "md2pdf.py"

# 阶段 → CLI 脚本 + 是否需要时间范围参数
STAGE_REGISTRY: dict[str, dict] = {
    "forecast": {
        "cli": SKILLS_DIR / "demand-forecast" / "scripts" / "cli_forecast.py",
        "needs_range": True,
        "label": "中长期需求预测",
    },
    "capacity_load": {
        "cli": SKILLS_DIR / "capacity-simulation" / "scripts" / "cli_capacity.py",
        "needs_range": False,
        "label": "产能负荷仿真",
    },
    "plan": {
        "cli": SKILLS_DIR / "plan-optimization" / "scripts" / "cli_optimize.py",
        "needs_range": True,
        "label": "多约束计划优化",
    },
    "risk": {
        "cli": SKILLS_DIR / "plan-risk-check" / "scripts" / "cli_risk.py",
        "needs_range": True,
        "label": "计划冲突风险检测",
    },
    "reschedule": {
        "cli": SKILLS_DIR / "dynamic-reschedule" / "scripts" / "cli_reschedule.py",
        "needs_range": True,
        "label": "动态滚动重排",
    },
    "downtime_risk": {
        "cli": SKILLS_DIR / "downtime-monitor" / "scripts" / "cli_monitor.py",
        "needs_range": False,
        "label": "停线风险监控",
    },
}


def _artifact_physical(stage: str, customer: str, date: str = "") -> Path:
    """按契约约定构造产物物理路径。"""
    from core.skill_bridge import aps_contract as contract  # noqa: E402

    return Path(contract.physical_path(stage, customer, date or None))


def run_aps_stage(
    stage: str,
    customer: str,
    start: str = "",
    end: str = "",
    date: str = "",
) -> str:
    """运行指定 APS 排产阶段，生成 Markdown 报告并转换为 PDF。

    这是 5 个 APS 技能的统一入口。会用 subprocess 执行对应 CLI 脚本，
    脚本自动完成「取数(L1) → 引擎(L2) → 写产物(L4契约)」。
    成功后自动生成 Markdown 报告 → 转 PDF → 返回 JSON（含下载链接）。

    Args:
        stage: 阶段码 forecast/capacity_load/plan/risk/reschedule。
        customer: 客户标识或中文关键词 (见 APS_REGISTRY)。
        start: 时间范围起始 YYYY-MM-DD (forecast/plan/risk/reschedule 需要)。
        end: 时间范围结束 YYYY-MM-DD。
        date: 产物业务日期 YYYYMMDD，留空为今天。

    Returns:
        成功时：JSON 字符串 {"result":true, "md":"...", "pdf":"..."}
        失败时：Markdown 格式的错误信息
    """
    stage_key = (stage or "").strip().lower()
    if stage_key not in STAGE_REGISTRY:
        supported = "、".join(f"{k}={v['label']}" for k, v in STAGE_REGISTRY.items())
        return (
            f"# ❌ APS 排产失败\n\n**错误**：未知阶段 `{stage}`。\n\n当前支持：{supported}。"
        )

    cfg = STAGE_REGISTRY[stage_key]
    cli = cfg["cli"]
    if not cli.exists():
        return f"# ❌ APS 排产失败\n\n**错误**：找不到 CLI 脚本 `{cli}`。"

    cmd = [sys.executable, str(cli), "--customer", customer]
    if cfg["needs_range"]:
        if not start or not end:
            return (
                f"# ❌ APS {cfg['label']}失败\n\n"
                f"**错误**：该阶段需要 start / end 时间范围参数。"
            )
        cmd += ["--start", start, "--end", end]
    if date:
        cmd += ["--date", date]

    logger.info("[aps] stage=%s customer=%s cmd=%s", stage_key, customer, cmd)
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=str(PROJECT_ROOT),
            timeout=600,
        )
    except subprocess.TimeoutExpired:
        return f"# ❌ APS {cfg['label']}超时\n\n脚本执行超过 600 秒。"

    stdout = result.stdout or ""
    stderr = result.stderr or ""
    if result.returncode != 0:
        return (
            f"# ❌ APS {cfg['label']}失败 (exit={result.returncode})\n\n"
            f"```\n{stdout}\n{stderr}\n```"
        )

    # ── 生成 Markdown 报告 ──
    md_body = _build_report_markdown(stage_key, customer, date, cfg["label"], stdout)
    from datetime import datetime as _dt
    from tools.aps_registry import normalize_customer as _norm_cust
    date_slug = date or _dt.now().strftime("%Y%m%d")
    # 用规范化 ASCII 客户标识构造文件名，避免中文字符导致 URL 编码问题
    safe_customer = _norm_cust(customer) or customer.replace(" ", "_")
    md_path = DATA_DIR / f"aps_{stage_key}_{safe_customer}_{date_slug}.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(md_body, encoding="utf-8")
    logger.info("[aps] Markdown 报告已保存: %s", md_path)

    # ── MD→PDF 转换 ──
    pdf_path = md_path.with_suffix(".pdf")
    try:
        conv = subprocess.run(
            [sys.executable, str(MD2PDF_SCRIPT), str(md_path), str(pdf_path)],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(PROJECT_ROOT),
        )
        if conv.returncode != 0:
            logger.warning("[aps] MD→PDF 转换失败: %s", conv.stderr.strip())
        else:
            logger.info("[aps] MD→PDF 转换成功: %s", pdf_path)
    except subprocess.TimeoutExpired:
        logger.warning("[aps] MD→PDF 转换超时")
    except Exception as e:
        logger.exception("[aps] MD→PDF 转换异常: %s", e)

    # ── 构造虚拟路径（供服务端 on_tool_end 构造下载链接）──
    try:
        virt_md = "/" + md_path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except Exception:
        virt_md = str(md_path)

    virt_pdf = None
    if pdf_path.exists():
        try:
            virt_pdf = "/" + pdf_path.resolve().relative_to(PROJECT_ROOT).as_posix()
        except Exception:
            virt_pdf = str(pdf_path)

    # ── 在 Markdown 末尾添加下载链接（供 LLM 直接引用）──
    md_body += f"""

---

## 📥 报告下载

- 📄 **Markdown 报告**：`{virt_md}`
- 📕 **PDF 报告**：`{virt_pdf}`

> 提示：PDF 下载链接会自动显示在前端页面底部；你也可以直接使用上述路径。"""

    # ── 嵌入 JSON 元数据（HTML 注释格式，对 LLM 不可见）──
    # 服务端 _parse_tool_output 扫描 { } 块提取 md/pdf 键构造 /download 链接。
    # 用 HTML 注释包裹，避免混淆 LLM 的输出呈现。
    metadata_json = json.dumps({
        "result": True,
        "stage": stage_key,
        "customer": customer,
        "md": virt_md,
        "pdf": virt_pdf,
    }, ensure_ascii=False)

    return md_body + "\n\n<!-- REPORT_META\n" + metadata_json + "\n-->"


def _build_report_markdown(
    stage: str, customer: str, date: str, label: str, stdout: str
) -> str:
    """从产物 JSON 构建完整的 Markdown 分析报告。"""
    from tools.aps_registry import normalize_customer  # noqa: E402

    cust = normalize_customer(customer) or customer
    lines = [
        f"# APS {label} — 分析报告",
        "",
        f"**客户**：{cust}  |  **阶段**：{label}（{stage}）",
        f"**业务日期**：{date or '(今日)'}",
        "",
        "---",
        "",
        "## 执行日志",
        "",
        "```",
        stdout.strip(),
        "```",
        "",
    ]

    # 尝试读取产物 JSON
    try:
        from core.skill_bridge import aps_contract as contract  # noqa: E402

        doc = contract.read_artifact(contract.virtual_path(stage, cust, date or None))
        meta = doc.get("meta", {})
        payload = doc.get("payload", {})

        vpath = contract.virtual_path(stage, cust, date or None)
        lines.append(f"**产物路径**：`{vpath}`")
        lines.append(f"**生成时间**：{meta.get('generated_at', 'N/A')}")
        if meta.get("upstream_ref"):
            lines.append(f"**上游依赖**：{meta['upstream_ref']}")
        lines.append("")

        # ── 关键指标摘要 ──
        summary = payload.get("summary", {})
        if summary:
            lines.append("## 关键指标")
            lines.append("")
            lines.append("| 指标 | 值 |")
            lines.append("|------|-----|")
            for k, v in summary.items():
                if isinstance(v, dict):
                    v_str = ", ".join(f"{kk}={vv}" for kk, vv in v.items())
                elif isinstance(v, list):
                    v_str = f"[{len(v)} 项]"
                else:
                    v_str = str(v)
                lines.append(f"| {k} | {v_str} |")
            lines.append("")

        # ── 损失/偏差指标 (reschedule 特有) ──
        deviations = payload.get("deviations", {})
        if deviations:
            lines.append("## 扰动统计")
            lines.append("")
            for k, v in deviations.items():
                lines.append(f"- **{k}**：{v}")
            lines.append("")

        loss = payload.get("loss", {})
        if loss:
            lines.append("## 损失评估")
            lines.append("")
            lines.append("| 指标 | 值 |")
            lines.append("|------|-----|")
            for k, v in loss.items():
                if isinstance(v, dict):
                    v_str = ", ".join(f"{kk}={vv}" for kk, vv in v.items())
                elif isinstance(v, (int, float)):
                    v_str = f"{v:,.2f}" if isinstance(v, float) else str(v)
                else:
                    v_str = str(v)
                lines.append(f"| {k} | {v_str} |")
            lines.append("")

        # ── 计划条目概览 (plan/reschedule 特有) ──
        new_plan = payload.get("new_plan", [])
        if new_plan and isinstance(new_plan, list) and len(new_plan) <= 50:
            lines.append(f"## 重排计划概览（共 {len(new_plan)} 条）")
            lines.append("")
            # 取前 5 条作为样例
            sample_keys = list(new_plan[0].keys())[:6] if new_plan and isinstance(new_plan[0], dict) else []
            if sample_keys:
                lines.append("| " + " | ".join(sample_keys) + " |")
                lines.append("|" + "|".join(["------"] * len(sample_keys)) + "|")
                for item in new_plan[:10]:
                    row = " | ".join(str(item.get(k, "")) for k in sample_keys)
                    lines.append(f"| {row} |")
                if len(new_plan) > 10:
                    lines.append(f"| ... | ... (共 {len(new_plan)} 条) |")
            lines.append("")

    except Exception as e:
        logger.warning("[aps] 产物读取失败: %s", e)
        lines.append(f"> ⚠️ 产物详情读取失败：{e}")

    return "\n".join(lines)

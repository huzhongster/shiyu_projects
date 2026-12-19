from pathlib import Path

from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("capacity_analysis_prompt.md")

CAPACITY_ANALYSIS_SUBAGENT: SubAgent = {
    "name": "capacity-analysis",
    "description": (
        "OEE产能效益分析专家。【仅限产能/效率/OEE相关意图调用】"
        "专门处理产能效益相关分析：当且仅当用户意图被识别为 capacity_analysis（包括 OEE 概览、"
        "设备效率对比、趋势分析、六大损失、产能产出、质量缺陷、班次对比、停机原因、改善建议、"
        "目标达成等 E1-E10 子任务）时才使用此子Agent。"
        "基于 testdb 数据库中的 OEE 五张核心表（oee_machine_config / oee_production_records / "
        "oee_downtime_events / oee_quality_inspections / oee_daily_summary）进行产能效益分析。"
        "支持简单 SQL 直接查询指标和复杂数据拉取+Python 脚本生成图表的混合分析模式。"
        "最终输出 Markdown 分析报告并自动转换为 PDF 返回给客户端。"
        "支持指定时间范围和设备筛选。"
        "注意：非产能效益类查询（如节拍分析、视觉质量、扫码追溯、设备健康等）不应路由到此子Agent。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

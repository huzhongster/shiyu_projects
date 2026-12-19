from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("compare_analysis_prompt.md")

COMPARE_ANALYSIS_SUBAGENT: SubAgent = {
    "name": "compare-analysis",
    "description": (
        "同比环比对比数据分析专家。【仅限深度对比类意图调用】"
        "当用户要求 同比、环比、跨时段对比、多设备/多工站横向PK、"
        "'哪个更好/差异分析/排名分层/波动一致性' 等深度对比分析时使用此子Agent。"
        "对两个周期或多组实体做对齐取数与量化对比（差异百分比/趋势相关性/"
        "波动CV），基于 testdb 的 oee_daily_summary / production_cycles 等表，"
        "输出对比结论报告（Markdown → PDF）。"
        "注意：简单两值相减不用此Agent（走常规查询）；只要图表不要结论→常规可视化；"
        "OEE六大损失专项→capacity-analysis。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

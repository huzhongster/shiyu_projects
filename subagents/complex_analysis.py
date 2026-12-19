from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("complex_analysis_prompt.md")

COMPLEX_ANALYSIS_SUBAGENT: SubAgent = {
    "name": "complex-analysis",
    "description": (
        "复杂数据分析专家。【仅限需要算法/建模/复杂逻辑的分析意图调用】"
        "当用户需求超出简单SQL能力时使用此子Agent：复杂统计（标准差/分位数/"
        "Z-Score/3σ）、异常检测算法（孤立森林/IQR/滑动窗口）、相关性与回归、"
        "高级时序处理（变点/插值/去噪）、预测建模（ARIMA等）、自定义加权评分。"
        "走 SQL拉数(execute_sqls)→Python科学计算→图表→报告(Markdown→PDF) 路径，"
        "基于 testdb 的 production_cycles / system_events / oee_* 表及 InfluxDB 时序。"
        "注意：简单检索聚合→text2sql常规流程；OEE专项→capacity-analysis；"
        "故障根因→root-cause-analysis；健康巡检→health-inspection。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("device_report_prompt.md")

DEVICE_REPORT_SUBAGENT: SubAgent = {
    "name": "device-report",
    "description": (
        "设备整体分析报告专家。【仅限整体运行报告/综合报告类意图调用】"
        "当用户要求'生成运行报告/整体报告/运行概况/近期运行分析/综合表现'"
        "等对设备或产线的全景式综合叙述时使用此子Agent。"
        "汇总 生产产出、效率OEE、节拍表现、质量良率、系统事件 五大板块，"
        "基于 testdb 的 oee_daily_summary / production_cycles / system_events 等表，"
        "输出连贯的自然语言综合报告（Markdown → PDF）。"
        "注意：体检式健康判定→health-inspection；OEE专项深挖（六大损失/停机帕累托）"
        "→capacity-analysis；对比分析→compare-analysis。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

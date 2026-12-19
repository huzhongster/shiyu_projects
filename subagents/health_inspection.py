from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("health_inspection_prompt.md")

HEALTH_INSPECTION_SUBAGENT: SubAgent = {
    "name": "health-inspection",
    "description": (
        "设备健康探测检测专家。【仅限健康巡检/体检/运行状态诊断类意图调用】"
        "当用户要求对设备/工站/产线做健康巡检、体检、状态评估、"
        "'运行状态怎么样/有没有异常'式的综合诊断时使用此子Agent。"
        "基于 testdb 的 system_events / production_cycles / oee_daily_summary "
        "做 5 维健康扫描（系统事件/节拍稳定性/视觉良率/偏移漂移/OEE水平），"
        "逐维判定 正常/关注/异常 并输出健康巡检报告（Markdown → PDF）。"
        "注意：要单一健康评分/剩余寿命→complex-analysis；要故障根因→root-cause-analysis；"
        "要全面运行叙述报告→device-report；OEE专项→capacity-analysis。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

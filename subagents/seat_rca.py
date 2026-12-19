from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("seat_rca_prompt.md")

SEAT_RCA_SUBAGENT: SubAgent = {
    "name": "seat-rca",
    "description": (
        "座椅产线根因分析(RCA)专家。当用户报告产线异常、需要排查根本原因时使用此子Agent。"
        "自动收集目标工位及所有上游设备的InfluxDB时序数据，执行多维度分析："
        "Z-score异常检测、变异系数(CV)波动排序、异常传播路径追溯、趋势分析。"
        "输出结构化Markdown/PDF根因分析报告，包含具体可操作的建议措施。"
        "支持设备ID自动映射(EQ→FS)，默认24小时分析窗口。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

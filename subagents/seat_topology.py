from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("seat_topology_prompt.md")

SEAT_TOPOLOGY_SUBAGENT: SubAgent = {
    "name": "seat-topology-nav",
    "description": (
        "座椅产线拓扑导航专家。当用户询问产线结构、工艺流程、设备上下游关系、"
        "缺陷品流向、返修路径、物料供给链等拓扑相关问题时使用此子Agent。"
        "基于知识图谱的11工位U型焊装线全拓扑数据，支持ASCII流程图可视化。"
        "涵盖：FS01-FS11工艺流、A01-A03辅助区、EQ01-EQ05设备、M01-M06物料、P01-P04产品。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

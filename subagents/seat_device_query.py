from deepagents.middleware.subagents import SubAgent
from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("seat_device_query_prompt.md")

SEAT_DEVICE_QUERY_SUBAGENT: SubAgent = {
    "name": "seat-device-query",
    "description": (
        "座椅产线设备数据查询专家。当用户需要查询座椅焊装产线某台工位/设备的运行数据时使用此子Agent。"
        "支持：最新状态查询、时序范围查询(默认24h)、窗口聚合、综合摘要、物料库存查询。"
        "数据来源：InfluxDB(seat_line_data bucket) + MySQL(seat_device_master表)。"
        "已知设备ID范围：FS01-FS11(工位), A01-A03(辅助区), EQ01-EQ05(设备)。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

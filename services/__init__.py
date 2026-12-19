# -*- coding: utf-8 -*-
"""services —— 业务逻辑层（``routes → services → dao/skills._shared``）。

本层的三条约定：

1. **只返回可直接 JSON 化的 dict / list**，不返回 ORM 对象、不返回 ``datetime``
   （统一用 ``routes.api_v1.envelope.fmt_time`` 转成 ``YYYY-MM-DD HH:mm:ss``）。
2. **不构造包络**。``{code,data,message,meta}`` 由路由层用 ``ok()`` / ``ok_page()``
   拼装，service 只给 ``data`` 段。
3. **不碰 ``mes_*`` 写操作**。MES 库对服务端是只读的（``jac_db._assert_readonly``
   会拦）；可写的只有 ``jac_paint_agent`` 库的 15 张表，走 ``dao.base``。

模块划分：

| 模块 | 职责 |
|---|---|
| ``points``       | 56 个涂装工艺参数点的主数据（规格限 / 工位 / 设备 / 关键度） |
| ``quality``      | 单点与全点位的 Cpk / Cp（overview 与 spc 共用同一份缓存） |
| ``series``       | 单参数点时序（MySQL ``mes_paint_param_result``） |
| ``overview``     | 首页 KPI 包 |
| ``spc``          | SPC 数据包 / 时序 / 单点 Cpk |
| ``alarm``        | 报警中心（5 个故事报警 + 30 个批量报警） |
| ``trace``        | 追溯包 / 单车 / 批次 |
| ``supplier``     | 供应商质量画像（3 期快照 + 高风险推送） |
| ``equipment``    | 设备健康度 / 温度趋势 / 健康趋势 |
| ``knowledge``    | 知识图谱包 + FMEA 库 |
| ``rectify``      | 整改工单 |
| ``iqc``          | 来料检验 |
| ``datahub``      | 数据中台的接入 / 治理 / 能力三张表 |
| ``qa``           | 知识问答（Agent 优先 + 确定性降级） |

⚠ 本包**不导出**任何名字，按需 ``from services import points`` 显式导入，
避免 ``import services`` 时把所有重依赖（MySQL / TDengine / Neo4j）都拉起来。
"""
from __future__ import annotations

__all__: list[str] = []

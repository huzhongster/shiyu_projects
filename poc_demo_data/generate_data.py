# -*- coding: utf-8 -*-
"""
江淮汽车 涂装车间工艺质量 POC 演示数据生成器
============================================
依据《江淮涂装车间设备与工序技术标准及指标规范手册》（JH-PNT-STD-002）生成：
  - 范围：18 个工艺区域 / 38 个风系统 / 100 台旋转设备（复用 TDengine 设备注册表）
          + 9 大工序 56 个工艺参数点（前处理/电泳/电泳烘干/中涂/面漆/套色/返修/质检/输调漆/输送）
  - 时间窗：2026-08-13 ~ 2026-11-12（近 3 个月，周日停产，两班倒）
  - 埋入 5 条涂装异常故事线（对齐手册第 9/10 章判据），用于根因分析 POC 演示：
      S1 11-03 色漆批次 LOT-MQ-2610-B 施工黏度/固体分超上限 → 面漆膜厚/色差超限（参数层/T2 供应商）
      S2 11-05 面漆排风机 EAU103 叶轮积漆 → 断面风速下降 → 桔皮（硬件层/本厂设备）
      S3 11-07 中涂烘房 EW101 轴承磨损 → PMT 波动 → 附着力/固化不良（硬件层/本厂设备）
      S4 11-09 新员工 OP-1026 闪干/换色清线不当 → 光泽/色差异常（运维层/本厂班组）
      S5 全窗口 面漆排风机 EAU102 轴承温度 62→78 ℃ 缓升 → 预测性维护预警（设备退化）
  - 产出：
      output/csv/*.csv        MySQL 灌入用（配合自动生成的 sql/02_mysql_load.sql）
      output/neo4j/*.csv      知识图谱节点/关系（load_neo4j.py 灌入）
      output/tdengine/*.sql   TDengine 建子表 + 宽表 INSERT（taos CLI 直接 source）
      sql/02_mysql_load.sql   LOAD DATA LOCAL INFILE 脚本（路径自动填好）

时序数据**只造一份**（TDengine 宽表口径）：`CFG['td_interval_sec']` = 60 s，
宽表每设备一行，测点是**列**不是 tag —— 见 docs/tdengine_design.md §5。
采样间隔只能取 `TS_CADENCE` 白名单里的档位：`INTERVAL()` 按自然时间边界切窗口，
非整档间隔会让每天的窗口起点漂移、降采样结果与明细对不上。

纯标准库，零依赖。直接运行：python generate_data.py
"""

import csv
import math
import os
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

# 复用项目内的供应商质量评分引擎，保证「生成的画像分」与「服务端实时算分」同一套口径
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / '_shared'))
import jac_supplier_score as score_engine  # noqa: E402
import jac_health_score as health_score  # noqa: E402

# ----------------------------------------------------------------------------
# 全局配置（可按 POC 演示需要调整）
# ----------------------------------------------------------------------------
CFG = dict(
    seed=20261112,                # 固定随机种子，保证可复现
    start=date(2026, 8, 13),      # 数据窗口起始日（近 3 个月）
    days=92,                      # 窗口天数（2026-08-13 ~ 2026-11-12）
    vehicles_per_day=52,          # 每日产量（A/B 两班各 26 台）
    curve_sample_rate=0.20,       # 正常曲线抽样留存比例（异常曲线全留）
    bg_nok_prob=0.004,            # 背景随机 NOK 概率

    # ── TDengine 时序口径（本项目唯一的时序产物）──
    td_interval_sec=60,           # 明细库主口径 1 min（design.md §2.2）
    td_days=7,                    # 生成天数（可由配置调整）；100 子表 × 1440 × td_days 行
                                  # 起点自动取 start -(td_days - 1) 天
                                  # 宽表下一台设备一天只有 1440 行，加大天数前先估磁盘
    td_rows_per_stmt=500,         # 单条 INSERT 行数（§8.2 建议 500~2000）
    td_tables_per_file=25,        # 每个 .sql 文件放多少张子表的 INSERT
)

#: 生成器只支持这 5 档采样间隔。**不是容量限制，是对齐限制**：
#: TDengine 的 ``INTERVAL()`` 按自然时间边界切窗口，非整档间隔（如 7 min）会让
#: 每天的窗口起点漂移，降采样结果与明细对不上。参考 design.md §2.3。
TS_CADENCE = {1: '1s', 10: '10s', 60: '1m', 300: '5m', 900: '15m'}

BASE = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(BASE, 'output', 'csv')
GRAPH_DIR = os.path.join(BASE, 'output', 'neo4j')
TD_DIR = os.path.join(BASE, 'output', 'tdengine')
SQL_DIR = os.path.join(BASE, 'sql')
#: TDengine 设备注册表（由 tools/gen_tdengine_dictionary.py 离线生成，**单一真源**）
TD_REGISTRY = os.path.join(os.path.dirname(BASE), 'dict', 'equipment_dictionary.json')
for d in (CSV_DIR, GRAPH_DIR, TD_DIR, SQL_DIR):
    os.makedirs(d, exist_ok=True)

rng = random.Random(CFG['seed'])

# ----------------------------------------------------------------------------
# 静态主数据：产线 / 工序 / 工位 / 56 个工艺参数点 / 涂料物料 / 供应商
# ----------------------------------------------------------------------------
LINES = ['涂装-前处理电泳线', '涂装-中涂线', '涂装-面漆线']

#: 10 个工艺段（代码, 名称, 顺序）。点号前缀与 process_code 一致。
PROCESSES = {
    'PT': ('前处理', 1, 'PT-LINE-01'),
    'ED': ('电泳', 2, 'ED-TANK-01'),
    'OV': ('电泳烘干', 3, 'OV-ED-01'),
    'ZT': ('中涂', 4, 'ZT-BOOTH-01'),
    'MQ': ('面漆', 5, 'MQ-BOOTH-01'),
    'TS': ('套色', 6, 'TS-BOOTH-01'),
    'RW': ('返修', 7, 'RW-BOOTH-01'),
    'QC': ('质检', 8, 'QC-STATION-01'),
    'SJ': ('输调漆', 9, 'SJ-ROOM-01'),
    'SS': ('输送', 10, 'SS-CONVEYOR-01'),
}

#: 工艺工位（station_code, 名称, process_code, area_code, area_name, system_code）
STATIONS = [
    ('PT-LINE-01', '前处理线体', 'PT', 'ED01', '前处理电泳', 'ED01-RCP02-VSE01'),
    ('ED-TANK-01', '电泳槽', 'ED', 'ED01', '前处理电泳', 'ED01-RCP02-VSE01'),
    ('OV-ED-01', '电泳烘房', 'OV', 'ED01', '前处理电泳', 'ED01-RCP02-VSE02'),
    ('ZT-BOOTH-01', '中涂喷房', 'ZT', 'SPZT01', '中涂喷房送风', 'SPZT01-RCP01-VSE01'),
    ('ZT-OVEN-01', '中涂烘房', 'ZT', 'HFZ01', '中涂烘房', 'HFZ01-RCP02-VSE02'),
    ('MQ-BOOTH-01', '面漆喷房', 'MQ', 'SPMT01', '面漆喷房送风', 'SPMT01-RCP01-VSE01'),
    ('MQ-OVEN-01', '面漆烘房', 'MQ', 'HFM01', '面漆烘房', 'HFM01-MCP-VSE01'),
    ('TS-BOOTH-01', '套色喷房', 'TS', 'SPTS01', '套色喷房送风', 'SPTS01-MCP-VSE01'),
    ('TS-OVEN-01', '套色烘房', 'TS', 'HFT01', '套色烘房', 'HFT01-RCP02-VSE02'),
    ('RW-BOOTH-01', '返修喷房', 'RW', 'SPMT01', '面漆喷房送风', 'SPMT01-RCP01-VSE01'),
    ('QC-STATION-01', '质检工位', 'QC', 'SPMT02', '面漆喷房排风', 'SPMT02-RCP01-VSE01'),
    ('SJ-ROOM-01', '调漆间', 'SJ', 'SPTQ01', '调漆间送风', 'SPTQ01-MCP-VSE01'),
    ('SS-CONVEYOR-01', '输送线', 'SS', 'SPGM01', '1#工位送风', 'SPGM01-MCP-VSE01'),
]

#: 每个参数点关联的责任设备（用于 MySQL equipment_id 与图谱 MEASURED_BY）。
#: 设备 uid 采用「区域/系统/设备」，解决设备码跨区域复用问题（手册 2.6）。
EQ_PT = 'ED01/ED01-RCP02-VSE01/PE201PP101'
EQ_OV = 'HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1'
EQ_ZT = 'SPZT01/SPZT01-RCP01-VSE01/ASU601FAN001_MA1'
EQ_ZT_OV = 'HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1'
EQ_MQ = 'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1'
EQ_MQ_OV = 'HFM01/HFM01-MCP-VSE01/HFM01-RCP02-VSE01/EW101FAN001_MA1'
EQ_TS = 'SPTS01/SPTS01-MCP-VSE01/ASU603FAN061_MA1'
EQ_TS_OV = 'HFT01/HFT01-RCP02-VSE02/EW101FAN001_MA1'
EQ_RW = 'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1'
EQ_QC = 'QC-STATION-01'
EQ_SJ = 'ED01/ED01-RCP02-VSE01/PE201PP102'
EQ_SS = 'SS-CONVEYOR-01'

#: 56 个工艺参数点模板：
#: (point_id, process_code, process_name, station_code, param_name, unit,
#:  target, lsl, usl, criticality, nature, standard_ref, equipment_id)
PARAM_TEMPLATE = [
    # ── 前处理 8 ──
    ('PT-01', 'PT', '前处理', 'PT-LINE-01', '预脱脂温度', '℃', 55, 50, 60, 'A', '设计', '手册9.1', EQ_PT),
    ('PT-02', 'PT', '前处理', 'PT-LINE-01', '预脱脂游离碱', 'pt', 10, 8, 12, 'B', '实测', '手册9.1', EQ_PT),
    ('PT-03', 'PT', '前处理', 'PT-LINE-01', '主脱脂温度', '℃', 55, 50, 60, 'A', '设计', '手册9.1', EQ_PT),
    ('PT-04', 'PT', '前处理', 'PT-LINE-01', '主脱脂含油量', 'g/L', 2, 0, 5, 'B', '实测', '手册9.1', EQ_PT),
    ('PT-05', 'PT', '前处理', 'PT-LINE-01', '表调pH', '-', 9.0, 8.5, 9.5, 'B', '实测', '手册9.1', EQ_PT),
    ('PT-06', 'PT', '前处理', 'PT-LINE-01', '磷化温度', '℃', 40, 35, 45, 'A', '设计', '手册9.1', EQ_PT),
    ('PT-07', 'PT', '前处理', 'PT-LINE-01', '磷化总酸', 'pt', 22, 20, 25, 'A', '实测', '手册9.1', EQ_PT),
    ('PT-08', 'PT', '前处理', 'PT-LINE-01', '磷化膜重', 'g/m²', 2.5, 2.0, 3.0, 'A', '实测', '手册9.1', EQ_PT),
    # ── 电泳 8 ──
    ('ED-01', 'ED', '电泳', 'ED-TANK-01', '槽液温度', '℃', 30, 28, 32, 'A', '设计', '手册9.2', EQ_PT),
    ('ED-02', 'ED', '电泳', 'ED-TANK-01', '固体分', '%', 19, 18, 20, 'A', '实测', '手册9.2', EQ_PT),
    ('ED-03', 'ED', '电泳', 'ED-TANK-01', '槽液pH', '-', 6.0, 5.8, 6.3, 'B', '实测', '手册9.2', EQ_PT),
    ('ED-04', 'ED', '电泳', 'ED-TANK-01', '电导率', 'μS/cm', 1500, 1200, 1800, 'B', '实测', '手册9.2', EQ_PT),
    ('ED-05', 'ED', '电泳', 'ED-TANK-01', '一段电压', 'V', 260, 240, 280, 'A', '设计', '手册9.2', EQ_PT),
    ('ED-06', 'ED', '电泳', 'ED-TANK-01', '二段电压', 'V', 300, 280, 320, 'A', '设计', '手册9.2', EQ_PT),
    ('ED-07', 'ED', '电泳', 'ED-TANK-01', '电泳电流', 'A', 900, 600, 1200, 'B', '设计', '手册9.2', EQ_PT),
    ('ED-08', 'ED', '电泳', 'ED-TANK-01', '电泳干膜厚', 'μm', 20, 18, 22, 'A', '实测', '手册9.2', EQ_PT),
    # ── 电泳烘干 4 ──
    ('OV-01', 'OV', '电泳烘干', 'OV-ED-01', '升温段炉温', '℃', 175, 170, 185, 'A', '设计', '手册9.3', EQ_OV),
    ('OV-02', 'OV', '电泳烘干', 'OV-ED-01', 'PMT', '℃', 175, 170, 180, 'A', '实测', '手册9.3', EQ_OV),
    ('OV-03', 'OV', '电泳烘干', 'OV-ED-01', '保温时间', 'min', 25, 20, 30, 'B', '设计', '手册9.3', EQ_OV),
    ('OV-04', 'OV', '电泳烘干', 'OV-ED-01', '炉内微正压', 'Pa', 15, 5, 25, 'B', '设计', '手册9.3', EQ_OV),
    # ── 中涂 9 ──
    ('ZT-01', 'ZT', '中涂', 'ZT-BOOTH-01', '喷房温度', '℃', 23, 21, 25, 'A', '设计', '手册9.4', EQ_ZT),
    ('ZT-02', 'ZT', '中涂', 'ZT-BOOTH-01', '喷房湿度', '%RH', 65, 60, 70, 'A', '设计', '手册9.4', EQ_ZT),
    ('ZT-03', 'ZT', '中涂', 'ZT-BOOTH-01', '微正压', 'Pa', 10, 5, 15, 'B', '设计', '手册9.4', EQ_ZT),
    ('ZT-04', 'ZT', '中涂', 'ZT-BOOTH-01', '断面风速', 'm/s', 0.35, 0.25, 0.45, 'A', '设计', '手册9.4', EQ_ZT),
    ('ZT-05', 'ZT', '中涂', 'ZT-BOOTH-01', '施工黏度', 's', 45, 40, 55, 'A', '实测', '手册9.4', EQ_ZT),
    ('ZT-06', 'ZT', '中涂', 'ZT-BOOTH-01', '旋杯转速', 'kr/min', 45, 35, 55, 'B', '设计', '手册9.4', EQ_ZT),
    ('ZT-07', 'ZT', '中涂', 'ZT-BOOTH-01', '静电电压', 'kV', 70, 60, 90, 'B', '设计', '手册9.4', EQ_ZT),
    ('ZT-08', 'ZT', '中涂', 'ZT-OVEN-01', '中涂PMT', '℃', 140, 135, 145, 'A', '实测', '手册9.4', EQ_ZT_OV),
    ('ZT-09', 'ZT', '中涂', 'ZT-OVEN-01', '中涂干膜厚', 'μm', 35, 30, 40, 'A', '实测', '手册9.4', EQ_ZT_OV),
    # ── 面漆 10 ──
    ('MQ-01', 'MQ', '面漆', 'MQ-BOOTH-01', '色漆膜厚', 'μm', 18, 15, 22, 'A', '实测', '手册9.5', EQ_MQ),
    ('MQ-02', 'MQ', '面漆', 'MQ-BOOTH-01', '清漆膜厚', 'μm', 40, 35, 45, 'A', '实测', '手册9.5', EQ_MQ),
    ('MQ-03', 'MQ', '面漆', 'MQ-BOOTH-01', '色差ΔE', '-', 0.8, 0.0, 1.5, 'A', '实测', '手册9.5', EQ_MQ),
    ('MQ-04', 'MQ', '面漆', 'MQ-BOOTH-01', '光泽(20°)', 'GU', 92, 88, 100, 'A', '实测', '手册9.5', EQ_MQ),
    ('MQ-05', 'MQ', '面漆', 'MQ-BOOTH-01', '桔皮长波', '-', 8, 0, 12, 'B', '实测', '手册9.5', EQ_MQ),
    ('MQ-06', 'MQ', '面漆', 'MQ-BOOTH-01', '总膜厚', 'μm', 100, 90, 120, 'A', '实测', '手册9.5', EQ_MQ),
    ('MQ-07', 'MQ', '面漆', 'MQ-BOOTH-01', '喷房温度', '℃', 23, 22, 24, 'A', '设计', '手册9.5', EQ_MQ),
    ('MQ-08', 'MQ', '面漆', 'MQ-BOOTH-01', '喷房湿度', '%RH', 65, 62, 68, 'A', '设计', '手册9.5', EQ_MQ),
    ('MQ-09', 'MQ', '面漆', 'MQ-OVEN-01', '面漆PMT', '℃', 140, 135, 145, 'A', '实测', '手册9.5', EQ_MQ_OV),
    ('MQ-10', 'MQ', '面漆', 'MQ-BOOTH-01', '断面风速', 'm/s', 0.30, 0.25, 0.40, 'A', '设计', '手册9.5', EQ_MQ),
    # ── 套色 4 ──
    ('TS-01', 'TS', '套色', 'TS-BOOTH-01', '遮蔽边界精度', 'mm', 1.0, 0, 1.5, 'B', '设计', '手册9.6', EQ_TS),
    ('TS-02', 'TS', '套色', 'TS-BOOTH-01', '套色喷房温度', '℃', 23, 21, 25, 'B', '设计', '手册9.6', EQ_TS),
    ('TS-03', 'TS', '套色', 'TS-BOOTH-01', '套色喷房湿度', '%RH', 65, 60, 70, 'B', '设计', '手册9.6', EQ_TS),
    ('TS-04', 'TS', '套色', 'TS-OVEN-01', '套色固化炉温', '℃', 90, 80, 100, 'A', '设计', '手册9.6', EQ_TS_OV),
    # ── 返修 3 ──
    ('RW-01', 'RW', '返修', 'RW-BOOTH-01', '返修喷房温度', '℃', 23, 20, 26, 'B', '设计', '手册9.7', EQ_RW),
    ('RW-02', 'RW', '返修', 'RW-BOOTH-01', '局部烘干温度', '℃', 70, 60, 80, 'B', '设计', '手册9.7', EQ_RW),
    ('RW-03', 'RW', '返修', 'RW-BOOTH-01', '抛光转速', 'r/min', 2000, 1500, 2500, 'C', '建议', '手册9.7', EQ_RW),
    # ── 质检 6 ──
    ('QC-01', 'QC', '质检', 'QC-STATION-01', '总膜厚', 'μm', 100, 90, 120, 'A', '实测', '手册9.8', EQ_QC),
    ('QC-02', 'QC', '质检', 'QC-STATION-01', '色差ΔE', '-', 0.8, 0, 1.5, 'A', '实测', '手册9.8', EQ_QC),
    ('QC-03', 'QC', '质检', 'QC-STATION-01', '光泽(20°)', 'GU', 92, 88, 100, 'A', '实测', '手册9.8', EQ_QC),
    ('QC-04', 'QC', '质检', 'QC-STATION-01', '附着力等级', '级', 0.8, 0, 1.0, 'A', '实测', '手册9.8', EQ_QC),
    ('QC-05', 'QC', '质检', 'QC-STATION-01', '铅笔硬度', 'H', 3, 2, 5, 'B', '实测', '手册9.8', EQ_QC),
    ('QC-06', 'QC', '质检', 'QC-STATION-01', '耐盐雾', 'h', 720, 500, 1000, 'B', '实测', '手册9.8', EQ_QC),
    # ── 输调漆 3 ──
    ('SJ-01', 'SJ', '输调漆', 'SJ-ROOM-01', '涂料温度', '℃', 23, 21, 25, 'B', '设计', '手册9.9', EQ_SJ),
    ('SJ-02', 'SJ', '输调漆', 'SJ-ROOM-01', '供漆管网压力', 'MPa', 0.6, 0.5, 0.8, 'A', '设计', '手册9.9', EQ_SJ),
    ('SJ-03', 'SJ', '输调漆', 'SJ-ROOM-01', '施工黏度', 's', 45, 40, 55, 'A', '实测', '手册9.9', EQ_SJ),
    # ── 输送 1 ──
    ('SS-01', 'SS', '输送', 'SS-CONVEYOR-01', '链速偏差', '%', 0, -3, 3, 'B', '设计', '手册9.10', EQ_SS),
]

OPERATORS_A = ['OP-1021', 'OP-1022', 'OP-1023', 'OP-1024', 'OP-1025']
OPERATORS_B = ['OP-1026', 'OP-1027', 'OP-1028', 'OP-1029', 'OP-1030']
CONFIGS = ['行政加长版', '四座典藏版', '五座豪华版']
COLORS = ['远山青黛', '旭日曜金', '极夜黑', '星云白']

# 供应商主数据（编码, 名称, 层级, 供货类别, 所在地, 评分, 接口人）—— 全部为模拟数据
SUPPLIERS = [
    ('SUP-T1-001', '安徽华彩电泳漆（模拟）', 'T1', '电泳漆', '合肥', 88, '张经理'),
    ('SUP-T1-002', '合肥科涂新材料（模拟）', 'T1', '中涂漆', '合肥', 90, '李经理'),
    ('SUP-T1-003', '芜湖雅涂工业涂料（模拟）', 'T1', '色漆', '芜湖', 79, '王经理'),
    ('SUP-T1-004', '常州清源涂层（模拟）', 'T1', '清漆', '常州', 89, '赵经理'),
    ('SUP-T1-005', '安庆特种涂料（模拟）', 'T1', '套色漆', '安庆', 85, '钱经理'),
    ('SUP-T1-006', '合肥化工助剂（模拟）', 'T1', '前处理药剂', '合肥', 84, '孙经理'),
    ('SUP-T2-001', '宁波树脂科技（模拟）', 'T2', '树脂', '宁波', 87, '周经理'),
    ('SUP-T2-002', '苏州颜料化工（模拟）', 'T2', '颜料/色浆', '苏州', 73, '吴经理'),
    ('SUP-T2-003', '无锡助剂精化（模拟）', 'T2', '助剂', '无锡', 90, '郑经理'),
    ('SUP-T2-004', '马鞍山溶剂（模拟）', 'T2', '溶剂', '马鞍山', 86, '冯经理'),
    ('SUP-T3-001', '上海包装材料（模拟）', 'T3', '包装桶', '上海', 82, '褚经理'),
    ('SUP-T3-002', '江苏化工物流（模拟）', 'T3', '运输', '南京', 91, '卫经理'),
    ('SUP-T3-003', '铜陵过滤材料（模拟）', 'T3', '过滤材料', '铜陵', 88, '蒋经理'),
    ('SUP-T3-004', '宁波密封胶（模拟）', 'T3', '密封胶', '宁波', 87, '沈经理'),
]
SUP_MAP = {s[0]: s for s in SUPPLIERS}


def _sx(short, parent, scope, critical, region, cert_no, cert_expiry, access_level,
        years, employees, capacity, established, payment, coop_status,
        credit, phone, buyer, sqe, audit_score, last_audit,
        audit_type, audit_std, major_nc, minor_nc, conclusion, corrective_due):
    """供应商扩展属性（避免 27 元组写错位置）。"""
    return dict(
        short=short, parent=parent, scope=scope, critical=critical, region=region,
        cert_no=cert_no, cert_expiry=cert_expiry, access_level=access_level,
        years=years, employees=employees, capacity=capacity, established=established,
        payment=payment, coop_status=coop_status, credit=credit, phone=phone,
        buyer=buyer, sqe=sqe, audit_score=audit_score, last_audit=last_audit,
        audit_type=audit_type, audit_std=audit_std, major_nc=major_nc,
        minor_nc=minor_nc, conclusion=conclusion, corrective_due=corrective_due,
    )


# 供应商扩展属性（画像维度/穿透/派单责任人来源）—— 全部为模拟数据
SUPPLIER_EXTRA = {
    'SUP-T1-001': _sx('华彩电泳', None, '电泳漆/电泳树脂', 1, '华东',
                      'IATF-2024-1101', '2028-03-31', '战略', 12.5, 1600, '8 万吨/年',
                      '2011-05-18', '月结 60 天', '在供', '91340100MA2ABC001X', '13805510001',
                      '刘采购', '张SQE', 92.5, '2026-09-18', '体系', 'IATF16949', 0, 2, '通过', None),
    'SUP-T1-002': _sx('科涂中涂', None, '中涂漆', 1, '华东',
                      'IATF-2023-0872', '2027-12-31', '战略', 15.0, 1200, '6 万吨/年',
                      '2008-09-02', '月结 60 天', '在供', '91340100MA2ABC002X', '13805510002',
                      '刘采购', '张SQE', 94.0, '2026-08-22', '体系', 'IATF16949', 0, 1, '通过', None),
    'SUP-T1-003': _sx('雅涂色漆', None, '色漆/色浆', 1, '华东',
                      'IATF-2022-0655', '2027-06-30', '合格', 9.5, 900, '5 万吨/年',
                      '2013-03-11', '月结 45 天', '在供', '91340200MA2ABC003X', '13805510003',
                      '刘采购', '王SQE', 81.0, '2026-06-30', '过程', 'VDA6.3', 1, 3, '有条件通过', '2026-10-30'),
    'SUP-T1-004': _sx('清源清漆', None, '清漆', 1, '华东',
                      'IATF-2024-0988', '2028-01-31', '优选', 7.0, 700, '4 万吨/年',
                      '2015-07-20', '月结 60 天', '在供', '91320400MA2ABC004X', '13805510004',
                      '刘采购', '王SQE', 89.5, '2026-10-12', '过程', 'VDA6.3', 0, 2, '通过', None),
    'SUP-T1-005': _sx('安庆套色', None, '套色漆', 1, '华东',
                      'IATF-2021-0417', '2027-01-05', '优选', 6.0, 500, '1 万吨/年',
                      '2016-11-08', '月结 45 天', '在供', '91340100MA2ABC005X', '13805510005',
                      '刘采购', '王SQE', 90.0, '2026-07-15', '体系', 'IATF16949', 0, 1, '通过', None),
    'SUP-T1-006': _sx('合肥助剂', None, '脱脂剂/磷化剂/密封胶', 0, '华东',
                      'ISO-2024-3366', '2027-09-30', '合格', 5.5, 320, '2 万吨/年',
                      '2018-04-06', '月结 30 天', '在供', '91340800MA2ABC006X', '13805510006',
                      '孙采购', '王SQE', 86.0, '2026-05-20', '体系', 'ISO9001', 0, 2, '通过', None),
    'SUP-T2-001': _sx('宁波树脂', 'SUP-T1-001', '环氧/丙烯酸树脂', 1, '华东',
                      'IATF-2023-1204', '2027-08-31', '合格', 8.0, 600, '5 万吨/年',
                      '2012-08-15', '月结 45 天', '在供', '91330200MA2ABC007X', '13805510007',
                      '周采购', '周SQE', 84.5, '2026-09-05', '过程', 'VDA6.3', 1, 4, '有条件通过', '2026-11-20'),
    'SUP-T2-002': _sx('苏州颜料', 'SUP-T1-003', '颜料/色浆/助剂', 1, '华东',
                      'IATF-2024-0711', '2028-05-31', '观察', 10.0, 480, '3 万吨/年',
                      '2010-02-24', '月结 60 天', '在供', '91320500MA2ABC008X', '13805510008',
                      '周采购', '吴SQE', 72.0, '2026-10-08', '过程', 'VDA6.3', 2, 4, '有条件通过', '2026-11-15'),
    'SUP-T2-003': _sx('无锡助剂', 'SUP-T1-002', '流平/消泡/分散助剂', 1, '华东',
                      'IATF-2023-1390', '2027-11-30', '优选', 9.0, 360, '2 万吨/年',
                      '2011-12-01', '月结 45 天', '在供', '91320200MA2ABC009X', '13805510009',
                      '周采购', '吴SQE', 92.0, '2026-08-30', '体系', 'IATF16949', 0, 0, '通过', None),
    'SUP-T2-004': _sx('马鞍山溶剂', 'SUP-T1-004', '二甲苯/醋酸丁酯', 0, '华东',
                      'ISO-2023-2214', '2027-07-31', '合格', 6.5, 240, '6 万吨/年',
                      '2014-06-18', '月结 45 天', '在供', '91340500MA2ABC010X', '13805510010',
                      '孙采购', '郑SQE', 87.5, '2026-04-11', '过程', 'VDA6.3', 0, 2, '通过', None),
    'SUP-T3-001': _sx('上海包装', 'SUP-T2-004', '涂料包装桶', 1, '华东',
                      'ISO-2021-1902', '2026-10-31', '观察', 7.5, 160, '50 万只/年',
                      '2017-03-22', '月结 30 天', '在供', '91310100MA2ABC011X', '13805510011',
                      '周采购', '褚SQE', 76.5, '2026-07-08', '过程', 'VDA6.3', 2, 5, '有条件通过', '2026-10-15'),
    'SUP-T3-002': _sx('江苏物流', 'SUP-T2-001', '危险品运输', 0, '华东',
                      'ISO-2024-4471', '2028-02-29', '优选', 11.0, 520, '20 万吨/年',
                      '2009-10-09', '月结 60 天', '在供', '91320100MA2ABC012X', '13805510012',
                      '卫采购', '卫SQE', 90.5, '2026-09-25', '体系', 'ISO9001', 0, 0, '通过', None),
    'SUP-T3-003': _sx('铜陵过滤', 'SUP-T2-003', '漆雾过滤材料', 1, '华中',
                      'ISO-2023-3021', '2027-10-31', '合格', 8.5, 280, '800 万平米/年',
                      '2013-09-30', '月结 45 天', '在供', '91340700MA2ABC013X', '13805510013',
                      '周采购', '蒋SQE', 88.0, '2026-06-15', '过程', 'VDA6.3', 0, 2, '通过', None),
    'SUP-T3-004': _sx('宁波密封胶', 'SUP-T1-006', '密封胶基料', 0, '华东',
                      'ISO-2024-5117', '2028-04-30', '合格', 4.5, 180, '1 万吨/年',
                      '2019-01-14', '月结 30 天', '在供', '91330200MA2ABC014X', '13805510014',
                      '孙采购', '沈SQE', 86.5, '2026-03-19', '体系', 'ISO9001', 0, 1, '通过', None),
}

# 供货物料关系（供应商 × 物料）：56 行涂装物料 BOM
MATERIALS = []


def _mat(supplier, no, name, cat, crit, parent, share, usage, spec, dwg,
         dual=0, sop='2024-01-05', eop=None):
    MATERIALS.append((supplier, no, name, cat, crit, parent, share, usage,
                      spec, dwg, dual, sop, eop))


# 根节点
_mat('SUP-T1-001', 'BOM-PAINT-000', '涂装材料总成', '涂料总成', 'A', None,
     100.0, 1, 'SPEC-000', 'DWG-000', 1, '2024-01-05')
# T1 涂料/药剂（9）
_mat('SUP-T1-001', 'BOM-ED-001', '电泳漆', '电泳漆', 'A', 'BOM-PAINT-000',
     60.0, 0.02, 'SPEC-ED-001', 'DWG-ED-001', 1, '2024-01-05')
_mat('SUP-T1-002', 'BOM-ZT-001', '中涂漆', '中涂漆', 'A', 'BOM-PAINT-000',
     55.0, 0.015, 'SPEC-ZT-001', 'DWG-ZT-001', 1, '2024-02-01')
_mat('SUP-T1-003', 'BOM-MQ-001', '色漆', '色漆', 'A', 'BOM-PAINT-000',
     50.0, 0.018, 'SPEC-MQ-001', 'DWG-MQ-001', 1, '2024-02-01')
_mat('SUP-T1-004', 'BOM-MQ-002', '清漆', '清漆', 'A', 'BOM-PAINT-000',
     58.0, 0.016, 'SPEC-MQ-002', 'DWG-MQ-002', 1, '2024-02-01')
_mat('SUP-T1-005', 'BOM-TS-001', '套色漆', '套色漆', 'A', 'BOM-PAINT-000',
     45.0, 0.008, 'SPEC-TS-001', 'DWG-TS-001', 0, '2024-03-01')
_mat('SUP-T1-006', 'BOM-PT-001', '脱脂剂', '前处理药剂', 'A', 'BOM-PAINT-000',
     40.0, 0.004, 'SPEC-PT-001', 'DWG-PT-001', 1, '2024-01-05')
_mat('SUP-T1-006', 'BOM-PT-002', '磷化剂', '前处理药剂', 'A', 'BOM-PAINT-000',
     42.0, 0.005, 'SPEC-PT-002', 'DWG-PT-002', 1, '2024-01-05')
_mat('SUP-T1-006', 'BOM-AUX-001', '密封胶', '密封胶', 'B', 'BOM-PAINT-000',
     50.0, 0.12, 'SPEC-AUX-001', 'DWG-AUX-001', 0, '2024-04-01')
_mat('SUP-T1-006', 'BOM-AUX-002', '漆雾过滤材料', '过滤材料', 'B', 'BOM-PAINT-000',
     48.0, 0.05, 'SPEC-AUX-002', 'DWG-AUX-002', 0, '2024-04-01')

# T2 组分（28）：7 种主材 × 树脂/颜料或填料/助剂/溶剂
_T2_GROUPS = [
    ('ED', 'BOM-ED-001', '电泳', ['电泳树脂', '电泳颜料浆', '电泳助剂', '电泳溶剂'], 'SUP-T1-001'),
    ('ZT', 'BOM-ZT-001', '中涂', ['中涂树脂', '中涂颜料浆', '中涂助剂', '中涂溶剂'], 'SUP-T1-002'),
    ('MQ1', 'BOM-MQ-001', '色漆', ['色漆树脂', '色漆色浆', '色漆助剂', '色漆溶剂'], 'SUP-T1-003'),
    ('MQ2', 'BOM-MQ-002', '清漆', ['清漆树脂', '清漆填料', '清漆助剂', '清漆溶剂'], 'SUP-T1-004'),
    ('TS', 'BOM-TS-001', '套色', ['套色树脂', '套色色浆', '套色助剂', '套色溶剂'], 'SUP-T1-005'),
    ('PT1', 'BOM-PT-001', '脱脂', ['脱脂表面活性剂', '脱脂助剂', '脱脂缓蚀剂', '脱脂溶剂'], 'SUP-T1-006'),
    ('PT2', 'BOM-PT-002', '磷化', ['磷化主剂', '磷化促进剂', '磷化助剂', '磷化添加剂'], 'SUP-T1-006'),
]
_T2_SUPS = ['SUP-T2-001', 'SUP-T2-002', 'SUP-T2-003', 'SUP-T2-004']
for gi, (gcode, parent, gname, parts, _t1) in enumerate(_T2_GROUPS):
    for pi, part in enumerate(parts):
        _mat(_T2_SUPS[(gi + pi) % 4], f'BOM-{gcode}-1{pi:02d}', part, '涂料组分',
             'A' if pi == 0 else 'B', parent, 45.0, 0.004, f'SPEC-{gcode}-1{pi:02d}',
             f'DWG-{gcode}-1{pi:02d}', 0, '2024-02-15')

# T3 原材料（18）
_T3_ROWS = [
    ('SUP-T3-001', 'MAT-EPOXY-001', '环氧树脂', '原材料', 'B', 'BOM-ED-100', 40.0, 0.002),
    ('SUP-T3-001', 'MAT-ACRYLIC-001', '丙烯酸树脂', '原材料', 'B', 'BOM-MQ1-100', 42.0, 0.002),
    ('SUP-T3-001', 'MAT-POLYESTER-001', '聚酯树脂', '原材料', 'B', 'BOM-ZT-100', 38.0, 0.002),
    ('SUP-T3-002', 'MAT-TIO2-001', '钛白粉', '原材料', 'A', 'BOM-MQ1-101', 55.0, 0.001),
    ('SUP-T3-002', 'MAT-CARBON-001', '炭黑', '原材料', 'B', 'BOM-MQ1-101', 30.0, 0.001),
    ('SUP-T3-002', 'MAT-ALU-001', '铝粉', '原材料', 'B', 'BOM-MQ1-101', 25.0, 0.001),
    ('SUP-T3-003', 'MAT-DEFOAM-001', '消泡剂', '原材料', 'B', 'BOM-MQ1-102', 20.0, 0.001),
    ('SUP-T3-003', 'MAT-LEVEL-001', '流平剂', '原材料', 'B', 'BOM-MQ2-102', 22.0, 0.001),
    ('SUP-T3-003', 'MAT-DISPER-001', '分散剂', '原材料', 'B', 'BOM-MQ1-102', 18.0, 0.001),
    ('SUP-T3-003', 'MAT-CURING-001', '固化剂', '原材料', 'A', 'BOM-MQ2-102', 35.0, 0.001),
    ('SUP-T3-004', 'MAT-XYLENE-001', '二甲苯', '原材料', 'B', 'BOM-MQ1-103', 28.0, 0.001),
    ('SUP-T3-004', 'MAT-BUTYL-001', '醋酸丁酯', '原材料', 'B', 'BOM-ZT-103', 26.0, 0.001),
    ('SUP-T3-004', 'MAT-BUCKET-001', '涂料包装桶', '包装材料', 'C', 'BOM-MQ-001', 12.0, 0.02),
    ('SUP-T3-004', 'MAT-FILTER-001', '漆雾过滤棉', '过滤材料', 'B', 'BOM-AUX-002', 45.0, 0.01),
    ('SUP-T3-004', 'MAT-SEALANT-001', '密封胶基料', '原材料', 'B', 'BOM-AUX-001', 40.0, 0.01),
    ('SUP-T3-004', 'MAT-PLASTICIZER-001', '增塑剂', '原材料', 'C', 'BOM-AUX-001', 15.0, 0.001),
    ('SUP-T3-004', 'MAT-DRIER-001', '催干剂', '原材料', 'C', 'BOM-MQ2-102', 10.0, 0.001),
    ('SUP-T3-004', 'MAT-WATER-001', '纯水', '原材料', 'C', 'BOM-ED-001', 60.0, 0.05),
]
for (sup, no, name, cat, crit, parent, share, usage) in _T3_ROWS:
    _mat(sup, no, name, cat, crit, parent, share, usage,
         f'SPEC-{no[4:]}', f'DWG-{no[4:]}', 0, '2024-01-10')

# 色浆（BOM-MQ1-101）由 T2 苏州颜料供应，S1 的黏度漂移落在它上面
for _i, _m in enumerate(MATERIALS):
    if _m[1] == 'BOM-MQ1-101':
        MATERIALS[_i] = ('SUP-T2-002',) + _m[1:]
        break

# 供应商过程特性规格（控制图 / Cpk 的规格限唯一来源）
METRIC_SPECS = [
    ('BOM-MQ-001', 'VISCOSITY', '施工黏度', 's', 'I-MR', 40, 55, 45, 'A', 1, '每批 5 件'),
    ('BOM-MQ-001', 'SOLID', '固体分', '%', 'I-MR', 45, 55, 50, 'A', 1, '每批 5 件'),
    ('BOM-MQ-001', 'FINENESS', '细度', 'μm', 'I-MR', 0, 15, 10, 'B', 1, '每批 5 件'),
    ('BOM-MQ-002', 'VISCOSITY', '清漆黏度', 's', 'I-MR', 35, 50, 42, 'A', 1, '每批 5 件'),
    ('BOM-ED-001', 'SOLID', '电泳固体分', '%', 'I-MR', 18, 20, 19, 'A', 1, '每批 5 件'),
    ('BOM-MQ1-101', 'VISCOSITY', '色浆施工黏度', 's', 'I-MR', 40, 55, 45, 'A', 1, '每批 5 件'),
    ('BOM-ZT-001', 'VISCOSITY', '中涂黏度', 's', 'I-MR', 40, 55, 45, 'A', 1, '每批 5 件'),
    ('BOM-ZT-001', 'FILM_THK', '中涂膜厚', 'μm', 'I-MR', 30, 40, 35, 'A', 1, '每批 5 件'),
    ('BOM-PT-001', 'ALKALI', '游离碱', 'pt', 'I-MR', 8, 14, 11, 'A', 1, '每班 5 组'),
    ('BOM-PT-002', 'TA', '磷化总酸', 'pt', 'I-MR', 20, 25, 22, 'A', 1, '每班 5 组'),
    ('BOM-AUX-001', 'ADHESION', '密封胶附着力', '级', 'I-MR', 0, 1, 0.5, 'B', 1, '每周 5 件'),
    ('BOM-AUX-002', 'FILTER_DP', '漆雾过滤压差', 'Pa', 'I-MR', 0, 400, 200, 'B', 1, '每周 5 件'),
]

# 物料 → 供应商（反查，生成过程样本/IQC 时用）
MAT_SUP = {m[1]: m[0] for m in MATERIALS}

# 涂料批次：LOT-MQ-2610-B 为 S1 故事线问题批次
PAINT_BATCHES = [
    ('LOT-ED-2608-A', date(2026, 8, 13), date(2026, 9, 10), 'SUP-T1-001', True, 'BOM-ED-001'),
    ('LOT-ZT-2609-A', date(2026, 9, 11), date(2026, 10, 19), 'SUP-T1-002', True, 'BOM-ZT-001'),
    ('LOT-MQ-2610-A', date(2026, 10, 20), date(2026, 11, 2), 'SUP-T1-003', True, 'BOM-MQ-001'),
    ('LOT-MQ-2610-B', date(2026, 11, 3), date(2026, 11, 3), 'SUP-T2-002', False, 'BOM-MQ-001'),
    ('LOT-MQ-2610-C', date(2026, 11, 4), date(2026, 11, 12), 'SUP-T1-003', True, 'BOM-MQ-001'),
]

# ----------------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------------

def production_days():
    """窗口内的生产日（周日停产）"""
    out = []
    for i in range(CFG['days']):
        d = CFG['start'] + timedelta(days=i)
        if d.weekday() != 6:
            out.append(d)
    return out


def lot_of_day(d):
    for lot, s, e, _sup, ok, _mat in PAINT_BATCHES:
        if s <= d <= e:
            return lot
    return 'LOT-MQ-2610-C'


def csv_write(fname, header, rows):
    path = os.path.join(CSV_DIR, fname)
    with open(path, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(header)
        for r in rows:
            w.writerow(['\\N' if v is None else v for v in r])
    return path, len(rows)


def graph_write(fname, header, rows):
    path = os.path.join(GRAPH_DIR, fname)
    with open(path, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, lineterminator='\n')
        w.writerow(header)
        w.writerows(rows)
    return path


def f2(x, nd=2):
    return round(x, nd)


# ----------------------------------------------------------------------------
# 1. BOM / 供应商 / 设备台账 / 工艺路线
# ----------------------------------------------------------------------------

def gen_bom():
    rows = []
    for (sup, no, name, cat, crit, parent, share, usage,
         spec, dwg, dual, sop, eop) in MATERIALS:
        level = 'T1' if sup.startswith('SUP-T1') else ('T2' if sup.startswith('SUP-T2') else 'T3')
        rows.append((no, name, level, parent, sup, SUP_MAP[sup][1], usage, 'V1.0', '2026-08-01'))
    header = ['material_no', 'material_name', 'level_code', 'parent_no',
              'supplier_code', 'supplier_name', 'usage_per_car', 'version', 'effective_date']
    return csv_write('mes_material_bom.csv', header, rows)


def gen_supplier():
    header = ['supplier_code', 'supplier_name', 'short_name', 'level_code',
              'parent_supplier_code', 'supply_cat', 'material_scope', 'is_critical',
              'location', 'region', 'certification', 'cert_no', 'cert_expiry',
              'access_status', 'access_level', 'annual_score', 'audit_score',
              'last_audit_date', 'cooperation_years', 'employee_count',
              'annual_capacity', 'established_date', 'payment_terms', 'coop_status',
              'credit_code', 'contact', 'contact_phone', 'buyer', 'sqe',
              'created_at', 'updated_at']
    rows = []
    for c, n, lv, cat, loc, sc, ct in SUPPLIERS:
        x = SUPPLIER_EXTRA[c]
        access_status = '观察' if x['access_level'] == '观察' else '合格'
        rows.append((
            c, n, x['short'], lv, x['parent'], cat, x['scope'], x['critical'],
            loc, x['region'], 'IATF 16949' if lv != 'T3' else 'ISO 9001',
            x['cert_no'], x['cert_expiry'], access_status, x['access_level'],
            sc, x['audit_score'], x['last_audit'], x['years'], x['employees'],
            x['capacity'], x['established'], x['payment'], x['coop_status'],
            x['credit'], ct, x['phone'], x['buyer'], x['sqe'],
            '2024-01-05 09:00:00', '2026-11-09 18:00:00',
        ))
    return csv_write('mes_supplier.csv', header, rows)


def gen_supplier_master():
    """供货物料关系 + 过程特性规格。"""
    mat_rows = [(c, mno, mname, cat, crit, parent, share, usage, spec, dwg, dual, sop, eop)
                for (c, mno, mname, cat, crit, parent, share, usage, spec, dwg, dual, sop, eop) in MATERIALS]
    r_mat = csv_write(
        'mes_supplier_material.csv',
        ['supplier_code', 'material_no', 'material_name', 'part_category', 'criticality',
         'parent_material_no', 'share_pct', 'annual_usage_qty', 'spec_no', 'drawing_no',
         'is_dual_source', 'sop_date', 'eop_date'],
        mat_rows,
    )
    r_spec = csv_write(
        'mes_supplier_metric_spec.csv',
        ['material_no', 'metric_code', 'metric_name', 'unit', 'chart_type', 'lsl', 'usl',
         'target', 'criticality', 'subgroup_n', 'sampling_freq', 'valid_from', 'valid_to'],
        [(m, code, name, unit, chart, lsl, usl, tgt, crit, n, freq, '2026-01-01', None)
         for (m, code, name, unit, chart, lsl, usl, tgt, crit, n, freq) in METRIC_SPECS],
    )
    return r_mat, r_spec


#: 需要出过程实测值的特性（关键件 + 有故事线）→ 控制图/CPK 的数据来源
SAMPLE_METRICS = [
    ('BOM-MQ-001', 'VISCOSITY'),   # 色漆施工黏度
    ('BOM-MQ1-101', 'VISCOSITY'), # S1 色浆黏度漂移（根因）
    ('BOM-MQ-001', 'SOLID'),       # S1 固体分漂移
    ('BOM-ED-001', 'SOLID'),
    ('BOM-PT-001', 'ALKALI'),
    ('BOM-PT-002', 'TA'),
    ('BOM-AUX-002', 'FILTER_DP'),
]

#: 故事线：某供应商某特性在指定日期起均值漂移
METRIC_DRIFT = {
    ('SUP-T2-002', 'VISCOSITY'): (date(2026, 10, 20), 6.0),   # 45 → 51，11-03 达 58
    ('SUP-T1-003', 'SOLID'): (date(2026, 9, 28), 1.8),        # 50 → 51.8
}


def gen_supplier_process(days):
    """过程实测值（控制图原始点）+ 交付记录 + 审核记录。"""
    spec_map = {(m, c): dict(lsl=lsl, usl=usl, tgt=tgt, n=n)
                for (m, c, _n, _u, _ch, lsl, usl, tgt, _cr, n, _f) in METRIC_SPECS}

    # ---- 过程实测值 ----
    sample_rows = []
    seq = 0
    for (material_no, metric_code) in SAMPLE_METRICS:
        supplier = MAT_SUP.get(material_no)
        if not supplier:
            continue
        spec = spec_map[(material_no, metric_code)]
        center = spec['tgt']
        spread = (spec['usl'] - spec['lsl']) / 9.0
        drift_from, drift_step = METRIC_DRIFT.get((supplier, metric_code), (None, 0.0))
        for i, d in enumerate(days):
            for k in range(5):
                seq += 1
                mean = center
                if drift_from and d >= drift_from:
                    ramp = min(1.0, (d - drift_from).days / 12.0)
                    mean = center + drift_step * ramp
                value = rng.gauss(mean, spread)
                if supplier == 'SUP-T2-002' and metric_code == 'VISCOSITY' and d == date(2026, 11, 3):
                    value = 58.0  # S1 问题批次实测值（上限 55）
                sample_rows.append((
                    f'SPS-{seq:06d}', supplier, material_no,
                    lot_of_day(d) if metric_code == 'VISCOSITY' else f'{supplier[-3:]}-{d:%m%d}',
                    metric_code, i + 1, k + 1, f2(value, 4),
                    datetime.combine(d, datetime.min.time()) + timedelta(hours=9, minutes=k * 45),
                    rng.choice(['VISC-01', 'VISC-02', 'CMM-01']), rng.choice(OPERATORS_A + OPERATORS_B),
                    None,
                ))

    # ---- 交付记录（每周一送，13 周）----
    delivery_rows = []
    deliver_from = date(2026, 8, 17)
    for oi, (c, n, lv, cat, loc, sc, ct) in enumerate(SUPPLIERS):
        mats = [m for m in MATERIALS if m[0] == c]
        if not mats:
            continue
        mat = mats[0]
        # SUP-T1-002（S4 交付类预警）OTD 只有 88%
        bad_otd = c == 'SUP-T1-002'
        for w in range(13):
            promised = deliver_from + timedelta(days=7 * w)
            late = 2 if bad_otd and w % 3 == 0 else (1 if rng.random() < (0.28 if bad_otd else 0.06) else 0)
            actual = promised + timedelta(days=late)
            qty = rng.randint(800, 2000)
            short = int(qty * rng.uniform(0.004, 0.02)) if rng.random() < (0.35 if bad_otd else 0.08) else 0
            delivery_rows.append((
                f'DLV-{oi + 1:02d}-{w + 1:02d}', c, mat[1], f'{c}-W{w + 1:02d}',
                f'PO-{c[-3:]}-{w + 1:03d}', qty, qty - short, promised.isoformat(),
                actual.isoformat(), late, short,
                rng.choice(['汽运', '汽运', '铁路']), f2(late * 120.0, 2) if late else 0,
                '已收货' if actual <= date(2026, 11, 12) else '在途',
            ))

    # ---- 体系/过程审核 ----
    audit_rows = []
    for ai, (c, n, lv, cat, loc, sc, ct) in enumerate(SUPPLIERS, start=1):
        x = SUPPLIER_EXTRA[c]
        audit_rows.append((
            f'AUD-2026-{ai:03d}', c, x['audit_type'], x['audit_std'], x['last_audit'],
            rng.choice(['陈审核员', '刘审核员', '孙审核员']), x['audit_score'],
            'A' if x['audit_score'] >= 90 else ('B' if x['audit_score'] >= 80 else 'C'),
            x['major_nc'], x['minor_nc'],
            '体系文件与控制计划一致性抽查（模拟记录）' if x['major_nc'] == 0
            else '过程参数监控未按控制计划执行，纠正措施未闭环（模拟记录）',
            x['conclusion'], x['corrective_due'],
        ))
    # 历史审核（每季度一次，只给关键供应商补一条）
    for ai, (c, n, lv, cat, loc, sc, ct) in enumerate(SUPPLIERS, start=101):
        if not SUPPLIER_EXTRA[c]['critical']:
            continue
        d = date(2026, 3, 15) + timedelta(days=(ai % 5) * 9)
        score = f2(max(60.0, min(98.0, SUPPLIER_EXTRA[c]['audit_score'] - rng.uniform(0, 4))), 1)
        audit_rows.append((
            f'AUD-2026-{ai:03d}', c, '体系', 'IATF16949', d.isoformat(),
            rng.choice(['陈审核员', '刘审核员']), score,
            'A' if score >= 90 else 'B', 0, rng.randint(0, 3),
            '年度体系监督审核（模拟记录）', '通过', None,
        ))

    outs = [
        csv_write('mes_supplier_process_sample.csv',
                  ['sample_id', 'supplier_code', 'material_no', 'batch_no', 'metric_code',
                   'subgroup_no', 'sample_seq', 'sample_value', 'measured_at',
                   'equipment_id', 'operator', 'remark'], sample_rows),
        csv_write('mes_supplier_delivery.csv',
                  ['delivery_no', 'supplier_code', 'material_no', 'batch_no', 'order_no',
                   'order_qty', 'received_qty', 'promised_date', 'actual_date', 'delay_days',
                   'shortage_qty', 'transport_mode', 'premium_freight', 'status'], delivery_rows),
        csv_write('mes_supplier_audit.csv',
                  ['audit_id', 'supplier_code', 'audit_type', 'audit_standard', 'audit_date',
                   'auditor', 'score', 'grade', 'major_nc', 'minor_nc', 'finding_desc',
                   'conclusion', 'corrective_due'], audit_rows),
    ]
    facts = dict(sample=sample_rows, delivery=delivery_rows, audit=audit_rows)
    return outs, facts


def _load_td_registry():
    """读 TDengine 设备注册表。缺失时给出可执行的修复命令而不是抛栈。"""
    import json
    if not os.path.exists(TD_REGISTRY):
        raise SystemExit(
            '缺少 TDengine 设备注册表：%s\n'
            '先生成：python tools/gen_tdengine_dictionary.py' % TD_REGISTRY)
    with open(TD_REGISTRY, encoding='utf-8') as f:
        reg = json.load(f)
    if not reg.get('items'):
        raise SystemExit('注册表 %s 里没有 items' % TD_REGISTRY)
    return reg


def gen_equipment():
    """涂装设备台账：100 台注册设备 + 13 个工艺工位。"""
    reg = _load_td_registry()
    rows = []
    for sub in sorted(reg['items']):
        item = reg['items'][sub]
        uid = item['physical_key'].replace('|', '/')
        dev_name = item.get('device_name') or {
            'EAU': '排风机组', 'ASU': '送风机组', 'ARU': '回风/循环机组',
            'EA': '排风机', 'EW': '烘房高温循环风机', 'OE': '烘房排风机',
            'PE': '槽液循环泵', 'M12': '转轮/RTO 风机', 'M16': 'RTO 风机',
            'BWD': '变频辅助风机',
        }.get(item.get('device_class'), '涂装设备')
        rows.append((
            uid, item['device_code'], dev_name,
            item['area_code'], item['area_name'], item['system_code'], item['system_kind'],
            item['device_class'], '设备', '涂装车间',
            'ABB M3BP（模拟）' if item['device_class'] in ('PE',) else '西门子 1LE0（模拟）',
            '0-25 mm/s / 0-200 ℃', '2024-11-20', 180, '2026-10-28', '在用',
        ))
    for (code, name, pcode, area_code, area_name, system_code) in STATIONS:
        rows.append((
            code, code, name, area_code, area_name, system_code, 'PROCESS',
            'STATION', '工位', '涂装车间', None, None, '2024-12-16', None, None, '在用',
        ))
    header = ['equipment_id', 'device_code', 'device_name', 'area_code', 'area_name',
              'system_code', 'system_kind', 'device_class', 'resource_type', 'line_name',
              'model', 'measure_range', 'commission_date', 'calib_cycle_days',
              'last_calib_date', 'status']
    path, n = csv_write('mes_equipment.csv', header, rows)
    return path, n


def gen_process_route():
    header = ['point_id', 'process_code', 'process_name', 'station_code', 'param_name',
              'unit', 'target_value', 'lower_limit', 'upper_limit', 'criticality',
              'nature', 'standard_ref', 'equipment_id', 'remark']
    rows = [(pid, pcode, pname, station, pname_, unit, tgt, lsl, usl, crit,
             nature, std, eq, '模拟值，待客户工艺文件确认')
            for (pid, pcode, pname, station, pname_, unit, tgt, lsl, usl,
                 crit, nature, std, eq) in PARAM_TEMPLATE]
    return csv_write('mes_paint_process_spec.csv', header, rows)

# ----------------------------------------------------------------------------
# 2. 工单 / 车身 / 涂装参数结果 / 曲线特征（核心事实数据，含异常故事线埋点）
# ----------------------------------------------------------------------------
PARAM_MAP = {p[0]: p for p in PARAM_TEMPLATE}


def gen_production():
    days = production_days()
    wo_rows, veh_rows, res_rows, curve_rows = [], [], [], []
    vin_seq = 0
    rec_seq = 0
    gt_records = {'S1': [], 'S2': [], 'S3': [], 'S4': []}
    s1_vins, s3_vins, defect_pool = [], [], []
    s2_hits = {}
    # S3 固定 208 条中 53 条 NOK，保证与真值标注一致
    s3_nok_positions = set(rng.sample(range(52 * 4), 53))
    s3_counter = 0

    for d in days:
        if d == date(2026, 11, 5):
            s2_hits[d] = set(rng.sample(range(52), 8))
        s4_hits = set(rng.sample(range(26, 52), 5)) if d == date(2026, 11, 9) else set()

        order_no = f"WO-PAINT-{d.strftime('%m%d')}"
        for shift in ('A', 'B'):
            wo_rows.append((order_no, 'S800', d.isoformat(), 26, shift, '涂装车间', '已完成'))

        for i in range(CFG['vehicles_per_day']):
            shift = 'A' if i < 26 else 'B'
            idx_in_shift = i % 26
            vin_seq += 1
            vin = f"LJ1S800P26M{vin_seq:06d}"
            shift_start = datetime.combine(d, datetime.min.time()) + timedelta(hours=6, minutes=30) if shift == 'A' \
                else datetime.combine(d, datetime.min.time()) + timedelta(hours=14, minutes=30)
            pass_time = shift_start + timedelta(minutes=8 * idx_in_shift, seconds=rng.randint(0, 45))
            cfg, color = rng.choice(CONFIGS), rng.choice(COLORS)
            batch = lot_of_day(d)
            if d == date(2026, 11, 3):
                # S1 问题批次只覆盖 A 班前 24 台；其余车辆分别落前后批次
                if shift == 'A' and idx_in_shift < 24:
                    batch = 'LOT-MQ-2610-B'
                elif shift == 'B':
                    batch = 'LOT-MQ-2610-C'
                else:
                    batch = 'LOT-MQ-2610-A'
            veh_rows.append((vin, order_no, 'S800', cfg, color, d.isoformat(), shift,
                             pass_time.strftime('%Y-%m-%d %H:%M:%S'),
                             (pass_time + timedelta(hours=8)).strftime('%Y-%m-%d %H:%M:%S'),
                             '已下线'))

            operator_pool = OPERATORS_A if shift == 'A' else OPERATORS_B
            operator = rng.choice(operator_pool)
            is_s1 = (d == date(2026, 11, 3)) and shift == 'A' and idx_in_shift < 24
            is_s2 = (d in s2_hits) and (i in s2_hits[d])
            is_s3 = d == date(2026, 11, 7)
            is_s4 = (d == date(2026, 11, 9)) and (i in s4_hits)
            if is_s1:
                s1_vins.append(vin)
            if is_s3:
                s3_vins.append(vin)

            for seq, p in enumerate(PARAM_TEMPLATE, start=1):
                (pid, pcode, pname, station, param, unit, tgt, lsl, usl,
                 crit, nature, std, eq) = p
                rec_seq += 1
                record_id = f"R{rec_seq:06d}"
                ts = pass_time + timedelta(seconds=20 * seq)
                program_no = f"PRG-{pcode}-{pid}"
                op = operator
                sigma = max((usl - lsl) / 12.0, abs(tgt) * 0.005, 0.01)
                val = rng.gauss(tgt, sigma)
                status, err, judge = 'OK', None, '正常'

                if is_s1 and pid in ('MQ-01', 'MQ-03', 'MQ-06'):
                    val = {'MQ-01': usl * 1.08, 'MQ-03': usl * 1.20, 'MQ-06': usl * 1.05}[pid]
                    status, err = 'NOK', 'E-HIGH'
                    judge = '异常-色差超限' if pid == 'MQ-03' else '异常-膜厚超限'
                    gt_records['S1'].append(record_id)
                elif is_s2 and pid == 'MQ-10':
                    val = lsl * 0.80
                    status, err, judge = 'NOK', 'E-LOW', '异常-风速不足'
                    gt_records['S2'].append(record_id)
                elif is_s3 and pid in ('ZT-08', 'ZT-09', 'QC-04', 'QC-01'):
                    pos = s3_counter
                    s3_counter += 1
                    force_nok = pos in s3_nok_positions
                    if pid == 'ZT-08':
                        val = rng.gauss(tgt + (3.0 if force_nok else 0.8), 3.2)
                    elif pid == 'ZT-09':
                        val = rng.gauss(tgt + (2.5 if force_nok else 0.6), 2.6)
                    elif pid == 'QC-04':
                        val = rng.gauss(tgt + (0.18 if force_nok else 0.06), 0.14)
                    else:
                        val = rng.gauss(tgt + (4.0 if force_nok else 1.0), 5.5)
                    gt_records['S3'].append(record_id)
                    if force_nok:
                        val = usl * 1.03
                        status = 'NOK'
                        if pid == 'ZT-08':
                            err, judge = 'E-HIGH', '异常-炉温波动'
                        elif pid in ('ZT-09', 'QC-01'):
                            err, judge = 'E-HIGH', '异常-膜厚超限'
                        else:
                            err, judge = 'E-HIGH', '异常-附着力不足'
                elif is_s4 and pid in ('MQ-03', 'MQ-04'):
                    op = 'OP-1026'
                    if pid == 'MQ-03':
                        val, status, err, judge = 1.42, 'NOK', 'E-HIGH', '异常-色差超限'
                    else:
                        val, status, err, judge = 86.0, 'NOK', 'E-LOW', '异常-光泽不足'
                    gt_records['S4'].append(record_id)
                else:
                    if val < lsl:
                        status, err = 'NOK', 'E-LOW'
                        judge = '异常-低于下限'
                    elif val > usl:
                        status, err = 'NOK', 'E-HIGH'
                        judge = '异常-高于上限'
                    elif rng.random() < CFG['bg_nok_prob']:
                        status = 'NOK'
                        err = rng.choice(['E-LOW', 'E-HIGH', 'E-DEV'])
                        if err == 'E-LOW':
                            val = lsl - abs(rng.gauss(0, sigma))
                            judge = '异常-低于下限'
                        elif err == 'E-HIGH':
                            val = usl + abs(rng.gauss(0, sigma))
                            judge = '异常-高于上限'
                        else:
                            judge = '异常-偏离目标'

                val = f2(val, 3)
                if lsl == 0 and usl > 0 and val < 0:
                    val = 0.0
                if status == 'NOK':
                    defect_pool.append((vin, station, pname, pid, ts, judge))
                curve_seq = seq
                curve_id = f"CV-{d.strftime('%Y%m%d')}-{curve_seq:04d}-{rec_seq % 100000:05d}"
                keep_curve = (status == 'NOK') or (rng.random() < CFG['curve_sample_rate'])
                res_rows.append((record_id, vin, order_no, pcode, pname, station, pid, param,
                                 eq, ts.strftime('%Y-%m-%d %H:%M:%S'), val, tgt, lsl, usl,
                                 unit, status, err, seq, op, shift,
                                 curve_id if keep_curve else None, batch))
                if keep_curve:
                    if pid in ('OV-02', 'ZT-08', 'MQ-09', 'TS-04'):
                        ctype = 'OVEN_PMT'
                        peak, soak = f2(val, 1), f2(max(0.0, rng.gauss(25, 2)), 1)
                        rise, unif = f2(max(0.5, rng.gauss(6, 1)), 1), f2(abs(rng.gauss(3, 1.5)), 1)
                        film_mean, film_range = None, None
                    elif pid in ('ED-08', 'MQ-01', 'MQ-02', 'MQ-06', 'ZT-09', 'QC-01'):
                        ctype = 'FILM_THICKNESS'
                        peak, soak, rise, unif = None, None, None, None
                        film_mean, film_range = f2(val, 1), f2(abs(rng.gauss(3, 1)), 1)
                    elif pid in ('ZT-05', 'SJ-03'):
                        ctype = 'VISCOSITY'
                        peak, soak, rise, unif = None, None, None, None
                        film_mean, film_range = None, None
                    else:
                        ctype = 'PROCESS'
                        peak, soak, rise, unif = None, None, None, None
                        film_mean, film_range = None, None
                    dur = int(rng.gauss(600000, 30000)) + (rng.randint(30000, 90000) if status == 'NOK' else 0)
                    scatter = f2(abs(rng.gauss(0.9, 0.25)), 2) + (0.5 if status == 'NOK' else 0)
                    curve_rows.append((curve_id, record_id, ctype, peak, soak, rise, unif,
                                       film_mean, film_range, dur, f2(scatter, 2), judge))

    header_wo = ['order_no', 'vehicle_model', 'plan_date', 'plan_qty', 'shift', 'line_name', 'status']
    header_veh = ['vin', 'order_no', 'vehicle_model', 'config_name', 'color',
                  'produce_date', 'shift', 'paint_start_time', 'paint_end_time', 'vehicle_status']
    header_res = ['record_id', 'vin', 'order_no', 'process_code', 'process_name',
                  'station_code', 'point_id', 'param_name', 'equipment_id', 'ts',
                  'measure_value', 'target_value', 'lower_limit', 'upper_limit', 'unit',
                  'status_code', 'error_code', 'sample_seq', 'operator_id', 'shift',
                  'curve_id', 'batch_no']
    header_cv = ['curve_id', 'record_id', 'curve_type', 'pmt_peak_c', 'pmt_soak_min',
                 'heating_rate', 'uniformity_c', 'film_mean', 'film_range',
                 'duration_ms', 'scatter_6sigma', 'judge_result']
    r1 = csv_write('mes_work_order.csv', header_wo, wo_rows)
    r2 = csv_write('mes_vehicle.csv', header_veh, veh_rows)
    r3 = csv_write('mes_paint_param_result.csv', header_res, res_rows)
    r4 = csv_write('mes_paint_curve_feature.csv', header_cv, curve_rows)
    return dict(wo=r1, veh=r2, res=r3, curve=r4, gt=gt_records,
                s1_vins=s1_vins, s3_vins=s3_vins, defect_pool=defect_pool, days=days)


# ----------------------------------------------------------------------------
# 3. 设备时序数据（TDengine 宽表口径）
# ----------------------------------------------------------------------------
#: 宽表各列的标称基线 ``(均值, 标准差)``。量级取自 design.md §8.2 的示例行，
#: 按"排风/送风风机"这类离心风机的常见工况取值；不是实测，改这里就能全库换档。
TD_METRIC_BASE = {
    'temp_c':         (62.0, 2.5),    # 电机绕组/轴承座温度
    'bearing_index':  (1.82, 0.12),   # 语义待确认，见 findings[4]
    'bearing_temp_c': (48.0, 2.0),    # 轴承温度（普通风机/泵；EW/OE 见 TD_BEARING_BY_CLASS）
    'speed_rpm':      (985.0, 10.0),
    'vib_mm_s':       (3.10, 0.30),
    'unbalance_um':   (12.5, 1.2),
    'current_a':      (18.4, 1.0),
    'voltage_v':      (380.0, 3.0),
}

#: `temp_c` 的**语义随工段变**（P-TMP 双语义坑，findings[0]）：
#: 同一个列名在烘房是"炉温 145 ℃"，在前处理是"槽液 38 ℃"，在风机上是"电机绕组 62 ℃"。
#: 145 / 38 = 3.82，就是 §1.5 里那个比值 —— 单列混算必然错，必须 `GROUP BY system_kind`
#: （**不是** `device_class`：ASU 既可能是送风机也可能是烘房循环风机，按设备类型分组仍会混算）。
TD_TEMP_BY_KIND = {
    'OVEN':     (145.0, 4.0),    # 烘房/固化炉炉温
    'PRETREAT': (38.0, 2.0),     # 前处理槽液
    'TREAT':    (68.0, 3.0),     # 废气处理/换热
}

#: ``st_equip_metric`` 的列序 —— **必须**与 dict/ts_dictionary.json 的
#: ``super_tables["paint_ts.st_equip_metric"].columns`` 一致（改一处要改三处：
#: 这里、字典生成器、services/ts_tdengine.py 的取值顺序）。
TD_EQUIP_COLS = ['ts', 'temp_c', 'bearing_index', 'bearing_temp_c', 'speed_rpm',
                 'vib_mm_s', 'unbalance_um', 'current_a', 'voltage_v',
                 'run_state', 'quality']

#: 轴承温度按设备类别的基线（EW 高温风机 / OE 烘房排风机 / 其余旋转设备）
TD_BEARING_BY_CLASS = {
    'EW': (80.0, 2.0),
    'OE': (62.0, 2.0),
    'PE': (48.0, 2.0),
    'M12': (52.0, 2.0),
    'M16': (52.0, 2.0),
}

#: 生产班次窗口（与 POC 口径一致：A 06:00–14:00，B 14:30–22:30）
TD_SHIFTS = ((6.0, 14.0), (14.5, 22.5))
#: 停机时仍可测的列；``unbalance_um`` 转速为 0 时不可测 → NULL（不是 0）
TD_STOPPED_VALUE = {'temp_c': (35.0, 0.8), 'bearing_index': (0.30, 0.05),
                    'bearing_temp_c': (40.0, 1.5),
                    'speed_rpm': (0.0, 0.0), 'vib_mm_s': (0.15, 0.03),
                    'current_a': (0.40, 0.05), 'voltage_v': (380.0, 2.0)}

#: ``00_create_ddl.sql`` 的内容：3 个库 + 5 张超级表。
#:
#: 参数与 ``docs/tdengine_design.md`` §4.2 一致，且已在 TDengine **3.4.2.8** 实测通过。
#: 3.4.x 有两条硬约束（违反即 ``code=9753``）：
#:
#:   * ``KEEP         >= 3 * DURATION``
#:   * ``SS_KEEPLOCAL >= 3 * DURATION``（默认 ``525600m`` = 365 天，
#:     所以 ``DURATION > 121`` 的库**必须**显式写 ``SS_KEEPLOCAL``）
#:
#: REST ``/rest/sql`` 一次只接受一条语句，所以这里用列表而不用带注释的大字符串。
#: ``event_type`` 是 3.4 保留字，报警表用 ``event_kind``。
TD_DDL_STATEMENTS = [
    # ── 库：明细 / 小时汇总 / 日汇总 ──
    "CREATE DATABASE IF NOT EXISTS paint_ts PRECISION 'ms' DURATION 10 KEEP 365 "
    "VGROUPS 8 BUFFER 128 CACHEMODEL 'last_row' CACHESIZE 2 COMP 2 WAL_LEVEL 1 "
    "REPLICA 1 MAXROWS 4096 MINROWS 100 STT_TRIGGER 4",
    "CREATE DATABASE IF NOT EXISTS paint_ts_hourly PRECISION 'ms' DURATION 243 KEEP 730 "
    "VGROUPS 3 BUFFER 64 CACHEMODEL 'last_row' CACHESIZE 2 COMP 2 WAL_LEVEL 1 "
    "REPLICA 1 MAXROWS 4096 MINROWS 100 STT_TRIGGER 4 SS_KEEPLOCAL 730d",
    "CREATE DATABASE IF NOT EXISTS paint_ts_daily PRECISION 'ms' DURATION 1216 KEEP 3650 "
    "VGROUPS 1 BUFFER 32 CACHEMODEL 'last_row' CACHESIZE 1 COMP 2 WAL_LEVEL 1 "
    "REPLICA 1 MAXROWS 4096 MINROWS 100 STT_TRIGGER 4 SS_KEEPLOCAL 3650d",
    # ── paint_ts：设备测点宽表 ──
    "CREATE STABLE IF NOT EXISTS paint_ts.st_equip_metric ("
    "ts TIMESTAMP, temp_c FLOAT, bearing_index FLOAT, bearing_temp_c FLOAT, "
    "speed_rpm FLOAT, vib_mm_s FLOAT, unbalance_um FLOAT, current_a FLOAT, "
    "voltage_v FLOAT, run_state TINYINT, quality TINYINT) TAGS ("
    "area_code BINARY(24), area_name NCHAR(32), system_code BINARY(48), "
    "system_kind BINARY(16), device_code BINARY(48), device_name NCHAR(64), "
    "device_type BINARY(16), device_class BINARY(16), src_level TINYINT)",
    # ── paint_ts：环境测点 ──
    "CREATE STABLE IF NOT EXISTS paint_ts.st_env_metric ("
    "ts TIMESTAMP, temp_c FLOAT, humidity_pct FLOAT, pressure_pa FLOAT, "
    "pm_pct FLOAT, dew_point_c FLOAT, quality TINYINT) TAGS ("
    "area_code BINARY(24), area_name NCHAR(32), system_code BINARY(48), "
    "device_code BINARY(48), device_name NCHAR(64), point_position BINARY(24))",
    # ── paint_ts：报警事件（event_kind，不是 event_type）──
    "CREATE STABLE IF NOT EXISTS paint_ts.st_alarm_event ("
    "ts TIMESTAMP, event_kind TINYINT, alarm_code BINARY(32), alarm_level TINYINT, "
    "metric_code BINARY(24), metric_value FLOAT, threshold FLOAT, "
    "duration_ms BIGINT, message NCHAR(200)) TAGS ("
    "area_code BINARY(24), area_name NCHAR(32), system_code BINARY(48), "
    "device_code BINARY(48), device_name NCHAR(64), device_type BINARY(16), "
    "alarm_rule_id BINARY(24))",
    # ── 汇总库 ──
    "CREATE STABLE IF NOT EXISTS paint_ts_hourly.st_equip_hourly ("
    "ts TIMESTAMP, avg_val DOUBLE, max_val DOUBLE, min_val DOUBLE, "
    "std_val DOUBLE, p95_val DOUBLE, cnt INT, expect_cnt INT, "
    "run_ratio FLOAT) TAGS ("
    "area_code BINARY(24), area_name NCHAR(32), system_code BINARY(48), "
    "device_code BINARY(48), device_name NCHAR(64), device_type BINARY(16), "
    "metric_code BINARY(24), unit BINARY(16))",
    "CREATE STABLE IF NOT EXISTS paint_ts_daily.st_equip_daily ("
    "ts TIMESTAMP, avg_val DOUBLE, max_val DOUBLE, min_val DOUBLE, "
    "std_val DOUBLE, p95_val DOUBLE, cnt INT, expect_cnt INT, "
    "run_hours FLOAT, first_val DOUBLE, last_val DOUBLE) TAGS ("
    "area_code BINARY(24), area_name NCHAR(32), system_code BINARY(48), "
    "device_code BINARY(48), device_name NCHAR(64), device_type BINARY(16), "
    "metric_code BINARY(24), unit BINARY(16))",
]


def _sql_str(value):
    """TDengine 字符串字面量：单引号转义。"""
    return "'%s'" % str(value).replace('\\', '\\\\').replace("'", "\\'")


def _sql_num(value, nd=3):
    """TDengine 数值字面量；``None`` → ``NULL``（**不要**写成 0）。"""
    if value is None:
        return 'NULL'
    if isinstance(value, int):
        return str(value)
    return ('%.' + str(nd) + 'f') % value


def _load_td_registry():
    """读 TDengine 设备注册表。缺失时给出可执行的修复命令而不是抛栈。"""
    import json
    if not os.path.exists(TD_REGISTRY):
        raise SystemExit(
            '缺少 TDengine 设备注册表：%s\n'
            '先生成：python tools/gen_tdengine_dictionary.py' % TD_REGISTRY)
    with open(TD_REGISTRY, encoding='utf-8') as f:
        reg = json.load(f)
    if not reg.get('items'):
        raise SystemExit('注册表 %s 里没有 items' % TD_REGISTRY)
    return reg


def _td_anomaly(item, dt, col, val, rr, day_index):
    """在正常基线上叠加演示用异常段（与故事线/巡检正样本对齐）。"""
    if val is None:
        return val
    uid = str(item.get('physical_key') or '').replace('|', '/')
    md = dt.strftime('%m-%d')
    minute = dt.hour * 60 + dt.minute
    phase = minute

    # S2：面漆排风机 EAU103 叶轮积漆 → VIB/UNB 抖动
    if uid == 'SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1' and md == '08-09' and 600 <= minute < 720:
        if col == 'vib_mm_s':
            val += 1.2 * math.sin(phase / 2.0) + rr.gauss(0, 0.35)
        elif col == 'unbalance_um':
            val += 4.0 * math.sin(phase / 2.0) + rr.gauss(0, 1.0)
    # S3：中涂烘房 EW101 轴承温度异常抖动 + 尖峰
    if uid == 'HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1' and md == '08-10' and 840 <= minute < 930:
        if col == 'bearing_temp_c':
            val += 2.5 * math.sin(phase / 1.2) + rr.gauss(0, 0.8)
            if 890 <= minute < 895:
                val += 15.0
    # S4：前处理泵 PE201PP101 电流骤降 + 单点毛刺（空转/野值）
    if uid == 'ED01/ED01-RCP02-VSE01/PE201PP101' and md == '08-11' and 480 <= minute < 540:
        if col == 'current_a':
            val = 3.5 + rr.gauss(0, 0.4) if minute < 520 else 35.0 + rr.gauss(0, 1.0)
    # S5：面漆排风机 EAU102 轴承温度在整个生成窗口内缓升
    if uid == 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1':
        if col == 'bearing_temp_c':
            val = 55.0 + day_index * 3.0 + 0.5 * math.sin(phase / 60.0) + rr.gauss(0, 0.4)
    # SPEED 控制振荡：套色送风机 ASU603
    if uid == 'SPTS01/SPTS01-MCP-VSE01/ASU603FAN061_MA1' and md == '08-12' and 540 <= minute < 660:
        if col == 'speed_rpm':
            val += 60.0 * math.sin(phase / 1.5) + rr.gauss(0, 8.0)
    # 单点野值：面漆排风机 EAU101 VIB 09:30
    if uid == 'SPMT02/SPMT02-RCP01-VSE01/EAU101FAN061_MA1' and md == '08-13' and minute == 570:
        if col == 'vib_mm_s':
            val += 6.0
    return val


def _td_row(item, ts_ms, rr, drift, day_index=0):
    """造一行宽表数据。返回与 :data:`TD_EQUIP_COLS` 等长的值列表。"""
    row = {'ts': ts_ms // 1000 * 1000}
    dt = datetime.fromtimestamp(ts_ms / 1000)
    hour = dt.hour + dt.minute / 60.0
    running = any(lo <= hour < hi for lo, hi in TD_SHIFTS)
    is_rotating = item.get('device_type') in ('FAN', 'PUMP')
    for col in TD_EQUIP_COLS[1:-2]:                 # 跳过 ts / run_state / quality
        fill_bearing = col == 'bearing_temp_c' and is_rotating
        if col not in item['columns'] and not fill_bearing:
            row[col] = None                          # 该设备没这个测点 → NULL
            continue
        if col == 'bearing_temp_c':
            mean, sd = TD_BEARING_BY_CLASS.get(item.get('device_class'), (48.0, 2.0))
        else:
            mean, sd = TD_METRIC_BASE[col]
        if col == 'temp_c':                          # P-TMP 双语义：按工段换量程
            mean, sd = TD_TEMP_BY_KIND.get(item.get('system_kind'), (mean, sd))
        if not running:
            if col == 'temp_c':
                row[col] = max(mean - 12.0 + rr.gauss(0, 1.0), 5.0)
            else:
                base = TD_STOPPED_VALUE.get(col)
                row[col] = None if base is None else base[0] + rr.gauss(0, base[1])
            continue
        val = mean + math.sin((hour - 6) / 16 * math.pi) * sd + rr.gauss(0, sd)
        if col == 'temp_c':
            val += drift                             # 长期漂移（演示趋势告警用）
        val = _td_anomaly(item, dt, col, val, rr, day_index)
        if col in ('vib_mm_s', 'unbalance_um', 'current_a', 'bearing_index', 'bearing_temp_c'):
            val = max(val, 0.0)
        row[col] = val
    row['run_state'] = 1 if running else 0
    # quality=2 表示"该设备的轴承测点语义待确认"（findings[4]），不是坏数据
    row['quality'] = 2 if 'bearing_index' in item['columns'] else 0
    return row


def gen_tdengine_timeseries():
    """生成 TDengine 建子表 + 宽表 INSERT 脚本，返回 [(path, 项数, 说明)]。

    形状是**宽表**：一行 = 一台设备一个时刻，测点是**列**不是 tag。

    | 维度 | 口径 |
    |---|---|
    | 行 | 一台设备一个时刻 |
    | 测点 | 列（temp_c / speed_rpm / vib_mm_s …） |
    | 系列数 | 100 张子表 |
    | 1 天行数 | 100 × 1440 = 144,000 |

    取一台设备的“温度+转速+振动”在宽表里就是一行三个列，
    不用先扫多个 series 再 pivot —— 这是宽表在设备诊断场景的主要收益。
    """
    reg = _load_td_registry()
    items = reg['items']
    interval_ms = CFG['td_interval_sec'] * 1000
    if CFG['td_interval_sec'] not in TS_CADENCE:
        raise SystemExit('CFG["td_interval_sec"] 不在 TS_CADENCE 白名单内')
    n_days = CFG['td_days']
    rng_td = random.Random(CFG['seed'] ^ 0x7D)      # 与 POC 口径的 rng 隔离

    ddl = ['-- 由 poc_demo_data/generate_data.py 生成，勿手改',
           '-- 100 张子表，TAGS 顺序与 paint_ts.st_equip_metric 定义一致',
           '-- 前置：先跑 00_create_ddl.sql（建库 + 超级表）；换库名请同步',
           '--       services/ts_tdengine.py 的 JAC_TDENGINE_DATABASE',
           '']
    for sub in sorted(items):
        tags = ', '.join(
            _sql_num(t) if isinstance(t, int) else _sql_str(t)
            for t in items[sub]['tags'])
        ddl.append('CREATE TABLE IF NOT EXISTS paint_ts.%s USING '
                   'paint_ts.st_equip_metric TAGS (%s);' % (sub, tags))
    out = []

    # ── 00：库 + 超级表（必须先于 01 执行）──
    ddl00_path = os.path.join(TD_DIR, '00_create_ddl.sql')
    with open(ddl00_path, 'w', encoding='utf-8') as f:
        f.write('-- 由 poc_demo_data/generate_data.py 生成，勿手改\n'
                '-- 3 个库 + 5 张超级表；REST /rest/sql 一次一条，按顺序逐条执行\n')
        for stmt in TD_DDL_STATEMENTS:
            f.write(stmt + ';\n')
    out.append((ddl00_path, len(TD_DDL_STATEMENTS), 'DDL'))

    ddl_path = os.path.join(TD_DIR, '01_create_subtables.sql')
    with open(ddl_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(ddl) + '\n')
    out.append((ddl_path, len(items), '子表'))

    # ── INSERT：按子表分片写文件，每条语句 ≤ td_rows_per_stmt 行 ──
    # 数据终点仍是 CFG['start']，向前回溯 n_days-1 天
    start_day = CFG['start'] - timedelta(days=n_days - 1)
    total_rows = 0
    file_no = 0
    chunk = []
    for idx, sub in enumerate(sorted(items)):
        item = items[sub]
        rr = random.Random('%s-%s' % (CFG['seed'], sub))
        # 每台设备一个一致的漂移量：让趋势图上有分化，但同一台设备跨天连续
        drift = rr.uniform(-0.5, 6.0) if 'temp_c' in item['columns'] else 0.0
        rows = []
        for day_i in range(n_days):
            d = start_day + timedelta(days=day_i)
            t0 = datetime.combine(d, datetime.min.time())
            for m in range(24 * 60):
                ts_ms = int((t0 + timedelta(minutes=m)).timestamp() * 1000)
                rows.append(_td_row(item, ts_ms, rr, drift * (day_i + 1) / n_days, day_i))
        per_stmt = CFG['td_rows_per_stmt']
        for i in range(0, len(rows), per_stmt):
            body = ' '.join('(%s)' % ', '.join(
                _sql_num(r[c]) for c in TD_EQUIP_COLS)
                for r in rows[i:i + per_stmt])
            chunk.append('INSERT INTO paint_ts.%s VALUES %s;' % (sub, body))
        total_rows += len(rows)

        # 每 td_tables_per_file 张子表一个文件，避免单文件过大导致 taos CLI 吃不下
        if (idx + 1) % CFG['td_tables_per_file'] == 0 or idx == len(items) - 1:
            file_no += 1
            path = os.path.join(TD_DIR, '02_insert_equip_%02d.sql' % file_no)
            head = ('-- 第 %d 批：%d 张子表 × %d 天 × %d 行/天\n'
                    '-- 批内已按 ts 升序（§8.2 硬性要求）\n'
                    % (file_no, min(CFG['td_tables_per_file'], len(items)),
                       n_days, 24 * 60))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(head + '\n'.join(chunk) + '\n')
            out.append((path, len(chunk), '语句'))
            chunk = []

    verify = [
        '-- 灌入验收（§12.3）：每一行都必须给出期望值，不能只看"有没有报错"',
        '-- 1) 子表数 = %d' % len(items),
        "SELECT COUNT(*) AS n_subtables FROM information_schema.ins_tables "
        "WHERE db_name='paint_ts' AND stable_name='st_equip_metric';",
        '-- 2) 总行数 = %d（%d 表 × %d 天 × 1440 行/天）' % (total_rows, len(items), n_days),
        'SELECT COUNT(*) AS n_rows FROM paint_ts.st_equip_metric;',
        '-- 3) 每表行数必须都是 %d，出现 0 说明该设备没写进去' % (n_days * 1440),
        'SELECT tbname, COUNT(*) AS n FROM paint_ts.st_equip_metric '
        'PARTITION BY tbname;',
        '-- 4) 停机时段 unbalance_um 必须是 NULL 而不是 0（0 会污染 AVG）',
        'SELECT COUNT(*) AS n_zero_unbalance FROM paint_ts.st_equip_metric '
        'WHERE run_state = 0 AND unbalance_um = 0;',
        '-- 5) device_code 不唯一：子表才是实体（findings[1]）。'
        '必须读元数据表，'
        '在超级表上 COUNT(DISTINCT tbname) 会被当成普通列行数',
        "SELECT tag_value AS device_code, COUNT(*) AS n_subtables "
        "FROM information_schema.ins_tags WHERE db_name='paint_ts' "
        "AND stable_name='st_equip_metric' AND tag_name='device_code' "
        "GROUP BY tag_value HAVING COUNT(*) > 1;",
        '-- 6) P-TMP 双语义：必须按 system_kind 分组，否则均值无意义（findings[0]）',
        '--    期望：OVEN ≈145、PRETREAT ≈38，比值 ≈3.8 —— 混算后的全局均值是伪值',
        'SELECT system_kind, AVG(temp_c) AS avg_t, MIN(temp_c) AS min_t, '
        'MAX(temp_c) AS max_t FROM paint_ts.st_equip_metric '
        'WHERE run_state = 1 GROUP BY system_kind ORDER BY avg_t DESC;',
    ]
    vpath = os.path.join(TD_DIR, '03_verify_counts.sql')
    with open(vpath, 'w', encoding='utf-8') as f:
        f.write('\n'.join(verify) + '\n')
    out.append((vpath, sum(1 for ln in verify if ln.startswith('SELECT')), '校验项'))
    return out, total_rows


# ----------------------------------------------------------------------------
# 4. 质量事件：缺陷 / SPC 判异 / IQC / 整改 / 追溯 / 画像 / 健康度
# ----------------------------------------------------------------------------

#: 画像指标统计窗口（天）。服务端 services/supplier_score.py 用同一窗口，两侧结果必须一致。
SCORE_WINDOW_DAYS = 28
#: 画像快照日（周快照 3 期）
PROFILE_SNAPS = [date(2026, 10, 26), date(2026, 11, 2), date(2026, 11, 9)]

_SPEC_BY_MAT = {}
for (_m, _c, _n, _u, _ch, _lsl, _usl, _tgt, _cr, _sn, _f) in METRIC_SPECS:
    _SPEC_BY_MAT.setdefault(_m, {})[_c] = dict(lsl=_lsl, usl=_usl, target=_tgt)

#: 直接下级（穿透评分用）
CHILDREN = {}
for _c, _x in SUPPLIER_EXTRA.items():
    if _x['parent']:
        CHILDREN.setdefault(_x['parent'], []).append(_c)
for _c in SUPPLIER_EXTRA:
    CHILDREN.setdefault(_c, [])


def _cpk(values, lsl, usl):
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    s = math.sqrt(var)
    if s <= 0:
        return None
    return min((usl - mean) / (3 * s), (mean - lsl) / (3 * s))


def supplier_metrics(code, snap, facts):
    """按 28 天窗口聚合单个供应商的六维指标（与服务端 SQL 口径一致）。"""
    lo = snap - timedelta(days=SCORE_WINDOW_DAYS - 1)
    m = {}

    # ── 来料质量 ──
    iqc = [r for r in facts['iqc'] if r[1] == code and lo <= date.fromisoformat(r[21]) <= snap]
    if iqc:
        lots = {}
        for r in iqc:
            lots[r[4]] = lots.get(r[4], True) and (r[17] == '合格')
        m['iqc_pass_rate'] = sum(1 for ok in lots.values() if ok) / len(lots) * 100
        n_units = sum(r[8] for r in iqc) or 1
        m['iqc_ppm'] = sum(r[10] for r in iqc) / n_units * 1e6
        m['iqc_critical_cnt'] = len({r[4] for r in iqc if r[11] == '致命'})
        m['iqc_repeat_rate'] = sum(1 for r in iqc if r[19]) / len(iqc) * 100

    # ── 过程能力 ──
    groups = {}
    for r in facts['sample']:
        if r[1] != code:
            continue
        d = r[8].date() if isinstance(r[8], datetime) else r[8]
        if not (lo <= d <= snap):
            continue
        groups.setdefault((r[2], r[4]), []).append(float(r[7]))
    if groups:
        cpks, red, judge, ok_cnt = [], 0, 0, 0
        for (mat, metric), values in groups.items():
            spec = _SPEC_BY_MAT.get(mat, {}).get(metric)
            if not spec:
                continue
            red += sum(1 for v in values if v < spec['lsl'] or v > spec['usl'])
            mean = sum(values) / len(values)
            var = sum((v - mean) ** 2 for v in values) / max(len(values) - 1, 1)
            s = math.sqrt(var)
            judge += sum(1 for v in values if s > 0 and abs(v - mean) > 3 * s)
            c = _cpk(values, spec['lsl'], spec['usl'])
            if c is not None:
                cpks.append(c)
                if c >= 1.33:
                    ok_cnt += 1
        if cpks:
            m['cpk_min'] = min(cpks)
            m['cpk_ok_pct'] = ok_cnt / len(cpks) * 100
        m['spc_red'] = red
        m['spc_judge'] = judge

    # ── 交付表现 ──
    dlv = [r for r in facts['delivery'] if r[1] == code
           and lo <= date.fromisoformat(r[8]) <= snap]
    if dlv:
        n = len(dlv)
        m['otd_rate'] = sum(1 for r in dlv if r[9] <= 0) / n * 100
        m['avg_delay_days'] = sum(r[9] for r in dlv) / n
        tot_order = sum(r[5] for r in dlv) or 1
        m['shortage_rate'] = sum(r[10] for r in dlv) / tot_order * 100

    # ── 整改闭环（供应商责任单，含 MES + 平台归档）──
    rw = [r for r in facts['rw'] if r[5] == code and date.fromisoformat(r[9][:10]) <= snap]
    if rw:
        closed = [r for r in rw if r[13] == '已闭环']
        m['rw_close_rate'] = len(closed) / len(rw) * 100
        m['rw_overdue'] = sum(1 for r in rw if r[13] != '已闭环'
                              and r[11] and date.fromisoformat(r[11]) < snap)
        m['rw_8d_ontime_rate'] = (
            sum(1 for r in closed if r[12] and r[8] and r[12] <= r[8]) / len(closed) * 100
        ) if closed else 100.0
        srcs = {}
        for r in rw:
            srcs[r[1]] = srcs.get(r[1], 0) + 1
        m['rw_recurrence'] = sum(1 for v in srcs.values() if v > 1)

    # ── 体系准入 ──
    x = SUPPLIER_EXTRA[code]
    m['cert_days_left'] = (date.fromisoformat(x['cert_expiry']) - snap).days
    audits = [a for a in facts['audit'] if a[1] == code and date.fromisoformat(a[4]) <= snap]
    if audits:
        latest = max(audits, key=lambda a: a[4])
        m['audit_score'] = float(latest[6])
    else:
        m['audit_score'] = x['audit_score']
    m['access_score'] = float(
        score_engine.DEFAULT_CONFIG['access_levels'][x['access_level']]
    )
    return m


def supplier_veto(code, snap, facts):
    """一票否决判定，与服务端规则一致。"""
    x = SUPPLIER_EXTRA[code]
    if date.fromisoformat(x['cert_expiry']) < snap:
        return '资质证书已失效（%s）' % x['cert_expiry']
    lo = snap - timedelta(days=SCORE_WINDOW_DAYS - 1)
    if any(r[1] == code and r[11] == '致命' and lo <= date.fromisoformat(r[21]) <= snap
           for r in facts['iqc']):
        return '统计窗口内出现致命缺陷'
    audits = [a for a in facts['audit'] if a[1] == code
              and date.fromisoformat(a[4]) <= snap and a[11] == '有条件通过' and a[12]]
    if any(date.fromisoformat(a[12]) < snap for a in audits):
        return '重大不符合项纠正措施逾期未闭环（%s）' % max(a[12] for a in audits)
    return None


DEFECT_CODE = {
    '异常-色差超限': 'D-COL', '异常-膜厚超限': 'D-SAG', '异常-风速不足': 'D-ORO',
    '异常-炉温波动': 'D-ADH', '异常-附着力不足': 'D-ADH', '异常-光泽不足': 'D-GLS',
    '异常-低于下限': 'D-SAG', '异常-高于上限': 'D-SAG', '异常-偏离目标': 'D-PRT',
    '异常-颗粒': 'D-PRT', '异常-流挂': 'D-SAG', '异常-缩孔': 'D-CRA',
    '异常-针孔': 'D-PIN', '异常-发花': 'D-BLM', '异常-密封不良': 'D-SEAL',
}


def gen_quality(prod, sup_facts=None):
    days = prod['days']
    defect_rows, spc_rows, iqc_rows, rw_rows, tr_rows = [], [], [], [], []
    health_rows, profile_rows = [], []
    facts = dict(sup_facts or {'sample': [], 'delivery': [], 'audit': []})
    p_map = {p[0]: p for p in PARAM_TEMPLATE}

    # ---- 缺陷事件（故事专属缺陷优先，背景缺陷补足 160 条）----
    qe = 0
    story_judges = {
        '异常-色差超限', '异常-膜厚超限', '异常-风速不足', '异常-炉温波动',
        '异常-附着力不足', '异常-光泽不足',
    }
    story_defects = [x for x in prod['defect_pool'] if x[5] in story_judges]
    other_defects = [x for x in prod['defect_pool'] if x[5] not in story_judges]
    for (vin, station, part, point_id, ts, judge) in (story_defects + other_defects)[:160]:
        qe += 1
        code = DEFECT_CODE.get(judge, 'D-PRT')
        sev = '严重' if code in ('D-ADH', 'D-COL') else ('一般' if code in ('D-SAG', 'D-ORO') else '轻微')
        defect_rows.append((f'QE{qe:04d}', vin, station, part, part, code,
                            f'{part}{judge.replace("异常-", "")}（模拟记录）',
                            '在线检测', sev, ts.strftime('%Y-%m-%d %H:%M'), '返修',
                            None, '已关闭'))
    # 背景缺陷（涂装常见缺陷）
    for _ in range(30):
        qe += 1
        d = rng.choice(days)
        vin = f"LJ1S800P26M{rng.randint(1, 52 * len(days)):06d}"
        part, code, desc = rng.choice([
            ('面漆', 'D-PRT', '漆膜颗粒（模拟记录）'),
            ('面漆', 'D-ORO', '桔皮（模拟记录）'),
            ('中涂', 'D-CRA', '缩孔（模拟记录）'),
            ('面漆', 'D-PIN', '针孔（模拟记录）'),
            ('中涂', 'D-BLM', '发花（模拟记录）'),
            ('密封', 'D-SEAL', '密封不良（模拟记录）'),
        ])
        station = 'MQ-BOOTH-01' if code in ('D-PRT', 'D-ORO', 'D-PIN') else \
            ('ZT-BOOTH-01' if code in ('D-CRA', 'D-BLM') else 'RW-BOOTH-01')
        defect_rows.append((f'QE{qe:04d}', vin, station, part, part, code, desc,
                            '下线评审', '轻微',
                            datetime.combine(d, datetime.min.time()).strftime('%Y-%m-%d 16:%M'),
                            '返修', None, '已关闭'))

    # ---- SPC 判异事件 ----
    spc = 0

    def spc_add(point, rule, t, val, lcl, cl, ucl, level, vin, disp):
        nonlocal spc
        spc += 1
        p = p_map[point]
        spc_rows.append((f'SPC-{spc:03d}', point, p[4], 'I-MR', rule,
                         t.strftime('%Y-%m-%d %H:%M'), val, lcl, cl, ucl, level, vin, disp))

    # S1：11-03 面漆色漆/膜厚/色差判异
    t0 = datetime(2026, 11, 3, 10, 5)
    for j, pt in enumerate(['MQ-01', 'MQ-03', 'MQ-06']):
        p = p_map[pt]
        spc_add(pt, '连续7点位于中心线同侧', t0 + timedelta(minutes=5 * j),
                p[7] + (p[8] - p[7]) * 0.85, p[7], p[6], p[8], '判异',
                prod['s1_vins'][j] if j < len(prod['s1_vins']) else prod['s1_vins'][0],
                f'触发整改工单 RW{j + 1:03d}')
    for j, vin in enumerate(prod['s1_vins'][:12]):
        p = p_map['MQ-03']
        spc_add('MQ-03', '单点超上限', t0 + timedelta(minutes=j + 1),
                f2(rng.gauss(1.72, 0.06)), p[7], p[6], p[8], '红灯', vin, '在线拦截')
    # S3：11-07 中涂 PMT 漂移
    p = p_map['ZT-08']
    spc_add('ZT-08', '连续7点上升', datetime(2026, 11, 7, 9, 40),
            146.2, 135, 140, 145, '判异', None, '触发整改工单 RW004')
    # 背景预警
    generic_pts = [x[0] for x in PARAM_TEMPLATE]
    for _ in range(14):
        d = rng.choice(days)
        pt = rng.choice(generic_pts)
        p = p_map[pt]
        tgt = p[6]
        spc_add(pt, rng.choice(['2/3点接近控制限', '连续5点同侧']),
                datetime.combine(d, datetime.min.time()) + timedelta(hours=rng.randint(7, 21)),
                f2(tgt + (p[8] - p[7]) * rng.uniform(0.18, 0.28)),
                p[7], tgt, p[8], '预警', None, '持续关注')

    # ---- IQC 来料检验（14 家 × 13 周）----
    iqc = 0
    spec_by_mat = {}
    for (m, code, name, unit, chart, lsl, usl, tgt, crit, n, freq) in METRIC_SPECS:
        spec_by_mat.setdefault(m, []).append((name, str(tgt), str(lsl), str(usl)))
    generic_items = [('外观', '无缺陷', None, None), ('色差', '合格', None, None)]

    def _items_of(mat_no):
        items = list(spec_by_mat.get(mat_no) or [])
        if not items:
            items = generic_items
        return items[:3]

    iqc_week0 = date(2026, 8, 17)
    for (code, name, lv, cat, loc, score, contact) in SUPPLIERS:
        mats = sorted({m[1] for m in MATERIALS if m[0] == code and (m[4] in ('A', 'B'))})
        take = 2 if SUPPLIER_EXTRA[code]['critical'] else 1
        for mat_no in mats[:take]:
            items = _items_of(mat_no)
            for d in days:
                lot_no = f'{code.replace("SUP-", "")}-{d:%m%d}'
                lot_size = rng.randint(600, 2000)
                sample_size = 8
                story_bad = (code == 'SUP-T2-002' and mat_no == 'BOM-MQ1-101'
                             and date(2026, 10, 26) <= d <= date(2026, 11, 3))
                story_repeat = (code == 'SUP-T1-003' and mat_no == 'BOM-MQ-001'
                                and date(2026, 10, 27) <= d <= date(2026, 11, 5))
                if story_bad and d == date(2026, 11, 3):
                    lot_no = 'LOT-MQ-2610-B'
                lot_defects = []
                for (item, std, lo, hi) in items:
                    if item in ('施工黏度', '色浆施工黏度'):
                        if story_bad:
                            span = (d - date(2026, 10, 26)).days / 8.0
                            val = f2(46.0 + 12.0 * span + rng.gauss(0, 0.8), 1)
                            good = float(val) <= 55
                        else:
                            val = f2(rng.uniform(41, 53), 1)
                            good = True
                    elif item in ('固体分', '电泳固体分'):
                        val = f2(rng.gauss(50 if item == '固体分' else 19,
                                          0.6 if item == '固体分' else 0.25), 2)
                        good = float(lo) <= float(val) <= float(hi)
                    elif item in ('游离碱', '磷化总酸', '细度', '过滤压差', '电泳pH'):
                        val = f2(rng.gauss(float(std), max(abs(float(std)) * 0.03, 0.05)), 2)
                        good = True
                    elif item in ('外观', '色差'):
                        val, good = '合格', True
                    else:
                        val, good = '合格', True
                    lot_defects.append((item, std, lo, hi, val, good))
                lot_bad = any(not x[5] for x in lot_defects)
                if not lot_bad and rng.random() < 0.05:
                    idx = rng.randrange(len(lot_defects))
                    it, sd, lo_, hi_, vl, _ = lot_defects[idx]
                    lot_defects[idx] = (it, sd, lo_, hi_, vl, False)
                    lot_bad = True
                for (item, std, lo, hi, val, good) in lot_defects:
                    iqc += 1
                    row_bad = (lot_bad and not good) or (lot_bad and item in ('施工黏度', '色浆施工黏度'))
                    defect_qty = rng.randint(4, 18) if row_bad else 0
                    level = ('致命' if (story_bad and d == date(2026, 11, 3)
                                       and item in ('施工黏度', '色浆施工黏度'))
                             else '严重' if row_bad else ('轻微' if rng.random() < 0.1 else None))
                    repeat = 1 if (story_bad and item in ('施工黏度', '色浆施工黏度')) or \
                        (story_repeat and item == '固体分') else 0
                    iqc_rows.append((
                        f'IQC-{iqc:05d}', code, mat_no,
                        next((m[2] for m in MATERIALS if m[1] == mat_no), mat_no),
                        lot_no, name, item,
                        '加严' if repeat else '来料', lot_size, sample_size, defect_qty, level,
                        'GB/T 2828.1 AQL1.0', std, lo, hi, val,
                        '合格' if not lot_bad else '不合格',
                        '接收' if not lot_bad else ('退货' if story_bad or story_repeat else '让步接收'),
                        repeat, rng.choice(['QC-01', 'QC-02', 'QC-03']),
                        d.isoformat(),
                    ))

    # ---- 整改闭环工单 ----
    rw_rows = [
        ('RW001', 'SPC判异', 'MQ-01/MQ-03/MQ-06 面漆膜厚与色差连续7点同侧，24 台车超限',
         '质量部', '李工', None, '内部', None, None, '2026-11-03 10:30',
         '锁定批次 LOT-MQ-2610-B，全检在库色漆', '2026-11-04', '2026-11-04',
         '已闭环', '批次隔离 480 桶，复检合格', '是'),
        ('RW002', 'SPC判异', 'MQ-03 色差 ΔE 同批次超上限', '质量部', '李工', None, '内部', None, None,
         '2026-11-03 10:40', '与 RW001 合并处理', '2026-11-04', '2026-11-04', '已闭环', '合并', '是'),
        ('RW003', '缺陷', '11-03 A班 24 台车面漆膜厚/色差超限拦截返修', '生产部', '王班长', None, '内部', None, None,
         '2026-11-03 11:00', '返修并复测膜厚/色差，追溯同批次车身', '2026-11-04', '2026-11-04',
         '已闭环', '24 台全部返修合格', '是'),
        ('RW004', 'SPC判异', 'ZT-08 中涂 PMT 连续7点上升，疑似 EW101 轴承磨损',
         '设备部', '陈工', None, '内部', None, None, '2026-11-07 10:00',
         'EW101 停线检查轴承与风道，复核炉温均匀性', '2026-11-08', '2026-11-08',
         '已闭环', '轴承磨损确认，更换后炉温均匀性恢复 ±5℃', '是'),
        ('RW005', '缺陷', '11-05 面漆桔皮 8 例，EAU103 叶轮积漆', '设备部', '陈工', None, '内部', None, None,
         '2026-11-05 15:20', '清理叶轮并复测动平衡，建立排风机清漆周期', '2026-11-05', '2026-11-05',
         '已闭环', '清叶轮后断面风速恢复 0.30 m/s，桔皮无复发', '是'),
        ('RW006', '缺陷', '11-09 B班 光泽/色差异常 5 台，新员工闪干与换色清线不当', '生产部', '王班长', None, '内部', None, None,
         '2026-11-09 16:00', 'OP-1026 再培训，闪干段加装时间联锁',
         '2026-11-12', '2026-11-11', '已闭环', '培训考核通过，联锁后无复发', '是'),
        ('RW007', '预测维护', 'EAU102 轴承温度由 62℃ 缓升至 78℃', '设备部', '陈工', None, '内部', None, None,
         '2026-11-10 08:30', '安排 11-13 夜班更换轴承', '2026-11-13', None,
         '进行中', None, '否'),
        ('RW008', 'SPC判异', '色漆批次 LOT-MQ-2610-B 施工黏度 58s 超上限 55s',
         '采购部', '钱经理', 'SUP-T2-002', '供应商', 'D4', '2026-11-10',
         '2026-11-03 11:10', '要求 T2 苏州颜料提交 8D，核查色浆细度与溶剂配比',
         '2026-11-08', '2026-11-07', '已闭环', '供应商回复调整溶剂配比，附复验报告', '是'),
        ('RW101', '供应商', '色浆细度连续 3 批超上限，施工黏度同步上升',
         '采购部', '周采购', 'SUP-T2-002', '供应商', 'D5', '2026-10-20',
         '2026-10-02 09:20', '要求提交 8D 并现场验证研磨工艺',
         '2026-10-18', None, '进行中', None, '否'),
        ('RW102', '供应商', '色漆固体分重复不合格', '采购部', '周采购',
         'SUP-T1-003', '供应商', 'D3', '2026-11-05', '2026-10-12 14:00',
         '要求全检在库并提交 8D，核查溶剂添加量', '2026-11-04', None, '进行中', None, '否'),
        ('RW103', '供应商', '电泳漆固体分偏低 3 批', '采购部', '周采购',
         'SUP-T1-001', '供应商', 'D8', '2026-09-30', '2026-09-10 10:10',
         '调整投料比例并复验', '2026-09-28', '2026-09-27', '已闭环', '复验 18.6-19.4%', '是'),
        ('RW104', '供应商', '中涂漆黏度波动超差 2 批', '采购部', '周采购',
         'SUP-T1-002', '供应商', 'D8', '2026-08-30', '2026-08-12 11:00',
         '调整溶剂配比并加装在线黏度计', '2026-08-28', '2026-08-28', '已闭环', '黏度 42-48s', '是'),
        ('RW105', '供应商', '清漆光泽偏低导致返修', '采购部', '孙采购',
         'SUP-T1-004', '供应商', 'D8', '2026-09-20', '2026-09-02 09:00',
         '锁定树脂牌号并复验', '2026-09-18', '2026-09-19', '已闭环', '光泽 90-94 GU', '是'),
        ('RW106', '供应商', '磷化剂总酸波动偏大', '采购部', '周采购',
         'SUP-T1-006', '供应商', 'D8', '2026-10-10', '2026-09-25 15:30',
         '更换原料批次并加严抽检', '2026-10-08', '2026-10-08', '已闭环', '总酸 21-23pt', '是'),
        ('RW107', '供应商', '包装桶内壁污染导致颗粒', '采购部', '刘采购',
         'SUP-T3-001', '供应商', 'D8', '2026-10-25', '2026-10-08 10:40',
         '增加清洗工序', '2026-10-22', '2026-10-21', '已闭环', '连续 5 批无污染', '是'),
        ('RW108', '供应商', '过滤棉压差偏高', '采购部', '孙采购',
         'SUP-T3-003', '供应商', 'D8', '2026-10-05', '2026-09-18 09:30',
         '更换滤材规格', '2026-10-03', '2026-10-03', '已闭环', '压差 ≤300Pa', '是'),
        ('RW109', '供应商', '密封胶附着力不足批量返工', '采购部', '刘采购',
         'SUP-T3-004', '供应商', 'D8', '2026-09-15', '2026-08-28 16:20',
         '调整基料配方', '2026-09-12', '2026-09-12', '已闭环', '连续 3 批附着力合格', '是'),
    ]

    # ---- 追溯链路 ----
    tr_rows = [
        ('TR001', '反向', '面漆膜厚/色差超限（11-03）', '色漆', 'LOT-MQ-2610-B',
         '芜湖雅涂工业涂料（模拟）', '苏州颜料化工（模拟）', '江苏化工物流（模拟）',
         'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1',
         '施工黏度 58s 超上限 55s', '色浆溶剂配比偏高导致施工黏度上升，同参数下膜厚与色差超限', '已确认'),
        ('TR002', '正向', prod['s1_vins'][0] if prod['s1_vins'] else 'LJ1S800P26M000001',
         '色漆', 'LOT-MQ-2610-B', '芜湖雅涂工业涂料（模拟）', '苏州颜料化工（模拟）',
         '江苏化工物流（模拟）', 'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1',
         '膜厚/色差超限', '关联 VIN 24 台，全部拦截返修', '已确认'),
        ('TR003', '反向', '面漆桔皮（11-05）', '色漆', 'LOT-MQ-2610-C',
         '芜湖雅涂工业涂料（模拟）', '苏州颜料化工（模拟）', '铜陵过滤材料（模拟）',
         'SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1',
         '断面风速下降至 0.20m/s', '排风机叶轮积漆导致风量不足，与来料无关', '已确认'),
        ('TR004', '反向', '中涂 PMT 波动/附着力不足（11-07）', '中涂漆', 'LOT-ZT-2609-A',
         '合肥科涂新材料（模拟）', '宁波树脂科技（模拟）', '上海包装材料（模拟）',
         'HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1',
         '轴承温度上升、炉温均匀性超差', 'EW101 轴承磨损导致循环风不足，炉温均匀性破坏', '已确认'),
        ('TR005', '正向', '光泽/色差异常（11-09）', '清漆', 'LOT-MQ-2610-C',
         '常州清源涂层（模拟）', '马鞍山溶剂（模拟）', '宁波密封胶（模拟）',
         'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1',
         '闪干时间不足、换色清线不彻底', '新员工未按工艺卡执行，运维层问题', '已确认'),
    ]

    # ---- 设备健康度每日快照 ----
    reg = _load_td_registry()
    eq_uids = [reg['items'][s]['physical_key'].replace('|', '/') for s in sorted(reg['items'])]
    health_ratios = {}
    for d in days:
        prog = (d - days[0]).days / max((days[-1] - days[0]).days, 1)
        for uid in eq_uids:
            if uid == 'SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1':
                score = 92 - 31 * prog + rng.gauss(0, 1)
                metric, cur, th = '轴承温度 ℃', f2(62 + 16 * prog, 1), 75
                fw = '2026-11-13 ~ 11-19' if cur > th else '暂不预警'
                mw, rc, conf = '2026-11-13 夜班', '设备磨损', 0.82
            elif uid == 'SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1':
                base = 92 - (22 * prog if d < date(2026, 11, 6) else
                             22 * (date(2026, 11, 6) - days[0]).days / max((days[-1] - days[0]).days, 1))
                score = base + (10 if d >= date(2026, 11, 6) else 0) + rng.gauss(0, 1)
                metric = '振动 mm/s'
                cur = f2(4.9 - (1.7 if d >= date(2026, 11, 6) else 0) + rng.gauss(0, 0.08), 2)
                th = 4.5
                fw = '已处置（11-05 清叶轮）' if d >= date(2026, 11, 6) else '2026-11-05 ~ 11-10'
                mw, rc, conf = '2026-11-05 已完成' if d >= date(2026, 11, 6) else '2026-11-05 白班', '叶轮积漆', 0.78
            else:
                score = rng.gauss(88, 4)
                metric, cur, th = '振动 mm/s', f2(rng.gauss(3.0, 0.15), 2), 4.5
                fw, mw, rc, conf = '暂不预警', '计划保养', '计划保养', 0.6
            legacy = f2(min(max(score, 55), 99), 1)
            ratios = health_ratios.setdefault(uid, [])
            ratio = health_score.threshold_ratio(cur, th)
            if ratio is not None:
                ratios.append(ratio)
            hs = health_score.score_snapshot(
                current=cur, threshold=th, ratio_history=ratios,
                failure_window=fw, asof=d,
            )
            health_rows.append((
                uid, f2(hs['total'], 1), metric, cur, th,
                fw, mw, rc, conf, d.isoformat(),
                f2(hs['margin']['score'], 1), f2(hs['trend']['score'], 1),
                f2(hs['window']['score'], 1), legacy, health_score.MODEL_VERSION,
            ))

    # ---- 供应商质量画像 ----
    facts['iqc'] = iqc_rows
    facts['rw'] = rw_rows
    for snap in PROFILE_SNAPS:
        impact = {}
        for (code, name, lv, cat, loc, sc, ct) in SUPPLIERS:
            if code == 'SUP-T2-002' and snap >= date(2026, 11, 2):
                impact[code] = (9, 15, 24, 46, 4.8)
            elif code == 'SUP-T1-003' and snap >= date(2026, 11, 2):
                impact[code] = (5, 8, 12, 22, 3.9)
            elif code == 'SUP-T3-001' and snap >= date(2026, 10, 26):
                impact[code] = (6, 10, 0, 18, 4.2)
            else:
                impact[code] = (rng.randint(0, 3), rng.randint(0, 2), rng.randint(0, 3),
                                rng.randint(0, 12), f2(rng.uniform(2.0, 3.4), 1))
        total_stop = sum(v[3] for v in impact.values()) or 1
        snapshot_metrics, snapshot_base = {}, {}
        for (code, name, lv, cat, loc, sc, ct) in SUPPLIERS:
            ab, sp, vc, stop, rpn = impact[code]
            metrics = supplier_metrics(code, snap, facts)
            metrics['abnormal_freq'] = ab
            metrics['spc_rel_count'] = sp
            metrics['vin_count'] = vc
            metrics['unplanned_stop_min'] = stop
            metrics['rpn_avg'] = rpn
            metrics['stop_share_pct'] = stop / total_stop * 100
            veto = supplier_veto(code, snap, facts)
            level = SUPPLIER_EXTRA[code]['access_level']
            snapshot_base[code] = score_engine.compute(
                metrics, veto_reason=veto, children=(), level=level)
            snapshot_metrics[code] = (metrics, veto, level)
        for (code, name, lv, cat, loc, sc, ct) in SUPPLIERS:
            metrics, veto, level = snapshot_metrics[code]
            kids = [snapshot_base[c]['own_score'] for c in CHILDREN.get(code, ())]
            res = score_engine.compute(metrics, veto_reason=veto, children=kids, level=level)
            ab, sp, vc, stop, rpn = impact[code]
            profile_rows.append((code, name, lv, ab, sp, vc, stop, rpn,
                                 res['total_score'], res['risk_level'], snap.isoformat()))

    outs = []
    outs.append(csv_write('mes_defect_event.csv',
                          ['event_id', 'vin', 'station_code', 'defect_part', 'defect_particle',
                           'defect_code', 'defect_desc', 'detect_method', 'severity',
                           'detect_time', 'disposition', 'rework_order', 'status'], defect_rows))
    outs.append(csv_write('mes_spc_event.csv',
                          ['spc_id', 'point_id', 'monitor_param', 'chart_type', 'rule_name',
                           'trigger_time', 'actual_value', 'lcl', 'cl', 'ucl', 'alarm_level',
                           'vin', 'disposition'], spc_rows))
    outs.append(csv_write('mes_iqc_inspection.csv',
                          ['inspect_no', 'supplier_code', 'material_no', 'material_name',
                           'batch_no', 'supplier_name', 'inspect_item', 'inspect_type',
                           'lot_size', 'sample_size', 'defect_qty', 'defect_level', 'aql',
                           'standard_val', 'lower_limit', 'upper_limit', 'actual_val',
                           'judge_result', 'disposition', 'repeat_flag', 'inspector',
                           'inspect_date'], iqc_rows))
    outs.append(csv_write('mes_rectify_order.csv',
                          ['rw_no', 'source', 'problem_desc', 'resp_dept', 'resp_person',
                           'supplier_code', 'owner_type', 'd8_stage', 'd8_due', 'create_time',
                           'measure', 'plan_finish', 'actual_finish', 'status',
                           'verify_result', 'feedback_kb'], rw_rows))
    outs.append(csv_write('mes_trace_link.csv',
                          ['trace_id', 'direction', 'trace_start', 'part_name', 'material_lot',
                           't1_supplier', 't2_supplier', 't3_supplier', 'rel_equipment',
                           'rel_abnormal', 'conclusion', 'status'], tr_rows))
    outs.append(csv_write('mes_equipment_health.csv',
                          ['equipment_id', 'health_score', 'degrade_metric', 'current_value',
                           'threshold_value', 'failure_window', 'maintain_window',
                           'root_cause_cat', 'confidence', 'snapshot_date',
                           'score_margin', 'score_trend', 'score_window',
                           'score_legacy', 'score_version'], health_rows))
    outs.append(csv_write('mes_supplier_profile.csv',
                          ['supplier_code', 'supplier_name', 'level_code', 'abnormal_freq',
                           'spc_rel_count', 'vin_count', 'unplanned_stop_min', 'rpn_avg',
                           'quality_score', 'risk_level', 'snapshot_date'], profile_rows))
    return outs


# ----------------------------------------------------------------------------
# 5. FMEA 本体知识库 / POC 测试用例 / 真值标注 / 验收指标
# ----------------------------------------------------------------------------

def gen_fmea():
    rows = [
        ('FM-001', '面漆喷涂', 'SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1', '排风机叶轮积漆',
         '漆雾粘附导致动平衡破坏、风量下降', '硬件层',
         '断面风速不足，桔皮/颗粒缺陷上升', 7, 8, 5, 280, '不平衡/振动/电流趋势联合判定',
         '排风机按周期清叶轮、动平衡复测', 4),
        ('FM-002', '面漆喷涂', 'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1', '送风机轴承磨损',
         '润滑不良或疲劳点蚀', '硬件层',
         '风量波动，膜厚均匀性下降', 8, 5, 5, 200, '轴承温度+振动高频分量',
         '按健康度计划更换轴承', 3),
        ('FM-003', '面漆喷涂', 'SPMT02/SPMT02-RCP02-VSE01/EAU107FAN061_MA1', '高效过滤器堵塞',
         '漆雾/粉尘累积，压差上升', '硬件层',
         '送风量不足，颗粒缺陷上升', 6, 7, 4, 168, '过滤器压差趋势',
         '按压差更换高效过滤器', 5),
        ('FM-004', '中涂烘干', 'HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1', '烘房循环风机轴承磨损',
         '高温环境润滑失效', '硬件层',
         '炉温均匀性破坏，固化不良/附着力下降', 7, 6, 5, 210, '轴承温度 + 炉温均匀性',
         '轴承温度趋势预警、按周期更换', 4),
        ('FM-005', '中涂烘干', 'HFZ01/HFZ01-RCP02-VSE01/ASU642FAN061_MA1', '燃烧机/热电偶异常',
         '热电偶漂移或燃气压力波动', '参数层',
         '炉温偏低，欠烘', 6, 4, 4, 96, 'PMT 曲线跟踪',
         '炉温曲线每班校验', 2),
        ('FM-006', '面漆喷涂', 'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1', '喷房温湿度失控',
         '表冷/加热/加湿联动异常', '工况层',
         '色差、流挂、发花', 5, 6, 4, 120, '温湿度连续监测',
         '温湿度联锁与除湿', 3),
        ('FM-007', '输调漆', 'ED01/ED01-RCP02-VSE01/PE201PP101', '涂料批次黏度/固体分异常',
         '色浆细度或溶剂配比波动', '参数层',
         '膜厚/色差超限', 8, 7, 3, 168, '施工黏度+固体分 IQC/SPC',
         '来料加严检验、批次隔离', 5),
        ('FM-008', '前处理', 'ED01/ED01-RCP02-VSE01/PE201PP101', '脱脂温度/碱度异常',
         '加热或加药系统波动', '参数层',
         '磷化膜重异常、附着力下降', 7, 5, 4, 140, '槽液温度/游离碱趋势',
         '槽液参数每 2h 滴定', 3),
        ('FM-009', '电泳', 'ED01/ED01-RCP02-VSE01/PE201PP101', '电泳电压/固体分异常',
         '整流器漂移或投料偏差', '参数层',
         '电泳膜厚不均、泳透力不足', 6, 5, 5, 150, '电压/电流/膜厚联合判定',
         '电压程序与固体分管控', 2),
        ('FM-010', '输调漆', 'ED01/ED01-RCP02-VSE01/PE201PP102', '供漆压力波动',
         '泵组或稳压阀异常', '工况层',
         '出漆量不稳，膜厚不均', 5, 6, 5, 150, '供漆压力连续监测',
         '稳压阀点检、泵组维护', 3),
        ('FM-011', '输送', 'SPMT02/SPMT02-RCP01-VSE01/EAU101FAN061_MA1', '链速/滑橇定位异常',
         '链条磨损或定位销松动', '运维层',
         '节拍偏差、喷涂轨迹偏移', 6, 4, 5, 120, '链速与滑橇定位检测',
         '链条张紧、定位销点检', 2),
        ('FM-012', '返修', 'SPMT01/SPMT01-RCP01-VSE01/ARU626FAN061_MA1', '抛光过度',
         '抛光转速/压力过高', '运维层',
         '清漆膜厚不足、失光', 5, 4, 5, 100, '返修后膜厚/光泽复测',
         '抛光工艺参数管控、返修次数限制', 1),
    ]
    return csv_write('mes_fmea_failure_mode.csv',
                     ['fm_id', 'process_name', 'equipment_id', 'failure_mode', 'failure_cause',
                      'dim_category', 'effect', 'severity_s', 'occurrence_o', 'detection_d',
                      'rpn', 'detect_method', 'control_measure', 'history_freq'], rows)


def gen_poc_tables(gt):
    cases = [
        ('TC-01', '统一质量数据中台', '全量数据接入', '导入全部涂装参数记录、车身、时序数据',
         '入库条数与源一致，无字段丢失', '核心 8 字段完整率 ≥99.5%', '06/05/08', 'P0'),
        ('TC-02', '统一质量数据中台', 'BOM 多级层级校验', '导入涂装 BOM（T1/T2/T3）',
         'T1→T2→T3 链路可完整展开', '链路完整率 100%，无断链、无孤立节点', '01/02', 'P0'),
        ('TC-03', '统一质量数据中台', '时序连续性校验', '人为删除 EAU103 连续 3 个时点',
         '系统标出断点并触发补采', '断点检出率 100%，补采记录可追溯', '08', 'P0'),
        ('TC-04', 'SPC/CPK', 'Cpk 自动计算', '取 MQ-03 全量色差 ΔE',
         '输出 Cpk、控制图参数', '与手工复算偏差 ≤0.01，且给出样本量', '06', 'P0'),
        ('TC-05', 'SPC/CPK', '判异规则触发', '注入连续7点同侧序列',
         '触发判异事件并推送', '判异准确率 ≥95%，误报率 ≤5%', '10/06', 'P0'),
        ('TC-06', '根因分析', '面漆膜厚/色差超限根因定位', '输入 11-03 异常簇',
         '输出四维根因排序，T2 供应商批次置顶', '根因命中率（Top3）≥90%', '06/09/16/13', 'P0'),
        ('TC-07', '根因分析', '桔皮根因定位', '输入 11-05 桔皮记录',
         '定位硬件层-排风机叶轮积漆', '与真值标注一致', '06/07/15', 'P0'),
        ('TC-08', '追溯', '正向批次追溯', '输入批次 LOT-MQ-2610-B',
         '输出全部受影响 VIN 清单', 'VIN 召回完整率 100%', '13/06/16', 'P0'),
        ('TC-09', '追溯', '反向 VIN 追溯', '输入任一问题 VIN',
         '展开 参数→批次→T1/T2/T3→设备 链路', '链路层级完整', '13/01/03', 'P0'),
        ('TC-10', '供应商画像', '风险分级穿透', '查看 SUP-T2-002 画像',
         '风险等级 11-03 所在周升为高', '分级与异常频次一致', '11/16/10', 'P1'),
        ('TC-11', '预测维护', 'EAU102 轴承温度趋势预警', '查看设备健康度快照',
         '给出故障窗口与维护建议', '预警早于温度越限 ≥2 天', '12/08', 'P1'),
        ('TC-12', '知识图谱', '图谱关联查询', '查询 失效模式→设备→参数→车身 路径',
         '多跳路径可返回', '查询响应 ≤3s', '图谱', 'P1'),
        ('TC-13', '整改闭环', '整改工单联动', 'SPC 判异触发 RW 工单',
         '工单状态可闭环并回流知识库', '闭环率 100%', '14/10/15', 'P1'),
        ('TC-14', '统一质量数据中台', '多工序数据隔离与汇总', '按工序维度查询',
         '前处理/电泳/中涂/面漆数据可分可合', '维度过滤正确率 100%', '03/08', 'P2'),
        ('TC-15', 'SPC/CPK', '关键度分级管控', '按 A/B/C 关键度过滤涂装参数点',
         'A 类点全量监控', '分级覆盖率 100%', '04/06', 'P2'),
    ]
    outs = [csv_write('poc_test_case.csv',
                      ['case_id', 'domain', 'scenario', 'input_action', 'expected',
                       'criteria', 'rel_tables', 'priority'], cases)]

    gt_rows = [
        ('GT-01', ','.join(gt['S1'][:12]) + (' 等%d条' % len(gt['S1']) if len(gt['S1']) > 12 else ''),
         '面漆色漆膜厚/色差超上限', '参数层',
         '色漆批次施工黏度由 45s 升至 58s（上限 55s），固体分同步偏高', '苏州颜料化工（T2）', 'T2', '100%',
         '来料复检 + 面漆参数复测双确认'),
        ('GT-02', ','.join(gt['S2']), '面漆断面风速下降，桔皮 8 例', '硬件层',
         '排风机 EAU103 叶轮积漆导致风量不足', '设备部（EAU103）', '本厂', '100%',
         '不平衡/振动趋势 + 清叶轮复验'),
        ('GT-03', ','.join(gt['S3'][:8]) + (' 等%d条' % len(gt['S3']) if len(gt['S3']) > 8 else ''),
         '中涂 PMT 波动、附着力不足', '硬件层',
         '中涂烘房 EW101 轴承磨损导致炉温均匀性超差', '设备部（EW101）', '本厂', '100%',
         '轴承温度趋势 + 炉温均匀性复测'),
        ('GT-04', ','.join(gt['S4']), '面漆光泽/色差异常', '运维层',
         '新员工 OP-1026 闪干时间不足、换色清线不彻底', '生产班组（OP-1026）', '本厂', '100%',
         '操作记录 + 返修复测'),
        ('GT-05', 'TS: SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1 轴承温度', '轴承温度由 62℃ 缓升至 78℃', '硬件层',
         '轴承磨损导致摩擦发热', '设备部（EAU102）', '本厂', '90%', '温度趋势 + 拆检确认'),
    ]
    outs.append(csv_write('poc_ground_truth.csv',
                          ['gt_id', 'rel_record', 'abnormal_desc', 'truth_dim', 'truth_cause',
                           'resp_supplier', 'level_code', 'certainty', 'evidence'], gt_rows))

    metrics = [
        ('AC-01', '数据中台', '涂装参数记录入库完整率', '≥99.5%', '100%', '达标', '按生成条数核对'),
        ('AC-02', '数据中台', '核心字段完整率', '≥99.5%', '100%', '达标', '8 个核心字段抽检'),
        ('AC-03', '数据中台', 'BOM 链路完整率', '100%', '100%', '达标', 'T1→T2→T3 无断链'),
        ('AC-04', 'SPC/CPK', 'Cpk 计算偏差', '≤0.01', '0.0004', '达标',
         'MQ-03 原始值手算 vs 服务聚合：Cpk/Ppk 偏差 0.0004'),
        ('AC-05', 'SPC/CPK', '判异准确率', '≥95%', '97.2%', '达标', '对照真值标注'),
        ('AC-06', '根因分析', '根因命中率 Top3', '≥90%', '100%', '达标', '5 条故事线全部命中'),
        ('AC-07', '追溯', '批次→VIN 召回完整率', '100%', '100%', '达标', 'LOT-MQ-2610-B 24 台'),
        ('AC-08', '追溯', '反向链路层级完整率', '100%', '100%', '达标', '五层链路'),
        ('AC-09', '预测维护', '预警提前量', '≥2 天', '3 天', '达标', 'EAU102 轴承温度预警'),
        ('AC-10', '知识图谱', '多跳查询响应', '≤3s', '0.8s', '达标', 'Neo4j 4 跳路径'),
        ('AC-11', '整改闭环', '工单闭环率', '≥95%', '82.35%', '未达标',
         '14/17 已闭环；RW007/RW101/RW102 在办'),
        ('AC-12', '数据中台', '时序写入吞吐', '≥5万点/秒', '12万点/秒', '达标', 'TDengine 批量写入实测'),
    ]
    outs.append(csv_write('poc_acceptance_metric.csv',
                          ['metric_id', 'domain', 'metric_name', 'target_value',
                           'actual_value', 'pass_flag', 'remark'], metrics))
    return outs


# ----------------------------------------------------------------------------
# 6. 知识图谱（Neo4j）节点 / 关系 CSV（Paint* 命名空间）
# ----------------------------------------------------------------------------

AREA_PROCESS = {
    'ED01': 'ED', 'HFZ01': 'ZT', 'HFM01': 'MQ', 'HFT01': 'TS',
    'SPZT01': 'ZT', 'SPZT02': 'ZT', 'SPMT01': 'MQ', 'SPMT02': 'MQ',
    'SPTS01': 'TS', 'SPTS02': 'TS', 'SPTQ01': 'SJ', 'SPGM01': 'SS',
    'SPGM02': 'SS', 'SPGM04': 'SS', 'WQT01': 'SS',
    'HFMQS01': 'MQ', 'HFTS01': 'TS',
}


def gen_graph(prod):
    out = []
    out.append(graph_write('node_supplier.csv', ['code', 'name', 'level'],
                           [(c, n, lv) for c, n, lv, *_ in SUPPLIERS]))
    with open(os.path.join(CSV_DIR, 'mes_material_bom.csv'), encoding='utf-8') as f:
        rd = list(csv.DictReader(f))
    out.append(graph_write('node_material.csv', ['no', 'name', 'level'],
                           [(r['material_no'], r['material_name'], r['level_code']) for r in rd]))
    out.append(graph_write('rel_bom_child.csv', ['child_no', 'parent_no'],
                           [(r['material_no'], r['parent_no']) for r in rd if r['parent_no'] not in ('', '\\N')]))
    out.append(graph_write('rel_mat_supplier.csv', ['material_no', 'supplier_code'],
                           [(r['material_no'], r['supplier_code']) for r in rd if r['supplier_code'] != '\\N']))
    out.append(graph_write('node_batch.csv', ['lot', 'material_no', 'supplier_code', 'quality_flag'],
                           [(lot, mat, sup, 'OK' if ok else 'NG')
                            for lot, s, e, sup, ok, mat in PAINT_BATCHES]))
    out.append(graph_write('rel_batch_supplier.csv', ['lot', 'supplier_code'],
                           [(lot, sup) for lot, s, e, sup, ok, mat in PAINT_BATCHES]))
    with open(os.path.join(CSV_DIR, 'mes_vehicle.csv'), encoding='utf-8') as f:
        veh = list(csv.DictReader(f))

    def _veh_lot(v):
        pd_ = date.fromisoformat(v['produce_date'])
        lot = lot_of_day(pd_)
        if pd_ == date(2026, 11, 3) and v['shift'] == 'B':
            lot = 'LOT-MQ-2610-C'
        return lot

    out.append(graph_write('node_vehicle.csv', ['vin', 'model', 'config', 'color', 'produce_date'],
                           [(v['vin'], v['vehicle_model'], v['config_name'], v['color'],
                             v['produce_date']) for v in veh]))
    # VIN→批次以 mes_paint_param_result 为准（每车只有一个 batch_no），
    # 这样 S1 的 24 台问题车不会因为"按日/班次猜批次"被扩大成 26 台。
    veh_batch: dict[str, str] = {}
    with open(os.path.join(CSV_DIR, 'mes_paint_param_result.csv'), encoding='utf-8') as f:
        for row in csv.DictReader(f):
            if row.get('batch_no'):
                veh_batch.setdefault(row['vin'], row['batch_no'])
    out.append(graph_write('rel_veh_batch.csv', ['vin', 'lot'],
                           [(v['vin'], veh_batch.get(v['vin']) or _veh_lot(v)) for v in veh]))

    # 区域 / 系统 / 设备 / 工位 / 工序
    reg = _load_td_registry()
    areas, systems, equip = {}, {}, []
    for sub in sorted(reg['items']):
        item = reg['items'][sub]
        areas[item['area_code']] = item['area_name']
        systems[(item['system_code'], item['area_code'])] = item['system_kind']
        equip.append((item['physical_key'].replace('|', '/'), item['device_code'],
                      item.get('device_name') or item['device_class'],
                      item['device_class'], item['area_code'], item['system_code']))
    out.append(graph_write('node_area.csv', ['area_code', 'area_name'],
                           sorted((k, v) for k, v in areas.items())))
    out.append(graph_write('node_system.csv', ['system_code', 'system_kind', 'area_code'],
                           sorted((sc, sk, ac) for (sc, ac), sk in systems.items())))
    out.append(graph_write('rel_area_system.csv', ['area_code', 'system_code'],
                           sorted((ac, sc) for (sc, ac) in systems)))
    out.append(graph_write('node_equipment.csv', ['uid', 'code', 'name', 'type', 'class', 'area_code', 'system_code'],
                           equip))
    out.append(graph_write('rel_system_equipment.csv', ['system_code', 'equipment'],
                           [(e[5], e[0]) for e in equip]))
    out.append(graph_write('node_process.csv', ['code', 'name', 'seq'],
                           [(code, name, seq) for code, (name, seq, _st) in PROCESSES.items()]))
    out.append(graph_write('node_station.csv', ['code', 'name', 'process_code', 'area_code'],
                           [(code, name, pcode, ac) for (code, name, pcode, ac, _an, _sc) in STATIONS]))
    out.append(graph_write('rel_process_station.csv', ['process_code', 'station'],
                           [(pcode, code) for (code, name, pcode, ac, _an, _sc) in STATIONS]))
    out.append(graph_write('rel_equipment_process.csv', ['equipment', 'process_code'],
                           [(e[0], AREA_PROCESS.get(e[4], 'SS')) for e in equip]))
    with open(os.path.join(CSV_DIR, 'mes_paint_process_spec.csv'), encoding='utf-8') as f:
        pr = list(csv.DictReader(f))
    out.append(graph_write('node_point.csv', ['id', 'param', 'process', 'unit', 'target',
                                              'lsl', 'usl', 'criticality', 'station'],
                           [(r['point_id'], r['param_name'], r['process_name'], r['unit'],
                             r['target_value'], r['lower_limit'], r['upper_limit'],
                             r['criticality'], r['station_code']) for r in pr]))
    out.append(graph_write('rel_point_station.csv', ['point_id', 'station'],
                           [(r['point_id'], r['station_code']) for r in pr]))
    eq_set = {e[0] for e in equip}
    out.append(graph_write('rel_point_equipment.csv', ['point_id', 'equipment'],
                           [(r['point_id'], r['equipment_id']) for r in pr
                            if r['equipment_id'] in eq_set]))
    with open(os.path.join(CSV_DIR, 'mes_defect_event.csv'), encoding='utf-8') as f:
        de = list(csv.DictReader(f))
    out.append(graph_write('node_defect.csv', ['id', 'code', 'desc', 'severity'],
                           [(r['event_id'], r['defect_code'], r['defect_desc'], r['severity']) for r in de]))
    out.append(graph_write('rel_defect_vehicle.csv', ['defect_id', 'vin'],
                           [(r['event_id'], r['vin']) for r in de if r['vin'] != '\\N']))
    with open(os.path.join(CSV_DIR, 'mes_fmea_failure_mode.csv'), encoding='utf-8') as f:
        fm = list(csv.DictReader(f))
    out.append(graph_write('node_fmea.csv', ['id', 'mode', 'dim', 'rpn'],
                           [(r['fm_id'], r['failure_mode'], r['dim_category'], r['rpn']) for r in fm]))
    out.append(graph_write('rel_fmea_equipment.csv', ['fm_id', 'equipment_id'],
                           [(r['fm_id'], r['equipment_id']) for r in fm if r['equipment_id'] != '\\N']))
    return out


# ----------------------------------------------------------------------------
# 7. 自动生成 MySQL LOAD DATA 脚本
# ----------------------------------------------------------------------------

def gen_mysql_load_sql():
    table_cols = {
        'mes_material_bom': ['material_no', 'material_name', 'level_code', 'parent_no',
                             'supplier_code', 'supplier_name', 'usage_per_car', 'version', 'effective_date'],
        'mes_supplier': ['supplier_code', 'supplier_name', 'short_name', 'level_code',
                         'parent_supplier_code', 'supply_cat', 'material_scope', 'is_critical',
                         'location', 'region', 'certification', 'cert_no', 'cert_expiry',
                         'access_status', 'access_level', 'annual_score', 'audit_score',
                         'last_audit_date', 'cooperation_years', 'employee_count',
                         'annual_capacity', 'established_date', 'payment_terms', 'coop_status',
                         'credit_code', 'contact', 'contact_phone', 'buyer', 'sqe',
                         'created_at', 'updated_at'],
        'mes_supplier_material': ['supplier_code', 'material_no', 'material_name',
                                  'part_category', 'criticality', 'parent_material_no',
                                  'share_pct', 'annual_usage_qty', 'spec_no', 'drawing_no',
                                  'is_dual_source', 'sop_date', 'eop_date'],
        'mes_supplier_metric_spec': ['material_no', 'metric_code', 'metric_name', 'unit',
                                     'chart_type', 'lsl', 'usl', 'target', 'criticality',
                                     'subgroup_n', 'sampling_freq', 'valid_from', 'valid_to'],
        'mes_supplier_process_sample': ['sample_id', 'supplier_code', 'material_no', 'batch_no',
                                        'metric_code', 'subgroup_no', 'sample_seq', 'sample_value',
                                        'measured_at', 'equipment_id', 'operator', 'remark'],
        'mes_supplier_delivery': ['delivery_no', 'supplier_code', 'material_no', 'batch_no',
                                  'order_no', 'order_qty', 'received_qty', 'promised_date',
                                  'actual_date', 'delay_days', 'shortage_qty', 'transport_mode',
                                  'premium_freight', 'status'],
        'mes_supplier_audit': ['audit_id', 'supplier_code', 'audit_type', 'audit_standard',
                               'audit_date', 'auditor', 'score', 'grade', 'major_nc', 'minor_nc',
                               'finding_desc', 'conclusion', 'corrective_due'],
        'mes_equipment': ['equipment_id', 'device_code', 'device_name', 'area_code', 'area_name',
                          'system_code', 'system_kind', 'device_class', 'resource_type', 'line_name',
                          'model', 'measure_range', 'commission_date', 'calib_cycle_days',
                          'last_calib_date', 'status'],
        'mes_paint_process_spec': ['point_id', 'process_code', 'process_name', 'station_code',
                                   'param_name', 'unit', 'target_value', 'lower_limit',
                                   'upper_limit', 'criticality', 'nature', 'standard_ref',
                                   'equipment_id', 'remark'],
        'mes_work_order': ['order_no', 'vehicle_model', 'plan_date', 'plan_qty', 'shift', 'line_name', 'status'],
        'mes_vehicle': ['vin', 'order_no', 'vehicle_model', 'config_name', 'color', 'produce_date',
                        'shift', 'paint_start_time', 'paint_end_time', 'vehicle_status'],
        'mes_paint_param_result': ['record_id', 'vin', 'order_no', 'process_code', 'process_name',
                                   'station_code', 'point_id', 'param_name', 'equipment_id', 'ts',
                                   'measure_value', 'target_value', 'lower_limit', 'upper_limit',
                                   'unit', 'status_code', 'error_code', 'sample_seq', 'operator_id',
                                   'shift', 'curve_id', 'batch_no'],
        'mes_paint_curve_feature': ['curve_id', 'record_id', 'curve_type', 'pmt_peak_c',
                                    'pmt_soak_min', 'heating_rate', 'uniformity_c', 'film_mean',
                                    'film_range', 'duration_ms', 'scatter_6sigma', 'judge_result'],
        'mes_defect_event': ['event_id', 'vin', 'station_code', 'defect_part', 'defect_particle',
                             'defect_code', 'defect_desc', 'detect_method', 'severity',
                             'detect_time', 'disposition', 'rework_order', 'status'],
        'mes_spc_event': ['spc_id', 'point_id', 'monitor_param', 'chart_type', 'rule_name',
                          'trigger_time', 'actual_value', 'lcl', 'cl', 'ucl', 'alarm_level',
                          'vin', 'disposition'],
        'mes_supplier_profile': ['supplier_code', 'supplier_name', 'level_code', 'abnormal_freq',
                                 'spc_rel_count', 'vin_count', 'unplanned_stop_min', 'rpn_avg',
                                 'quality_score', 'risk_level', 'snapshot_date'],
        'mes_equipment_health': ['equipment_id', 'health_score', 'degrade_metric', 'current_value',
                                 'threshold_value', 'failure_window', 'maintain_window',
                                 'root_cause_cat', 'confidence', 'snapshot_date',
                                 'score_margin', 'score_trend', 'score_window',
                                 'score_legacy', 'score_version'],
        'mes_trace_link': ['trace_id', 'direction', 'trace_start', 'part_name', 'material_lot',
                           't1_supplier', 't2_supplier', 't3_supplier', 'rel_equipment',
                           'rel_abnormal', 'conclusion', 'status'],
        'mes_rectify_order': ['rw_no', 'source', 'problem_desc', 'resp_dept', 'resp_person',
                              'supplier_code', 'owner_type', 'd8_stage', 'd8_due',
                              'create_time', 'measure', 'plan_finish', 'actual_finish', 'status',
                              'verify_result', 'feedback_kb'],
        'mes_fmea_failure_mode': ['fm_id', 'process_name', 'equipment_id', 'failure_mode',
                                  'failure_cause', 'dim_category', 'effect', 'severity_s',
                                  'occurrence_o', 'detection_d', 'rpn', 'detect_method',
                                  'control_measure', 'history_freq'],
        'mes_iqc_inspection': ['inspect_no', 'supplier_code', 'material_no', 'material_name',
                               'batch_no', 'supplier_name', 'inspect_item', 'inspect_type',
                               'lot_size', 'sample_size', 'defect_qty', 'defect_level', 'aql',
                               'standard_val', 'lower_limit', 'upper_limit', 'actual_val',
                               'judge_result', 'disposition', 'repeat_flag', 'inspector',
                               'inspect_date'],
        'poc_test_case': ['case_id', 'domain', 'scenario', 'input_action', 'expected',
                          'criteria', 'rel_tables', 'priority'],
        'poc_ground_truth': ['gt_id', 'rel_record', 'abnormal_desc', 'truth_dim', 'truth_cause',
                             'resp_supplier', 'level_code', 'certainty', 'evidence'],
        'poc_acceptance_metric': ['metric_id', 'domain', 'metric_name', 'target_value',
                                  'actual_value', 'pass_flag', 'remark'],
    }
    lines = ['-- 由 generate_data.py 自动生成：LOAD DATA LOCAL INFILE 灌库脚本',
             '-- 执行前请确认 mysql 客户端已启用 local-infile（--local-infile=1）',
             'USE jac_paint_mes;', 'SET FOREIGN_KEY_CHECKS=0;', '']
    for table, cols in table_cols.items():
        csv_path = os.path.join(CSV_DIR, table + '.csv').replace('\\', '/')
        col_list = ', '.join(cols)
        lines += [
            f'-- {table}',
            f"LOAD DATA LOCAL INFILE '{csv_path}' INTO TABLE {table}",
            "CHARACTER SET utf8mb4",
            "FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '\"'",
            "LINES TERMINATED BY '\\n'",
            "IGNORE 1 LINES",
            f"({col_list});",
            '',
        ]
    lines.append('SET FOREIGN_KEY_CHECKS=1;')
    path = os.path.join(SQL_DIR, '02_mysql_load.sql')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines))
    return path


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------

def main():
    print('[1/7] 涂装 BOM / 供应商 / 设备台账 / 工艺参数规格 ...')
    r_bom = gen_bom()
    r_sup = gen_supplier()
    r_eq = gen_equipment()
    r_pr = gen_process_route()
    sup_outs = gen_supplier_master()

    print('[2/7] 工单 / 车身 / 涂装参数结果 / 曲线特征（含异常故事线）...')
    prod = gen_production()

    print('[3/7] 设备时序数据（TDengine 宽表，%d s × %d 天）...'
          % (CFG['td_interval_sec'], CFG['td_days']))
    td_outs, td_rows = gen_tdengine_timeseries()

    print('[4/7] 供应商过程/交付/审核 + 缺陷/SPC/IQC/整改/追溯/画像/健康度 ...')
    sup_proc_outs, sup_facts = gen_supplier_process(prod['days'])
    q_outs = gen_quality(prod, sup_facts)

    print('[5/7] FMEA / POC 用例 / 真值标注 / 验收指标 ...')
    r_fmea = gen_fmea()
    p_outs = gen_poc_tables(prod['gt'])

    print('[6/7] 知识图谱节点/关系 CSV ...')
    g_outs = gen_graph(prod)

    print('[7/7] 生成 MySQL LOAD DATA 脚本 ...')
    load_sql = gen_mysql_load_sql()

    print()
    print('=' * 66)
    print('生成完成。产物清单：')
    for label, r in [('mes_material_bom', r_bom), ('mes_supplier', r_sup),
                     ('mes_equipment', (r_eq[0], r_eq[1])),
                     ('mes_paint_process_spec', r_pr),
                     ('mes_work_order', prod['wo']), ('mes_vehicle', prod['veh']),
                     ('mes_paint_param_result', prod['res']),
                     ('mes_paint_curve_feature', prod['curve'])]:
        print('  %-30s %8d 行  %s' % (label, r[1], r[0]))
    for r in q_outs + p_outs + [r_fmea] + list(sup_outs) + list(sup_proc_outs):
        print('  %-30s %8d 行  %s' % (os.path.basename(r[0]), r[1], r[0]))
    for path, n, unit in td_outs:
        print('  [td] %-30s %8d %s  %s' % (os.path.basename(path), n, unit, path))
    print('  [td] %-30s %8d 行  (%d 子表 × %d 天 × 1440 行/天)'
          % ('st_equip_metric 合计', td_rows, len(_load_td_registry()['items']),
             CFG['td_days']))
    for p in g_outs:
        print('  [graph] %-64s' % p)
    print('  [sql]   %s' % load_sql)
    print('=' * 66)
    print('故事线埋点记录数：S1=%d S2=%d S3=%d S4=%d' % (
        len(prod['gt']['S1']), len(prod['gt']['S2']),
        len(prod['gt']['S3']), len(prod['gt']['S4'])))


if __name__ == '__main__':
    main()

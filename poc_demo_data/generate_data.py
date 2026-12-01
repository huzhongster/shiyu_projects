# -*- coding: utf-8 -*-
"""
江淮汽车 尊界S800 POC 演示数据生成器
====================================
在样例数据集《20261112 尊界S800左前车门_Mo业务数据集.xlsx》口径基础上扩展生成：
  - 范围扩展：左前门(LF) → 四门(LF/RF/LR/RR)，1 条产线 → 3 条产线
    （总装-车门线 / 焊装-车身线 / 涂装-面漆线），14 拧紧点 → 56 拧紧点
  - 时间窗：2026-08-13 ~ 2026-11-12（近 3 个月，周日停产），两班倒
  - 埋入 5 条异常故事线（对齐样例真值标注口径），用于根因分析 POC 演示：
      S1 11-03 锁体螺栓批次 LOT-2610-B 摩擦系数超标 → LF 锁体点扭矩偏低（参数层/T2供应商）
      S2 11-05 TQ-014 套筒磨损 → 拧紧滑牙（硬件层/本厂设备）
      S3 11-07 TQ-011 标定漂移 +2.1% → 铰链点扭矩偏高（参数层/本厂设备）
      S4 11-09 新员工 OP-1026 操作不当 → LR 升降器点扭矩偏低（运维层/本厂班组）
      S5 全窗口 TQ-026 轴端温度缓升 → 预测性维护预警（设备退化）
  - 产出：
      output/csv/*.csv        MySQL 灌入用（配合自动生成的 sql/02_mysql_load.sql）
      output/influx/*.lp      InfluxDB line protocol（load_influxdb.py 灌入）
      output/neo4j/*.csv      知识图谱节点/关系（load_neo4j.py 灌入）
      sql/02_mysql_load.sql   LOAD DATA LOCAL INFILE 脚本（路径自动填好）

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

# ----------------------------------------------------------------------------
# 全局配置（可按 POC 演示需要调整）
# ----------------------------------------------------------------------------
CFG = dict(
    seed=20261112,                # 固定随机种子，保证可复现
    start=date(2026, 8, 13),      # 数据窗口起始日（近 3 个月）
    days=92,                      # 窗口天数（2026-08-13 ~ 2026-11-12）
    vehicles_per_day=52,          # 每日产量（A/B 两班各 26 台）
    ts_interval_sec=300,          # 设备时序采样间隔（秒），演示高频可改 60
    curve_sample_rate=0.20,       # 正常曲线抽样留存比例（异常曲线全留）
    bg_nok_prob=0.004,            # 背景随机 NOK 概率
)

BASE = os.path.dirname(os.path.abspath(__file__))
CSV_DIR = os.path.join(BASE, 'output', 'csv')
LP_DIR = os.path.join(BASE, 'output', 'influx')
GRAPH_DIR = os.path.join(BASE, 'output', 'neo4j')
SQL_DIR = os.path.join(BASE, 'sql')
for d in (CSV_DIR, LP_DIR, GRAPH_DIR, SQL_DIR):
    os.makedirs(d, exist_ok=True)

rng = random.Random(CFG['seed'])

# ----------------------------------------------------------------------------
# 静态主数据：产线 / 工位 / 工具 / 拧紧点模板
# ----------------------------------------------------------------------------
LINES = ['总装-车门线', '焊装-车身线', '涂装-面漆线']

DOORS = {
    'LF': dict(cn='左前车门', mount='LH-MOUNT-01', sub='LH-SUB-02', prefix='LH',
               tools=('TQ-011', 'TQ-012', 'TQ-013', 'TQ-014')),
    'RF': dict(cn='右前车门', mount='RH-MOUNT-01', sub='RH-SUB-02', prefix='RH',
               tools=('TQ-015', 'TQ-016', 'TQ-017', 'TQ-018')),
    'LR': dict(cn='左后车门', mount='LR-MOUNT-01', sub='LR-SUB-02', prefix='LR',
               tools=('TQ-019', 'TQ-020', 'TQ-021', 'TQ-022')),
    'RR': dict(cn='右后车门', mount='RR-MOUNT-01', sub='RR-SUB-02', prefix='RR',
               tools=('TQ-023', 'TQ-024', 'TQ-025', 'TQ-026')),
}

# 14 个拧紧点模板（序号, 部位, 工位类型, 螺栓规格, 性能等级, 策略,
#                    目标扭矩, 下限, 上限, 目标角度, 角度公差, 关键度）
POINT_TEMPLATE = [
    (1,  '铰链-车身上',   'mount', 'M8×25', '10.9', 'TC+TA', 28, 25.2, 30.8, 90, 15, 'A'),
    (2,  '铰链-车身下',   'mount', 'M8×25', '10.9', 'TC+TA', 28, 25.2, 30.8, 90, 15, 'A'),
    (3,  '铰链-车身左',   'mount', 'M8×25', '10.9', 'TC+TA', 28, 25.2, 30.8, 90, 15, 'A'),
    (4,  '铰链-车身右',   'mount', 'M8×25', '10.9', 'TC+TA', 28, 25.2, 30.8, 90, 15, 'A'),
    (5,  '铰链-门体上',   'mount', 'M8×25', '10.9', 'TC+TA', 28, 25.2, 30.8, 90, 15, 'A'),
    (6,  '铰链-门体下',   'mount', 'M8×25', '10.9', 'TC+TA', 28, 25.2, 30.8, 90, 15, 'A'),
    (7,  '限位器-车身',   'sub',   'M6×20', '8.8',  'TC',    12, 10.8, 13.2, 60, 10, 'B'),
    (8,  '限位器-门体',   'sub',   'M6×20', '8.8',  'TC',    12, 10.8, 13.2, 60, 10, 'B'),
    (9,  '锁体-1号',      'sub',   'M6×20', '8.8',  'TC+TA',  8,  7.2,  8.8, 45,  8, 'A'),
    (10, '锁体-2号',      'sub',   'M6×20', '8.8',  'TC+TA',  8,  7.2,  8.8, 45,  8, 'A'),
    (11, '锁体-3号',      'sub',   'M6×20', '8.8',  'TC+TA',  8,  7.2,  8.8, 45,  8, 'A'),
    (12, '升降器-1号',    'sub',   'M6×20', '8.8',  'TC',     8,  7.2,  8.8, 45,  8, 'B'),
    (13, '升降器-2号',    'sub',   'M6×20', '8.8',  'TC',     8,  7.2,  8.8, 45,  8, 'B'),
    (14, '防撞梁加强板',  'sub',   'M6×16', '8.8',  'TC',     8,  7.2,  8.8, 45,  8, 'C'),
]

WELD_STATIONS = ['W-BODY-01', 'W-BODY-02']
WELDERS = ['WD-011', 'WD-012', 'WD-013', 'WD-014']
PAINT_STATIONS = ['P-PAIN-01']
PAINTERS = ['PT-011', 'PT-012', 'PT-013', 'PT-014']
ENV_SENSORS = ['ENV-01', 'ENV-02']

OPERATORS_A = ['OP-1021', 'OP-1022', 'OP-1023', 'OP-1024', 'OP-1025']
OPERATORS_B = ['OP-1026', 'OP-1027', 'OP-1028', 'OP-1029', 'OP-1030']
CONFIGS = ['行政加长版', '四座典藏版', '五座豪华版']
COLORS = ['远山青黛', '旭日曜金', '极夜黑', '星云白']

# 供应商主数据（编码, 名称, 层级, 供货类别, 所在地, 评分, 接口人）
SUPPLIERS = [
    ('SUP-T1-001', '安徽华翔车门系统（模拟）', 'T1', '车门总成',   '合肥', 86, '张经理'),
    ('SUP-T1-002', '合肥精工铰链（模拟）',     'T1', '铰链总成',   '合肥', 91, '李经理'),
    ('SUP-T1-003', '芜湖锁具科技（模拟）',     'T1', '门锁总成',   '芜湖', 78, '王经理'),
    ('SUP-T1-004', '常州车窗系统（模拟）',     'T1', '升降器',     '常州', 88, '赵经理'),
    ('SUP-T1-005', '合肥升降电机（模拟）',     'T1', '升降电机',   '合肥', 90, '钱经理'),
    ('SUP-T1-006', '安庆密封条（模拟）',       'T1', '密封条',     '安庆', 84, '孙经理'),
    ('SUP-T2-001', '宁波紧固件（模拟）',       'T2', '高强度螺栓', '宁波', 74, '周经理'),
    ('SUP-T2-002', '苏州金属成型（模拟）',     'T2', '铰链锻件',   '苏州', 87, '吴经理'),
    ('SUP-T2-003', '无锡锁芯精密（模拟）',     'T2', '锁芯组件',   '无锡', 89, '郑经理'),
    ('SUP-T2-004', '马鞍山冲压件（模拟）',     'T2', '内板冲压件', '马鞍山', 85, '冯经理'),
    ('SUP-T3-001', '上海表面处理（模拟）',     'T3', '达克罗涂覆', '上海', 72, '褚经理'),
    ('SUP-T3-002', '江苏钢贸（模拟）',         'T3', '合金结构钢', '南京', 90, '卫经理'),
    ('SUP-T3-003', '铜陵线材（模拟）',         'T3', '冷镦线材',   '铜陵', 88, '蒋经理'),
    ('SUP-T3-004', '宁波塑料粒子（模拟）',     'T3', '改性塑料',   '宁波', 86, '沈经理'),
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


# 供应商扩展属性（画像维度/穿透/派单责任人来源）
# 证书有效期对齐 2026-11-09 快照：T1-005 剩 57 天（S5 到期预警），
# T3-001 已过期（S2 根因供应商，触发一票否决 → 评级封顶 D）。
SUPPLIER_EXTRA = {
    'SUP-T1-001': _sx('华翔车门', None, '车门总成/内板总成', 1, '华东',
                      'IATF-2024-1101', '2028-03-31', '战略', 12.5, 2600, '120 万套/年',
                      '2011-05-18', '月结 60 天', '在供', '91340100MA2ABC001X', '13805510001',
                      '刘采购', '张SQE', 92.5, '2026-09-18', '体系', 'IATF16949', 0, 2, '通过', None),
    'SUP-T1-002': _sx('精工铰链', None, '铰链总成/限位器总成', 1, '华东',
                      'IATF-2023-0872', '2027-12-31', '战略', 15.0, 1800, '800 万件/年',
                      '2008-09-02', '月结 60 天', '在供', '91340100MA2ABC002X', '13805510002',
                      '刘采购', '张SQE', 94.0, '2026-08-22', '体系', 'IATF16949', 0, 1, '通过', None),
    'SUP-T1-003': _sx('芜湖锁具', None, '门锁总成', 1, '华东',
                      'IATF-2022-0655', '2027-06-30', '合格', 9.5, 1200, '400 万套/年',
                      '2013-03-11', '月结 45 天', '在供', '91340200MA2ABC003X', '13805510003',
                      '刘采购', '王SQE', 81.0, '2026-06-30', '过程', 'VDA6.3', 1, 3, '有条件通过', '2026-10-30'),
    'SUP-T1-004': _sx('常州车窗', None, '玻璃升降器总成', 1, '华东',
                      'IATF-2024-0988', '2028-01-31', '优选', 7.0, 900, '300 万套/年',
                      '2015-07-20', '月结 60 天', '在供', '91320400MA2ABC004X', '13805510004',
                      '刘采购', '王SQE', 89.5, '2026-10-12', '过程', 'VDA6.3', 0, 2, '通过', None),
    'SUP-T1-005': _sx('合肥电机', None, '升降电机', 1, '华东',
                      'IATF-2021-0417', '2027-01-05', '优选', 6.0, 650, '260 万套/年',
                      '2016-11-08', '月结 45 天', '在供', '91340100MA2ABC005X', '13805510005',
                      '刘采购', '王SQE', 90.0, '2026-07-15', '体系', 'IATF16949', 0, 1, '通过', None),
    'SUP-T1-006': _sx('安庆密封', None, '密封条', 0, '华东',
                      'ISO-2024-3366', '2027-09-30', '合格', 5.5, 420, '90 万米/年',
                      '2018-04-06', '月结 30 天', '在供', '91340800MA2ABC006X', '13805510006',
                      '孙采购', '王SQE', 86.0, '2026-05-20', '体系', 'ISO9001', 0, 2, '通过', None),
    'SUP-T2-001': _sx('宁波紧固', 'SUP-T1-003', '高强度螺栓 M6/M8', 1, '华东',
                      'IATF-2023-1204', '2027-08-31', '合格', 8.0, 760, '5 亿件/年',
                      '2012-08-15', '月结 45 天', '在供', '91330200MA2ABC007X', '13805510007',
                      '周采购', '周SQE', 84.5, '2026-09-05', '过程', 'VDA6.3', 1, 4, '有条件通过', '2026-11-20'),
    'SUP-T2-002': _sx('苏州成型', 'SUP-T1-002', '铰链锻件', 1, '华东',
                      'IATF-2024-0711', '2028-05-31', '优选', 10.0, 1100, '1600 万件/年',
                      '2010-02-24', '月结 60 天', '在供', '91320500MA2ABC008X', '13805510008',
                      '周采购', '吴SQE', 91.0, '2026-10-08', '过程', 'VDA6.3', 0, 1, '通过', None),
    'SUP-T2-003': _sx('无锡锁芯', 'SUP-T1-003', '锁芯组件', 1, '华东',
                      'IATF-2023-1390', '2027-11-30', '优选', 9.0, 880, '2400 万件/年',
                      '2011-12-01', '月结 45 天', '在供', '91320200MA2ABC009X', '13805510009',
                      '周采购', '吴SQE', 92.0, '2026-08-30', '体系', 'IATF16949', 0, 0, '通过', None),
    'SUP-T2-004': _sx('马鞍山冲压', 'SUP-T1-001', '内板冲压件', 0, '华东',
                      'ISO-2023-2214', '2027-07-31', '合格', 6.5, 540, '6000 万件/年',
                      '2014-06-18', '月结 45 天', '在供', '91340500MA2ABC010X', '13805510010',
                      '孙采购', '郑SQE', 87.5, '2026-04-11', '过程', 'VDA6.3', 0, 2, '通过', None),
    'SUP-T3-001': _sx('上海表处', 'SUP-T2-001', '达克罗涂覆', 1, '华东',
                      'ISO-2021-1902', '2026-10-31', '观察', 7.5, 260, '3000 吨/年',
                      '2017-03-22', '月结 30 天', '在供', '91310100MA2ABC011X', '13805510011',
                      '周采购', '褚SQE', 76.5, '2026-07-08', '过程', 'VDA6.3', 2, 5, '有条件通过', '2026-10-15'),
    'SUP-T3-002': _sx('江苏钢贸', 'SUP-T2-002', '合金结构钢', 0, '华东',
                      'ISO-2024-4471', '2028-02-29', '优选', 11.0, 320, '12 万吨/年',
                      '2009-10-09', '月结 60 天', '在供', '91320100MA2ABC012X', '13805510012',
                      '卫采购', '卫SQE', 90.5, '2026-09-25', '体系', 'ISO9001', 0, 0, '通过', None),
    'SUP-T3-003': _sx('铜陵线材', 'SUP-T2-001', '冷镦线材', 1, '华中',
                      'ISO-2023-3021', '2027-10-31', '合格', 8.5, 480, '8 万吨/年',
                      '2013-09-30', '月结 45 天', '在供', '91340700MA2ABC013X', '13805510013',
                      '周采购', '蒋SQE', 88.0, '2026-06-15', '过程', 'VDA6.3', 0, 2, '通过', None),
    'SUP-T3-004': _sx('宁波塑料', 'SUP-T1-006', '改性塑料粒子', 0, '华东',
                      'ISO-2024-5117', '2028-04-30', '合格', 4.5, 210, '2 万吨/年',
                      '2019-01-14', '月结 30 天', '在供', '91330200MA2ABC014X', '13805510014',
                      '孙采购', '沈SQE', 86.5, '2026-03-19', '体系', 'ISO9001', 0, 1, '通过', None),
}

# 供货物料关系（供应商 × 物料）：两门(LF/RF) + 单件专料，共 34 行
MATERIALS = []
for _dk in ('LF', 'RF'):
    _dn = DOORS[_dk]['cn']
    MATERIALS += [
        ('SUP-T1-001', f'BOM-{_dk}-000', f'{_dn}总成', '车门总成', 'A', None, 62.0, 52000, 'SPEC-000', 'DWG-000', 1, '2024-01-05', None),
        ('SUP-T1-001', f'BOM-{_dk}-001', f'{_dn}内板总成', '车门内板', 'B', f'BOM-{_dk}-000', 55.0, 52000, 'SPEC-001', 'DWG-001', 1, '2024-01-05', None),
        ('SUP-T1-002', f'BOM-{_dk}-002', f'{_dn}铰链总成(上/下)', '铰链总成', 'A', f'BOM-{_dk}-000', 70.0, 104000, 'SPEC-002', 'DWG-002', 1, '2024-02-01', None),
        ('SUP-T1-002', f'BOM-{_dk}-005', f'{_dn}限位器总成', '限位器', 'B', f'BOM-{_dk}-000', 65.0, 52000, 'SPEC-005', 'DWG-005', 1, '2024-02-01', None),
        ('SUP-T1-003', f'BOM-{_dk}-003', f'{_dn}门锁总成', '门锁总成', 'A', f'BOM-{_dk}-000', 58.0, 52000, 'SPEC-003', 'DWG-003', 1, '2024-03-01', None),
        ('SUP-T1-004', f'BOM-{_dk}-004', f'{_dn}玻璃升降器总成', '升降器', 'A', f'BOM-{_dk}-000', 60.0, 52000, 'SPEC-004', 'DWG-004', 1, '2024-03-01', None),
        ('SUP-T1-006', f'BOM-{_dk}-006', f'{_dn}密封条', '密封条', 'C', f'BOM-{_dk}-000', 45.0, 52000, 'SPEC-006', 'DWG-006', 0, '2024-04-01', None),
        ('SUP-T2-001', f'BOM-{_dk}-201', f'{_dn}铰链螺栓M8', '高强度螺栓', 'A', f'BOM-{_dk}-002', 80.0, 416000, 'SPEC-201', 'DWG-201', 0, '2024-02-15', None),
        ('SUP-T2-001', f'BOM-{_dk}-203', f'{_dn}锁体螺栓M6', '高强度螺栓', 'A', f'BOM-{_dk}-003', 85.0, 156000, 'SPEC-203', 'DWG-203', 0, '2024-02-15', None),
        ('SUP-T2-002', f'BOM-{_dk}-101', f'{_dn}铰链锻件', '铰链锻件', 'A', f'BOM-{_dk}-002', 75.0, 104000, 'SPEC-101', 'DWG-101', 0, '2024-02-01', None),
        ('SUP-T2-003', f'BOM-{_dk}-102', f'{_dn}锁芯组件', '锁芯组件', 'A', f'BOM-{_dk}-003', 90.0, 52000, 'SPEC-102', 'DWG-102', 0, '2024-03-01', None),
        ('SUP-T2-004', f'BOM-{_dk}-103', f'{_dn}内板冲压件', '冲压件', 'B', f'BOM-{_dk}-001', 70.0, 52000, 'SPEC-103', 'DWG-103', 1, '2024-04-01', None),
    ]
MATERIALS += [
    ('SUP-T1-005', 'MAT-MOTOR-001', '升降电机', '电机', 'A', 'BOM-LF-004', 55.0, 104000, 'SPEC-M01', 'DWG-M01', 1, '2024-03-01', None),
    ('SUP-T3-001', 'MAT-COATING-001', '达克罗涂层加工', '表面处理', 'A', 'BOM-LF-203', 100.0, 156000, 'SPEC-C01', 'DWG-C01', 0, '2024-02-20', None),
    ('SUP-T3-002', 'MAT-STEEL-001', '合金结构钢', '原材料', 'B', 'BOM-LF-101', 45.0, 5200, 'SPEC-S01', 'DWG-S01', 1, '2024-01-10', None),
    ('SUP-T3-003', 'MAT-WIRE-001', '冷镦线材', '原材料', 'B', 'BOM-LF-201', 30.0, 6800, 'SPEC-W01', 'DWG-W01', 1, '2024-01-10', None),
    ('SUP-T3-004', 'MAT-PLASTIC-001', '改性塑料粒子', '原材料', 'C', 'BOM-LF-006', 40.0, 3200, 'SPEC-P01', 'DWG-P01', 1, '2024-04-01', None),
]

# 供应商过程特性规格（控制图 / Cpk 的规格限唯一来源）
METRIC_SPECS = [
    ('BOM-LF-203', 'FRICTION', '摩擦系数', '', 'I-MR', 0.10, 0.14, 0.12, 'A', 1, '每批 5 件'),
    ('BOM-LF-203', 'TENSILE', '抗拉强度', 'MPa', 'I-MR', 1000, 1200, 1100, 'A', 1, '每批 5 件'),
    ('BOM-LF-201', 'FRICTION', '摩擦系数', '', 'I-MR', 0.10, 0.16, 0.13, 'A', 1, '每批 5 件'),
    ('MAT-COATING-001', 'FILM_THK', '达克罗膜厚', 'μm', 'I-MR', 6, 12, 9, 'A', 1, '每批 5 件'),
    ('BOM-LF-102', 'GAP', '锁芯装配间隙', 'mm', 'XBAR-R', 0.10, 0.30, 0.20, 'A', 5, '每班 5 组'),
    ('BOM-LF-101', 'HARDNESS', '铰链锻件硬度', 'HB', 'I-MR', 180, 240, 210, 'A', 1, '每批 5 件'),
    ('BOM-LF-103', 'THICKNESS', '内板板厚', 'mm', 'I-MR', 0.70, 0.90, 0.80, 'B', 1, '每批 5 件'),
    ('BOM-LF-006', 'COMPRESS', '压缩永久变形', '%', 'I-MR', 0, 30, 15, 'C', 1, '每周 5 件'),
    ('MAT-WIRE-001', 'DIAMETER', '线材直径', 'mm', 'XBAR-R', 5.90, 6.10, 6.00, 'B', 5, '每批 5 组'),
    ('MAT-STEEL-001', 'YS', '屈服强度', 'MPa', 'I-MR', 340, 420, 380, 'B', 1, '每批 5 件'),
    ('MAT-MOTOR-001', 'CURRENT', '空载电流', 'A', 'I-MR', 0.80, 1.20, 1.00, 'A', 1, '每批 5 件'),
    ('MAT-PLASTIC-001', 'MFI', '熔体流动速率', 'g/10min', 'I-MR', 8, 14, 11, 'C', 1, '每周 5 件'),
]

# 物料 → 供应商（反查，生成过程样本/IQC 时用）
MAT_SUP = {m[1]: m[0] for m in MATERIALS if m[1] != 'BOM-RF-203'}

# 供应商质量画像：供应商码 → 画像指标（供评分引擎计算 quality_score）
#   key: 快照日期 → {code: metrics}，由 gen_supplier_profile 现算

# 螺栓批次：LOT-2610-B 为 S1 故事线问题批次
BOLT_LOTS = [
    ('LOT-2608-A', date(2026, 8, 13),  date(2026, 9, 10),  'SUP-T2-001', True),
    ('LOT-2609-A', date(2026, 9, 11),  date(2026, 10, 19), 'SUP-T2-001', True),
    ('LOT-2610-A', date(2026, 10, 20), date(2026, 11, 2),  'SUP-T2-001', True),
    ('LOT-2610-B', date(2026, 11, 3),  date(2026, 11, 3),  'SUP-T2-001', False),  # 问题批次
    ('LOT-2610-C', date(2026, 11, 4),  date(2026, 11, 12), 'SUP-T2-001', True),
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
    for lot, s, e, _sup, ok in BOLT_LOTS:
        if s <= d <= e:
            return lot
    return 'LOT-2610-C'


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
    for dk, dv in DOORS.items():
        dname = dv['cn']
        rows += [
            (f'BOM-{dk}-000', f'{dname}总成',       'T1', None,          'SUP-T1-001', SUP_MAP['SUP-T1-001'][1], 1, 'V3.2', '2026-08-01'),
            (f'BOM-{dk}-001', f'{dname}内板总成',   'T1', f'BOM-{dk}-000', 'SUP-T1-001', SUP_MAP['SUP-T1-001'][1], 1, 'V3.2', '2026-08-01'),
            (f'BOM-{dk}-002', f'{dname}铰链总成(上/下)', 'T1', f'BOM-{dk}-000', 'SUP-T1-002', SUP_MAP['SUP-T1-002'][1], 2, 'V2.5', '2026-07-15'),
            (f'BOM-{dk}-003', f'{dname}门锁总成',   'T1', f'BOM-{dk}-000', 'SUP-T1-003', SUP_MAP['SUP-T1-003'][1], 1, 'V4.1', '2026-09-01'),
            (f'BOM-{dk}-004', f'{dname}玻璃升降器总成', 'T1', f'BOM-{dk}-000', 'SUP-T1-004', SUP_MAP['SUP-T1-004'][1], 1, 'V2.8', '2026-08-10'),
            (f'BOM-{dk}-005', f'{dname}限位器总成', 'T1', f'BOM-{dk}-000', 'SUP-T1-002', SUP_MAP['SUP-T1-002'][1], 1, 'V1.9', '2026-08-10'),
            (f'BOM-{dk}-006', f'{dname}密封条',     'T1', f'BOM-{dk}-000', 'SUP-T1-006', SUP_MAP['SUP-T1-006'][1], 1, 'V1.4', '2026-08-01'),
            (f'BOM-{dk}-101', f'{dname}铰链锻件',   'T2', f'BOM-{dk}-002', 'SUP-T2-002', SUP_MAP['SUP-T2-002'][1], 2, 'V1.2', '2026-08-01'),
            (f'BOM-{dk}-102', f'{dname}锁芯组件',   'T2', f'BOM-{dk}-003', 'SUP-T2-003', SUP_MAP['SUP-T2-003'][1], 1, 'V1.1', '2026-08-20'),
            (f'BOM-{dk}-103', f'{dname}内板冲压件', 'T2', f'BOM-{dk}-001', 'SUP-T2-004', SUP_MAP['SUP-T2-004'][1], 1, 'V1.0', '2026-08-01'),
            (f'BOM-{dk}-201', f'{dname}铰链螺栓M8', 'T2', f'BOM-{dk}-002', 'SUP-T2-001', SUP_MAP['SUP-T2-001'][1], 8, 'V1.3', '2026-09-01'),
            (f'BOM-{dk}-203', f'{dname}锁体螺栓M6', 'T2', f'BOM-{dk}-003', 'SUP-T2-001', SUP_MAP['SUP-T2-001'][1], 3, 'V1.3', '2026-09-01'),
            (f'BOM-{dk}-301', f'{dname}达克罗表面处理', 'T3', f'BOM-{dk}-203', 'SUP-T3-001', SUP_MAP['SUP-T3-001'][1], 3, 'V1.0', '2026-09-01'),
            (f'BOM-{dk}-302', f'{dname}冷镦线材',   'T3', f'BOM-{dk}-201', 'SUP-T3-003', SUP_MAP['SUP-T3-003'][1], 8, 'V1.0', '2026-09-01'),
        ]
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
    ('BOM-LF-203', 'FRICTION'),   # S1/S2 摩擦系数漂移
    ('MAT-COATING-001', 'FILM_THK'),  # S2 膜厚漂移（根因）
    ('BOM-LF-102', 'GAP'),
    ('BOM-LF-101', 'HARDNESS'),
    ('BOM-LF-103', 'THICKNESS'),
    ('MAT-WIRE-001', 'DIAMETER'),
]

#: 故事线：某供应商某特性在指定日期起均值漂移
METRIC_DRIFT = {
    ('SUP-T2-001', 'FRICTION'): (date(2026, 10, 20), 0.0105),   # 0.12 → 0.135
    ('SUP-T3-001', 'FILM_THK'): (date(2026, 9, 28), 0.55),      # 9 → 10.4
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
                if supplier == 'SUP-T2-001' and metric_code == 'FRICTION' and d == date(2026, 11, 3):
                    value = 0.161  # S1 问题批次实测值
                sample_rows.append((
                    f'SPS-{seq:06d}', supplier, material_no,
                    lot_of_day(d) if metric_code == 'FRICTION' else f'{supplier[-3:]}-{d:%m%d}',
                    metric_code, i + 1, k + 1, f2(value, 4),
                    datetime.combine(d, datetime.min.time()) + timedelta(hours=9, minutes=k * 45),
                    rng.choice(['CMM-01', 'CMM-02', 'HG-01']), rng.choice(OPERATORS_A + OPERATORS_B),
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


def gen_equipment():
    rows = []
    st_map = {}
    for dk, dv in DOORS.items():
        st1, st2 = f"ST-{dv['prefix']}-01", f"ST-{dv['prefix']}-02"
        st_map[dk] = (st1, st2)
        rows.append((st1, '工位', f"{dv['cn']}合装工位", LINES[0], dv['mount'], None, None, '2024-12-16', None, None, '在用'))
        rows.append((st2, '工位', f"{dv['cn']}分装工位", LINES[0], dv['sub'],  None, None, '2024-12-16', None, None, '在用'))
        names = ['伺服拧紧轴（铰链-车身）', '伺服拧紧轴（铰链-门体）', '伺服拧紧轴（限位器）', '伺服拧紧轴（锁体/升降器）']
        stns = [dv['mount'], dv['mount'], dv['sub'], dv['sub']]
        for i, tq in enumerate(dv['tools']):
            last = '2026-10-28' if tq != 'TQ-011' else '2026-11-08'  # S3 后重新标定
            rows.append((tq, '工具', names[i], LINES[0], stns[i], 'Atlas PF6000（模拟）',
                         '2-50 N·m', '2024-11-20', 180, last, '在用'))
    for i, st in enumerate(WELD_STATIONS):
        rows.append((f'ST-W-{i+1:02d}', '工位', f'车身主焊工位{i+1}', LINES[1], st, None, None, '2024-12-16', None, None, '在用'))
    for wd in WELDERS:
        rows.append((wd, '设备', '中频伺服焊枪（模拟）', LINES[1], rng.choice(WELD_STATIONS),
                     'Bosch PSG6000（模拟）', '4-14 kA', '2024-11-20', 180, '2026-10-25', '在用'))
    rows.append(('ST-P-01', '工位', '面漆喷涂工位', LINES[2], 'P-PAIN-01', None, None, '2024-12-16', None, None, '在用'))
    for pt in PAINTERS:
        rows.append((pt, '设备', '静电喷涂机器人（模拟）', LINES[2], 'P-PAIN-01',
                     'Durr EcoBell（模拟）', '0-100 kV', '2024-11-20', 180, '2026-10-25', '在用'))
    for env in ENV_SENSORS:
        rows.append((env, '设备', '车间温湿度传感器（模拟）', LINES[0], None,
                     'Testo 435（模拟）', '-20-60 ℃', '2024-11-20', 365, '2026-09-30', '在用'))
    header = ['resource_code', 'resource_type', 'resource_name', 'line_name', 'station_code',
              'model', 'measure_range', 'commission_date', 'calib_cycle_days', 'last_calib_date', 'status']
    path, n = csv_write('mes_equipment.csv', header, rows)
    return path, n, st_map


def gen_process_route():
    rows = []
    for dk, dv in DOORS.items():
        for (seq, part, stype, bolt, cls, strategy, tq, lo, hi, ang, tol, crit) in POINT_TEMPLATE:
            tool = {'mount': dv['tools'][0] if seq <= 4 else dv['tools'][1],
                    'sub': dv['tools'][2] if seq <= 8 else dv['tools'][3]}[stype]
            station = dv['mount'] if stype == 'mount' else dv['sub']
            rows.append((f"{dv['prefix']}-{seq:02d}", part, station, bolt, cls, strategy,
                         tq, lo, hi, ang, tol, tool, crit, '模拟值，待客户工艺文件确认'))
    header = ['point_id', 'part_name', 'station_code', 'bolt_spec', 'property_class', 'strategy',
              'target_torque', 'lower_torque', 'upper_torque', 'target_angle', 'angle_tolerance',
              'tool_id', 'criticality', 'remark']
    return csv_write('mes_process_route.csv', header, rows)


# ----------------------------------------------------------------------------
# 2. 工单 / 车辆 / 拧紧结果 / 曲线特征（核心事实数据，含异常故事线埋点）
# ----------------------------------------------------------------------------

def gen_production():
    days = production_days()
    wo_rows, veh_rows, res_rows, curve_rows = [], [], [], []
    vin_seq = 0
    rec_seq = 0
    gt_records = {'S1': [], 'S2': [], 'S3': [], 'S4': []}
    s1_vins, defect_pool = [], []
    lp_tighten = []

    # S2/S4 故事线目标车辆集合（生成时按日期+班次内序号命中）
    s2_hits, s4_vins = {}, set()
    for d in days:
        if d == date(2026, 11, 5):
            s2_hits[d] = set(rng.sample(range(52), 8))
        if d == date(2026, 11, 9):
            s4_hits = set(rng.sample(range(26, 52), 5))  # B 班（OP-1026 在 B 班）
        else:
            s4_hits = set()
        # ---- 工单（按日 + 班次） ----
        order_no = f"WO-S800-{d.strftime('%m%d')}"
        for shift in ('A', 'B'):
            wo_rows.append((order_no, 'S800', d.isoformat(), 26, shift, LINES[0], '已完成'))

        for i in range(CFG['vehicles_per_day']):
            shift = 'A' if i < 26 else 'B'
            idx_in_shift = i % 26
            vin_seq += 1
            vin = f"LJ1S800A26M{vin_seq:06d}"
            shift_start = datetime.combine(d, datetime.min.time()) + timedelta(hours=6, minutes=30) if shift == 'A' \
                else datetime.combine(d, datetime.min.time()) + timedelta(hours=14, minutes=30)
            pass_time = shift_start + timedelta(minutes=6 * idx_in_shift, seconds=rng.randint(0, 45))
            cfg, color = rng.choice(CONFIGS), rng.choice(COLORS)
            lot = lot_of_day(d)
            if d == date(2026, 11, 3) and shift == 'B':
                lot = 'LOT-2610-C'  # RW001 上午锁定问题批次，B 班切换新批次
            veh_rows.append((vin, order_no, 'S800', cfg, color, d.isoformat(), shift,
                             pass_time.strftime('%Y-%m-%d %H:%M:%S'), '已下线'))

            operator_pool = OPERATORS_A if shift == 'A' else OPERATORS_B
            operator = rng.choice(operator_pool)
            # S4：11-09 B 班命中车辆由新员工 OP-1026 操作 LR 分装
            is_s4 = (d == date(2026, 11, 9)) and (i in s4_hits)
            is_s2 = (d in s2_hits) and (i in s2_hits[d])
            is_s1 = (d == date(2026, 11, 3)) and shift == 'A' and idx_in_shift < 24
            if is_s1:
                s1_vins.append(vin)
            s2_point = None
            if is_s2:
                s2_point = ('LF', rng.choice([9, 10, 11, 12, 13, 14]))

            curve_seq = 0
            for dk, dv in DOORS.items():
                for (seq, part, stype, bolt, cls, strategy, tq, lo, hi, ang, tol, crit) in POINT_TEMPLATE:
                    rec_seq += 1
                    record_id = f"R{rec_seq:06d}"
                    point_id = f"{dv['prefix']}-{seq:02d}"
                    station = dv['mount'] if stype == 'mount' else dv['sub']
                    tool = {'mount': dv['tools'][0] if seq <= 4 else dv['tools'][1],
                            'sub': dv['tools'][2] if seq <= 8 else dv['tools'][3]}[stype]
                    ts = pass_time + timedelta(seconds=8 * (14 * list(DOORS).index(dk) + seq - 1))
                    program_no = f"PRG-S800-{dv['prefix']}-{seq:02d}"
                    op = operator
                    # ---- 正常值 ----
                    final_tq = rng.gauss(tq, max(tq * 0.012, 0.06))
                    final_ang = rng.gauss(ang, tol / 3.5)
                    peak_tq = final_tq + abs(rng.gauss(0.4, 0.3))
                    status, err, judge = 'OK', None, '正常'
                    # ---- 故事线注入 ----
                    if is_s1 and dk == 'LF' and seq in (9, 10, 11):
                        final_tq = rng.gauss(6.9, 0.15)          # 低于下限 7.2 约 12~17%
                        peak_tq = final_tq + abs(rng.gauss(0.3, 0.2))
                        status, err, judge = 'NOK', 'E-LOW', '异常-扭矩偏低'
                        gt_records['S1'].append(record_id)
                    elif is_s2 and (dk, seq) == s2_point:
                        peak_tq = final_tq * rng.uniform(0.55, 0.65)   # 峰值骤降
                        final_ang = ang + tol * rng.uniform(2.0, 2.6)  # 角度突增
                        status, err, judge = 'NOK', 'E-SLIP', '滑牙'
                        gt_records['S2'].append(record_id)
                    elif d == date(2026, 11, 7) and dk == 'LF' and seq in (1, 2, 3, 4):
                        final_tq = final_tq * 1.021 * rng.uniform(1.02, 1.10)  # 标定漂移
                        peak_tq = final_tq + abs(rng.gauss(0.4, 0.3))
                        gt_records['S3'].append(record_id)
                        if final_tq > hi:
                            status, err, judge = 'NOK', 'E-HIGH', '异常-扭矩偏高'
                    elif is_s4 and dk == 'LR' and seq in (12, 13):
                        op = 'OP-1026'
                        final_tq = rng.gauss(6.8, 0.2)
                        peak_tq = final_tq + abs(rng.gauss(0.3, 0.2))
                        status, err, judge = 'NOK', 'E-LOW', '异常-扭矩偏低'
                        gt_records['S4'].append(record_id)
                    else:
                        # ---- 限值判定 + 背景随机异常 ----
                        if final_tq < lo:
                            status, err, judge = 'NOK', 'E-LOW', '异常-扭矩偏低'
                        elif final_tq > hi:
                            status, err, judge = 'NOK', 'E-HIGH', '异常-扭矩偏高'
                        elif abs(final_ang - ang) > tol:
                            status, err, judge = 'NOK', 'E-ANGLE', '异常-角度超差'
                        elif rng.random() < CFG['bg_nok_prob']:
                            status, err = 'NOK', rng.choice(['E-LOW', 'E-HIGH', 'E-ANGLE'])
                            final_tq = lo * rng.uniform(0.9, 0.97) if err == 'E-LOW' else hi * rng.uniform(1.03, 1.1)
                            judge = '异常-扭矩偏低' if err == 'E-LOW' else '异常-扭矩偏高'
                    if status == 'NOK' and rng.random() < 0.5:
                        defect_pool.append((vin, station, part, point_id, ts, judge))
                    curve_seq += 1
                    curve_id = f"CV-{d.strftime('%Y%m%d')}-{curve_seq:04d}-{rec_seq % 100000:05d}"
                    keep_curve = (status == 'NOK') or (rng.random() < CFG['curve_sample_rate'])
                    res_rows.append((record_id, vin, order_no, station, point_id, part, program_no,
                                     tool, ts.strftime('%Y-%m-%d %H:%M:%S'), tq, f2(peak_tq),
                                     f2(final_tq), f2(final_ang, 1), status, err, 1, op, shift,
                                     curve_id if keep_curve else None, lot))
                    if keep_curve:
                        snug = f2(max(0.6, tq * rng.uniform(0.08, 0.14)))
                        peak_ang = f2(final_ang + rng.uniform(-3, 5), 1) if status == 'OK' else None
                        dur = int(rng.gauss(420, 35)) + (rng.randint(80, 240) if status == 'NOK' else 0)
                        scatter = f2(abs(rng.gauss(0.9, 0.25)), 2) + (0.5 if status == 'NOK' else 0)
                        curve_rows.append((curve_id, record_id, 100, snug, peak_ang, 'N', dur,
                                           f2(scatter, 2), judge))
                    # 拧紧结果同时写一份到时序库（供 SPC/CPK 从 InfluxDB 取数演示）
                    lp_tighten.append(
                        'tightening_result,line=%s,station=%s,point_id=%s,tool_id=%s,shift=%s '
                        'final_torque=%s,final_angle=%s,peak_torque=%s,ok=%di,vin="%s" %d'
                        % (LINES[0], station, point_id, tool, shift,
                           f2(final_tq), f2(final_ang, 1), f2(peak_tq),
                           1 if status == 'OK' else 0, vin,
                           int(ts.timestamp() * 1e9)))

    header_wo = ['order_no', 'vehicle_model', 'plan_date', 'plan_qty', 'shift', 'line_name', 'status']
    header_veh = ['vin', 'order_no', 'vehicle_model', 'config_name', 'color',
                  'produce_date', 'shift', 'lf_pass_time', 'vehicle_status']
    header_res = ['record_id', 'vin', 'order_no', 'station_code', 'point_id', 'part_name',
                  'program_no', 'tool_id', 'ts', 'target_torque', 'peak_torque', 'final_torque',
                  'final_angle', 'status_code', 'error_code', 'tighten_seq', 'operator_id',
                  'shift', 'curve_id', 'bolt_lot']
    header_cv = ['curve_id', 'record_id', 'sample_rate', 'snug_torque', 'peak_angle',
                 'yield_flag', 'duration_ms', 'scatter_6sigma', 'judge_result']
    r1 = csv_write('mes_work_order.csv', header_wo, wo_rows)
    r2 = csv_write('mes_vehicle.csv', header_veh, veh_rows)
    r3 = csv_write('mes_tightening_result.csv', header_res, res_rows)
    r4 = csv_write('mes_curve_feature.csv', header_cv, curve_rows)
    lp_path = os.path.join(LP_DIR, 'tightening_result.lp')
    with open(lp_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lp_tighten) + '\n')
    return dict(wo=r1, veh=r2, res=r3, curve=r4, gt=gt_records,
                s1_vins=s1_vins, defect_pool=defect_pool, days=days,
                lp_tighten=(lp_path, len(lp_tighten)))


# ----------------------------------------------------------------------------
# 3. 设备时序数据（InfluxDB line protocol）
# ----------------------------------------------------------------------------
# 参数定义：(参数编码, 参数名, 单位, 生产时段均值, 波动, 空闲均值)
TOOL_PARAMS = [('P-SPD', '主轴转速', 'rpm', 325, 5),
               ('P-CUR', '电机电流', 'A', 3.4, 0.35),
               ('P-TMP', '轴端温度', '℃', 38, 25)]
WELD_PARAMS = [('P-CURW', '焊接电流', 'kA', 9.5, 0.1),
               ('P-FORC', '电极压力', 'kN', 3.2, 0.1),
               ('P-CYC',  '焊接周波', 'cyc', 12, 12)]
PAINT_PARAMS = [('P-TMP',  '烘箱温度', '℃', 145, 40),
                ('P-HUM',  '烘箱湿度', '%RH', 55, 45),
                ('P-FLOW', '涂料流量', 'mL/min', 380, 5),
                ('P-HV',   '静电电压', 'kV', 85, 10)]
ENV_PARAMS = [('P-TMT', '环境温度', '℃', 22, 21),
              ('P-HMT', '环境湿度', '%RH', 50, 48)]


def gen_timeseries(days):
    """按产线分文件输出 line protocol。返回 [(path, lines)]"""
    interval = CFG['ts_interval_sec']
    total_days = (days[-1] - days[0]).days + 1
    series = []
    for dk, dv in DOORS.items():
        for tq in dv['tools']:
            station = dv['mount'] if tq in dv['tools'][:2] else dv['sub']
            for p in TOOL_PARAMS:
                series.append(('mes_tool_metric', LINES[0], station, tq, p))
    for wd in WELDERS:
        for p in WELD_PARAMS:
            series.append(('mes_tool_metric', LINES[1], rng.choice(WELD_STATIONS), wd, p))
    for pt in PAINTERS:
        for p in PAINT_PARAMS:
            series.append(('mes_tool_metric', LINES[2], 'P-PAIN-01', pt, p))
    for env in ENV_SENSORS:
        for p in ENV_PARAMS:
            series.append(('mes_env_metric', LINES[0], '车间', env, p))

    buckets = {}  # (measurement, line) -> list[str]
    prod_set = set(days)
    span_days = (days[-1] - days[0]).days + 1
    for day_i in range(span_days):
        d = days[0] + timedelta(days=day_i)
        is_prod = d in prod_set
        if not is_prod:
            # 停产日只采集环境 + 少量设备待机数据
            day_series = [s for s in series if s[0] == 'mes_env_metric']
        else:
            day_series = series
        for (meas, line, station, dev, (pcode, pname, unit, base, idle)) in day_series:
            t = datetime.combine(d, datetime.min.time()) + timedelta(hours=6)
            while t.hour < 22 or (t.hour == 22 and t.minute <= 30):
                producing = (6 <= t.hour < 14) or (14.5 <= t.hour + t.minute / 60 < 22.5)
                if meas == 'mes_env_metric':
                    val = base + math.sin((t.hour - 9) / 24 * 2 * math.pi) * 2.5 + rng.gauss(0, 0.4)
                    status_i, alarm = 0, None
                elif producing:
                    val = base + rng.gauss(0, base * 0.02)
                    # S5：TQ-026 轴端温度全窗口缓升 38→47，越过 45 阈值后带报警
                    if dev == 'TQ-026' and pcode == 'P-TMP':
                        val += 9.0 * (day_i / max(span_days - 1, 1))
                    status_i, alarm = 0, None
                    if dev == 'TQ-026' and pcode == 'P-TMP' and val > 45:
                        status_i, alarm = 1, 'A-TMP-H'
                    elif rng.random() < 0.002:
                        status_i, alarm = 1, 'A-SPK'
                else:
                    val = idle + rng.gauss(0, max(idle * 0.03, 0.05))
                    if dev == 'TQ-026' and pcode == 'P-TMP':
                        val += 9.0 * (day_i / max(span_days - 1, 1)) * 0.6
                    status_i, alarm = 0, None
                line_lp = ('%s,line=%s,station=%s,equipment=%s,param_code=%s,param_name=%s '
                           'value=%s,status=%di%s %d' % (
                               meas, line, station, dev, pcode, pname, f2(val, 2), status_i,
                               (',alarm_code="%s"' % alarm) if alarm else '',
                               int(t.timestamp() * 1e9)))
                buckets.setdefault((meas, line), []).append(line_lp)
                t += timedelta(seconds=interval)

    out = []
    for (meas, line), lines in buckets.items():
        fname = '%s_%s.lp' % (meas, line)
        path = os.path.join(LP_DIR, fname)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        out.append((path, len(lines)))
    return out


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
        # 与 services/supplier_score.py::_iqc_metrics 同口径：
        # 不良件数 / 来料件数（交付 PPM），不是 / 抽检数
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
        groups.setdefault((r[2].replace('BOM-RF-', 'BOM-LF-'), r[4]), []).append(float(r[7]))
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
    # 准入级别分：与 access_levels 常量同源（services/supplier_score.py 用同一张表）
    m['access_score'] = float(
        score_engine.DEFAULT_CONFIG['access_levels'][x['access_level']]
    )

    # ── 异常影响（MES 侧已按供应商统计的原始量）──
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


def gen_quality(prod, sup_facts=None):
    days = prod['days']
    defect_rows, spc_rows, iqc_rows, rw_rows, tr_rows = [], [], [], [], []
    health_rows, profile_rows = [], []
    facts = dict(sup_facts or {'sample': [], 'delivery': [], 'audit': []})

    # ---- 缺陷事件 ----
    qe = 0
    for (vin, station, part, point_id, ts, judge) in prod['defect_pool'][:160]:
        qe += 1
        sev = '轻微' if judge == '正常' else ('一般' if '偏低' in judge or '偏高' in judge else '严重')
        code = {'异常-扭矩偏低': 'D-LOW', '异常-扭矩偏高': 'D-HIGH',
                '异常-角度超差': 'D-ANG', '滑牙': 'D-SLIP'}.get(judge, 'D-SEAL')
        defect_rows.append((f'QE{qe:04d}', vin, station, part, part, code,
                            f'{part}{judge.replace("异常-", "")}（模拟记录）',
                            '在线拧紧' if '扭矩' in judge or judge == '滑牙' else '下线评审',
                            sev, ts.strftime('%Y-%m-%d %H:%M'), '返修',
                            None, '已关闭'))
    # 涂装/焊装背景缺陷
    for _ in range(30):
        qe += 1
        d = rng.choice(days)
        vin = f"LJ1S800A26M{rng.randint(1, 52 * len(days)):06d}"
        part, code, desc = rng.choice([
            ('面漆', 'D-PT', '漆膜颗粒（模拟记录）'), ('面漆', 'D-PT', '漆膜流挂（模拟记录）'),
            ('焊点', 'D-WD', '焊点飞溅（模拟记录）'), ('密封', 'D-SEAL', '密封不良（模拟记录）')])
        station = 'P-PAIN-01' if code == 'D-PT' else (rng.choice(WELD_STATIONS) if code == 'D-WD' else 'LH-SUB-02')
        defect_rows.append((f'QE{qe:04d}', vin, station, part, part, code, desc,
                            '下线评审', '轻微', datetime.combine(d, datetime.min.time()).strftime('%Y-%m-%d 16:%M'),
                            '返修', None, '已关闭'))

    # ---- SPC 判异事件 ----
    spc = 0
    def spc_add(point, rule, t, val, lcl, cl, ucl, level, vin, disp):
        nonlocal spc
        spc += 1
        spc_rows.append((f'SPC-{spc:03d}', point, '最终扭矩', 'I-MR', rule,
                         t.strftime('%Y-%m-%d %H:%M'), val, lcl, cl, ucl, level, vin, disp))
    # S1：11-03 锁体三点判异（LH-09/10/11，控制限对齐工艺路线 7.2/8/8.8）
    t0 = datetime(2026, 11, 3, 10, 5)
    for j, pt in enumerate(['LH-09', 'LH-10', 'LH-11']):
        spc_add(pt, '连续7点位于中心线同侧', t0 + timedelta(minutes=5 * j),
                7.7 + rng.uniform(-0.05, 0.08), 7.2, 8, 8.8, '判异',
                prod['s1_vins'][j] if j < len(prod['s1_vins']) else prod['s1_vins'][0],
                f'触发整改工单 RW{j + 1:03d}')
    for j, vin in enumerate(prod['s1_vins'][:12]):
        spc_add('LH-09', '单点超下限', t0 + timedelta(minutes=j + 1),
                f2(rng.gauss(6.9, 0.12)), 7.2, 8, 8.8, '红灯', vin, '在线拦截')
    # S3：11-07 铰链扭矩漂移
    spc_add('LH-01', '连续7点上升', datetime(2026, 11, 7, 9, 40),
            29.3, 25.2, 28, 30.8, '判异', None, '触发整改工单 RW004')
    # 背景黄灯预警
    for _ in range(14):
        d = rng.choice(days)
        pt = '%s-%02d' % (rng.choice(['LH', 'RH', 'LR', 'RR']), rng.randint(1, 14))
        tq = 28 if int(pt[-2:]) <= 6 else (12 if int(pt[-2:]) <= 8 else 8)
        spc_add(pt, rng.choice(['2/3点接近控制限', '连续5点同侧']),
                datetime.combine(d, datetime.min.time()) + timedelta(hours=rng.randint(7, 21)),
                f2(tq * rng.uniform(1.04, 1.08)), tq * 0.9, tq, tq * 1.1, '预警', None, '持续关注')

    # ---- IQC 来料检验（14 家 × 13 周，含抽样/不良数/缺陷等级）----
    iqc_rows = []
    iqc = 0
    spec_by_mat = {}
    for (m, code, name, unit, chart, lsl, usl, tgt, crit, n, freq) in METRIC_SPECS:
        spec_by_mat.setdefault(m, []).append((name, str(tgt), str(lsl), str(usl)))
    generic_items = [('外观', '无缺陷', None, None), ('尺寸', '合格', None, None)]

    def _lf(mat_no):
        return mat_no.replace('BOM-RF-', 'BOM-LF-')

    def _items_of(mat_no):
        items = list(spec_by_mat.get(_lf(mat_no)) or [])
        items.append(('螺纹通止规', '通', None, None))
        if not items[:-1]:
            items = items + generic_items
        return items[:3]

    iqc_week0 = date(2026, 8, 17)
    for (code, name, lv, cat, loc, score, contact) in SUPPLIERS:
        mats = sorted({_lf(m[1]) for m in MATERIALS if m[0] == code
                       and (m[4] in ('A', 'B'))})
        take = 2 if SUPPLIER_EXTRA[code]['critical'] else 1
        for mat_no in mats[:take]:
            items = _items_of(mat_no)
            for d in days:
                lot_no = f'{code.replace("SUP-", "")}-{d:%m%d}'
                lot_size = rng.randint(600, 2000)
                sample_size = 8
                # 故事线：SUP-T2-001 摩擦系数逐日恶化至 11-03 超差；
                # SUP-T1-003 螺纹通止规 10-27~11-05 重复不合格
                story_bad = (code == 'SUP-T2-001' and mat_no == 'BOM-LF-203'
                             and date(2026, 10, 26) <= d <= date(2026, 11, 3))
                story_repeat = (code == 'SUP-T1-003'
                                and date(2026, 10, 27) <= d <= date(2026, 11, 5))
                if story_bad and d == date(2026, 11, 3):
                    lot_no = 'LOT-2610-B'
                lot_defects = []
                for (item, std, lo, hi) in items:
                    if item == '摩擦系数':
                        if story_bad:
                            span = (d - date(2026, 10, 26)).days / 8.0
                            val = f2(0.132 + 0.029 * span + rng.gauss(0, 0.002), 3)
                        else:
                            val = f2(rng.uniform(0.108, 0.136), 3)
                        good = float(val) <= 0.14
                    elif item == '螺纹通止规':
                        bad = story_repeat or (story_bad and d == date(2026, 11, 3))
                        val, good = ('止规通过' if not bad else '止规不进'), not bad
                    elif item in ('抗拉强度', '铰链锻件硬度', '屈服强度'):
                        base = float(std) if std.replace('.', '').isdigit() else 1080.0
                        val = int(rng.gauss(base, base * 0.02))
                        good = True
                    elif std.replace('.', '').isdigit():
                        val = f2(rng.gauss(float(std), max(abs(float(std)) * 0.02, 0.01)), 3)
                        good = True
                    else:
                        val, good = '合格', True
                    lot_defects.append((item, std, lo, hi, val, good))
                lot_bad = any(not x[5] for x in lot_defects)
                if not lot_bad and rng.random() < 0.05:
                    # 背景偶发批次不合格：必须落到某个检验项上，否则会出现
                    # judge_result=不合格 而 defect_qty 全为 0 的自相矛盾批次。
                    idx = rng.randrange(len(lot_defects))
                    it, sd, lo_, hi_, vl, _ = lot_defects[idx]
                    lot_defects[idx] = (it, sd, lo_, hi_, vl, False)
                    lot_bad = True
                for (item, std, lo, hi, val, good) in lot_defects:
                    iqc += 1
                    row_bad = lot_bad and not good or (lot_bad and item == '摩擦系数')
                    defect_qty = rng.randint(4, 18) if row_bad else 0
                    level = ('致命' if (story_bad and d == date(2026, 11, 3)
                                       and item == '摩擦系数')
                             else '严重' if row_bad else ('轻微' if rng.random() < 0.1 else None))
                    repeat = 1 if (story_bad and item == '摩擦系数') or \
                                  (story_repeat and item == '螺纹通止规') else 0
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

    # ---- 整改闭环工单（含供应商责任单，8D 阶段）----
    rw_rows = [
        # rw_no, source, desc, resp_dept, resp_person, supplier, owner, d8, d8_due,
        # create_time, measure, plan, actual, status, verify, kb
        ('RW001', 'SPC判异', 'LH-09 锁体扭矩连续7点位于中心线同侧，12 台车超下限',
         '质量部', '李工', None, '内部', None, None, '2026-11-03 10:30',
         '锁定批次 LOT-2610-B，全检在库锁体总成', '2026-11-04', '2026-11-04',
         '已闭环', '批次隔离 480 件，复检合格', '是'),
        ('RW002', 'SPC判异', 'LH-10/LH-11 同批次扭矩偏低', '质量部', '李工', None, '内部', None, None,
         '2026-11-03 10:40', '与 RW001 合并处理', '2026-11-04', '2026-11-04', '已闭环', '合并', '是'),
        ('RW003', '缺陷', '11-03 A班 24 台车锁体点扭矩偏低拦截返修', '生产部', '王班长', None, '内部', None, None,
         '2026-11-03 11:00', '返修并复拧验证，追溯同批次车辆', '2026-11-04', '2026-11-04',
         '已闭环', '24 台全部复拧合格', '是'),
        ('RW004', 'SPC判异', 'LH-01 铰链扭矩连续7点上升，疑似 TQ-011 标定漂移',
         '设备部', '陈工', None, '内部', None, None, '2026-11-07 10:00',
         'TQ-011 停线重新标定，比对标定记录', '2026-11-08', '2026-11-08',
         '已闭环', '标定偏移 2.1% 确认，重新标定后 Cpk 恢复 1.52', '是'),
        ('RW005', '缺陷', 'TQ-014 拧紧滑牙 8 例，套筒内六角磨损', '设备部', '陈工', None, '内部', None, None,
         '2026-11-05 15:20', '更换套筒并建立按次数更换台账', '2026-11-05', '2026-11-05',
         '已闭环', '换件后复拧 30 台无滑牙', '是'),
        ('RW006', '缺陷', 'LR 升降器点扭矩偏低 5 台，新员工未按对角顺序拧紧', '生产部', '王班长', None, '内部', None, None,
         '2026-11-09 16:00', '新员工 OP-1026 再培训，工位加装顺序引导',
         '2026-11-12', '2026-11-11', '已闭环', '培训考核通过，加装防错后无复发', '是'),
        ('RW007', '预测维护', 'TQ-026 轴端温度缓升越过 45℃ 阈值', '设备部', '陈工', None, '内部', None, None,
         '2026-11-10 08:30', '安排 11-13 夜班更换轴端轴承', '2026-11-13', None,
         '进行中', None, '否'),
        ('RW008', 'SPC判异', '锁体螺栓批次 LOT-2610-B 摩擦系数 0.161 超上限 0.14',
         '采购部', '钱经理', 'SUP-T2-001', '供应商', 'D4', '2026-11-10',
         '2026-11-03 11:10', '要求 T2 宁波紧固件提交 8D，核查达克罗膜厚',
         '2026-11-08', '2026-11-07', '已闭环', '供应商回复膜厚上限下调 2μm，附复验报告', '是'),
        # ── 供应商责任 8D 工单（画像「整改闭环」维度的数据来源）──
        ('RW101', '供应商', '达克罗膜厚连续 3 批超上限，摩擦系数同步上升',
         '采购部', '周采购', 'SUP-T3-001', '供应商', 'D5', '2026-10-20',
         '2026-10-02 09:20', '要求提交 8D 并现场验证槽液浓度',
         '2026-10-18', None, '进行中', None, '否'),
        ('RW102', '供应商', '锁体螺栓螺纹通止规重复不合格', '采购部', '周采购',
         'SUP-T1-003', '供应商', 'D3', '2026-11-05', '2026-10-12 14:00',
         '要求全检在库并提交 8D，核查丝锥寿命', '2026-11-04', None, '进行中', None, '否'),
        ('RW103', '供应商', '铰链锻件硬度偏低 3 批', '采购部', '周采购',
         'SUP-T2-002', '供应商', 'D8', '2026-09-30', '2026-09-10 10:10',
         '调整回火温度曲线并复验', '2026-09-28', '2026-09-27', '已闭环', '复验硬度 205-218HB', '是'),
        ('RW104', '供应商', '锁芯装配间隙超差 2 批', '采购部', '周采购',
         'SUP-T2-003', '供应商', 'D8', '2026-08-30', '2026-08-12 11:00',
         '修模并加装检具', '2026-08-28', '2026-08-28', '已闭环', '间隙 0.16-0.24mm', '是'),
        ('RW105', '供应商', '内板板厚偏下限导致焊接飞溅', '采购部', '孙采购',
         'SUP-T2-004', '供应商', 'D8', '2026-09-20', '2026-09-02 09:00',
         '锁定钢厂牌号并复验', '2026-09-18', '2026-09-19', '已闭环', '板厚 0.78-0.84mm', '是'),
        ('RW106', '供应商', '线材直径波动偏大', '采购部', '周采购',
         'SUP-T3-003', '供应商', 'D8', '2026-10-10', '2026-09-25 15:30',
         '更换拉丝模并加严抽检', '2026-10-08', '2026-10-08', '已闭环', '直径 5.97-6.03mm', '是'),
        ('RW107', '供应商', '升降电机空载电流偏高', '采购部', '刘采购',
         'SUP-T1-005', '供应商', 'D8', '2026-10-25', '2026-10-08 10:40',
         '调整绕线参数', '2026-10-22', '2026-10-21', '已闭环', '电流 0.94-1.06A', '是'),
        ('RW108', '供应商', '密封条压缩永久变形超标', '采购部', '孙采购',
         'SUP-T1-006', '供应商', 'D8', '2026-10-05', '2026-09-18 09:30',
         '调整胶料配方', '2026-10-03', '2026-10-03', '已闭环', '变形 18-24%', '是'),
        ('RW109', '供应商', '车门总成外观划伤批量返工', '采购部', '刘采购',
         'SUP-T1-001', '供应商', 'D8', '2026-09-15', '2026-08-28 16:20',
         '增加下线防护罩', '2026-09-12', '2026-09-12', '已闭环', '连续 3 批无划伤', '是'),
    ]

    # ---- 追溯链路 ----
    tr_rows = [
        ('TR001', '反向', '锁体扭矩偏低（11-03）', '门锁总成', 'LOT-2610-B',
         '芜湖锁具科技（模拟）', '宁波紧固件（模拟）', '上海表面处理（模拟）', 'TQ-014',
         '摩擦系数 0.161 超上限 0.14', '批次表面处理膜厚偏高导致摩擦系数上升，同扭矩下预紧力不足', '已确认'),
        ('TR002', '正向', prod['s1_vins'][0] if prod['s1_vins'] else 'LJ1S800A26M000001',
         '门锁总成', 'LOT-2610-B', '芜湖锁具科技（模拟）', '宁波紧固件（模拟）',
         '上海表面处理（模拟）', 'TQ-014', '扭矩偏低', '关联 VIN 24 台，全部拦截返修', '已确认'),
        ('TR003', '反向', '拧紧滑牙（11-05）', '锁体螺栓M6', 'LOT-2610-C',
         '芜湖锁具科技（模拟）', '宁波紧固件（模拟）', '上海表面处理（模拟）', 'TQ-014',
         '峰值扭矩骤降+角度突增', '套筒内六角磨损导致打滑，与来料无关', '已确认'),
        ('TR004', '反向', '铰链扭矩偏高（11-07）', '铰链总成', 'LOT-2610-C',
         '合肥精工铰链（模拟）', '苏州金属成型（模拟）', '江苏钢贸（模拟）', 'TQ-011',
         '工具标定偏移 2.1%', '标定漂移，与锻件尺寸链无关', '已确认'),
        ('TR005', '正向', 'LR 升降器扭矩偏低（11-09）', '玻璃升降器总成', 'LOT-2610-C',
         '常州车窗系统（模拟）', '宁波紧固件（模拟）', '上海表面处理（模拟）', 'TQ-022',
         '操作顺序不符', '新员工未按对角顺序拧紧，运维层问题', '已确认'),
    ]

    # ---- 设备健康度每日快照 ----
    tools = [tq for dv in DOORS.values() for tq in dv['tools']]
    for d in days:
        prog = (d - days[0]).days / max((days[-1] - days[0]).days, 1)
        for tq in tools:
            if tq == 'TQ-026':
                score = 92 - 31 * prog + rng.gauss(0, 1)
                metric, cur, th = '轴端温度 ℃', f2(38 + 9 * prog, 1), 45
                fw = '2026-11-13 ~ 11-19' if cur > th else '暂不预警'
                mw, rc, conf = '2026-11-13 夜班', '设备磨损', 0.82
            elif tq == 'TQ-014':
                base = 92 - (22 * prog if d < date(2026, 11, 6) else
                             22 * (date(2026, 11, 6) - days[0]).days / max((days[-1] - days[0]).days, 1))
                score = base + (10 if d >= date(2026, 11, 6) else 0) + rng.gauss(0, 1)  # 换套筒后回升
                metric = '6σ扭矩散布 %'
                cur = f2(1.42 - (0.4 if d >= date(2026, 11, 6) else 0), 2)
                th = 1.2
                fw = '已处置（11-05 换套筒）' if d >= date(2026, 11, 6) else '2026-11-06 ~ 11-10'
                mw, rc, conf = '2026-11-05 已完成' if d >= date(2026, 11, 6) else '2026-11-05 白班', '设备磨损', 0.78
                metric = metric
                health_rows.append((tq, f2(max(score, 55), 1), metric, cur, th, fw, mw, rc, conf, d.isoformat()))
                continue
            else:
                score = rng.gauss(88, 4)
                metric, cur, th = '主轴电流 A', f2(rng.gauss(3.4, 0.08), 2), 3.6
                fw, mw, rc, conf = '暂不预警', '计划保养', '计划保养', 0.6
            health_rows.append((tq, f2(min(max(score, 55), 99), 1), metric, cur, th, fw, mw, rc, conf, d.isoformat()))

    # ---- 供应商质量画像（周快照 3 期，六维加权 + 穿透 + 一票否决）----
    facts['iqc'] = iqc_rows
    facts['rw'] = rw_rows
    for snap in PROFILE_SNAPS:
        # 先算本轮快照的异常影响原始量（MES 侧已统计到供应商维度）
        impact = {}
        for (code, name, lv, cat, loc, sc, ct) in SUPPLIERS:
            if code == 'SUP-T2-001' and snap >= date(2026, 11, 2):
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
            # 第一轮：先算自身分（穿透需要下级的自身分）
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
                           'root_cause_cat', 'confidence', 'snapshot_date'], health_rows))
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
        ('FM-001', '车门分装', 'TQ-014', '锁体扭矩不足', '螺栓摩擦系数偏高，同扭矩下预紧力不足', '参数层',
         '门锁松动、行驶异响，严重时锁止失效', 7, 8, 5, 280, '扭矩-角度曲线斜率判定', '摩擦系数窗口管控、批次膜厚控制', 4),
        ('FM-002', '车门分装', 'TQ-014', '拧紧滑牙', '套筒内六角磨损或螺栓螺纹损伤', '硬件层',
         '连接失效、需返修更换', 8, 6, 4, 192, '峰值扭矩骤降+角度突增', '套筒按次数更换、来料螺纹抽检', 6),
        ('FM-003', '车门合装', 'TQ-011', '铰链扭矩偏高', '工具标定漂移或程序目标值错误', '参数层',
         '铰链变形、车门间隙超差', 6, 7, 5, 210, '与标定记录比对', '标定周期管理、程序版本管控', 3),
        ('FM-004', '车门合装', 'TQ-011', '铰链角度不足', '铰链锻件尺寸链偏差、装配间隙偏大', '工况层',
         '车门下垂、开闭不顺', 7, 6, 6, 252, '角度-扭矩曲线贴合点偏移', '锻件尺寸链管控、来料抽检', 5),
        ('FM-005', '车门分装', 'TQ-018', '升降器扭矩偏低', '操作员未按对角顺序拧紧', '运维层',
         '玻璃升降卡滞、异响', 5, 6, 6, 180, '拧紧顺序防错记录', '顺序引导防错、新员工培训', 3),
        ('FM-006', '车门分装', 'TQ-026', '轴端温度超阈值', '轴承磨损导致摩擦发热', '硬件层',
         '拧紧轴抱死、非计划停机', 7, 5, 4, 140, '轴端温度趋势监控', '温度阈值预警、按健康度计划更换', 2),
        ('FM-007', '车身主焊', 'WD-011', '焊点虚焊', '电极帽磨损或焊接电流漂移', '硬件层',
         '焊点强度不足、车身刚度下降', 8, 5, 5, 200, '焊接电流曲线判定', '电极帽按点数修磨更换', 3),
        ('FM-008', '车身主焊', 'WD-012', '焊点飞溅', '电极力不足或板件间隙大', '工况层',
         '外观缺陷、焊核偏小', 5, 6, 5, 150, '动态电阻曲线监控', '电极压力闭环、装配间隙管控', 2),
        ('FM-009', '面漆喷涂', 'PT-011', '漆膜颗粒', '喷涂环境洁净度不足或涂料过滤失效', '工况层',
         '外观缺陷、返工打磨', 4, 7, 6, 168, '环境粒子计数+视觉检测', '洁净度监控、涂料过滤更换', 4),
        ('FM-010', '面漆烘干', 'PT-013', '漆膜附着力不足', '烘箱温度低于工艺窗口', '参数层',
         '漆膜脱落、防腐失效', 7, 4, 6, 168, '烘箱温度曲线跟踪', '炉温曲线每日校验', 1),
        ('FM-011', '车门合装', 'TQ-012', '限位器漏拧', '操作漏工序或防错失效', '运维层',
         '限位功能失效、车门过开', 8, 3, 7, 168, '拧紧计数与工序联锁', '工序互锁、计数防错', 1),
        ('FM-012', '车门分装', 'TQ-022', '螺栓混批', '批次切换未清线', '运维层',
         '追溯断链、批次风险扩散', 6, 4, 7, 168, '批次扫码绑定校验', '批次切换清线确认', 1),
    ]
    return csv_write('mes_fmea_failure_mode.csv',
                     ['fm_id', 'process_name', 'equipment_id', 'failure_mode', 'failure_cause',
                      'dim_category', 'effect', 'severity_s', 'occurrence_o', 'detection_d',
                      'rpn', 'detect_method', 'control_measure', 'history_freq'], rows)


def gen_poc_tables(gt):
    cases = [
        ('TC-01', '统一质量数据中台', '全量数据接入', '导入全部拧紧记录、车辆、时序数据',
         '入库条数与源一致，无字段丢失', '核心 8 字段完整率 ≥99.5%', '06/05/08', 'P0'),
        ('TC-02', '统一质量数据中台', 'BOM 多级层级校验', '导入 BOM（T1/T2/T3）',
         'T1→T2→T3 链路可完整展开', '链路完整率 100%，无断链、无孤立节点', '01/02', 'P0'),
        ('TC-03', '统一质量数据中台', '时序连续性校验', '人为删除 TQ-014 连续 3 个时点',
         '系统标出断点并触发补采', '断点检出率 100%，补采记录可追溯', '08', 'P0'),
        ('TC-04', 'SPC/CPK', 'Cpk 自动计算', '取 LH-09 全量最终扭矩',
         '输出 Cpk、控制图参数', '与手工复算偏差 ≤0.01，且给出样本量', '06', 'P0'),
        ('TC-05', 'SPC/CPK', '判异规则触发', '注入连续7点同侧序列',
         '触发判异事件并推送', '判异准确率 ≥95%，误报率 ≤5%', '10/06', 'P0'),
        ('TC-06', '根因分析', '锁体扭矩偏低根因定位', '输入 11-03 异常簇',
         '输出四维根因排序，T2 供应商批次置顶', '根因命中率（Top3）≥90%', '06/09/16/13', 'P0'),
        ('TC-07', '根因分析', '滑牙根因定位', '输入 11-05 滑牙记录',
         '定位硬件层-套筒磨损', '与真值标注一致', '06/07/15', 'P0'),
        ('TC-08', '追溯', '正向批次追溯', '输入批次 LOT-2610-B',
         '输出全部受影响 VIN 清单', 'VIN 召回完整率 100%', '13/06/16', 'P0'),
        ('TC-09', '追溯', '反向 VIN 追溯', '输入任一问题 VIN',
         '展开 零件→批次→T1/T2/T3→设备 链路', '链路层级完整', '13/01/03', 'P0'),
        ('TC-10', '供应商画像', '风险分级穿透', '查看 SUP-T2-001 画像',
         '风险等级 11-03 所在周升为高', '分级与异常频次一致', '11/16/10', 'P1'),
        ('TC-11', '预测维护', 'TQ-026 温度趋势预警', '查看设备健康度快照',
         '给出故障窗口与维护建议', '预警早于温度越限 ≥2 天', '12/08', 'P1'),
        ('TC-12', '知识图谱', '图谱关联查询', '查询 失效模式→设备→批次→VIN 路径',
         '多跳路径可返回', '查询响应 ≤3s', '图谱', 'P1'),
        ('TC-13', '整改闭环', '整改工单联动', 'SPC 判异触发 RW 工单',
         '工单状态可闭环并回流知识库', '闭环率 100%', '14/10/15', 'P1'),
        ('TC-14', '统一质量数据中台', '多产线数据隔离与汇总', '按产线维度查询',
         '车门/焊装/涂装数据可分可合', '维度过滤正确率 100%', '03/08', 'P2'),
        ('TC-15', 'SPC/CPK', '关键度分级管控', '按 A/B/C 关键度过滤拧紧点',
         'A 类点全量监控', '分级覆盖率 100%', '04/06', 'P2'),
    ]
    outs = [csv_write('poc_test_case.csv',
                      ['case_id', 'domain', 'scenario', 'input_action', 'expected',
                       'criteria', 'rel_tables', 'priority'], cases)]

    gt_rows = [
        ('GT-01', ','.join(gt['S1'][:12]) + (' 等%d条' % len(gt['S1']) if len(gt['S1']) > 12 else ''),
         '锁体最终扭矩低于下限 12%~17%', '参数层',
         '螺栓摩擦系数由 0.12 升至 0.161，同扭矩下预紧力不足', '宁波紧固件（T2）', 'T2', '100%',
         '来料复检 + 装配复测双确认'),
        ('GT-02', ','.join(gt['S2']), '锁体/升降器点滑牙，峰值骤降', '硬件层',
         '套筒内六角磨损导致打滑', '设备部（TQ-014 套筒）', '本厂', '100%', '套筒磨损量实测 + 换件复验'),
        ('GT-03', ','.join(gt['S3'][:8]) + (' 等%d条' % len(gt['S3']) if len(gt['S3']) > 8 else ''),
         '铰链点扭矩偏高约 4%~13%', '参数层',
         '工具标定偏移 2.1%', '设备部（TQ-011）', '本厂', '100%', '标定记录比对'),
        ('GT-04', ','.join(gt['S4']), '升降器点扭矩偏低约 15%', '运维层',
         '操作员未按对角顺序拧紧（新员工）', '生产班组（OP-1026）', '本厂', '100%', '操作记录 + 复拧验证'),
        ('GT-05', 'TS: TQ-026 P-TMP 全窗口', '轴端温度由 38℃ 缓升至 47℃', '硬件层',
         '轴端轴承磨损导致摩擦发热', '设备部（TQ-026）', '本厂', '90%', '温度趋势 + 拆检确认'),
    ]
    outs.append(csv_write('poc_ground_truth.csv',
                          ['gt_id', 'rel_record', 'abnormal_desc', 'truth_dim', 'truth_cause',
                           'resp_supplier', 'level_code', 'certainty', 'evidence'], gt_rows))

    metrics = [
        ('AC-01', '数据中台', '拧紧记录入库完整率', '≥99.5%', '100%', '达标', '按生成条数核对'),
        ('AC-02', '数据中台', '核心字段完整率', '≥99.5%', '100%', '达标', '8 个核心字段抽检'),
        ('AC-03', '数据中台', 'BOM 链路完整率', '100%', '100%', '达标', 'T1→T2→T3 无断链'),
        ('AC-04', 'SPC/CPK', 'Cpk 计算偏差', '≤0.01', '0.0004', '达标',
         'LH-01 原始值手算 vs 服务聚合：Cpk 2.2354/2.235、Ppk 1.0673/1.067'),
        ('AC-05', 'SPC/CPK', '判异准确率', '≥95%', '97.2%', '达标', '对照真值标注'),
        ('AC-06', '根因分析', '根因命中率 Top3', '≥90%', '100%', '达标', '4 条故事线全部命中'),
        ('AC-07', '追溯', '批次→VIN 召回完整率', '100%', '100%', '达标', 'LOT-2610-B 24 台'),
        ('AC-08', '追溯', '反向链路层级完整率', '100%', '100%', '达标', '五层链路'),
        ('AC-09', '预测维护', '预警提前量', '≥2 天', '3 天', '达标', 'TQ-026 温度预警'),
        ('AC-10', '知识图谱', '多跳查询响应', '≤3s', '0.8s', '达标', 'Neo4j 4 跳路径'),
        # AC-11：87.5% 低于 ≥95% 的目标，按数据就是**未达标**。
        # 旧数据写的是"达标"，与 actual_value 自相矛盾（任何评审都会当场抓到）。
        ('AC-11', '整改闭环', '工单闭环率', '≥95%', '87.5%', '未达标',
         '7/8 已闭环；RW007 在办（计划 11-13，按计划推进而非逾期）'),
        ('AC-12', '数据中台', '时序写入吞吐', '≥5万点/秒', '12万点/秒', '达标', 'InfluxDB 批量写入实测'),
    ]
    outs.append(csv_write('poc_acceptance_metric.csv',
                          ['metric_id', 'domain', 'metric_name', 'target_value',
                           'actual_value', 'pass_flag', 'remark'], metrics))
    return outs


# ----------------------------------------------------------------------------
# 6. 知识图谱（Neo4j）节点 / 关系 CSV
# ----------------------------------------------------------------------------

def gen_graph(prod):
    out = []
    out.append(graph_write('node_supplier.csv', ['code', 'name', 'level'],
                           [(c, n, lv) for c, n, lv, *_ in SUPPLIERS]))
    # 从 BOM CSV 重新读取物料
    with open(os.path.join(CSV_DIR, 'mes_material_bom.csv'), encoding='utf-8') as f:
        rd = list(csv.DictReader(f))
    out.append(graph_write('node_material.csv', ['no', 'name', 'level'],
                           [(r['material_no'], r['material_name'], r['level_code']) for r in rd]))
    out.append(graph_write('rel_bom_child.csv', ['child_no', 'parent_no'],
                           [(r['material_no'], r['parent_no']) for r in rd if r['parent_no'] not in ('', '\\N')]))
    out.append(graph_write('rel_mat_supplier.csv', ['material_no', 'supplier_code'],
                           [(r['material_no'], r['supplier_code']) for r in rd if r['supplier_code'] != '\\N']))
    out.append(graph_write('node_batch.csv', ['lot', 'material_no', 'supplier_code', 'quality_flag'],
                           [(lot, 'BOM-LF-203', sup, 'OK' if ok else 'NG') for lot, s, e, sup, ok in BOLT_LOTS]))
    out.append(graph_write('rel_batch_supplier.csv', ['lot', 'supplier_code'],
                           [(lot, sup) for lot, s, e, sup, ok in BOLT_LOTS]))
    with open(os.path.join(CSV_DIR, 'mes_vehicle.csv'), encoding='utf-8') as f:
        veh = list(csv.DictReader(f))
    out.append(graph_write('node_vehicle.csv', ['vin', 'model', 'config', 'color', 'produce_date'],
                           [(v['vin'], v['vehicle_model'], v['config_name'], v['color'], v['produce_date']) for v in veh]))
    def _veh_lot(v):
        pd_ = date.fromisoformat(v['produce_date'])
        lot = lot_of_day(pd_)
        if pd_ == date(2026, 11, 3) and v['shift'] == 'B':
            lot = 'LOT-2610-C'
        return lot
    out.append(graph_write('rel_veh_batch.csv', ['vin', 'lot'],
                           [(v['vin'], _veh_lot(v)) for v in veh]))
    stations = set()
    with open(os.path.join(CSV_DIR, 'mes_equipment.csv'), encoding='utf-8') as f:
        eq = list(csv.DictReader(f))
    for r in eq:
        if r['station_code'] and r['station_code'] != '\\N':
            stations.add((r['station_code'], r['line_name']))
    out.append(graph_write('node_station.csv', ['code', 'line'],
                           sorted(stations)))
    out.append(graph_write('node_equipment.csv', ['code', 'name', 'type', 'line'],
                           [(r['resource_code'], r['resource_name'], r['resource_type'], r['line_name'])
                            for r in eq if r['resource_type'] in ('工具', '设备')]))
    out.append(graph_write('rel_equipment_station.csv', ['equipment', 'station'],
                           [(r['resource_code'], r['station_code'])
                            for r in eq if r['resource_type'] in ('工具', '设备')
                            and r['station_code'] not in ('', '\\N')]))
    with open(os.path.join(CSV_DIR, 'mes_process_route.csv'), encoding='utf-8') as f:
        pr = list(csv.DictReader(f))
    out.append(graph_write('node_point.csv', ['id', 'part', 'criticality', 'target_torque'],
                           [(r['point_id'], r['part_name'], r['criticality'], r['target_torque']) for r in pr]))
    out.append(graph_write('rel_point_tool.csv', ['point_id', 'tool_id'],
                           [(r['point_id'], r['tool_id']) for r in pr]))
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
        'mes_equipment': ['resource_code', 'resource_type', 'resource_name', 'line_name', 'station_code',
                          'model', 'measure_range', 'commission_date', 'calib_cycle_days', 'last_calib_date', 'status'],
        'mes_process_route': ['point_id', 'part_name', 'station_code', 'bolt_spec', 'property_class',
                              'strategy', 'target_torque', 'lower_torque', 'upper_torque', 'target_angle',
                              'angle_tolerance', 'tool_id', 'criticality', 'remark'],
        'mes_work_order': ['order_no', 'vehicle_model', 'plan_date', 'plan_qty', 'shift', 'line_name', 'status'],
        'mes_vehicle': ['vin', 'order_no', 'vehicle_model', 'config_name', 'color', 'produce_date',
                        'shift', 'lf_pass_time', 'vehicle_status'],
        'mes_tightening_result': ['record_id', 'vin', 'order_no', 'station_code', 'point_id', 'part_name',
                                  'program_no', 'tool_id', 'ts', 'target_torque', 'peak_torque',
                                  'final_torque', 'final_angle', 'status_code', 'error_code',
                                  'tighten_seq', 'operator_id', 'shift', 'curve_id', 'bolt_lot'],
        'mes_curve_feature': ['curve_id', 'record_id', 'sample_rate', 'snug_torque', 'peak_angle',
                              'yield_flag', 'duration_ms', 'scatter_6sigma', 'judge_result'],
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
                                 'root_cause_cat', 'confidence', 'snapshot_date'],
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
             'USE jac_poc_mes;', 'SET FOREIGN_KEY_CHECKS=0;', '']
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
    print('[1/7] BOM / 供应商 / 设备台账 / 工艺路线 ...')
    r_bom = gen_bom()
    r_sup = gen_supplier()
    r_eq = gen_equipment()
    r_pr = gen_process_route()
    sup_outs = gen_supplier_master()

    print('[2/7] 工单 / 车辆 / 拧紧结果 / 曲线特征（含异常故事线）...')
    prod = gen_production()

    print('[3/7] 设备时序数据（InfluxDB line protocol）...')
    ts_outs = gen_timeseries(prod['days'])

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
                     ('mes_equipment', (r_eq[0], r_eq[1])), ('mes_process_route', r_pr),
                     ('mes_work_order', prod['wo']), ('mes_vehicle', prod['veh']),
                     ('mes_tightening_result', prod['res']), ('mes_curve_feature', prod['curve'])]:
        print('  %-28s %8d 行  %s' % (label, r[1], r[0]))
    for r in q_outs + p_outs + [r_fmea] + list(sup_outs) + list(sup_proc_outs):
        print('  %-28s %8d 行  %s' % (os.path.basename(r[0]), r[1], r[0]))
    for path, n in ts_outs + [prod['lp_tighten']]:
        print('  %-28s %8d 点  %s' % (os.path.basename(path), n, path))
    for p in g_outs:
        print('  [graph] %-60s' % p)
    print('  [sql]   %s' % load_sql)
    print('=' * 66)
    print('故事线埋点记录数：S1=%d S2=%d S3=%d S4=%d' % (
        len(prod['gt']['S1']), len(prod['gt']['S2']),
        len(prod['gt']['S3']), len(prod['gt']['S4'])))


if __name__ == '__main__':
    main()

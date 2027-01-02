/**
 * en-US 扁平字典分片 15 —— 质量追溯（正向追溯 / 反向追溯样例页）
 */
export default {
  '0 / 0（规格缺失）': '0 / 0 (spec missing)',
  'JMES 无时间戳（快照 2026-12-10）': 'No timestamp in JMES (snapshot 2026-12-10)',
  'JOB / 程序组': 'JOB / Program group',
  'JOB {job} · 程序组 {batch}': 'JOB {job} · Program group {batch}',
  'M 车型 X6M · 左前门总成': 'Model M X6M · Left front door assembly',
  'NOK 记录:': 'NOK records:',
  '{nok} / {total} 点': '{nok} / {total} points',
  '{n} 点 / {nok} NOK': '{n} points / {nok} NOK',
  '交互：': 'Interaction: ',
  '共 {n} 台': '{n} vehicles',
  '当前条件下没有 NOK 车辆': 'No NOK vehicles under the current filter',
  '待穿透': 'Pending drill-down',
  '扭矩': 'Torque',
  '扭矩规格 N·m': 'Torque spec N·m',
  '拧紧号': 'Tightening no.',
  '数据源：拧紧JMES数据.xlsx（原始行，未改动）；扭矩单位 N·m，角度单位 °；「程序组」即源表“批次号”字段（取值 11 / 12）。':
    'Source: Tightening JMES data.xlsx (raw rows, unmodified); torque in N·m, angle in °; "Program group" is the "Batch No." field of the source sheet (values 11 / 12).',
  '数据边界：': 'Data boundaries: ',
  '样例仅内置 5 台异常 VIN，未找到「{raw}」。可查询：{list}':
    'This sample only includes 5 abnormal VINs; "{raw}" was not found. Available: {list}',
  '样例说明：': 'Sample notes: ',
  '源表无配置/颜色': 'No configuration/color in source sheet',
  '生产日期:': 'Production date:',
  '示例 VIN：': 'Example VINs: ',
  '程序组 {b}': 'Program group {b}',
  '筛选 VIN / 车身号': 'Filter VIN / body no.',
  '角度': 'Angle',
  '角度规格 °': 'Angle spec °',
  '设备 · 固定左门限位器到车身 · 拧紧工位': 'Equipment · Fix left door limiter to body · Tightening station',
  '设备 · 固定铰链锁紧螺栓到车身（左）· 拧紧工位': 'Equipment · Fix hinge lock bolt to body (left) · Tightening station',
  '请输入 VIN 或车身号': 'Please enter a VIN or body number',
  '超规 / 待判定': 'Out of spec / Pending',
  '车身号 {k}': 'Body no. {k}',
  '车辆 · VIN · 拧紧点 {n} 个': 'Vehicle · VIN · {n} tightening points',
  '输入 VIN 或车身号，例如 LJ1H6B3U5TH105016': 'Enter VIN or body number, e.g. LJ1H6B3U5TH105016',
  '输入或点选上方示例 VIN 后点「查询」；点击任意节点行可展开明细（拧紧记录 / 批次台账 / 供应商指标）。':
    'Enter or click an example VIN above, then click "Query"; click any node row to expand details (tightening records / lot ledger / supplier metrics).',
  '配置/颜色:': 'Configuration/Color:',
  '本页为「质量数据存证与追溯 — 正向追溯」交互样例，数据取自紧固/拧紧演示数据集（左前门限位器 6109100X8V010A / 左前门上·下铰链总成 6106100X8V0100、6106300X8V0100）。切换批次口径可查看该批次「批次 → 物料层级 → T1/二级/三级 → 设备 → 影响范围」的追溯链路及受影响的 NOK 车辆清单；点击任一行可展开该车全部拧紧记录（含工位、拧紧号、JOB/程序组、扭矩/角度规格与实测值、判定）。':
    'This page is the "Quality data evidence & traceability — Forward trace" interactive sample, using the tightening demo dataset (left front door limiter 6109100X8V010A / upper & lower hinge assemblies 6106100X8V0100, 6106300X8V0100). Switching the batch scope shows the trace chain (batch → material level → T1/T2/T3 → equipment → impact scope) and the affected NOK vehicle list; click any row to expand all tightening records of that vehicle (station, tightening no., JOB/program group, torque/angle spec and measured value, verdict).',
  'JMES 数据无 VIN 时间戳与班次字段（生产日期 / 班次显示为 —）；车辆配置为样例固定值；源表「批次号」字段实为程序组号（11 / 12），物料批次以台账批次号（261C0000 / 26C72713）为准，VIN 与物料批次的绑定待 MES 扫码落地；T2 / T3 与紧固件台账无系统字段，标注为「待穿透 / 待补」，不做推断。':
    'JMES data has no VIN timestamp or shift field (production date / shift shown as —); vehicle configuration is a fixed sample value; the "Batch No." field of the source sheet is actually the program group number (11 / 12); material lots follow the ledger lot numbers (261C0000 / 26C72713), and VIN-to-material-lot binding awaits MES scanning; T2 / T3 and fastener ledgers have no system fields and are marked "Pending drill-down / To be supplemented" without inference.',
  '顶部下拉切换批次口径（ALL / 261C0000 / 26C72713）；搜索框按 VIN 或车身号即时过滤；点击 NOK 车辆行展开 / 收起明细；表格仅列有 NOK 记录的车辆。':
    'Use the top dropdown to switch batch scope (ALL / 261C0000 / 26C72713); the search box filters by VIN or body number instantly; click a NOK vehicle row to expand / collapse details; the table lists only vehicles with NOK records.',
  '本页为「质量数据存证与追溯 · 反向追溯」界面样例，数据结构为「车 → 批 → 供 → 备」。车/批/供/备节点数据来自空间内 拧紧JMES数据.xlsx（6,801 条 / 2,262 VIN）、左前车门 BOM（4,869 行）、检验完成台账.xls（8,516 行）与三张 T1 月度指标；T2/T3 无系统字段，统一标注「待穿透」，未编造供应商名称。':
    'This page is the "Quality data evidence & traceability · Reverse trace" UI sample with the structure "vehicle → lot → supplier → equipment". Vehicle/lot/supplier/equipment node data comes from Tightening JMES data.xlsx (6,801 rows / 2,262 VINs), the left front door BOM (4,869 rows), the inspection ledger .xls (8,516 rows) and three T1 monthly metrics; T2/T3 have no system fields and are uniformly marked "Pending drill-down", with no fabricated supplier names.',
  '设备时序诊断': 'Device time-series diagnosis',
  '点位': 'Point',
  '设备：{v}': 'Device: {v}',
  '点位：{v}': 'Point: {v}',
  '指标：{v}': 'Metric: {v}',
  '编码：{v}': 'Code: {v}',
  '实体：{v}': 'Entity: {v}',
  '已隐藏无读数点位': 'Points with no readings are hidden',
  '该设备下暂无可展示的测点': 'No measurement points to display for this device',
  '未找到该设备的测点清单：': 'No point list found for device: ',
  '数据刷新超时，已保留上一批结果，正在重试': 'Refresh timed out; keeping the previous results and retrying',
};

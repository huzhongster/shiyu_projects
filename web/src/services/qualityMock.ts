/**
 * 质量与设备域离线演示数据。
 *
 * 后端不可达（或演示账号未就绪）时由 `qualityApi` 回落到这里，
 * 结构严格对齐真实接口，页面无需区分在线/离线。
 */

import type {
  DefectRecord,
  Device,
  DeviceCheck,
  DeviceMaintenancePlan,
  DeviceOverview,
  DeviceUtilization,
  Inspection,
  InspectionTemplate,
  ReworkOrder,
  SopDoc,
  TraceTimeline,
} from './qualityTypes'

interface PageQuery {
  page?: number
  pageSize?: number
  [key: string]: unknown
}

/** 通用分页切片（演示数据在内存里分页）。 */
export function mockPage<T>(rows: T[], query: PageQuery = {}): {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
} {
  const page = Number(query.page ?? 1) || 1
  const pageSize = Number(query.pageSize ?? 20) || 20
  const start = (page - 1) * pageSize
  return {
    list: rows.slice(start, start + pageSize),
    total: rows.length,
    page,
    pageSize,
    totalPages: Math.max(1, Math.ceil(rows.length / pageSize)),
  }
}

function daysAgo(days: number, hour = 9): string {
  const date = new Date()
  date.setDate(date.getDate() - days)
  date.setHours(hour, 20, 0, 0)
  return date.toISOString().replace('Z', '')
}

function daysLater(days: number): string {
  const date = new Date()
  date.setDate(date.getDate() + days)
  return date.toISOString().slice(0, 10)
}

/* ------------------------------------------------------------------ 不良记录 */
const DEFECT_ITEMS = ['尺寸超差', '毛刺未清', '焊缝气孔', '装配错位', '表面划伤', '材质不符']
const PRODUCTS = ['金属外壳', '连接支架', '齿轮轴', '散热底座', '控制面板']
const PROCESSES = ['下料', '冲压', '焊接', '装配', '喷涂', '检验']

export const mockDefects: DefectRecord[] = Array.from({ length: 16 }, (_, index) => {
  const status = index % 5 === 3 ? 'HANDLING' : index % 7 === 5 ? 'CLOSED' : 'OPEN'
  const item = DEFECT_ITEMS[index % DEFECT_ITEMS.length] ?? '尺寸超差'
  return {
    id: index + 1,
    woNo: `WO2026103${String(index + 1).padStart(4, '0')}`,
    processName: PROCESSES[index % PROCESSES.length] ?? '检验',
    productName: PRODUCTS[index % PRODUCTS.length] ?? '金属外壳',
    defectItemName: item,
    qty: Number((index % 4) + 1),
    responsibility: index % 3 === 0 ? 'SELF' : index % 3 === 1 ? 'SUPPLIER' : 'PROCESS',
    handlerName: status === 'OPEN' ? null : '王五',
    status,
    handling: status === 'OPEN' ? null : index % 2 === 0 ? 'REWORK' : 'SCRAP',
    source: index % 4 === 0 ? 'MANUAL' : 'REPORT',
    finderName: ['王五', '李四', '赵六'][index % 3] ?? '王五',
    occurredAt: daysAgo(index, 10),
    remark: index % 3 === 0 ? '首件检验发现' : null,
    voidReason: null,
    photoUrls: [],
  }
})

/** 不良项帕累托（看板/统计用）。 */
export function mockDefectStats(): { total: number; list: Array<{ name: string; qty: number }> } {
  const map = new Map<string, number>()
  mockDefects.forEach((row) => {
    if (row.status === 'VOID') return
    map.set(row.defectItemName, (map.get(row.defectItemName) ?? 0) + Number(row.qty))
  })
  const list = [...map.entries()]
    .map(([name, qty]) => ({ name, qty }))
    .sort((a, b) => b.qty - a.qty)
  return { total: list.reduce((sum, item) => sum + item.qty, 0), list }
}

/* ------------------------------------------------------------------ 返工单 */
export const mockReworks: ReworkOrder[] = Array.from({ length: 12 }, (_, index) => {
  const status = index % 4 === 0 ? 'PENDING' : index % 4 === 1 ? 'IN_PROGRESS' : index % 4 === 2 ? 'COMPLETED' : 'COMPLETED'
  const qty = (index % 5) + 2
  const done = status === 'COMPLETED' ? qty - (index % 2) : status === 'IN_PROGRESS' ? Math.max(1, qty - 2) : 0
  return {
    id: index + 1,
    rwNo: `RW2026103${String(index + 1).padStart(4, '0')}`,
    woNo: `WO2026103${String(index + 1).padStart(4, '0')}`,
    productName: PRODUCTS[index % PRODUCTS.length],
    processName: PROCESSES[index % PROCESSES.length],
    defectItemName: DEFECT_ITEMS[index % DEFECT_ITEMS.length],
    qty,
    doneQty: done,
    scrapQty: status === 'COMPLETED' ? qty - done : 0,
    status,
    assigneeName: ['张三', '李四', '王五'][index % 3],
    reason: '尺寸超差返修',
    startedAt: status === 'PENDING' ? null : daysAgo(index, 9),
    finishedAt: status === 'COMPLETED' ? daysAgo(Math.max(0, index - 1), 16) : null,
    planFinishAt: daysLater(3 - (index % 6)),
    ownerProcessId: null,
    hours: status === 'COMPLETED' ? 1.5 : 0,
    cost: status === 'COMPLETED' ? 35 + index * 5 : 0,
    backfilled: status === 'COMPLETED' && index % 4 === 2 ? 1 : 0,
    backfilledAt: status === 'COMPLETED' && index % 4 === 2 ? daysAgo(index, 17) : null,
    backfillReportId: null,
    processes: [
      { seq: 1, processName: '返修补焊', planQty: qty, doneQty: done, status },
      { seq: 2, processName: '复检', planQty: qty, doneQty: status === 'COMPLETED' ? qty : 0, status: status === 'COMPLETED' ? 'DONE' : 'PENDING' },
    ],
  }
})

/* ------------------------------------------------------------------ 检验 */
export const mockInspections: Inspection[] = Array.from({ length: 14 }, (_, index) => {
  const sample = 5 + (index % 4) * 5
  const defect = index % 3 === 0 ? 2 : index % 5 === 1 ? 1 : 0
  const type = ['IQC', 'IPQC', 'FQC', 'OQC'][index % 4] ?? 'IPQC'
  return {
    id: index + 1,
    insNo: `QC2026103${String(index + 1).padStart(4, '0')}`,
    type,
    status: index % 9 === 8 ? 'DRAFT' : 'ARCHIVED',
    woNo: type === 'IQC' ? null : `WO2026103${String(index + 1).padStart(4, '0')}`,
    receiptNo: type === 'IQC' ? `PR2026103${String(index + 1).padStart(4, '0')}` : null,
    processName: PROCESSES[index % PROCESSES.length],
    productName: PRODUCTS[index % PRODUCTS.length],
    batchNo: `B2610-${String(index + 1).padStart(3, '0')}`,
    sampleQty: sample,
    defectQty: defect,
    qualifiedQty: sample - defect,
    result: defect === 0 ? 'PASS' : index % 6 === 0 ? 'CONCESSION' : 'FAIL',
    disposal: defect === 0 ? 'ACCEPT' : index % 2 === 0 ? 'SORT' : 'REJECT',
    dispositionNote: defect === 0 ? null : '全检挑拣后让步接收',
    inspectorName: ['王五', '李四'][index % 2] ?? '王五',
    inspectedAt: daysAgo(index, 14),
    items: [
      { name: '尺寸', standard: '200±0.5mm', value: defect ? '200.8' : '200.1', result: defect ? 'NG' : 'OK' },
      { name: '外观', standard: '无划伤', value: '', result: 'OK' },
    ],
    attachmentUrls: [],
    note: null,
    voidReason: null,
  }
})

export const mockTemplates: InspectionTemplate[] = [
  {
    id: 1,
    code: 'QC-T1',
    name: '外壳首件检验',
    type: 'IPQC',
    productName: '金属外壳',
    processName: '冲压',
    sampleRule: '每批首件 3 件 + 巡检 5 件',
    status: 'ACTIVE',
    note: '演示模板',
    items: [
      { seq: 1, itemName: '尺寸', method: '卡尺', standard: '200±0.5mm', minValue: 199.5, maxValue: 200.5, isKey: true },
      { seq: 2, itemName: '外观', method: '目测', standard: '无划伤、无毛刺', minValue: null, maxValue: null, isKey: false },
    ],
  },
  {
    id: 2,
    code: 'QC-T2',
    name: '来料抽检',
    type: 'IQC',
    productName: '冷轧钢板',
    processName: null,
    sampleRule: 'GB2828 一般检验水平 II',
    status: 'ACTIVE',
    note: '来料通用模板',
    items: [
      { seq: 1, itemName: '厚度', method: '千分尺', standard: '1.5±0.05mm', minValue: 1.45, maxValue: 1.55, isKey: true },
      { seq: 2, itemName: '材质证明', method: '查证', standard: '随货质保书齐全', minValue: null, maxValue: null, isKey: true },
    ],
  },
]

/* ------------------------------------------------------------------ 追溯时间轴 */
export function mockTrace(code: string): TraceTimeline {
  const batchNo = code || 'B2610-001'
  const nodes = [
    { type: 'RECEIPT', id: 1, code: 'PR2026103001', title: '采购到货', subtitle: '宝钢贸易', qty: 1000, status: 'AUDITED', time: daysAgo(6, 8), nodeType: 'RECEIPT', typeLabel: '采购到货' },
    { type: 'PICK', id: 1, code: 'ST2026103001', title: '领料出库', subtitle: '原料仓 → 冲压线', qty: 120, status: 'DONE', time: daysAgo(5, 9), nodeType: 'PICK', typeLabel: '领料出库' },
    { type: 'REPORT', id: 1, code: 'RP2026103001', title: '生产报工', subtitle: '张三 · 冲压', qty: 118, defectQty: 3, status: 'APPROVED', time: daysAgo(4, 15), nodeType: 'REPORT', typeLabel: '生产报工' },
    { type: 'INSPECTION', id: 1, code: 'QC2026103001', title: '质量检验', subtitle: '王五 · IPQC', qty: 10, defectQty: 2, status: 'ARCHIVED', time: daysAgo(3, 14), nodeType: 'INSPECTION', typeLabel: '质量检验' },
    { type: 'REWORK', id: 1, code: 'RW2026103001', title: '返工处理', subtitle: '返修补焊', qty: 2, status: 'COMPLETED', time: daysAgo(2, 10), nodeType: 'REWORK', typeLabel: '返工处理' },
    { type: 'INBOUND', id: 1, code: 'ST2026103002', title: '完工入库', subtitle: '成品仓', qty: 115, status: 'DONE', time: daysAgo(1, 17), nodeType: 'INBOUND', typeLabel: '完工入库' },
  ]
  const groups = new Map<string, typeof nodes>()
  nodes.forEach((node) => {
    const date = String(node.time).slice(0, 10)
    const list = groups.get(date) ?? []
    list.push(node)
    groups.set(date, list)
  })
  return {
    code: batchNo,
    batchNo,
    direction: 'BACKWARD',
    degraded: false,
    degradedReason: null,
    nodeTypes: ['RECEIPT', 'PICK', 'REPORT', 'INSPECTION', 'REWORK', 'INBOUND', 'SHIPMENT'],
    total: nodes.length,
    nodes,
    groups: [...groups.entries()].map(([date, list]) => ({ date, nodes: list })),
    summary: {
      batchNo,
      productName: '金属外壳',
      goodQty: 115,
      defectQty: 3,
      nodeCount: nodes.length,
      hasInspection: true,
      hasRework: true,
      hasShipment: false,
    },
    catalog: [],
  }
}

/* ------------------------------------------------------------------ 设备 */
const DEVICE_SEEDS: Array<[string, string, string, string, string, string, number, number]> = [
  ['EQ001', '注塑机 A', '注塑机', 'HTF-160', '注塑一车间', '张三', 5, 480],
  ['EQ002', '焊接机器人', '机器人', 'KR-16', '焊装车间', '李四', 18, 480],
  ['EQ003', '空压机', '辅机', 'GA-37', '动力站', '王五', -2, 480],
  ['EQ004', '老化测试台', '测试设备', 'AG-08', '测试车间', '赵六', 12, 720],
  ['EQ005', '数控车床', '机加工', 'CK6140', '机加车间', '张三', 26, 480],
  ['EQ006', '喷涂线', '涂装线', 'PT-200', '涂装车间', '李四', -5, 720],
]

export const mockDevices: Device[] = DEVICE_SEEDS.map((seed, index) => {
  const [code, name, type, model, deptName, ownerName, daysTo, available] = seed
  const status = daysTo < -3 ? 'REPAIR' : index % 4 === 3 ? 'IDLE' : 'RUNNING'
  return {
    id: index + 1,
    code,
    name,
    type,
    model,
    deptName,
    processName: PROCESSES[index % PROCESSES.length],
    ownerName,
    status,
    statusLabel: { RUNNING: '运行中', IDLE: '待机', REPAIR: '维修中', DISABLED: '停用' }[status],
    statusColor: { RUNNING: 'green', IDLE: 'blue', REPAIR: 'orange', DISABLED: 'gray' }[status],
    purchaseDate: '2023-06-01',
    maintenanceCycleDays: 30,
    nextMaintenanceDate: daysLater(daysTo),
    lastMaintainAt: daysAgo(30 - daysTo > 0 ? 30 - daysTo : 1, 10),
    utilizationMode: index % 3 === 0 ? 'MANUAL' : 'REPORT_DERIVED',
    availableHours: available,
    maintenanceDue: daysTo < 0,
    maintenanceWarn: daysTo >= 0 && daysTo <= 7,
    daysToMaintenance: daysTo,
    utilization: Number((62 + index * 3.4).toFixed(1)),
  }
})

export function mockUtilization(deviceId: number, days = 7): DeviceUtilization {
  const device = (mockDevices.find((item) => item.id === deviceId) ?? mockDevices[0]) as Device
  const available = Number(device.availableHours)
  const trend = Array.from({ length: days }, (_, index) => {
    const runMinutes = 300 + index * 12 + (deviceId % 3) * 10
    const downMinutes = Math.max(20, available - runMinutes)
    return {
      date: daysLater(index - days + 1),
      runMinutes,
      downMinutes,
      outputQty: Math.round(runMinutes / 3),
      utilization: Number(((runMinutes / available) * 100).toFixed(1)),
    }
  })
  const totalRun = trend.reduce((sum, item) => sum + item.runMinutes, 0)
  const totalDown = trend.reduce((sum, item) => sum + item.downMinutes, 0)
  return {
    deviceId,
    mode: device.utilizationMode ?? 'MANUAL',
    dayCount: days,
    availableMinutesPerDay: available,
    days: trend,
    gauge: {
      utilization: Number(((totalRun / (available * days)) * 100).toFixed(1)),
      runMinutes: totalRun,
      downMinutes: totalDown,
      capacityMinutes: available * days,
    },
  }
}

export function mockOverview(deviceId: number): DeviceOverview {
  const device = (mockDevices.find((item) => item.id === deviceId) ?? mockDevices[0]) as Device
  const utilization = mockUtilization(deviceId, 7)
  return {
    ...device,
    trend: utilization.days,
    gauge: utilization.gauge,
    recentPlans: mockPlans.filter((plan) => plan.deviceId === deviceId).slice(0, 5),
    recentChecks: mockChecks.filter((check) => check.deviceId === deviceId).slice(0, 5),
  }
}

export const mockPlans: DeviceMaintenancePlan[] = mockDevices.flatMap((device, index) => [
  {
    id: index * 2 + 1,
    deviceId: device.id,
    deviceCode: device.code,
    deviceName: device.name,
    planDate: daysLater(-(index * 5 + 3)),
    kind: index % 3 === 0 ? 'CALIBRATION' : 'PREVENTIVE',
    status: index === 2 ? 'OVERDUE' : 'PENDING',
    cycleDays: device.maintenanceCycleDays,
    ownerName: device.ownerName,
    cost: 0,
    content: '润滑、紧固、精度校验',
    doneAt: null,
  },
  {
    id: index * 2 + 2,
    deviceId: device.id,
    deviceCode: device.code,
    deviceName: device.name,
    planDate: daysLater(-(index * 5 + 30)),
    kind: 'PREVENTIVE',
    status: 'DONE',
    cycleDays: device.maintenanceCycleDays,
    ownerName: device.ownerName,
    cost: 120 + index * 10,
    content: '例行保养',
    doneAt: daysAgo(30 + index * 5, 11),
  },
])

export const mockChecks: DeviceCheck[] = mockDevices.flatMap((device, index) =>
  Array.from({ length: 3 }, (_, offset) => ({
    id: index * 3 + offset + 1,
    deviceId: device.id,
    deviceCode: device.code,
    deviceName: device.name,
    checkDate: daysLater(-offset),
    shift: offset % 2 === 0 ? 'DAY' : 'NIGHT',
    result: offset === 0 && index === 2 ? 'NG' : 'OK',
    items: [
      { name: '压力', result: offset === 0 && index === 2 ? 'NG' : 'OK' },
      { name: '温度', result: 'OK' },
      { name: '异响', result: 'OK' },
    ],
    abnormalDesc: offset === 0 && index === 2 ? '压力不足 0.4MPa，已报修' : null,
    reported: offset === 0 && index === 2 ? 1 : 0,
    checkerName: device.ownerName,
  })),
)

/* ------------------------------------------------------------------ E-SOP */
export const mockSopDocs: SopDoc[] = [
  {
    id: 1,
    code: 'SOP-OP10',
    name: '下料作业指导书',
    processName: '下料',
    productName: null,
    versionNo: 'V3',
    content: '1. 核对材料牌号与批次\n2. 按图纸设定下料尺寸（公差 ±0.5）\n3. 首件送检并记录',
    fileUrl: null,
    status: 'ACTIVE',
    targetType: 'PROCESS',
    docType: 'SOP',
    effectiveDate: daysLater(-30),
    requiredBeforeReport: true,
    versionGroup: 'SOP-OP10',
    isCurrent: true,
    expired: false,
  },
  {
    id: 2,
    code: 'SOP-OP10',
    name: '下料作业指导书',
    processName: '下料',
    productName: null,
    versionNo: 'V2',
    content: '1. 核对材料牌号\n2. 按图纸设定下料尺寸\n3. 首件送检',
    fileUrl: null,
    status: 'ARCHIVED',
    targetType: 'PROCESS',
    docType: 'SOP',
    effectiveDate: daysLater(-90),
    requiredBeforeReport: false,
    versionGroup: 'SOP-OP10',
    isCurrent: false,
    expired: true,
  },
  {
    id: 3,
    code: 'SOP-OP30',
    name: '打磨作业指导书',
    processName: '打磨',
    productName: null,
    versionNo: 'V1',
    content: '1. 佩戴防护用品\n2. 打磨至无毛刺\n3. 首件送检',
    fileUrl: null,
    status: 'ACTIVE',
    targetType: 'PROCESS',
    docType: 'SOP',
    effectiveDate: daysLater(-15),
    requiredBeforeReport: true,
    versionGroup: 'SOP-OP30',
    isCurrent: true,
    expired: false,
  },
  {
    id: 4,
    code: 'WI-ASM-01',
    name: '装配作业指导书',
    processName: '装配',
    productName: '金属外壳',
    versionNo: 'V1',
    content: '1. 按图示装配顺序\n2. 扭矩 8N·m\n3. 自检并签卡',
    fileUrl: null,
    status: 'DRAFT',
    targetType: 'PRODUCT',
    docType: 'WI',
    effectiveDate: null,
    requiredBeforeReport: false,
    versionGroup: 'WI-ASM-01',
    isCurrent: true,
    expired: false,
  },
]

export function mockResolve(processId?: number | string, productId?: number | string) {
  const docs = mockSopDocs.filter((doc) => doc.isCurrent)
  const doc =
    (processId ? docs.find((item) => item.processName === '下料') : undefined) ??
    (productId ? docs[0] : undefined) ??
    docs[0]
  return {
    found: Boolean(doc),
    doc: doc ?? null,
    versions: doc ? mockSopDocs.filter((item) => item.versionGroup === doc.versionGroup) : [],
    required: Boolean(doc?.requiredBeforeReport),
  }
}

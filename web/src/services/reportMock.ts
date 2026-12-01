/**
 * 报表演示数据（后端不可达时降级使用）。
 *
 * 全部由确定性伪随机生成，刷新不会跳变；量级与 PRD 示例（4930 件 / 128 单 /
 * 96.0% / 356.2 元）保持同一数量级，方便评审时看排版而不被数字误导。
 * 页面通过 `offlineMode` 显示「演示数据」角标。
 */

import type {
  ReportChart,
  ReportColumnMeta,
  ReportKpi,
  ReportQueryRequest,
  ReportQueryResponse,
  ReportRow,
} from './reportTypes'

function rng(seed: number): () => number {
  let state = seed % 2147483647
  if (state <= 0) state += 2147483646
  return () => {
    state = (state * 16807) % 2147483647
    return (state - 1) / 2147483646
  }
}

function hash(text: string): number {
  let value = 7
  for (let i = 0; i < text.length; i += 1) value = (value * 31 + text.charCodeAt(i)) % 2147483647
  return value || 1
}

const round = (value: number, digits = 2): number => {
  const base = 10 ** digits
  return Math.round(value * base) / base
}

interface MockSpec {
  name: string
  group: string
  columns: ReportColumnMeta[]
  rows: (count: number, seed: number) => ReportRow[]
  kpis: (rows: ReportRow[]) => ReportKpi[]
  chart?: (rows: ReportRow[], seed: number) => ReportChart | null
}

const col = (
  key: string,
  label: string,
  type: ReportColumnMeta['type'] = 'string',
  extra: Partial<ReportColumnMeta> = {},
): ReportColumnMeta => ({ key, label, type, align: type === 'number' || type === 'money' ? 'right' : 'left', ...extra })

const sum = (rows: ReportRow[], key: string): number =>
  round(rows.reduce((total, row) => total + Number(row[key] ?? 0), 0), 2)

const PRODUCTS = ['金属外壳', '密封圈', '支架组件', '传动轴', '盖板']
const PROCESSES = ['下料', '焊接', '打磨', '装配', '检验']
const PEOPLE = ['张三', '李四', '王五', '赵六', '孙七', '周八']
const DEPTS = ['生产一部', '生产二部', '装配车间', '质检部']
const DEFECTS = ['尺寸超差', '焊缝气孔', '表面划伤', '毛刺未清', '装配错位', '漏工序', '材质混料', '包装破损']

const SPECS: Record<string, MockSpec> = {
  PROD_PROGRESS: {
    name: '生产进度表',
    group: '生产',
    columns: [
      col('woNo', '工单编号', 'string', { width: 150, fixed: true }),
      col('productCode', '产品编号', 'string', { width: 110 }),
      col('productName', '产品名称', 'string', { width: 180 }),
      col('productSpec', '产品规格', 'string', { width: 120 }),
      col('planQty', '计划数', 'number', { width: 90, summable: true }),
      col('goodQty', '已完成良品', 'number', { width: 100, summable: true }),
      col('progress', '生产进度', 'progress', { width: 200 }),
      col('currentProcess', '当前工序', 'tag', { width: 120 }),
      col('currentOwner', '当前责任人', 'string', { width: 100 }),
      col('planEndAt', '计划完工', 'date', { width: 110 }),
      col('expectedEndAt', '预计完工', 'date', { width: 110 }),
      col('delayDays', '延误天数', 'number', { width: 90 }),
      col('status', '状态', 'tag', { width: 90 }),
    ],
    rows: (count, seed) => {
      const rand = rng(seed)
      const statuses = ['执行中', '执行中', '待派工', '已暂停', '已完工']
      return Array.from({ length: Math.min(count, 26) }, (_, index) => {
        const planQty: number = [100, 150, 200, 240, 300, 400][Math.floor(rand() * 6)] ?? 100
        const ratio = round(rand(), 2)
        const delayDays = rand() > 0.7 ? Math.ceil(rand() * 9) : 0
        const status = statuses[Math.floor(rand() * statuses.length)]
        return {
          woNo: `WO20261030${String(index + 1).padStart(4, '0')}`,
          productCode: `P00${(index % 3) + 1}`,
          productName: PRODUCTS[index % PRODUCTS.length],
          productSpec: `T${(index % 4) + 1}.0×${200 + index * 5}`,
          planQty,
          goodQty: round(planQty * ratio, 0),
          progress: round(ratio * 100, 1),
          currentProcess: PROCESSES[index % PROCESSES.length],
          currentOwner: PEOPLE[index % PEOPLE.length],
          planEndAt: `2026-11-${String((index % 27) + 1).padStart(2, '0')}`,
          expectedEndAt: ratio >= 1 ? null : `2026-11-${String((index % 27) + 3).padStart(2, '0')}`,
          expectedInsufficient: ratio >= 1,
          delayDays,
          isDelayed: delayDays > 0,
          status,
          statusLabel: status,
          customerName: '—',
        }
      })
    },
    kpis: (rows) => {
      const delayed = rows.filter((row) => row.isDelayed).length
      const dueSoon = rows.filter((row) => Number(row.delayDays) === 0).length
      const avg = rows.length
        ? round(rows.reduce((total, row) => total + Number(row.progress ?? 0), 0) / rows.length, 1)
        : 0
      return [
        { key: 'wipOrders', label: '在制工单', value: rows.filter((row) => row.status !== '已完工').length, unit: '单' },
        { key: 'delayed', label: '已延期', value: delayed, unit: '单', tone: 'danger', clickable: true },
        { key: 'dueSoon', label: '3 天内到期', value: dueSoon, unit: '单', tone: 'warn', clickable: true },
        { key: 'avgProgress', label: '平均进度', value: avg, unit: '%', tone: 'brand' },
      ]
    },
  },
  OUTPUT_STATS: {
    name: '产量统计',
    group: '生产',
    columns: [
      col('date', '日期', 'date', { width: 120 }),
      col('goodQty', '良品数', 'number', { width: 100, summable: true }),
      col('defectQty', '不良数', 'number', { width: 100, summable: true }),
      col('reportCount', '报工数', 'number', { width: 90, summable: true }),
      col('defectRate', '不良率', 'percent', { width: 90 }),
      col('hours', '工时', 'number', { width: 90, summable: true }),
      col('perCapita', '人均产量', 'number', { width: 100 }),
    ],
    rows: (count, seed) => {
      const rand = rng(seed)
      return Array.from({ length: Math.min(count, 30) }, (_, index) => {
        const good = Math.round(120 + rand() * 90)
        const defect = Math.round(good * (0.008 + rand() * 0.02))
        return {
          date: `2026-10-${String(index + 1).padStart(2, '0')}`,
          goodQty: good,
          defectQty: defect,
          reportCount: Math.round(good / 12 + rand() * 6),
          defectRate: round((defect / (good + defect)) * 100, 2),
          hours: round(good / 8.5, 1),
          perCapita: round(good / 4, 1),
        }
      })
    },
    kpis: (rows) => {
      const good = sum(rows, 'goodQty')
      const defect = sum(rows, 'defectQty')
      return [
        { key: 'goodQty', label: '总产量', value: good, unit: '件', tone: 'brand' },
        { key: 'goodOnly', label: '良品数', value: good, unit: '件' },
        { key: 'defectQty', label: '不良数', value: defect, unit: '件', tone: 'danger' },
        { key: 'defectRate', label: '不良率', value: round((defect / (good + defect || 1)) * 100, 2), unit: '%', tone: 'warn' },
        { key: 'hours', label: '总工时', value: sum(rows, 'hours'), unit: 'h' },
        { key: 'perCapita', label: '人均产量', value: round(good / 6, 1), unit: '件/人' },
      ]
    },
    chart: (rows) => ({
      type: 'dual',
      categories: rows.map((row) => String(row.date)),
      series: [
        { name: '良品数', type: 'bar', data: rows.map((row) => Number(row.goodQty)), axis: 0 },
        { name: '不良数', type: 'bar', data: rows.map((row) => Number(row.defectQty)), axis: 0 },
        { name: '不良率', type: 'line', data: rows.map((row) => Number(row.defectRate)), axis: 1 },
      ],
    }),
  },
  WO_SUMMARY: {
    name: '生产报表',
    group: '生产',
    columns: [
      col('woNo', '工单编号', 'string', { width: 150, fixed: true }),
      col('productName', '产品名称', 'string', { width: 170 }),
      col('planQty', '计划数', 'number', { width: 90, summable: true }),
      col('goodQty', '良品数', 'number', { width: 90, summable: true }),
      col('defectQty', '不良数', 'number', { width: 90, summable: true }),
      col('yieldRate', '良率', 'percent', { width: 90 }),
      col('cycleDays', '生产周期', 'number', { width: 100 }),
      col('onTime', '准时完工', 'tag', { width: 100 }),
      col('status', '状态', 'tag', { width: 90 }),
    ],
    rows: (count, seed) => {
      const rand = rng(seed + 3)
      return Array.from({ length: Math.min(count, 28) }, (_, index) => {
        const plan: number = [100, 150, 200, 300][index % 4] ?? 100
        const good = Math.round(plan * (0.9 + rand() * 0.1))
        const defect = Math.round(plan * rand() * 0.02)
        return {
          woNo: `WO20261030${String(index + 1).padStart(4, '0')}`,
          productName: PRODUCTS[index % PRODUCTS.length],
          planQty: plan,
          goodQty: good,
          defectQty: defect,
          yieldRate: round((good / (good + defect)) * 100, 2),
          cycleDays: round(3 + rand() * 7, 1),
          onTime: rand() > 0.25 ? '准时' : '超期',
          status: rand() > 0.2 ? '已完工' : '执行中',
        }
      })
    },
    kpis: (rows) => {
      const onTime = rows.filter((row) => row.onTime === '准时').length
      return [
        { key: 'orders', label: '工单总数', value: rows.length, unit: '单' },
        { key: 'finished', label: '已完工', value: rows.filter((row) => row.status === '已完工').length, unit: '单', tone: 'brand' },
        { key: 'onTimeRate', label: '准时率', value: round((onTime / (rows.length || 1)) * 100, 1), unit: '%' },
        { key: 'avgCycle', label: '平均周期', value: round(rows.reduce((total, row) => total + Number(row.cycleDays), 0) / (rows.length || 1), 1), unit: '天' },
      ]
    },
  },
  WIP: {
    name: '在制品报表',
    group: '生产',
    columns: [
      col('woNo', '工单编号', 'string', { width: 150, fixed: true }),
      col('productName', '产品名称', 'string', { width: 170 }),
      col('processName', '工序', 'tag', { width: 120 }),
      col('goodQty', '已报良品', 'number', { width: 100, summable: true }),
      col('wipQty', '在制数量', 'number', { width: 100, summable: true }),
      col('wipAmount', '在制金额', 'money', { width: 110, summable: true }),
      col('stayDays', '停留天数', 'number', { width: 90 }),
      col('abnormal', '异常', 'tag', { width: 90 }),
    ],
    rows: (count, seed) => {
      const rand = rng(seed + 5)
      return Array.from({ length: Math.min(count, 18) }, (_, index) => {
        const good = Math.round(40 + rand() * 160)
        const wip = Math.round(good * (0.2 + rand() * 0.6))
        const stayDays = Math.round(rand() * 14)
        return {
          woNo: `WO20261030${String(index + 1).padStart(4, '0')}`,
          productName: PRODUCTS[index % PRODUCTS.length],
          processName: PROCESSES[index % PROCESSES.length],
          goodQty: good,
          wipQty: wip,
          wipAmount: round(wip * 18.6, 2),
          stayDays,
          abnormal: stayDays > 7 ? '呆滞' : '',
        }
      })
    },
    kpis: (rows) => [
      { key: 'wipQty', label: '在制数量', value: sum(rows, 'wipQty'), unit: '件', tone: 'brand' },
      { key: 'wipAmount', label: '在制金额', value: sum(rows, 'wipAmount'), unit: '元' },
      { key: 'wipOrders', label: '在制工单', value: rows.length, unit: '单' },
      { key: 'staleCount', label: '呆滞工序(>7天)', value: rows.filter((row) => row.abnormal === '呆滞').length, unit: '项', tone: 'warn' },
    ],
  },
  DEFECT_ANALYSIS: {
    name: '不良品项分析',
    group: '质量',
    columns: [
      col('name', '不良项', 'string', { width: 150, fixed: true }),
      col('defectQty', '不良数', 'number', { width: 100, summable: true }),
      col('share', '占比', 'percent', { width: 90 }),
      col('cumulativeShare', '累计占比', 'percent', { width: 110 }),
      col('wow', '周同比', 'tag', { width: 100 }),
      col('defectRate', '不良率', 'percent', { width: 90 }),
      col('responsibility', '责任归属', 'tag', { width: 110 }),
      col('topProduct', '主要产品', 'string', { width: 150 }),
      col('topProcess', '主要工序', 'string', { width: 120 }),
    ],
    rows: (_count, seed) => {
      const rand = rng(seed + 7)
      const raw = DEFECTS.slice(0, 8).map((name, index) => ({
        name,
        qty: Math.round((60 - index * 6) * (0.7 + rand() * 0.6)),
        responsibility: ['工人', '设备', '材料', '工艺'][index % 4],
        product: PRODUCTS[index % PRODUCTS.length],
        process: PROCESSES[index % PROCESSES.length],
      }))
      const total = raw.reduce((acc, item) => acc + item.qty, 0)
      let cumulative = 0
      return raw.map((item) => {
        const share = round((item.qty / total) * 100, 2)
        cumulative = round(cumulative + share, 2)
        const wow = round(rand() * 40 - 20, 1)
        return {
          name: item.name,
          defectQty: item.qty,
          share,
          cumulativeShare: cumulative,
          wow,
          wowLabel: `${wow > 0 ? '+' : ''}${wow}%`,
          defectRate: round((item.qty / 220) * 100, 2),
          responsibility: item.responsibility,
          topProduct: item.product,
          topProcess: item.process,
        }
      })
    },
    kpis: (rows) => {
      const total = sum(rows, 'defectQty')
      return [
        { key: 'defectQty', label: '不良总数', value: total, unit: '件', tone: 'danger' },
        { key: 'defectRate', label: '不良率', value: 1.48, unit: '%' },
        { key: 'itemCount', label: '不良项数', value: rows.length, unit: '项' },
        { key: 'topShare', label: 'TOP1 占比', value: Number(rows[0]?.share ?? 0), unit: '%', tone: 'warn' },
      ]
    },
    chart: (rows) => ({
      type: 'donut',
      items: rows.slice(0, 8).map((row) => ({ name: String(row.name), value: Number(row.defectQty) })),
    }),
  },
  EMPLOYEE_PERF: {
    name: '员工绩效',
    group: '人事',
    columns: [
      col('employeeNo', '工号', 'string', { width: 100 }),
      col('employeeName', '姓名', 'string', { width: 100, fixed: true }),
      col('deptName', '部门', 'string', { width: 130 }),
      col('goodQty', '良品数', 'number', { width: 100, summable: true }),
      col('defectQty', '不良数', 'number', { width: 90, summable: true }),
      col('attendDays', '出勤天数', 'number', { width: 100, summable: true }),
      col('actualHours', '实际工时', 'number', { width: 100, summable: true }),
      col('standardHours', '标准工时', 'number', { width: 100, summable: true }),
      col('efficiency', '效率', 'percent', { width: 100 }),
      col('pieceWage', '计件工资', 'money', { width: 110, summable: true }),
    ],
    rows: (_count, seed) => {
      const rand = rng(seed + 11)
      return PEOPLE.map((name, index) => {
        const good = Math.round(900 + rand() * 700)
        const defect = Math.round(good * rand() * 0.02)
        const actualHours = round(good / 9, 1)
        return {
          employeeNo: `E00${index + 1}`,
          employeeName: name,
          deptName: DEPTS[index % DEPTS.length],
          position: '操作工',
          goodQty: good,
          defectQty: defect,
          defectRate: round((defect / (good + defect)) * 100, 2),
          reportCount: Math.round(good / 40 + 6),
          attendDays: 18 + (index % 4),
          actualHours,
          standardHours: round(actualHours * 1.1, 1),
          efficiency: round((actualHours / 8 / 22) * 100 * (0.8 + rand() * 0.5), 1),
          qtyPerDay: round(good / 20, 1),
          pieceWage: round(good * 0.32, 2),
        }
      })
    },
    kpis: (rows) => [
      { key: 'employeeCount', label: '参与人数', value: rows.length, unit: '人' },
      { key: 'goodQty', label: '良品总数', value: sum(rows, 'goodQty'), unit: '件', tone: 'brand' },
      {
        key: 'avgEfficiency',
        label: '平均效率',
        value: round(rows.reduce((total, row) => total + Number(row.efficiency ?? 0), 0) / (rows.length || 1), 1),
        unit: '%',
      },
      { key: 'totalHours', label: '总工时', value: sum(rows, 'actualHours'), unit: 'h' },
    ],
  },
  WAGE_SHEET: {
    name: '工资报表',
    group: '人事',
    columns: [
      col('employeeNo', '工号', 'string', { width: 100 }),
      col('employeeName', '姓名', 'string', { width: 100, fixed: true }),
      col('deptName', '部门', 'string', { width: 130 }),
      col('pieceQty', '计件数量', 'number', { width: 100, summable: true }),
      col('pieceAmount', '计件工资', 'money', { width: 110, summable: true }),
      col('timeHours', '计时工时', 'number', { width: 100, summable: true }),
      col('timeAmount', '计时工资', 'money', { width: 110, summable: true }),
      col('adjustAmount', '调整', 'money', { width: 100, summable: true }),
      col('deductAmount', '扣款', 'money', { width: 100, summable: true }),
      col('payableAmount', '应发合计', 'money', { width: 120, summable: true }),
    ],
    rows: (_count, seed) => {
      const rand = rng(seed + 13)
      return PEOPLE.map((name, index) => {
        const pieceAmount = round(1200 + rand() * 1800, 2)
        const timeAmount = round(200 + rand() * 500, 2)
        const adjust = index % 5 === 0 ? 200 : 0
        const deduct = index % 4 === 0 ? 50 : 0
        return {
          employeeNo: `E00${index + 1}`,
          employeeName: name,
          deptName: DEPTS[index % DEPTS.length],
          periodMonth: '2026-10',
          pieceQty: Math.round(pieceAmount / 0.32),
          pieceAmount,
          timeHours: round(8 + rand() * 20, 1),
          timeAmount,
          adjustAmount: adjust,
          deductAmount: deduct,
          payableAmount: round(pieceAmount + timeAmount + adjust - deduct, 2),
          attendDays: 18 + (index % 4),
        }
      })
    },
    kpis: (rows) => [
      { key: 'payableAmount', label: '应发合计', value: sum(rows, 'payableAmount'), unit: '元', tone: 'brand' },
      { key: 'pieceAmount', label: '计件工资', value: sum(rows, 'pieceAmount'), unit: '元' },
      { key: 'employeeCount', label: '核算人数', value: rows.length, unit: '人' },
      { key: 'periodMonth', label: '核算月份', value: '2026-10', unit: '' },
    ],
  },
  INV_STOCK: {
    name: '进销存报表',
    group: '库存',
    columns: [
      col('productCode', '产品编号', 'string', { width: 110, fixed: true }),
      col('productName', '产品名称', 'string', { width: 170 }),
      col('openingQty', '期初数量', 'number', { width: 110, summable: true }),
      col('inQty', '入库数量', 'number', { width: 110, summable: true }),
      col('outQty', '出库数量', 'number', { width: 110, summable: true }),
      col('closingQty', '期末数量', 'number', { width: 110, summable: true }),
      col('openingAmount', '期初金额', 'money', { width: 120, summable: true }),
      col('inAmount', '入库金额', 'money', { width: 120, summable: true }),
      col('outAmount', '出库金额', 'money', { width: 120, summable: true }),
      col('closingAmount', '期末金额', 'money', { width: 120, summable: true }),
      col('turnoverRate', '周转率', 'number', { width: 100 }),
      col('checkLabel', '账实核对', 'tag', { width: 110 }),
    ],
    rows: (_count, seed) => {
      const rand = rng(seed + 17)
      return PRODUCTS.map((name, index) => {
        const opening = Math.round(200 + rand() * 600)
        const inbound = Math.round(80 + rand() * 260)
        const outbound = Math.round(inbound * (0.5 + rand() * 0.6))
        const closing = opening + inbound - outbound
        const unit = 12.5 + index
        return {
          productCode: `P00${index + 1}`,
          productName: name,
          productSpec: `T${index + 1}.0`,
          unitName: '件',
          openingQty: opening,
          inQty: inbound,
          outQty: outbound,
          closingQty: closing,
          openingAmount: round(opening * unit, 2),
          inAmount: round(inbound * unit, 2),
          outAmount: round(outbound * unit, 2),
          closingAmount: round(closing * unit, 2),
          turnoverRate: round(outbound / ((opening + closing) / 2), 2),
          checkLabel: '一致',
        }
      })
    },
    kpis: (rows) => [
      { key: 'openingAmount', label: '期初金额', value: sum(rows, 'openingAmount'), unit: '元' },
      { key: 'inAmount', label: '入库金额', value: sum(rows, 'inAmount'), unit: '元' },
      { key: 'outAmount', label: '出库金额', value: sum(rows, 'outAmount'), unit: '元' },
      { key: 'closingAmount', label: '期末金额', value: sum(rows, 'closingAmount'), unit: '元', tone: 'brand' },
      {
        key: 'turnoverRate',
        label: '平均周转率',
        value: round(rows.reduce((total, row) => total + Number(row.turnoverRate ?? 0), 0) / (rows.length || 1), 2),
        unit: '次',
      },
    ],
    chart: (_rows, seed) => {
      const rand = rng(seed + 19)
      const categories = Array.from({ length: 12 }, (_, index) => `W${index + 1}`)
      return {
        type: 'bar',
        categories,
        series: [
          { name: '入库', type: 'bar', data: categories.map(() => Math.round(60 + rand() * 160)) },
          { name: '出库', type: 'bar', data: categories.map(() => Math.round(50 + rand() * 140)) },
        ],
      }
    },
  },
}

export const mockReportCodes = Object.keys(SPECS)

/** 生成一份与后端 `ReportQueryResponse` 同构的演示响应。 */
export function mockReport(code: string, request: ReportQueryRequest = {}): ReportQueryResponse {
  const spec: MockSpec = SPECS[code] ?? SPECS.PROD_PROGRESS ?? Object.values(SPECS)[0]!
  const seed = hash(`${code}:${request.dateFrom ?? ''}:${request.dateTo ?? ''}`)
  const page = Number(request.page ?? 1)
  const pageSize = Number(request.pageSize ?? 50)
  const all = spec.rows(30, seed)
  const start = (page - 1) * pageSize
  const rows = all.slice(start, start + pageSize)
  const totals = Object.fromEntries(
    spec.columns.filter((column) => column.summable).map((column) => [column.key, sum(all, column.key)]),
  )
  return {
    code,
    name: spec.name,
    group: spec.group,
    columns: spec.columns,
    rows,
    list: rows,
    total: all.length,
    page,
    pageSize,
    pageCount: Math.max(1, Math.ceil(all.length / pageSize)),
    totals,
    summary: totals,
    kpis: spec.kpis(all),
    chart: spec.chart ? spec.chart(all, seed) : null,
    meta: {
      dateFrom: request.dateFrom,
      dateTo: request.dateTo,
      granularity: request.granularity ?? 'DAY',
      dimensions: request.dimensions ?? [],
      pageSizeOptions: [20, 50, 100, 200],
      cacheTtlSeconds: 60,
    },
    cacheHit: false,
    computedAt: new Date().toISOString().slice(0, 19).replace('T', ' '),
    refreshedAt: null,
  }
}

export function mockCatalog(): Array<{ code: string; name: string; group: string }> {
  return Object.entries(SPECS).map(([code, spec]) => ({ code, name: spec.name, group: spec.group }))
}

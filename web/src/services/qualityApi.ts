/**
 * 质量与设备域接口封装。
 *
 * 约定：
 * * 所有查询走 `withFallback(real, mock)`，后端不可达时自动演示降级；
 * * 写操作不降级（业务错误必须让用户看到）；
 * * 后端以字符串返回 Decimal（`"2.0000"`），这里统一转成 number，页面可直接参与计算。
 */

import { http } from './http'
import { withFallback } from './resilient'
import * as mock from './qualityMock'
import type {
  DefectPayload,
  DefectRecord,
  Device,
  DeviceCheck,
  DeviceMaintenancePlan,
  DeviceOverview,
  DeviceUtilization,
  Inspection,
  InspectionPayload,
  InspectionTemplate,
  PageData,
  PageQuery,
  ReworkOrder,
  ReworkPayload,
  SopDoc,
  SopResolve,
  TraceTimeline,
} from './qualityTypes'

/* ------------------------------------------------------------------ 工具 */
const DEFECT_NUMS = ['qty']
const REWORK_NUMS = ['qty', 'doneQty', 'scrapQty', 'hours', 'cost', 'planQty']
const INSPECTION_NUMS = ['sampleQty', 'defectQty', 'qualifiedQty']
const DEVICE_NUMS = ['availableHours', 'maintenanceCycleDays', 'utilization', 'daysToMaintenance']

/** 把接口返回的字符串数字转成 number（保留 null）。 */
export function toNumber(value: unknown): number {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  return Number.isFinite(num) ? num : 0
}

function numeric<T>(row: T, keys: string[]): T {
  const out = { ...(row as Record<string, unknown>) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = toNumber(out[key])
  })
  // 返工工序子表的计划数/完成数同样是 Decimal
  if (Array.isArray(out.processes)) out.processes = (out.processes as Record<string, unknown>[]).map((item) => numeric(item, REWORK_NUMS))
  return out as T
}

function numericList<T>(rows: T[], keys: string[]): T[] {
  return (rows ?? []).map((row) => numeric(row, keys))
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

/** 关键字过滤（离线演示用）。 */
function keywordHit(row: Record<string, unknown>, keyword?: string): boolean {
  if (!keyword) return true
  const needle = String(keyword).toLowerCase()
  return Object.values(row).some((value) => typeof value === 'string' && value.toLowerCase().includes(needle))
}

function mockFiltered<T>(
  rows: T[],
  query: PageQuery,
  extra: Array<[string, string]> = [],
): PageData<T> {
  const asRecord = (row: T) => row as unknown as Record<string, unknown>
  let result = rows.filter((row) => keywordHit(asRecord(row), query.keyword))
  extra.forEach(([param, field]) => {
    const value = query[param]
    if (value === undefined || value === null || value === '') return
    result = result.filter((row) => String(asRecord(row)[field] ?? '') === String(value))
  })
  return mock.mockPage(result, query)
}

/** 日期展示：`2026-10-27T00:00:00` → `2026-10-27`。 */
export function formatDate(value: unknown): string {
  if (!value) return '—'
  const text = String(value)
  return text.length >= 10 ? text.slice(0, 10) : text
}

/** 日期时间展示：`2026-10-27T14:05:00` → `2026-10-27 14:05`。 */
export function formatDateTime(value: unknown): string {
  if (!value) return '—'
  const text = String(value).replace('T', ' ')
  return text.length >= 16 ? text.slice(0, 16) : text
}

/** 数量展示：去掉无意义的尾随 0（`2.0000` → `2`）。 */
export function formatQty(value: unknown): string {
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value ?? ''))
  if (!Number.isFinite(num)) return '—'
  return String(Number(num.toFixed(4)))
}

export interface ApiOption {
  id: number
  code: string
  label: string
}

/** 通用下拉选项（基础资料 /options/{entity}）。 */
export type OptionEntity = 'product' | 'process' | 'employee' | 'defectItem' | 'customer' | 'supplier' | 'warehouse'

export async function fetchOptions(entity: OptionEntity, keyword?: string): Promise<ApiOption[]> {
  return withFallback(
    async () => (await http.get<ApiOption[]>(`/options/${entity}`, { query: clean({ keyword, limit: 200 }) })) ?? [],
    () => {
      const base: Record<string, Array<[string, string]>> = {
        product: [['P001', '金属外壳'], ['P002', '连接支架'], ['P003', '齿轮轴']],
        process: [['OP10', '下料'], ['OP20', '冲压'], ['OP30', '打磨'], ['OP40', '装配']],
        employee: [['E001', '张三'], ['E002', '李四'], ['E003', '王五']],
        defectItem: [['D01', '尺寸超差'], ['D02', '毛刺未清'], ['D03', '焊缝气孔'], ['D04', '表面划伤']],
        customer: [['C001', '华东机械']],
        supplier: [['S001', '宝钢贸易']],
        warehouse: [['W001', '原料仓'], ['W002', '成品仓']],
      }
      return (base[entity] ?? []).map(([code, label], index) => ({ id: index + 1, code, label }))
    },
  )
}

/* ------------------------------------------------------------------ 质量 */
export const qualityApi = {
  meta: () =>
    withFallback(
      () => http.get<Record<string, Record<string, string>>>('/quality/meta'),
      () => ({
        defectStatus: { OPEN: '待处理', HANDLING: '处理中', CLOSED: '已关闭', VOID: '已作废' },
        defectHandling: { REWORK: '返工', SCRAP: '报废', CONCESSION: '让步接收', RETURN: '退货' },
        defectSource: { REPORT: '报工产生', MANUAL: '手工登记', REWORK: '返工产生' },
        reworkStatus: { PENDING: '待开始', IN_PROGRESS: '返工中', COMPLETED: '已完成', SCRAPPED: '已报废' },
        inspectionStatus: { DRAFT: '草稿', ARCHIVED: '已归档', VOID: '已作废' },
        inspectionDisposal: { ACCEPT: '接收', REJECT: '拒收', SORT: '全检挑拣', SCRAP: '报废' },
        inspectionResult: { PASS: '合格', FAIL: '不合格', CONCESSION: '让步接收' },
      }),
    ),

  /* ---- 不良品 ---- */
  defects: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<DefectRecord>>('/quality/defects', { query: clean(query) }).then((data) => ({
        ...data,
        list: numericList(data?.list ?? [], DEFECT_NUMS),
      })),
      () => mockFiltered(mock.mockDefects, query, [['status', 'status'], ['handling', 'handling']]),
    ),

  defectDetail: (id: number) =>
    withFallback(
      () => http.get<DefectRecord>(`/quality/defects/${id}`).then((data) => numeric(data, DEFECT_NUMS)),
      () => numeric(mock.mockDefects.find((row) => row.id === id) ?? mock.mockDefects[0], DEFECT_NUMS),
    ),

  defectStats: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<{ total: number; list: Array<{ name: string; qty: number }> }>('/quality/defects/stats', { query: clean(query) }),
      () => mock.mockDefectStats(),
    ),

  createDefect: (payload: DefectPayload) => http.post<DefectRecord>('/quality/defects', payload),

  updateDefect: (id: number, payload: Partial<DefectPayload>) =>
    http.put<DefectRecord>(`/quality/defects/${id}`, payload),

  voidDefect: (id: number, reason: string) =>
    http.post<DefectRecord>(`/quality/defects/${id}/void`, { reason }),

  handleDefect: (id: number, payload: Record<string, unknown>) =>
    http.post<DefectRecord>(`/quality/defects/${id}/handle`, payload),

  /* ---- 返工 ---- */
  reworks: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<ReworkOrder>>('/quality/reworks', { query: clean(query) }).then((data) => ({
        ...data,
        list: numericList(data?.list ?? [], REWORK_NUMS),
      })),
      () => mockFiltered(mock.mockReworks, query, [['status', 'status']]),
    ),

  reworkDetail: (id: number) =>
    withFallback(
      () => http.get<ReworkOrder>(`/quality/reworks/${id}`).then((data) => numeric(data, REWORK_NUMS)),
      () => numeric(mock.mockReworks.find((row) => row.id === id) ?? mock.mockReworks[0], REWORK_NUMS),
    ),

  createRework: (payload: ReworkPayload) => http.post<ReworkOrder>('/quality/reworks', payload),

  updateRework: (id: number, payload: Partial<ReworkPayload>) =>
    http.put<ReworkOrder>(`/quality/reworks/${id}`, payload),

  startRework: (id: number) => http.post<ReworkOrder>(`/quality/reworks/${id}/start`),

  finishRework: (id: number, payload: { doneQty: number; scrapQty: number; hours?: number; cost?: number; scrapReason?: string }) =>
    http.post<ReworkOrder>(`/quality/reworks/${id}/finish`, payload),

  scrapRework: (id: number, payload: { scrapQty?: number; scrapReason?: string }) =>
    http.post<ReworkOrder>(`/quality/reworks/${id}/scrap`, payload),

  backfillRework: (id: number, payload: { hours?: number; goodQty?: number; operatorId?: number } = {}) =>
    http.post<ReworkOrder & { reportId?: number; reportNo?: string }>(`/quality/reworks/${id}/backfill`, payload),

  /* ---- 检验 ---- */
  inspections: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<PageData<Inspection>>('/quality/inspections', { query: clean(query) }).then((data) => ({
        ...data,
        list: numericList(data?.list ?? [], INSPECTION_NUMS),
      })),
      () => mockFiltered(mock.mockInspections, query, [['type', 'type'], ['result', 'result'], ['status', 'status']]),
    ),

  inspectionDetail: (id: number) =>
    withFallback(
      () => http.get<Inspection>(`/quality/inspections/${id}`).then((data) => numeric(data, INSPECTION_NUMS)),
      () => numeric(mock.mockInspections.find((row) => row.id === id) ?? mock.mockInspections[0], INSPECTION_NUMS),
    ),

  inspectionTemplates: (query: PageQuery = {}) =>
    withFallback(
      () => http.get<InspectionTemplate[]>('/quality/inspections/templates', { query: clean(query) }).then((data) => data ?? []),
      () => mock.mockTemplates,
    ),

  createInspection: (payload: InspectionPayload) => http.post<Inspection>('/quality/inspections', payload),

  updateInspection: (id: number, payload: Partial<InspectionPayload>) =>
    http.put<Inspection>(`/quality/inspections/${id}`, payload),

  submitInspection: (id: number) => http.post<Inspection>(`/quality/inspections/${id}/submit`),

  voidInspection: (id: number, reason: string) =>
    http.post<Inspection>(`/quality/inspections/${id}/void`, { reason }),

  /* ---- 追溯 ---- */
  trace: (code: string, options: { direction?: 'FORWARD' | 'BACKWARD'; nodeTypes?: string[] } = {}) =>
    withFallback(
      () =>
        http.get<TraceTimeline>('/quality/trace', {
          query: clean({
            code,
            direction: options.direction ?? 'BACKWARD',
            nodeTypes: options.nodeTypes?.length ? options.nodeTypes.join(',') : undefined,
          }),
        }),
      () => {
        const timeline = mock.mockTrace(code)
        if (options.direction) timeline.direction = options.direction
        if (options.nodeTypes?.length) {
          const allowed = new Set(options.nodeTypes)
          timeline.nodes = timeline.nodes.filter((node) => allowed.has(node.type))
          timeline.groups = timeline.groups
            .map((group) => ({ ...group, nodes: group.nodes.filter((node) => allowed.has(node.type)) }))
            .filter((group) => group.nodes.length > 0)
          timeline.total = timeline.nodes.length
        }
        return timeline
      },
    ),
}

/* ------------------------------------------------------------------ 设备 */
export interface DeviceLedger extends PageData<Device> {
  items: Device[]
}

function ledgerMock(query: PageQuery): DeviceLedger {
  const rows = mock.mockDevices.filter((row) => keywordHit(row as unknown as Record<string, unknown>, query.keyword))
    .filter((row) => (query.status ? row.status === query.status : true))
  const page = mock.mockPage(rows, query)
  return { ...page, list: page.list, items: page.list }
}

export const deviceApi = {
  meta: () =>
    withFallback(
      () => http.get<Record<string, unknown>>('/devices/meta'),
      () => ({
        status: [
          { value: 'RUNNING', label: '运行中', color: 'green' },
          { value: 'IDLE', label: '待机', color: 'blue' },
          { value: 'REPAIR', label: '维修中', color: 'orange' },
          { value: 'DISABLED', label: '停用', color: 'gray' },
        ],
        maintenanceKind: { PREVENTIVE: '预防保养', PREDICTIVE: '预测保养', CALIBRATION: '校准' },
        planStatus: {
          PENDING: { label: '待执行', color: 'blue' },
          DONE: { label: '已完成', color: 'green' },
          OVERDUE: { label: '已逾期', color: 'red' },
          SKIPPED: { label: '已跳过', color: 'gray' },
        },
        utilizationMode: [
          { value: 'REPORT_DERIVED', label: '按报工工时' },
          { value: 'MANUAL', label: '按设备日报' },
        ],
      }),
    ),

  /** 台账：后端返回 `{items,total,page,pageSize}`（注意不是 `list`）。 */
  ledger: (query: PageQuery = {}) =>
    withFallback(
      async () => {
        const data = await http.get<{ items?: Device[]; total?: number; page?: number; pageSize?: number }>('/devices/ledger', {
          query: clean(query),
        })
        const items = numericList(data?.items ?? [], DEVICE_NUMS)
        const total = data?.total ?? items.length
        const page = data?.page ?? 1
        const pageSize = data?.pageSize ?? 20
        return {
          items,
          list: items,
          total,
          page,
          pageSize,
          totalPages: Math.max(1, Math.ceil(total / pageSize)),
        } as DeviceLedger
      },
      () => ledgerMock(query),
    ),

  due: (days = 30) =>
    withFallback(
      () =>
        http.get<{ devices: Device[]; plans: DeviceMaintenancePlan[]; overdue: number; dueSoon: number }>(
          '/devices/maintenance/due',
          { query: clean({ days, limit: 100 }) },
        ).then((data) => ({
          devices: numericList(data?.devices ?? [], DEVICE_NUMS),
          plans: data?.plans ?? [],
          overdue: data?.overdue ?? 0,
          dueSoon: data?.dueSoon ?? 0,
        })),
      () => ({
        devices: mock.mockDevices.filter((row) => (row.daysToMaintenance ?? 99) <= days),
        plans: mock.mockPlans,
        overdue: mock.mockPlans.filter((plan) => plan.status === 'OVERDUE').length,
        dueSoon: mock.mockDevices.filter((row) => row.maintenanceWarn).length,
      }),
    ),

  overview: (id: number, days = 7) =>
    withFallback(
      () => http.get<DeviceOverview>(`/devices/${id}/overview`, { query: clean({ days }) }).then((data) => numeric(data, DEVICE_NUMS)),
      () => mock.mockOverview(id),
    ),

  utilization: (id: number, days = 7) =>
    withFallback(
      () => http.get<DeviceUtilization>(`/devices/${id}/utilization`, { query: clean({ days }) }),
      () => mock.mockUtilization(id, days),
    ),

  checks: (id: number, limit = 50) =>
    withFallback(
      () => http.get<DeviceCheck[]>(`/devices/${id}/checks`, { query: clean({ limit }) }).then((data) => data ?? []),
      () => mock.mockChecks.filter((row) => row.deviceId === id),
    ),

  maintain: (id: number, payload: Record<string, unknown>) =>
    http.post<DeviceMaintenancePlan>(`/devices/${id}/maintain`, payload),

  spotCheck: (id: number, payload: Record<string, unknown>) =>
    http.post<DeviceCheck>(`/devices/${id}/spot-check`, payload),

  dailyReport: (id: number, payload: Record<string, unknown>) =>
    http.post<Record<string, unknown>>(`/devices/${id}/daily-report`, payload),
}

/* ------------------------------------------------------------------ E-SOP */
export const sopApi = {
  list: (query: PageQuery = {}) =>
    withFallback(
      () =>
        http.get<PageData<SopDoc>>('/sop-docs', { query: clean(query) }).then((data) => ({
          ...data,
          list: (data?.list ?? []).map((row) => ({
            ...row,
            requiredBeforeReport: Boolean(Number(row.requiredBeforeReport ?? 0)),
            isCurrent: Boolean(row.isCurrent),
          })),
        })),
      () => mockFiltered(mock.mockSopDocs as unknown as Record<string, unknown>[], query) as unknown as PageData<SopDoc>,
    ),

  detail: (id: number) =>
    withFallback(
      () => http.get<SopDoc>(`/sop-docs/${id}`),
      () => mock.mockSopDocs.find((row) => row.id === id) ?? mock.mockSopDocs[0],
    ),

  create: (payload: Record<string, unknown>) => http.post<SopDoc>('/sop-docs', payload),

  update: (id: number, payload: Record<string, unknown>) => http.put<SopDoc>(`/sop-docs/${id}`, payload),

  resolve: (query: { processId?: number; productId?: number } = {}) =>
    withFallback(
      () => http.get<SopResolve>('/sop-docs/resolve', { query: clean(query) }),
      () => mock.mockResolve(query.processId, query.productId) as SopResolve,
    ),

  versions: (id: number) =>
    withFallback(
      () => http.get<{ groupId: string; currentId: number; items: SopDoc[] }>(`/sop-docs/${id}/versions`),
      () => {
        const doc = (mock.mockSopDocs.find((row) => row.id === id) ?? mock.mockSopDocs[0]) as SopDoc
        const items = mock.mockSopDocs.filter((row) => row.versionGroup === doc.versionGroup)
        return { groupId: doc.versionGroup ?? doc.code, currentId: doc.id, items }
      },
    ),

  createVersion: (id: number, payload: Record<string, unknown>) =>
    http.post<SopDoc>(`/sop-docs/${id}/versions`, payload),
}

export { emptyPage }

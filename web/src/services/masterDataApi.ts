/**
 * 基础资料（BAS-03 ~ BAS-12）接口封装。
 *
 * 与 `masterApi.ts` 的关键区别：**查询不做演示数据降级**。
 * 那批编造的「编号/名称/分类/负责人/数量」行会让人误以为数据已经存进去了，
 * 排查「为什么我新建的东西不见了」时尤其致命。所以这里后端不可达就直接把
 * `ApiError` 抛给页面，由页面显示错误态 + 重试。
 *
 * 写操作同样不降级（与全局约定一致）。
 */

import { http } from './http'
import { toNumber } from './masterApi'
import {
  NUM_FIELDS,
  type BomPayload,
  type BomRow,
  type CustomerPayload,
  type CustomerRow,
  type DefectItemPayload,
  type DefectItemRow,
  type EmployeePayload,
  type EmployeeRow,
  type LocationPayload,
  type LocationRow,
  type MasterOption,
  type MasterQuery,
  type PageData,
  type PaySchemePayload,
  type PaySchemeRow,
  type PriceListPayload,
  type PriceListRow,
  type ProcessPayload,
  type ProcessRow,
  type RoutePayload,
  type RouteRow,
  type SupplierPayload,
  type SupplierRow,
  type WarehousePayload,
  type WarehouseRow,
} from './masterDataTypes'

/* ------------------------------------------------------------------ 归一化 */

function numeric<T>(row: T, fields: readonly string[]): T {
  if (!row || typeof row !== 'object') return row
  const out = { ...(row as Record<string, unknown>) }
  for (const key of fields) {
    const value = out[key]
    // 后端把布尔型列（`is_default`、`require_approve` …）序列化成 JSON true/false，
    // 直接丢给 `toNumber` 会得到 NaN→0，于是「默认配方」永远是 0 个。
    if (typeof value === 'boolean') out[key] = value ? 1 : 0
    else if (value !== undefined && value !== null && value !== '') out[key] = toNumber(value)
  }
  return out as T
}

function numericList<T>(list: T[] | null | undefined, fields: readonly string[]): T[] {
  return (list ?? []).map((row) => numeric(row, fields))
}

function pageOf<T>(data: unknown, fields: readonly string[]): PageData<T> {
  const body = (data ?? {}) as Partial<PageData<T>>
  return {
    list: numericList(body.list as T[], fields),
    total: Number(body.total ?? 0),
    page: Number(body.page ?? 1),
    pageSize: Number(body.pageSize ?? 20),
    totalPages: Number(body.totalPages ?? 1),
  }
}

/** 把查询参数里的空值去掉，避免后端把 `keyword=` 当成有效过滤条件。 */
function query(args: MasterQuery = {}): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(args)) {
    if (value === undefined || value === null || value === '') continue
    out[key] = value
  }
  return out
}

/* ---------------------------------------------------------------- 下拉选项 */

/** 后端 `/options/{entity}` 支持的实体（见 `MasterDataService.options`）。 */
export type MasterOptionEntity =
  | 'product'
  | 'customer'
  | 'supplier'
  | 'process'
  | 'warehouse'
  | 'employee'
  | 'unit'
  | 'defectItem'

/**
 * 通用下拉选项。
 *
 * 各资源自己的 `/xxx/options` 只返回该资源本身，而 BOM 用料需要挑「产品」、
 * 工艺路线需要挑「工序」，所以统一走 `/options/{entity}`——它按 `code` /
 * `name` 模糊匹配，且同样不做演示数据降级。
 */
export function masterOptions(
  entity: MasterOptionEntity,
  keyword = '',
  limit = 100,
): Promise<MasterOption[]> {
  return http
    .get<MasterOption[]>(`/options/${entity}`, { query: query({ keyword, limit }) })
    .then((data) => (Array.isArray(data) ? data : []))
}


/* ---------------------------------------------------------------- 工厂 */

/** 详情里嵌套的子表：`key` 是字段名，`fields` 是需要数值化的列。 */
export interface ResourceChildren {
  key: string
  fields: string[]
}

export interface ResourceConfig<T> {
  /** 接口前缀，如 `/boms` */
  base: string
  /** 行上需要把 Decimal 字符串转成 number 的字段 */
  fields: readonly string[]
  /** 详情接口返回的子表（子表内同样做数值化） */
  children?: readonly ResourceChildren[]
  /** 新建后额外归一化（例如补默认 `status`） */
  normalize?: (row: T) => T
}

export interface BatchResult {
  success: number[]
  failed: Array<{ id: number; code: number; message: string }>
}

export interface CrudResource<T, P> {
  list: (args?: MasterQuery) => Promise<PageData<T>>
  detail: (id: number) => Promise<T>
  create: (payload: P) => Promise<T>
  update: (id: number, payload: Partial<P>) => Promise<T>
  remove: (id: number) => Promise<{ success: boolean; id: number }>
  batchRemove: (ids: number[]) => Promise<BatchResult>
  options: (keyword?: string, limit?: number) => Promise<MasterOption[]>
}

/** 生成一组标准 CRUD 方法（列表 / 详情 / 新增 / 修改 / 删除 / 批量删除 / 下拉）。 */
export function crudResource<T extends { id: number }, P>(
  config: ResourceConfig<T>,
): CrudResource<T, P> {
  const { base, fields, children = [], normalize } = config

  const one = (row: unknown): T => {
    const out = numeric(row as T, fields)
    for (const child of children) {
      const value = (out as Record<string, unknown>)[child.key]
      if (Array.isArray(value)) (out as Record<string, unknown>)[child.key] = numericList(value, child.fields)
    }
    return normalize ? normalize(out) : out
  }

  return {
    list: (args) =>
      http
        .get<PageData<T>>(base, { query: query(args) })
        .then((data) => pageOf<T>(data, fields)),

    detail: (id) => http.get<T>(`${base}/${id}`).then(one),

    create: (payload) => http.post<T>(base, payload).then(one),

    update: (id, payload) => http.put<T>(`${base}/${id}`, payload).then(one),

    remove: (id) => http.delete<{ success: boolean; id: number }>(`${base}/${id}`),

    batchRemove: (ids) =>
      http.post<BatchResult>(`${base}/batch-delete`, { ids }).then((data) => ({
        success: data?.success ?? [],
        failed: data?.failed ?? [],
      })),

    options: (keyword, limit = 200) =>
      http
        .get<MasterOption[] | { list?: MasterOption[] }>(`${base}/options`, {
          query: query({ keyword, limit }),
        })
        .then((data) => (Array.isArray(data) ? data : (data?.list ?? []))),
  }
}

/* ---------------------------------------------------------------- 导出 */

/** BAS-03 物料清单。 */
export const bomApi = crudResource<BomRow, BomPayload>({
  base: '/boms',
  fields: NUM_FIELDS.boms,
  children: [{ key: 'lines', fields: NUM_FIELDS['bom-lines'] }],
})

/** BAS-04 工序。 */
export const processApi = crudResource<ProcessRow, ProcessPayload>({
  base: '/processes',
  fields: NUM_FIELDS.processes,
})

/** BAS-05 工艺路线。 */
export const routeApi = crudResource<RouteRow, RoutePayload>({
  base: '/routes',
  fields: NUM_FIELDS.routes,
  children: [
    { key: 'steps', fields: NUM_FIELDS['route-steps'] },
    { key: 'edges', fields: ['fromStepId', 'toStepId', 'seq'] },
  ],
})

/** BAS-06 不良品项。 */
export const defectItemApi = crudResource<DefectItemRow, DefectItemPayload>({
  base: '/defect-items',
  fields: NUM_FIELDS['defect-items'],
})

/** BAS-07 仓库。 */
export const warehouseApi = crudResource<WarehouseRow, WarehousePayload>({
  base: '/warehouses',
  fields: NUM_FIELDS.warehouses,
  children: [{ key: 'locations', fields: NUM_FIELDS.locations }],
})

/** BAS-07 库位（挂在仓库下，但走独立资源根）。 */
export const locationApi = crudResource<LocationRow, LocationPayload>({
  base: '/locations',
  fields: NUM_FIELDS.locations,
})

/** BAS-08 员工档案。 */
export const employeeApi = crudResource<EmployeeRow, EmployeePayload>({
  base: '/employees',
  fields: NUM_FIELDS.employees,
})

/** BAS-10 客户档案。 */
export const customerApi = crudResource<CustomerRow, CustomerPayload>({
  base: '/customers',
  fields: NUM_FIELDS.customers,
})

/** BAS-11 供应商档案。 */
export const supplierApi = crudResource<SupplierRow, SupplierPayload>({
  base: '/suppliers',
  fields: NUM_FIELDS.suppliers,
})

/** BAS-09 绩效工资配置。 */
export const paySchemeApi = crudResource<PaySchemeRow, PaySchemePayload>({
  base: '/pay-schemes',
  fields: NUM_FIELDS['pay-schemes'],
  children: [
    { key: 'tiers', fields: ['seq', 'minQty', 'maxQty', 'price'] },
    { key: 'splits', fields: ['employeeId', 'ratio'] },
  ],
})

/** BAS-12 客户价目表。 */
export const priceListApi = crudResource<PriceListRow, PriceListPayload>({
  base: '/price-lists',
  fields: NUM_FIELDS['price-lists'],
  children: [{ key: 'lines', fields: NUM_FIELDS['price-list-lines'] }],
})

/** 价目表行的独立访问入口（行编辑保存时按需单独取）。 */
export const priceListLineFields = NUM_FIELDS['price-list-lines'] as string[]

export type {
  BomLineRow,
  BomPayload,
  BomRow,
  CustomerPayload,
  CustomerRow,
  DefectItemPayload,
  DefectItemRow,
  EmployeePayload,
  EmployeeRow,
  LocationPayload,
  LocationRow,
  PaySchemePayload,
  PaySchemeRow,
  PriceListLineRow,
  PriceListPayload,
  PriceListRow,
  ProcessPayload,
  ProcessRow,
  RoutePayload,
  RouteRow,
  SupplierPayload,
  SupplierRow,
  WarehousePayload,
  WarehouseRow,
} from './masterDataTypes'

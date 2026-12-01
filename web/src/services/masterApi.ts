/**
 * 基础资料域接口封装（BAS-01 单位 / BAS-02 产品单位配置）。
 *
 * 约定（与 `inventoryApi` 一致）：
 * * 查询走 `withFallback(real, mock)`，后端不可达时自动演示降级；
 * * 写操作**不降级**——业务错误（40001 跨类别、40014 双主单位、40016 编码重复）
 *   必须让用户看到；
 * * 后端 Decimal 以字符串返回，这里统一转成 number。
 */

import { http } from './http'
import { withFallback } from './resilient'
import * as mock from './masterMock'
import type {
  OptionRow,
  PageData,
  ProductPayload,
  ProductRow,
  ProductUnitPayload,
  ProductUnitRow,
  UnitPayload,
  UnitRow,
  UnitUsage,
} from './masterTypes'

/* ------------------------------------------------------------------ 工具 */
const UNIT_NUMS = ['rate', 'decimalPlaces', 'allowEntry', 'baseUnitId', 'version']
const PRODUCT_NUMS = [
  'unitId',
  'safetyStock',
  'standardCost',
  'shelfLifeDays',
  'expiryWarningDays',
  'version',
]
const PRODUCT_UNIT_NUMS = ['unitId', 'rate', 'seq', 'version', 'productId']
const USAGE_NUMS = ['unitId', 'productCount', 'auxProductCount']

export function toNumber(value: unknown): number {
  if (value === null || value === undefined || value === '') return 0
  const num = typeof value === 'number' ? value : Number.parseFloat(String(value))
  return Number.isFinite(num) ? num : 0
}

function numeric<T>(row: T, keys: string[]): T {
  const out = { ...(row as Record<string, unknown>) }
  keys.forEach((key) => {
    if (out[key] !== undefined && out[key] !== null) out[key] = toNumber(out[key])
  })
  return out as T
}

function clean(query: object): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '' || value === false) return
    out[key] = typeof value === 'boolean' ? String(value) : (value as string | number)
  })
  return out
}

export function emptyPage<T>(pageSize = 20): PageData<T> {
  return { list: [], total: 0, page: 1, pageSize, totalPages: 1 }
}

const unitRow = (row: UnitRow): UnitRow => numeric(row, UNIT_NUMS)
const productRow = (row: ProductRow): ProductRow => numeric(row, PRODUCT_NUMS)
const productUnitRow = (row: ProductUnitRow): ProductUnitRow => numeric(row, PRODUCT_UNIT_NUMS)

/** 计量类别的中文名与展示顺序。 */
export const DIMENSION_LABELS: Record<string, string> = {
  COUNT: '数量',
  WEIGHT: '重量',
  LENGTH: '长度',
  AREA: '面积',
  VOLUME: '体积',
  TIME: '时间',
}

export const DIMENSION_OPTIONS = Object.keys(DIMENSION_LABELS)

export const CONVERT_TYPE_LABELS: Record<string, string> = {
  FIXED: '固定换算',
  FLOAT: '浮动换算',
}

export const STATUS_LABELS: Record<string, string> = {
  ACTIVE: '启用',
  INACTIVE: '停用',
}

export interface UnitQuery {
  page?: number
  pageSize?: number
  keyword?: string
  dimension?: string
  status?: string
}

export interface ProductQuery {
  page?: number
  pageSize?: number
  keyword?: string
  category?: string
  status?: string
}

export const masterApi = {
  /* -------------------------------------------------------------- 单位 */
  units: (query: UnitQuery = {}) =>
    withFallback(
      () => http.get<PageData<UnitRow>>('/units', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map(unitRow) })),
      () => Promise.resolve(mock.mockUnits(query)).then((data) => ({
        ...data,
        list: data.list.map(unitRow),
      })),
    ),

  unitOptions: (keyword?: string) =>
    withFallback(
      () => http.get<OptionRow[]>('/units/options', { query: clean({ keyword, limit: 200 }) })
        .then((data) => data ?? []),
      () => mock.mockUnitOptions(keyword),
    ),

  unitUsage: (id: number) =>
    withFallback(
      () => http.get<UnitUsage>(`/units/${id}/usage`).then((data) => numeric(data, USAGE_NUMS)),
      () => mock.mockUnitUsage(id),
    ),

  createUnit: (payload: UnitPayload) =>
    http.post<UnitRow>('/units', payload).then(unitRow),

  updateUnit: (id: number, payload: UnitPayload) =>
    http.put<UnitRow>(`/units/${id}`, payload).then(unitRow),

  deleteUnit: (id: number) =>
    http.delete<{ success?: string[]; failed?: unknown[] }>(`/units/${id}`),

  /* -------------------------------------------------------------- 产品 */
  products: (query: ProductQuery = {}) =>
    withFallback(
      () => http.get<PageData<ProductRow>>('/products', { query: clean(query) })
        .then((data) => ({ ...data, list: (data?.list ?? []).map(productRow) })),
      () => Promise.resolve(mock.mockProducts(query)).then((data) => ({
        ...data,
        list: data.list.map(productRow),
      })),
    ),

  /** 产品档案：新建 / 修改（含保质期与临期预警天数，F-PLT-003）。 */
  createProduct: (payload: ProductPayload) =>
    http.post<ProductRow>('/products', payload).then(productRow),

  updateProduct: (id: number, payload: ProductPayload) =>
    http.put<ProductRow>(`/products/${id}`, payload).then(productRow),

  productUnits: (productId: number) =>
    withFallback(
      () => http.get<ProductUnitRow[]>(`/products/${productId}/units`)
        .then((data) => (data ?? []).map(productUnitRow)),
      () => mock.mockProductUnits(productId).map(productUnitRow),
    ),

  /**
   * 整表替换：后端会 soft-delete 旧行、插入新行，并为换率写 `unit_change_log`。
   *
   * 写操作不做离线降级——「保存成功」必须是真的写进库里，否则用户会以为换率
   * 已经生效，而实际历史单据仍在用旧率。
   */
  saveProductUnits: (productId: number, rows: ProductUnitPayload[]) =>
    http.put<ProductUnitRow[] | { list?: ProductUnitRow[] }>(
      `/products/${productId}/units`,
      { rows },
    ).then((data) => {
      const list = Array.isArray(data) ? data : (data?.list ?? [])
      return list.map(productUnitRow)
    }),
}

export type {
  OptionRow,
  PageData,
  ProductPayload,
  ProductRow,
  ProductUnitRow,
  UnitPayload,
  UnitRow,
  UnitUsage,
}

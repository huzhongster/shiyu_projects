/**
 * 基础资料域离线演示数据（后端不可达时由 `withFallback` 兜底）。
 *
 * 数据刻意与后端种子保持一致的口径（`1 卷 = 500 米`、`1 箱 = 12 件`），
 * 这样断网演示时页面上的换算关系仍然自洽，不会出现「卷 → 件」这类跨类别怪值。
 */

import type {
  OptionRow,
  PageData,
  ProductRow,
  ProductUnitRow,
  UnitRow,
  UnitUsage,
} from './masterTypes'

export interface MockQuery {
  page?: number
  pageSize?: number
  keyword?: string
  dimension?: string
  status?: string
  category?: string
}

const UNITS: UnitRow[] = [
  {
    id: 1, code: 'PCS', name: '件', dimension: 'COUNT', rate: 1, decimalPlaces: 0,
    convertType: 'FIXED', allowEntry: 1, isBase: true, status: 'ACTIVE', version: 1,
  },
  {
    id: 2, code: 'KG', name: '千克', dimension: 'WEIGHT', rate: 1, decimalPlaces: 3,
    convertType: 'FIXED', allowEntry: 1, isBase: true, status: 'ACTIVE', version: 1,
  },
  {
    id: 3, code: 'M', name: '米', dimension: 'LENGTH', rate: 1, decimalPlaces: 2,
    convertType: 'FIXED', allowEntry: 1, isBase: true, status: 'ACTIVE', version: 1,
  },
  {
    id: 4, code: 'ROLL', name: '卷', dimension: 'LENGTH', rate: 500, decimalPlaces: 0,
    convertType: 'FLOAT', allowEntry: 1, isBase: false, status: 'ACTIVE', version: 1,
  },
  {
    id: 5, code: 'M2', name: '平方米', dimension: 'AREA', rate: 1, decimalPlaces: 2,
    convertType: 'FIXED', allowEntry: 1, isBase: true, status: 'ACTIVE', version: 1,
  },
  {
    id: 6, code: 'BOX', name: '箱', dimension: 'COUNT', rate: 12, decimalPlaces: 0,
    convertType: 'FIXED', allowEntry: 1, isBase: false, status: 'ACTIVE', version: 1,
  },
  {
    id: 7, code: 'H', name: '小时', dimension: 'TIME', rate: 1, decimalPlaces: 2,
    convertType: 'FIXED', allowEntry: 1, isBase: true, status: 'ACTIVE', version: 1,
  },
  {
    id: 8, code: 'MIN', name: '分钟', dimension: 'TIME', rate: 0.016667, decimalPlaces: 0,
    convertType: 'FIXED', allowEntry: 1, isBase: false, status: 'ACTIVE', version: 1,
  },
]

const PRODUCTS: ProductRow[] = [
  {
    id: 26, code: 'INV-DEMO-01', name: '伺服电机', spec: 'MSMF042L1U2M', category: 'FG',
    unitId: 1, unitName: '件', unitMode: 'MULTI', status: 'ACTIVE', version: 1,
  },
  {
    id: 27, code: 'INV-DEMO-02', name: '行星减速机', spec: 'PLF90-10', category: 'FG',
    unitId: 1, unitName: '件', unitMode: 'SINGLE', status: 'ACTIVE', version: 1,
  },
  {
    id: 28, code: 'RM-PVC-01', name: 'PVC 卷材', spec: '1.2mm×1.2m', category: 'RM',
    unitId: 3, unitName: '米', unitMode: 'MULTI', status: 'ACTIVE', version: 1,
  },
  {
    id: 29, code: 'RM-STEEL-01', name: '冷轧钢板', spec: 'SPCC 1.0mm', category: 'RM',
    unitId: 2, unitName: '千克', unitMode: 'SINGLE', status: 'ACTIVE', version: 1,
  },
]

/** 各产品已配置的换算关系。 */
const PRODUCT_UNITS: Record<number, ProductUnitRow[]> = {
  26: [
    { unitId: 1, unitName: '件', unitCode: 'PCS', rate: 1, isBase: true, isDefaultInput: true, seq: 1, status: 'ACTIVE' },
    { unitId: 6, unitName: '箱', unitCode: 'BOX', rate: 12, isBase: false, isDefaultInput: false, seq: 2, status: 'ACTIVE' },
  ],
  27: [
    { unitId: 1, unitName: '件', unitCode: 'PCS', rate: 1, isBase: true, isDefaultInput: true, seq: 1, status: 'ACTIVE' },
  ],
  28: [
    { unitId: 3, unitName: '米', unitCode: 'M', rate: 1, isBase: true, isDefaultInput: false, seq: 1, status: 'ACTIVE' },
    { unitId: 4, unitName: '卷', unitCode: 'ROLL', rate: 500, isBase: false, isDefaultInput: true, seq: 2, status: 'ACTIVE' },
  ],
  29: [
    { unitId: 2, unitName: '千克', unitCode: 'KG', rate: 1, isBase: true, isDefaultInput: true, seq: 1, status: 'ACTIVE' },
  ],
}

function hit(text: string | null | undefined, keyword: string): boolean {
  if (!keyword) return true
  return String(text ?? '').toLowerCase().includes(keyword)
}

function paginate<T>(rows: T[], query: MockQuery, defaultSize = 20): PageData<T> {
  const pageSize = query.pageSize && query.pageSize > 0 ? query.pageSize : defaultSize
  const page = query.page ?? 1
  const start = (page - 1) * pageSize
  return {
    list: rows.slice(start, start + pageSize),
    total: rows.length,
    page,
    pageSize,
    totalPages: Math.max(1, Math.ceil(rows.length / pageSize)),
  }
}

export function mockPage<T>(rows: T[], query: MockQuery): PageData<T> {
  return paginate(rows, query)
}

export function mockUnits(query: MockQuery = {}): PageData<UnitRow> {
  const keyword = String(query.keyword ?? '').trim().toLowerCase()
  const rows = UNITS.filter((row) => {
    if (keyword && !hit(row.code, keyword) && !hit(row.name, keyword)) return false
    if (query.dimension && row.dimension !== query.dimension) return false
    if (query.status && row.status !== query.status) return false
    return true
  })
  return paginate(rows, query)
}

export function mockUnitOptions(keyword?: string): OptionRow[] {
  const needle = String(keyword ?? '').trim().toLowerCase()
  return UNITS.filter((row) => !needle || hit(row.code, needle) || hit(row.name, needle))
    .map((row) => ({ id: row.id, label: row.name, code: row.code }))
}

export function mockUnitUsage(unitId: number): UnitUsage {
  const unit = UNITS.find((row) => row.id === unitId)
  const productCount = Object.values(PRODUCT_UNITS)
    .filter((rows) => rows.some((row) => row.unitId === unitId)).length
  const auxProductCount = Object.values(PRODUCT_UNITS)
    .filter((rows) => rows.some((row) => row.unitId === unitId && !row.isBase)).length
  return {
    unitId,
    unitName: unit?.name ?? '',
    productCount,
    auxProductCount,
    used: productCount > 0,
  }
}

export function mockProducts(query: MockQuery = {}): PageData<ProductRow> {
  const keyword = String(query.keyword ?? '').trim().toLowerCase()
  const rows = PRODUCTS.filter((row) => {
    if (keyword && !hit(row.code, keyword) && !hit(row.name, keyword) && !hit(row.spec, keyword)) {
      return false
    }
    if (query.category && row.category !== query.category) return false
    if (query.status && row.status !== query.status) return false
    return true
  })
  return paginate(rows, query)
}

export function mockProductUnits(productId: number): ProductUnitRow[] {
  return (PRODUCT_UNITS[productId] ?? []).map((row) => ({ ...row, productId }))
}

/** 离线保存：只写内存，刷新后回到初始演示数据。 */
export function saveMockProductUnits(productId: number, rows: ProductUnitRow[]): ProductUnitRow[] {
  const next = rows.map((row, index) => ({ ...row, productId, seq: index + 1 }))
  PRODUCT_UNITS[productId] = next
  return next
}

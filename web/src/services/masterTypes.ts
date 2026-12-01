/**
 * 基础资料域（BAS）数据类型。
 *
 * 只挑前端页面真正用到的字段：后端 `serialize_row` 会额外返回
 * `tenantId / createdAt / version / isDeleted` 等审计列，这里按需声明。
 */

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

/** 计量类别（F-PLT-002）。跨类别换算一律拒绝。 */
export type UnitDimension = 'COUNT' | 'WEIGHT' | 'LENGTH' | 'AREA' | 'VOLUME' | 'TIME'

/** FIXED 固定换算 / FLOAT 浮动换算。 */
export type UnitConvertType = 'FIXED' | 'FLOAT'

export interface UnitRow {
  id: number
  code: string
  name: string
  dimension: string
  /** 相对基准单位的换算率，1 <单位> = rate <基准单位> */
  rate: number
  decimalPlaces: number
  convertType: string
  /** 是否允许出现在单据 / 报工的「录入单位」下拉里（1/0） */
  allowEntry: number
  baseUnitId?: number | null
  isBase?: boolean
  status: string
  version?: number
  remark?: string | null
  updatedAt?: string
}

/** 新增 / 修改单位的提交体（camelCase，后端 `_fields` 会转 snake_case）。 */
export interface UnitPayload {
  code: string
  name: string
  dimension: string
  rate: number
  decimalPlaces: number
  convertType: string
  allowEntry: number
  status: string
  remark?: string | null
  /** 传入则走乐观锁（40902 版本冲突） */
  version?: number
}

/** 单位被引用情况，删除前的守卫（GET /units/{id}/usage）。 */
export interface UnitUsage {
  unitId: number
  unitName: string
  productCount: number
  auxProductCount: number
  used: boolean
}

export interface ProductRow {
  id: number
  code: string
  name: string
  spec?: string | null
  category?: string | null
  unitId: number | null
  unitName?: string | null
  /** 默认工艺路线（建工单时后端据此拆工序；为空表示该产品还不能生产）。 */
  defaultRouteId?: number | null
  /** 默认入库仓库。 */
  defaultWarehouseId?: number | null
  /** SINGLE 单单位 / MULTI 多单位（配置换算表后自动置 MULTI） */
  unitMode?: string
  /** 保质期（天），入库时据此推算批次到期日；0/空 表示不做效期管理 */
  shelfLifeDays?: number | null
  /** 临期预警天数，缺省按 30 天 */
  expiryWarningDays?: number | null
  status: string
  version?: number
  /** 自定义字段值（键为后端 `field_key`）。 */
  customFields?: Record<string, unknown>
}

/** 产品档案提交体（新建 / 修改）。 */
export interface ProductPayload {
  code?: string
  name: string
  spec?: string | null
  category?: string | null
  unitId?: number | null
  status?: string
  /** 保质期（天） */
  shelfLifeDays?: number | null
  /** 临期预警天数 */
  expiryWarningDays?: number | null
  /** 传入则走乐观锁（40902 版本冲突） */
  version?: number
  /** 自定义字段：不带 = 不动，`{}` = 清空全部。 */
  customFields?: Record<string, unknown>
}

export interface ProductUnitRow {
  id?: number
  productId?: number
  unitId: number
  unitName?: string | null
  unitCode?: string | null
  /** 1 <unit> = rate <产品主单位> */
  rate: number
  isBase: boolean
  isDefaultInput: boolean
  seq: number
  status: string
}

/** PUT /products/{id}/units 的提交体，整表替换语义。 */
export interface ProductUnitPayload {
  unitId: number
  rate: number
  isBase: boolean
  isDefaultInput: boolean
  seq: number
  status: string
}

export interface OptionRow {
  id: number
  label: string
  code?: string
}

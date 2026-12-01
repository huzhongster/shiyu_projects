/**
 * 基础资料（BAS-03 ~ BAS-12）的数据契约与枚举字典。
 *
 * 这里刻意与 `masterTypes.ts` 分开：那边的 BAS-01/02 走「查询可降级到演示数据」
 * 的老路，而本文件服务的页面**只认真实接口**——后端一旦不可达就应该显式报错，
 * 而不是展示一批编造的「编号/名称/分类/负责人」。
 *
 * 字段名与后端 `serialize_row` 输出的 camelCase 一一对应；后端把 Decimal 以
 * 字符串返回，页面层用 `masterDataApi` 里的 `numeric()` 统一转 number。
 */

import type { PageData } from './masterTypes'
import type { SelectOption } from '@/types/ui'

export type { PageData }

/** 所有主数据行共有的列（后端 `AuditModel` / `SimpleModel` 的公共部分）。 */
export interface MasterRowBase {
  id: number
  status: string
  /** 乐观锁版本号，回传即启用（40902 版本冲突） */
  version?: number
  remark?: string | null
  createdAt?: string
  updatedAt?: string
}

/** 下拉选项（后端 `/options` 统一返回 `{id,label,code}`）。 */
export interface MasterOption {
  id: number
  label: string
  code?: string | null
}

/* ------------------------------------------------------------------ 字典 */

/** 启停用（与 `masterApi.STATUS_LABELS` 保持一致）。 */
export const STATUS_LABELS: Record<string, string> = {
  ACTIVE: '启用',
  INACTIVE: '停用',
}

/** 工序计价方式。 */
export const PROCESS_PRICING_LABELS: Record<string, string> = {
  PIECE: '计件',
  TIME: '计时',
  MIXED: '混合',
  BATCH: '整批',
}

/** 工序类别（决定报工界面上的分组与默认单价）。 */
export const PROCESS_CATEGORY_LABELS: Record<string, string> = {
  CUT: '下料',
  WELD: '焊接',
  POLISH: '打磨',
  ASSEMBLY: '装配',
  PACK: '包装',
  QC: '质检',
  OTHER: '其他',
}

/** 工序之间的流转关系（非 NORMAL 需要开通「并行/汇合」或「返工」功能）。 */
export const PROCESS_REL_TYPE_LABELS: Record<string, string> = {
  NORMAL: '串行',
  PARALLEL: '并行',
  BRANCH: '分支',
  MERGE: '汇合',
  REWORK: '返工',
}

/** 仓库类型。 */
export const WAREHOUSE_TYPE_LABELS: Record<string, string> = {
  RAW: '原料仓',
  WIP: '在制仓',
  FINISHED: '成品仓',
  DEFECT: '不良品仓',
  OTHER: '其他',
}

/** 员工计薪方式：计件走方案、计时走时薪、混合两者都要。 */
export const EMPLOYEE_PAY_TYPE_LABELS: Record<string, string> = {
  PIECE: '计件',
  TIME: '计时',
  MIXED: '混合',
}

/** 价目表类型：决定往来单位是客户还是供应商。 */
export const PRICE_LIST_TYPE_LABELS: Record<string, string> = {
  SALES: '销售（客户）',
  PURCHASE: '采购（供应商）',
}

/** 不良品项的责任归属。 */
export const RESPONSIBILITY_LABELS: Record<string, string> = {
  WORKER: '操作工',
  MACHINE: '设备',
  MATERIAL: '物料',
  METHOD: '工艺',
  SUPPLIER: '供应商',
  OTHER: '其他',
}

/** 不良品项的分类。 */
export const DEFECT_CATEGORY_LABELS: Record<string, string> = {
  PROCESS: '制程不良',
  INCOMING: '来料不良',
  FINAL: '成品不良',
  OTHER: '其他',
}

/** 报工授权对象类型。 */
export const AUTH_TARGET_LABELS: Record<string, string> = {
  ROLE: '角色',
  USER: '用户',
  EMPLOYEE: '员工',
  TEAM: '班组',
}

/** 把 `{CODE: '中文'}` 字典摊平成下拉选项。 */
export function toOptions(dict: Record<string, string>): SelectOption[] {
  return Object.entries(dict).map(([value, label]) => ({ value, label }))
}

/** 字典翻译；未收录返回原值，空值返回「—」。 */
export function dictLabel(dict: Record<string, string>, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  return dict[String(value)] ?? String(value)
}

export const STATUS_OPTIONS = toOptions(STATUS_LABELS)
export const PROCESS_PRICING_OPTIONS = toOptions(PROCESS_PRICING_LABELS)
export const PROCESS_CATEGORY_OPTIONS = toOptions(PROCESS_CATEGORY_LABELS)
export const WAREHOUSE_TYPE_OPTIONS = toOptions(WAREHOUSE_TYPE_LABELS)
export const EMPLOYEE_PAY_TYPE_OPTIONS = toOptions(EMPLOYEE_PAY_TYPE_LABELS)
export const PRICE_LIST_TYPE_OPTIONS = toOptions(PRICE_LIST_TYPE_LABELS)
export const RESPONSIBILITY_OPTIONS = toOptions(RESPONSIBILITY_LABELS)
export const DEFECT_CATEGORY_OPTIONS = toOptions(DEFECT_CATEGORY_LABELS)

/* -------------------------------------------------------------- 物料清单 */

/** BOM 子件行。`actualQty` 是后端算好的「用量 ×（1+损耗率）」。 */
export interface BomLineRow {
  id?: number
  bomId?: number
  seq: number
  materialId: number
  qty: number
  unitId?: number | null
  /** 损耗率，0.02 = 2% */
  lossRate: number
  warehouseId?: number | null
  remark?: string | null
  /* 后端补出的展示字段 */
  materialCode?: string | null
  materialName?: string | null
  materialSpec?: string | null
  unitName?: string | null
  unitCode?: string | null
  warehouseName?: string | null
  /** qty × (1 + lossRate) */
  actualQty?: number
}

export interface BomRow extends MasterRowBase {
  code: string
  productId: number
  versionNo?: string | null
  baseQty: number
  unitId?: number | null
  productUnitId?: number | null
  isDefault: number | boolean
  /* 富化字段 */
  productCode?: string | null
  productName?: string | null
  productSpec?: string | null
  unitName?: string | null
  unitCode?: string | null
  lineCount?: number
  lines?: BomLineRow[]
}

export interface BomPayload {
  code?: string
  productId: number
  versionNo?: string | null
  baseQty?: number
  unitId?: number | null
  isDefault?: boolean
  status?: string
  remark?: string | null
  lines: Array<{
    materialId: number
    qty: number
    lossRate?: number
    unitId?: number | null
    warehouseId?: number | null
    remark?: string | null
  }>
}

/* ---------------------------------------------------------------- 工序 */

/** 工序报工授权（只读展示：写入入口在角色配置）。 */
export interface ProcessReportAuthRow {
  id: number
  processId: number
  targetType: string
  targetId: number
  canReport: number
  canApprove: number
}

export interface ProcessRow extends MasterRowBase {
  code: string
  name: string
  category?: string | null
  pricingType?: string
  standardMinutes?: number
  defaultUnitId?: number | null
  requireApprove?: number
  requireSop?: number
  allowOverReport?: number
  /* 富化字段 */
  defaultUnitCode?: string | null
  defaultUnitName?: string | null
  /** 引用总数（工艺路线 + 生产任务 + 报工） */
  refCount?: number
  routeCount?: number
  taskCount?: number
  reportAuths?: ProcessReportAuthRow[]
}

export interface ProcessPayload {
  code?: string
  name: string
  category?: string | null
  pricingType?: string
  standardMinutes?: number
  defaultUnitId?: number | null
  requireApprove?: boolean
  requireSop?: boolean
  allowOverReport?: boolean
  status?: string
  remark?: string | null
}

/* ------------------------------------------------------------ 工艺路线 */

export interface RouteStepRow {
  id?: number
  routeId?: number
  seq: number
  processId: number
  planFactor: number
  standardMinutes: number
  isKey: boolean | number
  isLast: boolean | number
  stepKey?: string | null
  relType: string
  preKeys?: string[] | null
  branchExpr?: string | null
  reworkTo?: string | null
  allowOverReport?: boolean | number
  remark?: string | null
  /* 富化字段 */
  processCode?: string | null
  processName?: string | null
  processCategory?: string | null
}

export interface RouteEdgeRow {
  id: number
  routeId: number
  fromStepId: number
  toStepId: number
  edgeType?: string
  branchExpr?: string | null
  seq?: number
}

/** 后端 `route_graph.build_graph` 的摘要，用于判断是否线性、画出顺序。 */
export interface RouteGraph {
  linear: boolean
  nodes: number
  edges?: number
  reworkEdges?: number
  lastKeys: string[]
  mainLastKey: string | null
  order?: string[]
  error?: string
}

export interface RouteRow extends MasterRowBase {
  code: string
  name: string
  productId?: number | null
  versionNo?: string | null
  isDefault: number | boolean
  mainLastStepId?: number | null
  /* 富化字段 */
  productCode?: string | null
  productName?: string | null
  productSpec?: string | null
  stepCount?: number
  /** true = 全程串行（没有并行/分支/多前驱） */
  isLinear?: boolean
  steps?: RouteStepRow[]
  edges?: RouteEdgeRow[]
  graph?: RouteGraph
}

export interface RoutePayload {
  code?: string
  name: string
  productId?: number | null
  isDefault?: boolean
  status?: string
  remark?: string | null
  mainLastKey?: string | null
  steps: Array<{
    processId: number
    planFactor?: number
    standardMinutes?: number
    isKey?: boolean
    stepKey?: string | null
    relType?: string
    preKeys?: string[]
    branchExpr?: string | null
    /** 返工目标工序标识；`relType='REWORK'` 时后端强制要求 */
    reworkTo?: string | null
    allowOverReport?: boolean
  }>
}

/* --------------------------------------------------------- 不良品项 */

export interface DefectItemRow extends MasterRowBase {
  code: string
  name: string
  category?: string | null
  responsibility?: string | null
  deduct?: number
  /** 被质检记录 + 报工不良引用的次数 */
  refCount?: number
}

export interface DefectItemPayload {
  code?: string
  name: string
  category?: string | null
  responsibility?: string | null
  deduct?: number
  status?: string
  remark?: string | null
}

/* ------------------------------------------------------- 仓库与库位 */

export interface LocationRow extends MasterRowBase {
  code: string
  name: string
  warehouseId: number
  /* 富化字段 */
  warehouseCode?: string | null
  warehouseName?: string | null
}

export interface LocationPayload {
  code?: string
  name: string
  warehouseId: number
  status?: string
  remark?: string | null
}

export interface WarehouseRow extends MasterRowBase {
  code: string
  name: string
  type?: string
  address?: string | null
  deptId?: number | null
  managerEmployeeId?: number | null
  isDefault: number | boolean
  /* 富化字段 */
  locationCount?: number
  /** 该仓当前库存总量（所有产品求和） */
  stockQty?: number
  locations?: LocationRow[]
}

export interface WarehousePayload {
  code?: string
  name: string
  type?: string
  address?: string | null
  deptId?: number | null
  managerEmployeeId?: number | null
  isDefault?: boolean
  status?: string
  remark?: string | null
}

/* ------------------------------------------------------------ 员工档案 */

export interface EmployeeRow extends MasterRowBase {
  employeeNo: string
  name: string
  phone?: string | null
  userId?: number | null
  deptId?: number | null
  teamId?: number | null
  position?: string | null
  /** PIECE / TIME / MIXED */
  payType?: string
  paySchemeId?: number | null
  hourlyRate?: number
  entryDate?: string | null
  /* 富化字段 */
  deptName?: string | null
  teamName?: string | null
  paySchemeCode?: string | null
  paySchemeName?: string | null
}

export interface EmployeePayload {
  employeeNo?: string
  name: string
  phone?: string | null
  deptId?: number | null
  teamId?: number | null
  position?: string | null
  payType?: string
  paySchemeId?: number | null
  hourlyRate?: number
  entryDate?: string | null
  status?: string
  remark?: string | null
}

/* -------------------------------------------------------------- 往来单位 */

export interface CustomerRow extends MasterRowBase {
  code: string
  name: string
  contact?: string | null
  phone?: string | null
  address?: string | null
  creditLimit?: number
  /** 已下达/已完工的销售订单数，删除前提示用 */
  orderCount?: number
}

export interface CustomerPayload {
  code?: string
  name: string
  contact?: string | null
  phone?: string | null
  address?: string | null
  creditLimit?: number
  status?: string
  remark?: string | null
}

export interface SupplierRow extends MasterRowBase {
  code: string
  name: string
  contact?: string | null
  phone?: string | null
  address?: string | null
  orderCount?: number
}

export interface SupplierPayload {
  code?: string
  name: string
  contact?: string | null
  phone?: string | null
  address?: string | null
  status?: string
  remark?: string | null
}

/* -------------------------------------------------------------- 价目表 */

export interface PriceListLineRow {
  id?: number
  priceListId?: number
  productId: number
  /** 起订量：达到该数量才适用本条价格 */
  minQty: number
  price: number
  /** 折扣率，0.1 = 让价 10% */
  discount: number
  /* 富化字段 */
  productCode?: string | null
  productName?: string | null
  productSpec?: string | null
  unitName?: string | null
  unitCode?: string | null
  /** price × (1 - discount) */
  discountPrice?: number
}

export interface PriceListRow extends MasterRowBase {
  code: string
  name: string
  type: string
  partnerId?: number | null
  currency?: string
  effectiveFrom?: string | null
  effectiveTo?: string | null
  /* 富化字段 */
  partnerCode?: string | null
  partnerName?: string | null
  lineCount?: number
  lines?: PriceListLineRow[]
}

export interface PriceListPayload {
  code?: string
  name: string
  type?: string
  partnerId?: number | null
  currency?: string
  effectiveFrom?: string | null
  effectiveTo?: string | null
  status?: string
  remark?: string | null
  lines: Array<{
    productId: number
    minQty?: number
    price: number
    discount?: number
  }>
}

/* --------------------------------------------------------- 计价方案明细 */

export interface PayTierRow {
  id?: number
  schemeId?: number
  seq: number
  minQty: number
  maxQty?: number | null
  price: number
}

export interface PaySplitRow {
  id?: number
  schemeId?: number
  employeeId: number
  ratio: number
}

/** 计价方案（BAS-09 绩效工资配置）。 */
export interface PaySchemeRow extends MasterRowBase {
  code: string
  name: string
  /** PIECE 计件 / TIME 计时 / POINT 积分 / MIXED 混合 / CUSTOM 自定义 */
  template: string
  /** 计量维度：QTY/WEIGHT/LENGTH/AREA/TIME/CYCLE/POINT/BATCH */
  metric: string
  metricUnitId?: number | null
  defectRate?: number
  /** 阶梯累计口径：NONE/DAY/MONTH/ORDER/BATCH */
  tierScope?: string
  /** FLAT 命中段单价 × 总量 / PROGRESSIVE 分段累加 */
  tierMode?: string
  expression?: string | null
  unitPrice?: number
  minAmount?: number | null
  maxAmount?: number | null
  defectPricing?: string
  reworkPricing?: string
  allocationMethod?: string
  roundMode?: string
  productId?: number | null
  processId?: number | null
  employeeId?: number | null
  priority?: number
  /* 富化字段 */
  metricUnitName?: string | null
  productName?: string | null
  processName?: string | null
  tierCount?: number
  splitCount?: number
  employeeCount?: number
  tiers?: PayTierRow[]
  splits?: PaySplitRow[]
}

export interface PaySchemePayload {
  code?: string
  name: string
  template?: string
  metric?: string
  metricUnitId?: number | null
  defectRate?: number
  tierScope?: string
  tierMode?: string
  expression?: string | null
  unitPrice?: number
  minAmount?: number | null
  maxAmount?: number | null
  defectPricing?: string
  reworkPricing?: string
  allocationMethod?: string
  roundMode?: string
  productId?: number | null
  processId?: number | null
  employeeId?: number | null
  priority?: number
  status?: string
  remark?: string | null
  tiers?: Array<{ seq?: number; minQty: number; maxQty?: number | null; price: number }>
  splits?: Array<{ employeeId: number; ratio: number }>
}

/* ------------------------------------------------------------------ 查询 */

/** 所有列表接口共用的分页 + 关键字查询参数。 */
export interface MasterQuery {
  page?: number
  pageSize?: number
  keyword?: string
  status?: string
  /** 各资源特有的过滤（如 `productId`、`warehouseId`、`type`） */
  [key: string]: string | number | boolean | undefined
}

/** 数值字段清单：`crudResource` 用它在行数据上把 Decimal 字符串转 number。 */
export const NUM_FIELDS = {
  boms: ['baseQty', 'unitId', 'productId', 'productUnitId', 'isDefault', 'lineCount', 'version'],
  'bom-lines': ['seq', 'materialId', 'qty', 'unitId', 'lossRate', 'warehouseId', 'actualQty'],
  processes: [
    'standardMinutes', 'defaultUnitId', 'requireApprove', 'requireSop',
    'allowOverReport', 'refCount', 'routeCount', 'taskCount', 'version',
  ],
  routes: ['productId', 'isDefault', 'mainLastStepId', 'stepCount', 'version'],
  'route-steps': [
    'seq', 'processId', 'planFactor', 'standardMinutes', 'isKey', 'isLast',
    'allowOverReport',
  ],
  'defect-items': ['deduct', 'refCount', 'version'],
  warehouses: [
    'deptId', 'managerEmployeeId', 'isDefault', 'locationCount', 'stockQty', 'version',
  ],
  locations: ['warehouseId', 'version'],
  employees: ['userId', 'deptId', 'teamId', 'paySchemeId', 'hourlyRate', 'version'],
  customers: ['creditLimit', 'orderCount', 'version'],
  suppliers: ['orderCount', 'version'],
  'pay-schemes': [
    'metricUnitId', 'defectRate', 'unitPrice', 'minAmount', 'maxAmount',
    'productId', 'processId', 'employeeId', 'priority', 'tierCount', 'splitCount',
    'employeeCount', 'version',
  ],
  'price-lists': ['partnerId', 'lineCount', 'version'],
  'price-list-lines': ['productId', 'minQty', 'price', 'discount', 'discountPrice'],
}

/**
 * 标签与条码（WM-036~038）。
 *
 * 设计要点：**几何在服务端算，前端只按毫米坐标涂色**。
 * 条码宽度序列 `bars` 与二维码模块矩阵 `cells` 都由后端给出，前端不引入
 * 任何条码/二维码依赖，因此屏幕预览、A4 套打、标签机三种出口的走位一致，
 * 不会出现「预览好看、打出来错位」的经典问题。
 *
 * 单位说明：所有 `x / y / w / h / size` 在字段类条目中是**毫米**（`text` 的
 * `size` 是字号 pt），`page`/`card` 也是毫米。
 */

import { http } from './http'

/* ------------------------------------------------------------------ 类型 */

export type LabelScene = 'WORK_ORDER' | 'PRODUCT' | 'BATCH'

export type LabelAlign = 'left' | 'center' | 'right'

export interface LabelPageBox {
  /** 纸张宽（mm） */
  w: number
  /** 纸张高（mm） */
  h: number
  /** 页边距（mm） */
  margin: number
}

export interface LabelCardBox {
  w: number
  h: number
}

export interface LabelGrid {
  cols: number
  rows: number
  gapX: number
  gapY: number
}

export interface LabelTemplate {
  code: string
  name: string
  scene: LabelScene
  desc: string
  page: LabelPageBox
  card: LabelCardBox
  grid: LabelGrid
}

interface LabelItemBase {
  key: string
  label?: string
  x: number
  y: number
  w: number
  h: number
}

export interface LabelTextItem extends LabelItemBase {
  type: 'text'
  /** 字号（pt） */
  size?: number
  align?: LabelAlign
  bold?: boolean
  value?: string | number | null
}

export interface LabelBarcodeItem extends LabelItemBase {
  type: 'barcode'
  symbology?: string
  showText?: boolean
  /** 实际编码内容，空串表示该工单没有可编码的业务号 */
  text: string
  /** 条码总模块数（= 所有 bar 宽度之和） */
  modules: number
  /** 从左到右**交替**的黑白宽度序列，第一个元素是黑条 */
  bars: number[]
  /** 静区宽度（模块数），两侧各留一份 */
  quietZone?: number
}

export interface LabelQrItem extends LabelItemBase {
  type: 'qr'
  text: string
  /** 矩阵边长（模块数），0 表示无内容 */
  size: number
  /** 0/1 模块矩阵，行优先 */
  cells: number[][]
}

export interface LabelTableColumn {
  key: string
  label: string
  w: number
  align?: LabelAlign
}

export interface LabelTableItem extends LabelItemBase {
  type: 'table'
  columns: LabelTableColumn[]
  rows: Record<string, string | number | null>[]
}

export type LabelItem = LabelTextItem | LabelBarcodeItem | LabelQrItem | LabelTableItem

/** 单张卡片的完整描述：模板元数据 + 已填好坐标的字段 */
export interface LabelCard {
  templateCode: string
  card: LabelCardBox
  page: LabelPageBox
  grid: LabelGrid
  items: LabelItem[]
}

export interface LabelPrintResult {
  template: {
    code: string
    name: string
    page: LabelPageBox
    card: LabelCardBox
    grid: LabelGrid
  }
  labels: LabelCard[]
}

export interface BarcodeGeometry {
  symbology: string
  text: string
  codeSet?: string
  codes?: number[]
  checksum?: number
  modules: number
  bars: number[]
  quietZone?: number
}

export interface QrGeometry {
  symbology: string
  text: string
  size: number
  cells: number[][]
}

export type BarcodeSymbology = 'CODE128' | 'QR' | 'C128' | '128' | 'QRCODE' | 'QRC'

export interface ProductLabelQuery {
  template?: string
  batchNo?: string
  qty?: number | string
}

export interface WorkOrderLabelQuery {
  ids: number[]
  template?: string
}

const idsOf = (ids: number[]): string => ids.filter((id) => Number(id) > 0).join(',')

/* ------------------------------------------------------------------ 接口 */

export const labelApi = {
  /** 模板目录（`scene` 可选：WORK_ORDER / PRODUCT / BATCH） */
  templates: (scene?: LabelScene) =>
    http
      .get<{ list: LabelTemplate[] }>('/labels/templates', {
        query: scene ? { scene } : undefined,
      })
      .then((data) => data?.list ?? []),

  /** 条码 / 二维码几何（不落库，纯计算） */
  barcode: (text: string, symbology: BarcodeSymbology = 'CODE128', errorCorrection = 'M') =>
    http.get<BarcodeGeometry | QrGeometry>('/labels/barcode', {
      query: { text, symbology, errorCorrection },
    }),

  /** 单个工单的流转卡 / 标签 */
  workOrder: (woId: number, template?: string) =>
    http.get<LabelPrintResult>(`/labels/work-orders/${woId}`, {
      query: { template },
    }),

  /** 批量工单套打（一次最多 50 张，服务端校验） */
  workOrders: ({ ids, template }: WorkOrderLabelQuery) =>
    http.get<LabelPrintResult>('/labels/work-orders', {
      query: { ids: idsOf(ids), template },
    }),

  /** 产品 / 批次标签 */
  product: (productId: number, query: ProductLabelQuery = {}) =>
    http.get<LabelPrintResult>(`/labels/products/${productId}`, {
      query: { template: query.template, batchNo: query.batchNo, qty: query.qty },
    }),
}

export default labelApi

/**
 * INV-13 标签打印（WM-037）+ 指令渲染。
 *
 * 分两层：
 * - **预览**：复用 `labelApi` 的模板 / 工单 / 产品标签接口，拿到卡片结构交给
 *   `LabelSheet` 渲染成纸张样式；
 * - **下发**：`POST /labels/print` 把同一套入参交给后端渲染成 TSPL / CPCL / ZPL
 *   指令文本，落一条 `label_print_job` 记录并返回 `content`，前端负责通过蓝牙、
 *   串口或浏览器打印把文本送到标签机（Web 端拿不到蓝牙句柄时只做展示与复制）。
 *
 * 重打（`reprint`）会复制原记录生成新流水号，并把原记录标记成 `REPRINTED`，
 * 保证「同一张标签打了两次」可追溯。
 */
import { http } from './http'
import { labelApi } from './labelApi'
import type {
  LabelPrintResult,
  LabelScene,
  LabelTemplate,
  ProductLabelQuery,
  WorkOrderLabelQuery,
} from './labelApi'

export interface PageQuery {
  page?: number
  pageSize?: number
  keyword?: string
  [key: string]: unknown
}

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

function clean(query: PageQuery): Record<string, string | number> {
  const out: Record<string, string | number> = {}
  Object.entries(query).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return
    out[key] = value as string | number
  })
  return out
}

/** 标签机指令协议。 */
export type LabelProtocol = 'TSPL' | 'CPCL' | 'ZPL'

export const LABEL_PROTOCOLS: Array<{ value: LabelProtocol; label: string }> = [
  { value: 'TSPL', label: 'TSPL（TSC / 得力）' },
  { value: 'CPCL', label: 'CPCL（斑马移动机）' },
  { value: 'ZPL', label: 'ZPL（Zebra 桌面机）' },
]

/** 打印场景（BATCH 仅用于模板目录筛选，下发只支持前两种）。 */
export type PrintScene = 'WORK_ORDER' | 'PRODUCT'

export interface PrintInput {
  scene: PrintScene
  /** WORK_ORDER 场景：工单 id 列表（一次最多 50 张） */
  woIds?: number[]
  /** PRODUCT 场景：产品 id */
  productId?: number
  batchNo?: string
  qty?: number
  templateCode?: string
  protocol?: LabelProtocol
  copies?: number
  dpi?: number
  printerName?: string
  bizType?: string
  bizId?: number
}

export interface PrintResult {
  jobId: number
  jobNo: string
  jobIds: number[]
  scene: string
  templateCode: string
  protocol: string
  dpi: number
  copies: number
  labelCount: number
  /** 打印指令文本（TSPL / CPCL / ZPL） */
  content: string
  /** UTF-8 字节数，蓝牙分包下发时用得上 */
  bytes: number
}

export interface PrintJobRow {
  id: number
  jobNo?: string | null
  templateCode?: string | null
  scene?: string | null
  protocol?: string | null
  copies?: number | null
  printerName?: string | null
  status?: string | null
  bizType?: string | null
  bizId?: number | null
  operatorName?: string | null
  reprintOfId?: number | null
  content?: string | null
  error?: string | null
  createdAt?: string | null
}

export const labelPrintApi = {
  /** 下发打印：渲染指令 + 落打印记录 */
  print: (body: PrintInput) => http.post<PrintResult>('/labels/print', body),

  /** 打印历史（按流水号 / 场景 / 状态筛选） */
  jobs: (query: PageQuery = {}) =>
    http.get<PageData<PrintJobRow>>('/labels/print-jobs', {
      query: clean(query),
    }),

  /** 重打：`copies` 可选，默认沿用原份数 */
  reprint: (jobId: number, body: { copies?: number } = {}) =>
    http.post<PrintResult>(`/labels/print-jobs/${jobId}/reprint`, body),

  /* -------------------------------------------------- 预览（复用 labelApi） */
  templates: (scene?: LabelScene): Promise<LabelTemplate[]> =>
    labelApi.templates(scene),
  workOrder: (woId: number, template?: string): Promise<LabelPrintResult> =>
    labelApi.workOrder(woId, template),
  workOrders: (query: WorkOrderLabelQuery): Promise<LabelPrintResult> =>
    labelApi.workOrders(query),
  product: (
    productId: number,
    query: ProductLabelQuery = {},
  ): Promise<LabelPrintResult> => labelApi.product(productId, query),
}

export default labelPrintApi

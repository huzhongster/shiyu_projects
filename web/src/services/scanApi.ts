/**
 * KIO-03 PDA 扫码解析。
 *
 * 后端把任意扫描内容（带校验位的二维码 `WO:<租户>:<单号>` / `EMP:<租户>:<工号>`，
 * 或明文单号 / 编码）解析成业务对象，并给出当前可执行的动作：
 * - `WORK_ORDER`：未结案（PLANNED/DISPATCHED/RUNNING/PAUSED）才有「报工 / 打印标签」；
 * - `EMPLOYEE`：报工 / 查看；
 * - `BATCH`：追溯 / 查看库存；
 * - `PRODUCT`：查看 / 打印标签。
 *
 * 未命中返回 40401，空内容返回 40002，前端按 `message` 直接提示即可。
 */
import { http } from './http'

export type ScanKind = 'WORK_ORDER' | 'EMPLOYEE' | 'BATCH' | 'PRODUCT'

export interface ScanResult {
  type: ScanKind
  id: number
  code: string
  /** 业务对象中文名（生产工单 / 员工 / 批次 / 产品） */
  label: string
  name?: string | null
  spec?: string | null
  unitName?: string | null
  productId?: number | null
  productName?: string | null
  woStatus?: string | null
  planQty?: number | null
  qty?: number | null
  /** 当前可执行动作，按钮直接照此渲染 */
  actions: string[]
  extra?: Record<string, unknown> | null
}

export const scanApi = {
  resolve: (content: string) =>
    http.post<ScanResult>('/scan/resolve', { content: content.trim() }),
}

export default scanApi

export type WorkOrderStatus = '草稿' | '执行中' | '已结束' | '已取消'

export interface ProcessNode {
  id: string
  name: string
  percent: number
  completed: number
  planned: number
}

export interface WorkOrderRow extends Record<string, unknown> {
  id: string
  code: string
  productCode: string
  productName: string
  specification: string
  processes: ProcessNode[]
  unit: string
  status: WorkOrderStatus
  plannedStart: string
  plannedEnd: string
  delayed: boolean
  urgent: boolean
  reportCount: number
}

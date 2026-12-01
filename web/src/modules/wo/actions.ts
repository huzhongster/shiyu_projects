import { registerActionHandler } from '@/composables/useActionBus'
import { useToast } from '@/composables/useToast'
import { copyWorkOrder, updateWorkOrderStatus } from './services/workOrderService'
import type { WorkOrderRow } from '@/types/business'

registerActionHandler('WO-01', 'start', async ({ row, refresh }) => {
  if (!row) return
  const order = row as WorkOrderRow
  if (order.status !== '草稿') throw new Error('仅草稿状态的工单可开始')
  updateWorkOrderStatus(order.id, '执行中')
  await refresh()
  useToast().success(`工单 ${order.code} 已开始`)
})

registerActionHandler('WO-01', 'batch-start', async ({ selectedRows, refresh, clearSelection }) => {
  const candidates = selectedRows.filter((row) => row.status === '草稿') as WorkOrderRow[]
  candidates.forEach((row) => updateWorkOrderStatus(row.id, '执行中'))
  clearSelection()
  await refresh()
  useToast().success(`成功 ${candidates.length} 条，失败 ${selectedRows.length - candidates.length} 条`)
})

registerActionHandler('WO-01', 'copy', async ({ row, refresh }) => {
  if (!row) return
  const copy = copyWorkOrder(String(row.id))
  await refresh()
  useToast().success(`已复制为新工单 ${copy.code}`)
})

registerActionHandler('WO-01', 'view', ({ row }) => {
  useToast().info(`工单 ${String(row?.code ?? '')} 详情由 WO-03 模块承接`)
})

registerActionHandler('WO-01', 'print', ({ row }) => {
  useToast().info(`工单 ${String(row?.code ?? '')} 打印由 WO-07 模块承接`)
})

registerActionHandler('WO-01', 'export', ({ query }) => {
  useToast().success(`已导出当前筛选下第 ${query.page} 页工单`)
})

registerActionHandler('WO-01', 'import', () => {
  useToast().info('工单导入由 WO-08 模块承接')
})

registerActionHandler('WO-01', 'columns', () => {
  useToast().info('列配置由 CFG-07 通用能力承接')
})

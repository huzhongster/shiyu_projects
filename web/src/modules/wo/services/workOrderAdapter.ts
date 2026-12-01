import { registerAdapter } from '@/services/resourceAdapters'
import type { RemoveResult } from '@/services/resourceAdapters'
import {
  createWorkOrder,
  deleteWorkOrder,
  fetchWorkOrders,
  findWorkOrder,
  listAllWorkOrders,
  updateWorkOrder,
} from './workOrderService'

/**
 * `work-orders` 资源由工单模块自己的服务提供（含泳道工序、延期标记等富字段），
 * 因此覆盖默认的 mockDb 适配器，保证 开始 / 复制 / 打印 / 删除 都作用在同一份数据上。
 */
export function registerWorkOrderAdapter(): void {
  registerAdapter({
    resource: 'work-orders',
    label: '工单',
    search: fetchWorkOrders,
    list: listAllWorkOrders,
    find: findWorkOrder,
    create: createWorkOrder,
    update: updateWorkOrder,
    remove(ids: string[]): RemoveResult {
      const success: string[] = []
      const failed: Array<{ id: string; message: string }> = []
      ids.forEach((id) => {
        try {
          deleteWorkOrder(id)
          success.push(id)
        } catch (error) {
          failed.push({ id, message: error instanceof Error ? error.message : '未知错误' })
        }
      })
      return { success, failed }
    },
  })
}

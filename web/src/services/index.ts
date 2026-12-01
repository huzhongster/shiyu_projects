import { fetchWorkOrders } from '@/modules/wo/services/workOrderService'
import { registerWorkOrderAdapter } from '@/modules/wo/services/workOrderAdapter'
import wo01Schema from '@/modules/wo/schemas/wo01'
import type { TableColumn } from '@/types/ui'
import { initDensity, registerColumns } from './columns'
import { fetchGenericRows } from './genericService'
import { pageTermKeys } from './pageTermKeys'
import { createPageService } from './pageService'
import { registerAllActions } from './actions'
import { registerService, setServiceFallback } from './registry'
// 注册演示环境自动登录（首次调用 /api/v1 前拿 token）
import './auth'

/**
 * 服务注册中心（应用启动时执行一次）。
 *
 * - `page:<PAGE_ID>` 由工厂按需构建，88 个页面无需逐条注册
 * - `wo.list` 保留原有富数据服务
 * - 通用动作在 `services/actions/` 中按裸 actionId 兜底注册
 */
registerService('wo.list', fetchWorkOrders)
registerService('generic', fetchGenericRows)

registerWorkOrderAdapter()

// WO-01 走模块自带的静态 schema（不经过 schemaFactory），
// 把它的列数组接入列配置状态机，这样「列配置」对它同样生效。
const wo01Columns = registerColumns('WO-01', wo01Schema.table.columns as TableColumn[], pageTermKeys('WO-01'))
wo01Schema.table.columns = wo01Columns as unknown as typeof wo01Schema.table.columns

setServiceFallback((key) => {
  if (!key.startsWith('page:')) return undefined
  return createPageService(key.slice('page:'.length))
})

registerAllActions()
initDensity()

export { resolveService, registerService } from './registry'

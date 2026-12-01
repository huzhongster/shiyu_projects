/**
 * 行内动作可用性规则（ui-spec A29 / A32 / A35 的「可用条件」）。
 *
 * 放在共享模块里，`AppTable` 直接引用即可，
 * 无需给 `SchemaPage.vue` 增加任何 prop 或逻辑。
 */

const LOCKED_STATUSES = ['已完成', '已结束', '已取消', '已关闭']

export function rowActionDisabled(actionId: string, row: Record<string, unknown>): boolean {
  const status = String(row.status ?? '')
  const locked = LOCKED_STATUSES.includes(status)
  switch (actionId) {
    case 'edit':
    case 'delete':
      return locked
    case 'start':
      return !['草稿', '待处理'].includes(status)
    case 'withdraw':
      return status !== '执行中'
    case 'finish':
      return status !== '执行中'
    case 'cancel-order':
      return !['草稿', '待处理', '执行中'].includes(status)
    default:
      return false
  }
}

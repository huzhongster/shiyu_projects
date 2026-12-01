import { registerAllActions } from './actions'

/**
 * @deprecated 通用动作已迁移到 `services/actions/`，并按裸 actionId 兜底注册
 * （修复了原 `registerActionHandler(id, id, …)` 生成 `create:create`、
 * 永远无法被 `useActionBus.execute` 命中的问题）。
 * 保留本导出仅为兼容既有引用。
 */
export function registerGenericActions(): void {
  registerAllActions()
}

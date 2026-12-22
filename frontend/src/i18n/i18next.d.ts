import 'i18next'
import type zhCN from './locales/zh-CN'

/**
 * 让 `t()` 具备编译期 key 校验：写错 key（或中文侧新增后忘了英文侧）会直接报类型错误。
 * 动态拼接的 key 请走 `translate(t, key)` / `enumLabel(scope, code)`。
 */
declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'translation'
    resources: {
      translation: typeof zhCN
    }
    returnNull: false
  }
}

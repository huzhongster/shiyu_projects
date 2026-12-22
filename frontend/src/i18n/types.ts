/**
 * 字典类型工具。
 *
 * 英文聚合对象声明为 `MessageSchema<typeof zhCN>`：中文有、英文缺（或多）任意一条
 * key 都会在 `npm run typecheck` 阶段报错。运行时 i18next 配了 `fallbackLng: 'zh'`，
 * 缺词只会静默回退成中文，靠类型约束才能兜住。
 */
export type MessageSchema<T> = {
  [K in keyof T]: T[K] extends string ? string : MessageSchema<T[K]>
}

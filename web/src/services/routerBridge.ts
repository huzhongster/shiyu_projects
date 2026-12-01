/**
 * 导航桥：services 层不能直接 `useRouter()`（不在组件上下文中），
 * 直接 import `@/router` 又会与 `services` 形成循环依赖，
 * 因此由 `main.ts` 在启动时注入一次。
 */
let pushFn: (path: string) => void = (path) => {
  window.location.assign(path)
}
let backFn: () => void = () => {
  window.history.back()
}

export function setNavigator(push: (path: string) => void, back: () => void): void {
  pushFn = push
  backFn = back
}

export function goTo(path: string): void {
  pushFn(path)
}

export function goBack(): void {
  backFn()
}

export function currentQuery(): Record<string, string> {
  const result: Record<string, string> = {}
  if (typeof window === 'undefined') return result
  new URLSearchParams(window.location.search).forEach((value, key) => {
    result[key] = value
  })
  return result
}

export function currentPath(): string {
  if (typeof window === 'undefined') return '/'
  return window.location.pathname
}

/** 整页重载并带上新的筛选条件（筛选方案「应用」需要重新初始化页面状态） */
export function reloadWithQuery(query: Record<string, string>): void {
  const params = new URLSearchParams()
  Object.entries(query).forEach(([key, value]) => {
    if (value !== '') params.set(key, value)
  })
  const search = params.toString()
  window.location.assign(`${window.location.pathname}${search ? `?${search}` : ''}`)
}

/**
 * 浮层内改写数据后的刷新手段。
 *
 * `SchemaPage.vue` 不外暴露 refresh，浮层也不在它的组件树里，
 * 因此这里先让提示条展示 ~450ms，再整页重载以拉取最新数据。
 */
export function reloadSoon(delay = 450): void {
  window.setTimeout(() => window.location.reload(), delay)
}

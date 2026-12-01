import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { navigation } from '@/app/navigation'
import { moduleRoutes } from '@/router/registry'

/**
 * 面包屑条目。
 *
 * - `path` 有值 → 渲染成可点击链接，点了就进那个页面；
 * - `current` → 当前页，只能当文字看（点自己没有意义）。
 */
export interface BreadcrumbEntry {
  label: string
  path?: string
  current: boolean
}

/** 面包屑数组拼成一个可比较的键，例如 `生产管理 / 工单 / 工单详情`。 */
function trailKey(labels: readonly string[]): string {
  return labels.join(' \u0000 ')
}

/**
 * 页面路径索引。数据源是各模块 `definitions.ts` 里的 `breadcrumbs`，
 * 所以「某一段面包屑指向哪个页面」这件事不用另建一张表。
 */
const pathByTrail = new Map<string, string>()
const pathByTitle = new Map<string, string>()

for (const route of moduleRoutes) {
  // 独立布局页（登录页 SH-01 等）不在壳里，不能当面包屑的落点，
  // 否则点「全局壳与通用」会直接跳出应用壳落到登录页。
  if (route.layout === 'none') continue
  const trail = route.breadcrumbs?.length ? route.breadcrumbs : [route.title]
  // 同名页面（如多个模块都有「任务」）以后出现的为准，但面包屑优先走整条路径匹配，
  // 只有兜底才会用到标题匹配，这里的影响面很小。
  pathByTrail.set(trailKey(trail), route.path)
  pathByTitle.set(route.title, route.path)
}

/** 一级面包屑是模块名，模块本身没有独立首页，统一回落到侧栏该分组的第一页。 */
const pathByGroup = new Map<string, string>()
for (const item of navigation) {
  if (!item.children?.length) continue
  const first = item.children.find((child) => child.path)
  if (first?.path) pathByGroup.set(item.label, first.path)
}

/**
 * 求某一段面包屑应该跳到哪儿。
 *
 * 优先级：
 *  1. 整条路径精确命中（「生产管理 / 工单」→ /wo/WO-01）；
 *  2. 以该路径为前缀的第一个页面（「生产管理」→ 该模块第一个页面）；
 *  3. 侧栏分组首页（面包屑里的模块名和侧栏分组名不一定完全一致，如「质量与追溯」vs「质量与设备」）；
 *  4. 页面标题命中。
 *
 * 解析结果等于当前路径时返回 undefined：点自己没有意义，直接当纯文字渲染。
 */
function resolvePath(trail: readonly string[], index: number, currentPath: string): string | undefined {
  const prefix = trail.slice(0, index + 1)
  const key = trailKey(prefix)
  const usable = (path?: string): string | undefined =>
    path && path !== currentPath ? path : undefined

  const exact = usable(pathByTrail.get(key))
  if (exact) return exact

  // 只取第一个命中：它就是「这一段面包屑对应的页面」。
  // 命中结果是当前页时直接收工（返回 undefined 渲染成纯文字），
  // 不能继续往下找兄弟页面，否则「生产管理」会被解析成同模块的第二张单。
  const prefixed = `${key} \u0000 `
  for (const [routeTrail, path] of pathByTrail) {
    if (routeTrail.startsWith(prefixed)) return usable(path)
  }

  if (index === 0) {
    const groupPath = usable(prefix[0] ? pathByGroup.get(prefix[0]) : undefined)
    if (groupPath) return groupPath
  }

  const label = prefix[index]
  return usable(label ? pathByTitle.get(label) : undefined)
}

/**
 * 把 `route.meta.breadcrumbs`（纯字符串数组）翻译成可点击的面包屑。
 * 文案本身不改，只补上目标路径。
 */
export function useBreadcrumbs() {
  const route = useRoute()

  return computed<BreadcrumbEntry[]>(() => {
    const labels = (route.meta.breadcrumbs as string[] | undefined)?.length
      ? (route.meta.breadcrumbs as string[])
      : [String(route.meta.title ?? '主页')]

    return labels.map((label, index) => {
      const current = index === labels.length - 1
      return {
        label,
        current,
        path: current ? undefined : resolvePath(labels, index, route.path),
      }
    })
  })
}

/**
 * 页面 → 权限码：**唯一事实源**。
 *
 * 之前权限只在个别页面里零散判断（报表页有、采购页没有），侧栏与路由守卫完全不看权限，
 * 结果工人也能看到「采购管理 / 财务成本 / 角色权限」这些菜单，点进去还会因为
 * `resilient.ts` 把 40302 当成「可降级的连通性问题」而渲染一屏**演示数据**。
 *
 * 现在统一成两张表（前缀默认 + 页面特例），三个消费点：
 * 1. `AppShell.vue` 侧栏：无权限的菜单直接**不渲染**；
 * 2. `router/index.ts` 守卫：手敲 URL 进来 → 落到 FORBIDDEN 页，明确说「无权限」；
 * 3. 页面内按钮继续用 `hasPermission('module:action')` 做更细的动作级判断。
 *
 * 权限码口径与后端 `role_permission(module, action)` 一致：`module:action`。
 */

import { navigation } from '@/app/navigation'
import { hasPermission } from '@/stores/session'
import type { NavigationItem } from '@/types/navigation'

/** 按页面 ID 前缀推断的默认只读权限码（覆盖绝大多数页面）。 */
const PREFIX_PERMISSIONS: ReadonlyArray<readonly [string, string]> = [
  ['AGENT-', 'agent:view'],
  ['WO-', 'work_order:view'],
  ['RPT-', 'work_report:view'],
  ['BAS-', 'master:view'],
  ['INV-', 'stock:view'],
  ['PUR-', 'purchase:view'],
  ['SAL-', 'sales:view'],
  ['FIN-', 'finance:view'],
  ['COST-', 'cost:view'],
  ['QC-', 'quality:view'],
  ['EQ-', 'device:view'],
  ['RD-', 'ecn:view'],
  ['MF-', 'schedule:view'],
  ['AS-', 'after_sales:view'],
  ['RS-', 'report:view'],
  ['CFG-', 'config:view'],
  ['SYS-', 'system:view'],
  ['KIO-', 'work_report:view'],
  ['SCR-', 'report:view'],
]

/** 与模块默认权限不一致的页面。 */
const PAGE_OVERRIDES: Readonly<Record<string, string>> = {
  /** 主页看板走报表 + 简报接口 */
  home: 'report:view',
  /** 语音报工挂在售后模块下，权限码是 voice:* */
  'AS-05': 'voice:view',
  /** 异常安灯挂在排产模块下，权限码是 andon:* */
  'MF-03': 'andon:view',
  /** 图纸有自己的 drawing:* 权限 */
  'RD-20': 'drawing:view',
  'RD-21': 'drawing:view',
  /** 工资报表比普通报表严格 */
  'RS-07': 'wage:view',
  /** 开放平台有独立权限码 */
  'SYS-13': 'open_api:view',
}

/**
 * 移动端页面不做前端门禁。
 *
 * 工人端只用 `task:claim` / `work_report:create` 少数权限，页面本身就是极简形态，
 * 一旦按模块码拦截，未绑定工号的新工人会连绑定页都进不去。
 */
const UNGATED_PREFIXES = ['MOB-']

/** 页面 ID → 需要的权限码；返回 `null` 表示不拦截。 */
export function permissionForPage(pageId: string | null | undefined): string | null {
  const id = String(pageId ?? '').trim()
  if (!id) return null
  const override = PAGE_OVERRIDES[id]
  if (override) return override
  if (UNGATED_PREFIXES.some((prefix) => id.startsWith(prefix))) return null
  const hit = PREFIX_PERMISSIONS.find(([prefix]) => id.startsWith(prefix))
  return hit ? hit[1] : null
}

/** 当前会话是否有权打开某个页面。 */
export function canOpenPage(pageId: string | null | undefined): boolean {
  const code = permissionForPage(pageId)
  return code === null || hasPermission(code)
}

/**
 * 按权限裁剪侧栏：无权限的叶子节点直接不渲染，分组内的叶子全不可见时整组隐藏。
 *
 * 返回新对象，不改动 `navigation` 常量（它是全站共享的静态数据）。
 */
export function filterNavigationByPermission(items: NavigationItem[]): NavigationItem[] {
  const result: NavigationItem[] = []
  for (const item of items) {
    if (!item.children) {
      if (canOpenPage(item.id)) result.push(item)
      continue
    }
    const children = item.children.filter((child) => canOpenPage(child.id))
    if (children.length > 0) result.push({ ...item, children })
  }
  return result
}

/**
 * 当前角色第一个可访问的页面（按侧栏顺序）。
 *
 * 用途：根路径 `/` 的默认落地页，以及无权限页的「返回」按钮。
 * 写死 `/wo/WO-01` 会让仓管员 / 质检员这类没有 `work_order:view` 的角色
 * 一进系统就直接扑到无权限页，第一印象非常差。
 */
export function firstAvailablePath(fallback = '/rs/RS-10'): string {
  for (const item of filterNavigationByPermission(navigation)) {
    if (!item.children) {
      if (item.path) return item.path
      continue
    }
    const child = item.children.find((node) => node.path)
    if (child?.path) return child.path
  }
  return fallback
}

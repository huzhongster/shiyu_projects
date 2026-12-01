/**
 * 登录会话（角色 / 权限 / 字段权限 / 数据范围）。
 *
 * 后端登录响应里已经带 `permissions`、`fieldPermissions`、`user.dataScope`，
 * 但早期的 `auth.ts` 只保留了 token。这里把它们收进一个模块级单例，
 * 页面用 `hasPermission('report:export')` 决定按钮/列是否渲染。
 *
 * 用 `reactive` 而不是 pinia：`ensureLogin()` 在首次 HTTP 请求时就会触发，
 * 那时可能还没装 pinia 实例。
 */

import { computed, reactive } from 'vue'

export interface SessionUser {
  id?: number
  account?: string
  name?: string
  identity?: string
  /** 角色码（后端 `_user_profile` 下发，如 R1 / R3） */
  roleCodes?: string[]
  employeeId?: number | null
  employeeNo?: string | null
  deptId?: number | null
  teamId?: number | null
  isAdmin?: boolean
  dataScope?: DataScope
  permissions?: string[]
}

export interface DataScope {
  type?: string
  deptIds?: number[]
  userIds?: number[]
  [key: string]: unknown
}

/**
 * 字段级权限与后端 `auth_service._permission_codes()` 的 `fields[entity]` 对齐：
 * `{ hidden: [...], readonly: [...] }`。
 *
 * 历史遗留是 `string[]`（把「隐藏字段名数组」直接挂在 entity 上），老版本写进
 * sessionStorage 的数据可能还是那个形状，所以 `normalizeFields()` 两种都吃。
 */
export interface FieldRule {
  hidden?: string[]
  readonly?: string[]
}

export interface SessionPayload {
  user?: SessionUser | null
  permissions?: string[]
  fieldPermissions?: Record<string, FieldRule | string[]>
  dataScope?: DataScope
}

function normalizeFields(
  raw: Record<string, FieldRule | string[]> | null | undefined,
): Record<string, FieldRule> {
  const result: Record<string, FieldRule> = {}
  for (const [entity, rules] of Object.entries(raw ?? {})) {
    if (Array.isArray(rules)) result[entity] = { hidden: rules }
    else if (rules && typeof rules === 'object') result[entity] = { ...rules }
  }
  return result
}

const state = reactive<{
  user: SessionUser | null
  permissions: string[]
  fieldPermissions: Record<string, FieldRule>
  dataScope: DataScope
  ready: boolean
}>({
  user: null,
  permissions: [],
  fieldPermissions: {},
  dataScope: {},
  ready: false,
})

const STORAGE_KEY = 'cfg.auth.session'

export function applySession(payload: SessionPayload | null | undefined): void {
  state.user = payload?.user ?? null
  state.permissions = payload?.permissions ?? []
  state.fieldPermissions = normalizeFields(payload?.fieldPermissions)
  state.dataScope = payload?.dataScope ?? payload?.user?.dataScope ?? {}
  state.ready = true
  persist()
}

function persist(): void {
  try {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        user: state.user,
        permissions: state.permissions,
        fieldPermissions: state.fieldPermissions,
        dataScope: state.dataScope,
      }),
    )
  } catch {
    // 无痕模式 / 配额不足时忽略：刷新后权限退回“未知”，按 fail-closed 处理（菜单隐藏）。
  }
}

/** 页面刷新后从 sessionStorage 恢复会话（token 本身也在 sessionStorage）。 */
function restore(): void {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const parsed = JSON.parse(raw) as SessionPayload
    applySession(parsed)
  } catch {
    clearSession()
  }
}

restore()

export function clearSession(): void {
  state.user = null
  state.permissions = []
  state.fieldPermissions = {}
  state.dataScope = {}
  state.ready = false
  try {
    sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // ignore
  }
}

export const session = state

export const currentUser = computed(() => state.user)

/**
 * 是否拥有某个权限码（`*` 等于全部权限）。
 *
 * **fail-closed**：会话尚未就绪时返回 `false`。
 * 以前的 `!ready → true` 会让「没权限的按钮」在首屏闪一下再消失，也会让路由守卫
 * 在恢复会话的窗口期放行任意页面；宁可晚 20ms 出菜单，也不要把入口先亮出来。
 */
export function hasPermission(code: string): boolean {
  if (!state.ready) return false
  if (state.permissions.includes('*')) return true
  if (state.permissions.includes(code)) return true
  // 支持 `module:*` 通配
  const [module] = code.split(':')
  return state.permissions.includes(`${module}:*`)
}

export function hasAnyPermission(...codes: string[]): boolean {
  return codes.some((code) => hasPermission(code))
}

/** 字段级权限：返回 false 表示该字段对当前角色不可见（连列都不该渲染）。 */
export function canSeeField(entity: string, field: string): boolean {
  const hidden = state.fieldPermissions[entity]?.hidden
  if (!hidden || hidden.length === 0) return true
  return !hidden.includes(field)
}

/** 字段级权限：返回 true 表示可读但不可改（渲染成纯文本 / 禁用输入框）。 */
export function isFieldReadonly(entity: string, field: string): boolean {
  const readonly = state.fieldPermissions[entity]?.readonly
  if (!readonly || readonly.length === 0) return false
  return readonly.includes(field)
}

export const isAdmin = computed(() => Boolean(state.user?.isAdmin) || hasPermission('*'))

export const dataScopeType = computed(() => String(state.dataScope?.type ?? 'ALL'))

/** 数据范围为「本人」时，页面应预填当前员工并禁用筛选。 */
export const selfOnly = computed(() => dataScopeType.value === 'SELF')

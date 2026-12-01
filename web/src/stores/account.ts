/**
 * 账号有效期状态（全局单例）。
 *
 * 三个来源都会写这里：
 * 1. 登录响应里的 `user.accountState`（`services/auth.ts` 写入）；
 * 2. `GET /billing/account`（外壳启动 / 续费成功后刷新）；
 * 3. 任意接口返回 `40201 账号已到期`（`services/http.ts` 广播）。
 *
 * 之所以不用 pinia：`http.ts` 是最底层模块，这里必须零依赖，否则会出现
 * `http -> store -> http` 的循环。
 */

import { computed, reactive } from 'vue'
import type { StatusTone } from '@/types/ui'

export type ExpiryState = 'NONE' | 'NORMAL' | 'SOON' | 'EXPIRED'

export interface AccountState {
  /** 到期时间（后端给 `YYYY-MM-DD HH:mm:ss`） */
  expireAt: string | null
  daysLeft: number | null
  state: ExpiryState
  message: string
  /** 是否允许自助续费 */
  renewable: boolean
  /** 提前预警天数 */
  noticeDays: number[]
  billingEnabled: boolean
  /** `/billing/account` 额外下发 */
  account?: string
  name?: string
  canUseBusiness?: boolean
}

function emptyState(): AccountState {
  return {
    expireAt: null,
    daysLeft: null,
    state: 'NONE',
    message: '',
    renewable: true,
    noticeDays: [],
    billingEnabled: true,
  }
}

const store = reactive({
  current: emptyState(),
  /** 本次会话是否被 `40201` 拦下过（用于常驻悬浮条 / 外壳横幅） */
  blocked: false,
})

export const accountState = computed(() => store.current)

/** 账号已到期：业务接口被拦下（40201）。 */
export const isExpired = computed(() => store.current.state === 'EXPIRED')

/** 即将到期（仍可用，只提示）。 */
export const isExpiringSoon = computed(() => store.current.state === 'SOON')

export const isBlocked = computed(() => store.blocked)

export const expireAt = computed(() => store.current.expireAt)

/** 写入完整状态（`/billing/account`、登录响应）。 */
export function setAccountState(next: Partial<AccountState> | null | undefined): void {
  if (!next) return
  store.current = { ...emptyState(), ...next }
  if (store.current.state !== 'EXPIRED') store.blocked = false
}

/**
 * 收到 `40201` 时的降级写入：后端只带回 detail（expireAt/daysLeft/message），
 * 其余字段沿用当前值，避免把套餐开关等信息冲掉。
 */
export function markExpired(detail: unknown): void {
  const data = (detail ?? {}) as Partial<AccountState>
  store.current = {
    ...store.current,
    state: 'EXPIRED',
    expireAt: typeof data.expireAt === 'string' ? data.expireAt : store.current.expireAt,
    daysLeft: typeof data.daysLeft === 'number' ? data.daysLeft : store.current.daysLeft,
    message:
      typeof data.message === 'string' && data.message
        ? data.message
        : '账号已到期，请充值续费后继续使用',
    renewable: true,
  }
  store.blocked = true
}

/** 退出登录 / 换账号：清空。 */
export function resetAccountState(): void {
  store.current = emptyState()
  store.blocked = false
}

/** 格式化展示：`2026-12-05 23:59:59` -> `2026-12-05`。 */
export function formatExpire(value: string | null | undefined): string {
  if (!value) return '永久有效'
  return value.slice(0, 10)
}

export const EXPIRY_TONE: Record<ExpiryState, StatusTone> = {
  NONE: 'neutral',
  NORMAL: 'done',
  SOON: 'warning',
  EXPIRED: 'delay',
}

export const EXPIRY_LABEL: Record<ExpiryState, string> = {
  NONE: '永久有效',
  NORMAL: '正常',
  SOON: '即将到期',
  EXPIRED: '已到期',
}

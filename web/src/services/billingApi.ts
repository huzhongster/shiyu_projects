/**
 * 在线续费（`/api/v1/billing/*`）的类型化封装。
 *
 * 这条链路不像其他模块有演示数据兜底：续费涉及真金白银，接口不可达时直接
 * 抛 `ApiError`，由页面展示错误，绝不能静默写入内存 mock 库。
 */

import { http } from './http'
import type { AccountState } from '@/stores/account'

export type OrderStatus = 'PENDING' | 'PAID' | 'CANCELLED' | 'CLOSED' | 'REFUNDED'

export interface SaaSPlan {
  id: number
  code: string
  name: string
  durationDays: number
  /** 实付金额（分） */
  priceCents: number
  /** 原价（分），用于划线价 */
  originalPriceCents?: number | null
  seatLimit?: number | null
  deviceScope?: string | null
  features?: string | null
  description?: string | null
  status: 'ON' | 'OFF'
  sortNo?: number
  isRecommended?: boolean
  createdAt?: string
  updatedAt?: string
}

export interface PlanOption {
  id: number
  label: string
  code: string
  priceCents: number
  durationDays: number
  recommended: boolean
}

export interface SaaSOrder {
  id: number
  tenantId?: number
  orderNo: string
  userId: number
  account: string
  planId: number
  planCode: string
  planName: string
  durationDays: number
  amountCents: number
  amountYuan: number
  listPriceCents?: number | null
  discountCents?: number | null
  status: OrderStatus
  payChannel: string
  payable: boolean
  closeAt?: string | null
  paidAt?: string | null
  expireAtBefore?: string | null
  expireAtAfter?: string | null
  clientUuid?: string | null
  createdAt?: string
  updatedAt?: string
  payments?: SaaSPayment[]
}

export interface SaaSPayment {
  id: number
  orderNo: string
  channel: string
  channelTradeNo: string
  amountCents: number
  status: string
  signVerified?: number
  notifiedAt?: string | null
  createdAt?: string
}

export interface RenewQuote {
  planId: number
  planCode: string
  planName: string
  durationDays: number
  amountCents: number
  /** `YYYY-MM-DD` */
  expireAtBefore: string | null
  expireAtAfter: string
  currentState?: AccountState['state']
}

export interface PayIntent {
  channel: string
  orderNo: string
  tradeNo: string
  amountCents: number
  payUrl: string
  sign: string
  mock: boolean
  expiresAt?: string
}

export interface PayResult {
  order: SaaSOrder
  /** 同一笔交易重复回调时为 true */
  alreadyPaid: boolean
  /** `YYYY-MM-DD` */
  expireAt: string | null
}

export interface MyAccount extends AccountState {
  account: string
  name: string
  canUseBusiness: boolean
}

export interface PageData<T> {
  list: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export type Query = Record<string, unknown>

/** 我的账号有效期状态。 */
export function getAccount(): Promise<MyAccount> {
  return http.get<MyAccount>('/billing/account')
}

/** 在售套餐（含当前账号状态）。 */
export function listPlans(): Promise<{ items: SaaSPlan[]; accountState: AccountState }> {
  return http.get<{ items: SaaSPlan[]; accountState: AccountState }>('/billing/plans')
}

/** 续费预览：买这个套餐后能到哪天、要付多少。 */
export function previewRenewal(planId: number, userId?: number): Promise<RenewQuote> {
  return http.post<RenewQuote>('/billing/preview', {
    planId,
    ...(userId ? { userId } : {}),
  })
}

export interface CreateOrderInput {
  planId: number
  /** 幂等键：刷新/重复点击不会产生多张订单 */
  clientUuid?: string
}

export function createOrder(input: CreateOrderInput): Promise<SaaSOrder> {
  return http.post<SaaSOrder>('/billing/orders', input)
}

export function listMyOrders(query: Query = {}): Promise<PageData<SaaSOrder>> {
  return http.get<PageData<SaaSOrder>>('/billing/orders', { query })
}

export function orderDetail(orderNo: string): Promise<SaaSOrder> {
  return http.get<SaaSOrder>(`/billing/orders/${orderNo}`)
}

/** 发起支付：拿到渠道支付参数（演示环境返回 `mock://` 链接）。 */
export function payOrder(orderNo: string, channel?: string): Promise<PayIntent> {
  return http.post<PayIntent>(`/billing/orders/${orderNo}/pay`, channel ? { channel } : {})
}

/** 演示环境：直接模拟渠道回调入账，跳过后端签名往返。 */
export function mockPay(orderNo: string): Promise<PayResult> {
  return http.post<PayResult>(`/billing/orders/${orderNo}/mock-pay`, {})
}

export function cancelOrder(orderNo: string, reason?: string): Promise<SaaSOrder> {
  return http.post<SaaSOrder>(`/billing/orders/${orderNo}/cancel`, reason ? { reason } : {})
}

/* ------------------------------------------------------------------ 管理端 */
export function listAllOrders(query: Query = {}): Promise<PageData<SaaSOrder>> {
  return http.get<PageData<SaaSOrder>>('/billing/admin/orders', { query })
}

export function refundOrder(orderNo: string, reason?: string): Promise<SaaSOrder> {
  return http.post<SaaSOrder>(
    `/billing/admin/orders/${orderNo}/refund`,
    reason ? { reason } : {},
  )
}

export function closeExpiredOrders(): Promise<{ closed: number; orderNos: string[] }> {
  return http.post<{ closed: number; orderNos: string[] }>('/billing/admin/close-expired', {})
}

export function runExpiryNotices(): Promise<{ sent: number; scanned: number }> {
  return http.post<{ sent: number; scanned: number }>('/billing/admin/notices/run', {})
}

export function listExpiryNotices(query: Query = {}): Promise<PageData<Record<string, unknown>>> {
  return http.get<PageData<Record<string, unknown>>>('/billing/admin/notices', { query })
}

/** 分 → `¥199.00`。 */
export function yuan(cents: number | null | undefined): string {
  return `¥${((Number(cents) || 0) / 100).toFixed(2)}`
}

export const ORDER_STATUS_LABELS: Record<OrderStatus, string> = {
  PENDING: '待支付',
  PAID: '已支付',
  CANCELLED: '已取消',
  CLOSED: '已关闭',
  REFUNDED: '已退款',
}

export function orderStatusLabel(status: string): string {
  return ORDER_STATUS_LABELS[status as OrderStatus] ?? status
}

/** 续费中心页面路径（登录页 / 到期提示统一引用，避免散落硬编码）。 */
export const RENEW_PATH = '/sys/SYS-14'

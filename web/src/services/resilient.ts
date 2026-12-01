/**
 * 真实后端优先、mock 兜底。
 *
 * **只在「后端不可达 / 超时」时**才回落到本地演示数据，用来支撑无后端的纯前端预览。
 *
 * 曾经 `40101`（未登录）与 `40302`（无操作权限）也被当成可降级，后果是：工人点开
 * 「采购订单」看到的是**一屏演示数据**，还带着「新建 / 删除」按钮——不是隐藏也不是空表，
 * 而是凭空造数据，这是最不可接受的呈现。现在这类响应直接抛出，由页面渲染错误态。
 */

import { ref } from 'vue'
import { isConnectivityError } from './http'

/** 当前是否处于离线演示模式（后端不可用）。 */
export const offlineMode = ref(false)

export function markOffline(value: boolean): void {
  offlineMode.value = value
}

/** 判断异常是否属于「可以降级」的连通性问题（仅网络层，不含业务码）。 */
export function canFallback(error: unknown): boolean {
  return isConnectivityError(error)
}

export async function withFallback<T>(real: () => Promise<T>, mock: () => T | Promise<T>): Promise<T> {
  try {
    const value = await real()
    markOffline(false)
    return value
  } catch (error) {
    if (!canFallback(error)) throw error
    markOffline(true)
    return mock()
  }
}

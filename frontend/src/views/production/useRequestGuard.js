/**
 * 请求时序守卫 —— 只让「最后一次发起」的响应写状态。
 *
 * 生产运营这两个页面都是「改筛选就自动重查」，用户可以连着点工位 / 天数。
 * 请求是并发的，返回顺序不受控：先发的慢请求晚回来，会把新结果盖掉，
 * 于是**下拉框显示 C0700A，表格却是 C0200A 的数**，而且没有任何报错。
 * 这类错在演示现场最难解释，因为它看起来「就是数据不对」。
 *
 * 用法（每个 loader 一个独立守卫，互不干扰）：
 *
 * ```js
 * const guard = useRequestGuard()
 * const load = async () => {
 *   const token = guard.begin()
 *   loading.value = true
 *   try {
 *     const result = await getSomething()
 *     if (!guard.isCurrent(token)) return   // 已被更新的请求取代，整段状态都不写
 *     rows.value = result.data
 *   } finally {
 *     if (guard.isCurrent(token)) loading.value = false
 *   }
 * }
 * ```
 *
 * 两条容易写错的规则：
 *
 * 1. **`isCurrent` 要包住每一次状态写入**，包括 `lastStop` 这种「顺带更新」的
 *    基准值 —— 旧的 stop 一旦写回去，后面所有窗口都会跟着错。
 * 2. **`loading` 只能由当前请求清掉**。旧请求在 `finally` 里无条件 `false`
 *    会让新请求的骨架屏提前消失。
 */

/**
 * @typedef {object} RequestGuard
 * @property {() => number} begin 开一次新请求，返回它的序号（越大越新）
 * @property {(token: number) => boolean} isCurrent 该序号是否仍然是最新的
 * @property {() => void} invalidate 作废所有在途请求（卸载时调用）
 */

/**
 * 造一个时序守卫。纯内存、无依赖，所以能直接 `node --test` 引进来测。
 * @returns {RequestGuard}
 */
export function useRequestGuard() {
  /** @type {number} */
  let current = 0
  return {
    begin() {
      current += 1
      return current
    },
    isCurrent(token) {
      return token === current
    },
    invalidate() {
      current += 1
    },
  }
}

export default useRequestGuard

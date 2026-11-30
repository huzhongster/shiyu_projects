/**
 * 全局事件总线（长城 `utils/bus.ts` 的同形实现）。
 *
 * 长城用 `mitt`，华翔的依赖表里没有它 —— 而这里真正用到的只有
 * `on / off / emit`，多装一个包只为 12 行代码不值得。语义与 mitt 保持
 * 一致：事件名可以是任意键，`emit` 时逐个调用，某个订阅者抛错不影响其它
 * 订阅者（这是 mitt 的行为，页面依赖它才能「一个面板出错不拖死整页」）。
 */

type Handler = (payload?: any) => void

export interface EventBus {
  on(type: string, handler: Handler): void
  off(type: string, handler?: Handler): void
  emit(type: string, payload?: any): void
  all(): Record<string, Handler[]>
}

const createBus = (): EventBus => {
  const map = new Map<string, Handler[]>()

  return {
    on(type, handler) {
      const list = map.get(type) || []
      list.push(handler)
      map.set(type, list)
    },
    off(type, handler) {
      if (!handler) {
        map.delete(type)
        return
      }
      const list = map.get(type)
      if (!list) return
      const next = list.filter((item) => item !== handler)
      if (next.length) map.set(type, next)
      else map.delete(type)
    },
    emit(type, payload) {
      const list = map.get(type)
      if (!list) return
      // 复制一份再遍历：订阅者里 `off` 自己不会打乱本次派发。
      for (const handler of [...list]) {
        try {
          handler(payload)
        } catch (error) {
          console.error(`[bus] handler for "${type}" failed:`, error)
        }
      }
    },
    all() {
      const out: Record<string, Handler[]> = {}
      map.forEach((list, key) => {
        out[key] = [...list]
      })
      return out
    },
  }
}

export const bus = createBus()

export default bus

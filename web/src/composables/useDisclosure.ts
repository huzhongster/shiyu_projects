/**
 * 折叠面板状态（带 localStorage 记忆）。
 *
 * 首页驾驶舱与报表页的「首屏降密」都靠它：默认折叠，用户展开过一次之后
 * 下次进来还记得，不会每次都手动点开。
 *
 * ```ts
 * const chart = useDisclosure('rs10.chart')            // 默认折叠
 * const kpi = useDisclosure('rs10.kpi', true)          // 默认展开
 * ```
 *
 * 读取/写入 `localStorage` 全部包在 try 里：隐私模式、SSR、配额满都不该
 * 让页面白屏（这也是把记忆做成「尽力而为」的原因）。
 */
import { ref, watch } from 'vue'
import type { Ref } from 'vue'

const PREFIX = 'ui.disclosure.'

const memory = new Map<string, boolean>()

function read(key: string, fallback: boolean): boolean {
  const cached = memory.get(key)
  if (cached !== undefined) return cached
  try {
    const raw = window.localStorage.getItem(`${PREFIX}${key}`)
    if (raw === '1') return true
    if (raw === '0') return false
  } catch {
    // 隐私模式 / 存储被禁用：用默认值
  }
  return fallback
}

function write(key: string, value: boolean): void {
  memory.set(key, value)
  try {
    window.localStorage.setItem(`${PREFIX}${key}`, value ? '1' : '0')
  } catch {
    // 写不进去就算了，本次会话仍然有效（memory 里有）
  }
}

export interface Disclosure {
  open: Ref<boolean>
  toggle: () => void
  show: () => void
  hide: () => void
}

export function useDisclosure(key: string, defaultOpen = false): Disclosure {
  const open = ref(read(key, defaultOpen))
  watch(open, (value) => write(key, value))
  return {
    open,
    toggle: () => {
      open.value = !open.value
    },
    show: () => {
      open.value = true
    },
    hide: () => {
      open.value = false
    },
  }
}

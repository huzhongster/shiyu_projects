import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

export type MockScenario = 'normal' | 'empty' | 'error'
export type ToastTone = 'success' | 'info' | 'warning' | 'error'

export interface ToastMessage {
  id: number
  tone: ToastTone
  text: string
  duration: number
}

let toastId = 0

export const useAppStore = defineStore('app', () => {
  const storedCollapsed = typeof window === 'undefined' ? '0' : window.localStorage.getItem('ui.sider.collapsed')
  const collapsed = ref(storedCollapsed === '1')
  // 侧栏工厂名：默认演示品牌；教学/私有化环境可用 VITE_DEMO_FACTORY_NAME 覆盖
  const factoryName = ref<string>(
    (import.meta.env.VITE_DEMO_FACTORY_NAME as string | undefined) ?? '草莓工业示范工厂',
  )
  const userName = ref('系统管理员')
  // 真实未读数由 AppShell 启动时拉取；默认 0，避免上线先亮一个假红点
  const unreadCount = ref(0)
  const mockScenario = ref<MockScenario>('normal')
  const mockDelay = ref(360)
  const toasts = ref<ToastMessage[]>([])

  const contentFlush = computed(() => collapsed.value)

  function toggleSider(): void {
    collapsed.value = !collapsed.value
    window.localStorage.setItem('ui.sider.collapsed', collapsed.value ? '1' : '0')
  }

  function setMockScenario(value: MockScenario): void {
    mockScenario.value = value
  }

  function setMockDelay(value: number): void {
    mockDelay.value = Math.max(0, Math.min(value, 5000))
  }

  function dismissToast(id: number): void {
    toasts.value = toasts.value.filter((item) => item.id !== id)
  }

  function notify(text: string, tone: ToastTone = 'info', duration?: number): number {
    const id = ++toastId
    const defaultDuration = tone === 'success' ? 2000 : tone === 'info' ? 3000 : 4500
    toasts.value = [...toasts.value.filter((item) => item.tone !== tone), {
      id,
      tone,
      text,
      duration: duration ?? defaultDuration,
    }]
    return id
  }

  return {
    collapsed,
    factoryName,
    userName,
    unreadCount,
    mockScenario,
    mockDelay,
    toasts,
    contentFlush,
    toggleSider,
    setMockScenario,
    setMockDelay,
    dismissToast,
    notify,
  }
})

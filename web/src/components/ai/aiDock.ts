/**
 * 悬浮问数窗口的开关状态。
 *
 * 窗口只挂在 `AppShell` 里（全局一个实例，切页面不丢对话），所以「从别处唤起」
 * 需要一个共享状态：大模型配置页的客服头像、以后可能的快捷键/引导都用它。
 */

import { ref } from 'vue'

/** 是否展开问数面板 */
export const aiDockOpen = ref(false)

export function openAiDock(): void {
  aiDockOpen.value = true
}

export function closeAiDock(): void {
  aiDockOpen.value = false
}

export function toggleAiDock(): void {
  aiDockOpen.value = !aiDockOpen.value
}

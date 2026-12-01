import { nextTick, onScopeDispose, watch } from 'vue'
import type { Ref } from 'vue'
import { useScrollLock } from './useScrollLock'

const focusableSelector = '[data-autofocus], button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'

/**
 * 叠层栈：嵌套遮罩（例如详情抽屉里再打开打印抽屉）只有最上层负责焦点回收与 Esc。
 * 否则两层的 onFocusIn 会互相把焦点抢回自己的容器，形成无限递归
 * （控制台报 `RangeError: Maximum call stack size exceeded`）。
 */
const overlayStack: symbol[] = []

function isTopmost(id: symbol): boolean {
  return overlayStack[overlayStack.length - 1] === id
}

function detach(id: symbol): void {
  const at = overlayStack.indexOf(id)
  if (at >= 0) overlayStack.splice(at, 1)
}

export function useOverlay(open: Ref<boolean>, container: Ref<HTMLElement | undefined>, close: () => void) {
  const { lock, unlock } = useScrollLock()
  const id = Symbol('overlay')
  let restoreTarget: HTMLElement | null = null

  function onKeydown(event: KeyboardEvent): void {
    if (event.key !== 'Escape' || !isTopmost(id)) return
    close()
  }

  function onFocusIn(event: FocusEvent): void {
    if (!isTopmost(id)) return
    if (!open.value || !container.value || container.value.contains(event.target as Node)) return
    container.value.querySelector<HTMLElement>(focusableSelector)?.focus()
  }

  watch(open, async (value) => {
    if (value) {
      detach(id)
      overlayStack.push(id)
      restoreTarget = document.activeElement as HTMLElement | null
      lock()
      document.addEventListener('keydown', onKeydown)
      document.addEventListener('focusin', onFocusIn)
      await nextTick()
      if (isTopmost(id)) container.value?.querySelector<HTMLElement>(focusableSelector)?.focus()
    } else {
      detach(id)
      unlock()
      document.removeEventListener('keydown', onKeydown)
      document.removeEventListener('focusin', onFocusIn)
      restoreTarget?.focus()
    }
  }, { immediate: true })

  onScopeDispose(() => {
    detach(id)
    document.removeEventListener('keydown', onKeydown)
    document.removeEventListener('focusin', onFocusIn)
  })
}

import { onScopeDispose } from 'vue'

let lockCount = 0

export function useScrollLock() {
  let owned = false

  function lock(): void {
    if (owned || typeof document === 'undefined') return
    owned = true
    if (lockCount === 0) {
      const scrollbarWidth = window.innerWidth - document.documentElement.clientWidth
      document.body.style.setProperty('--sbw', `${scrollbarWidth}px`)
      document.body.classList.add('is-locked')
    }
    lockCount += 1
  }

  function unlock(): void {
    if (!owned) return
    owned = false
    lockCount = Math.max(0, lockCount - 1)
    if (lockCount === 0) document.body.classList.remove('is-locked')
  }

  onScopeDispose(unlock)
  return { lock, unlock }
}

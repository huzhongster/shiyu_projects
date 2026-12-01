import { useAppStore } from '@/app/store'
import type { ToastTone } from '@/app/store'

export function useToast() {
  const store = useAppStore()

  function show(text: string, tone: ToastTone = 'info', duration?: number): number {
    return store.notify(text, tone, duration)
  }

  return {
    show,
    success: (text: string) => show(text, 'success'),
    info: (text: string) => show(text, 'info'),
    warning: (text: string) => show(text, 'warning'),
    error: (text: string) => show(text, 'error'),
    dismiss: store.dismissToast,
  }
}

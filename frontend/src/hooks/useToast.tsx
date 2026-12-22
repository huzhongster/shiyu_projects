import React, { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react'

export type ToastKind = 'ok' | 'err' | 'info'

interface Toast {
  id: number
  kind: ToastKind
  title: string
  body?: string
}

interface ToastApi {
  push: (kind: ToastKind, title: string, body?: string) => void
  ok: (title: string, body?: string) => void
  err: (title: string, body?: string) => void
}

const ToastContext = createContext<ToastApi | null>(null)

let seq = 0

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<Toast[]>([])
  const timers = useRef<number[]>([])

  const push = useCallback((kind: ToastKind, title: string, body?: string) => {
    const id = ++seq
    setItems((prev) => [...prev, { id, kind, title, body }].slice(-4))
    const t = window.setTimeout(() => {
      setItems((prev) => prev.filter((x) => x.id !== id))
    }, kind === 'err' ? 6500 : 3800)
    timers.current.push(t)
  }, [])

  const api = useMemo<ToastApi>(
    () => ({
      push,
      ok: (t, b) => push('ok', t, b),
      err: (t, b) => push('err', t, b),
    }),
    [push],
  )

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="fx-toasts">
        {items.map((x) => (
          <div key={x.id} className={`fx-toast ${x.kind === 'err' ? 'err' : x.kind === 'ok' ? 'ok' : ''}`}>
            <div className="fx-toast-title">{x.title}</div>
            {x.body ? <div className="fx-toast-body">{x.body}</div> : null}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext)
  if (!ctx) throw new Error('useToast must be used inside <ToastProvider>')
  return ctx
}

import { useEffect, useRef, useState } from 'react'
import { eventsApi } from '../api/endpoints'
import { getAccessToken } from '../api/client'
import type { RealtimeEvent } from '../api/types'

type Status = 'idle' | 'connecting' | 'open' | 'closed'

interface Options {
  enabled?: boolean
  /** Subscribed WBS codes; when empty the whole project stream is consumed. */
  wbs?: string[]
  onEvent?: (evt: RealtimeEvent) => void
}

/**
 * Subscribes to the backend SSE stream.
 *
 * Design notes:
 * - EventSource cannot carry Authorization headers, so the access token is
 *   passed as a query parameter and the backend accepts it for /events/stream.
 * - The access token rotates on refresh; the stream is re-established whenever
 *   the token or the WBS filter changes.
 * - Reconnection uses a capped exponential backoff so a backend restart does
 *   not hammer the server.
 */
export function useRealtime({ enabled = true, wbs, onEvent }: Options = {}) {
  const [status, setStatus] = useState<Status>('idle')
  const [lastEvent, setLastEvent] = useState<RealtimeEvent | null>(null)
  const [eventCount, setEventCount] = useState(0)

  const handlerRef = useRef(onEvent)
  handlerRef.current = onEvent
  const tokenRef = useRef<string | null>(getAccessToken())
  const wbsKey = (wbs ?? []).join(',')

  useEffect(() => {
    if (!enabled) {
      setStatus('idle')
      return
    }
    let closed = false
    let es: EventSource | null = null
    let retry = 0
    let retryTimer: number | undefined

    const connect = () => {
      if (closed) return
      const token = getAccessToken()
      tokenRef.current = token
      if (!token) {
        setStatus('closed')
        return
      }
      setStatus('connecting')
      const url = eventsApi.streamUrl(token, wbsKey ? wbsKey.split(',') : undefined)
      es = new EventSource(url)

      es.onopen = () => {
        retry = 0
        setStatus('open')
      }

      es.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data) as RealtimeEvent
          if ((data as unknown as { type?: string }).type === 'heartbeat') return
          setLastEvent(data)
          setEventCount((c) => c + 1)
          handlerRef.current?.(data)
        } catch {
          /* ignore malformed frame */
        }
      }

      es.onerror = () => {
        es?.close()
        es = null
        if (closed) return
        setStatus('closed')
        retry += 1
        const delay = Math.min(1000 * 2 ** (retry - 1), 15000)
        retryTimer = window.setTimeout(connect, delay)
      }
    }

    connect()

    // Token rotation invalidates the query-param credential; rebuild the stream.
    const rotationCheck = window.setInterval(() => {
      if (getAccessToken() !== tokenRef.current) {
        es?.close()
        es = null
        retry = 0
        connect()
      }
    }, 5000)

    return () => {
      closed = true
      window.clearInterval(rotationCheck)
      if (retryTimer) window.clearTimeout(retryTimer)
      es?.close()
      setStatus('idle')
    }
  }, [enabled, wbsKey])

  return { status, lastEvent, eventCount }
}

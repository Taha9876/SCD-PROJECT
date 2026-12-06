import { useCallback, useEffect, useRef, useState } from 'react'
import { api, eventStream } from '../api/client'
import type { RunEvent, RunStatus } from '../api/types'

/** Follows one run: live events over SSE (polling as a fallback) plus its status. */
export function useRun(runId: string | null) {
  const [events, setEvents] = useState<RunEvent[]>([])
  const [run, setRun] = useState<RunStatus | null>(null)
  const lastSeq = useRef(0)

  const refresh = useCallback(async () => {
    if (!runId) return
    const r = await api.run(runId)
    setRun(r)
    return r
  }, [runId])

  useEffect(() => {
    if (!runId) return
    setEvents([])
    setRun(null)
    lastSeq.current = 0
    let stopped = false
    const add = (e: RunEvent) => {
      if (e.seq <= lastSeq.current) return
      lastSeq.current = e.seq
      setEvents((prev) => [...prev, e])
      if (e.type === 'pause' || e.type === 'run' || e.type === 'state') void refresh()
    }
    let close: (() => void) | null = null
    const poll = async () => {
      while (!stopped) {
        try {
          const batch = await api.events(runId, lastSeq.current)
          batch.forEach(add)
          const r = await refresh()
          if (r && (r.status === 'done' || r.status === 'failed') && r.state === 'finished') break
        } catch {
          /* transient: keep polling */
        }
        await new Promise((res) => setTimeout(res, 900))
      }
    }
    if (typeof EventSource !== 'undefined') {
      close = eventStream(runId, 0, add, () => {
        void refresh()
        void poll()
      })
    } else {
      void poll()
    }
    void refresh()
    return () => {
      stopped = true
      close?.()
    }
  }, [runId, refresh])

  return { events, run, refresh }
}

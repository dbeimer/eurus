import { usePanelApi } from './usePanelApi'
import { useEffect, useState, useCallback } from 'react'
import type { AgentEditRequest } from '../types/api'

// FIFO queue of agent-proposed edits. The agent's writeTextFile is parked
// in the core until we (or another client) answer it. We surface the head of the
// queue as `current`; subsequent ones queue silently and pop forward.
//
// Mirrors Warp's RequestFileEditsExecutor: the tool-call is open while
// the user reviews. Multiple files in rapid succession stack, but for
// now we render them sequentially (one card at a time) — grouping into
// tabs is a follow-up.
export function useAgentEditQueue() {
  const eurus = usePanelApi()
  const [queue, setQueue] = useState<AgentEditRequest[]>([])

  useEffect(() => {
    const api = eurus
    if (!api?.onAcpEditPending) return
    const off = api.onAcpEditPending((req) => {
      setQueue((q) => {
        // De-dupe by requestId in case main retransmits.
        if (q.some((r) => r.requestId === req.requestId)) return q
        return [...q, req]
      })
    })
    // Answered elsewhere (another client, Eurus, a cancel): the card goes.
    const offResolved = api.onAcpEditResolved?.(({ requestId }) => {
      setQueue((q) => q.filter((r) => r.requestId !== requestId))
    })
    return () => { off(); offResolved?.() }
  }, [])

  const respond = useCallback((requestId: string, accepted: boolean, editedContent?: string) => {
    eurus.acpEditRespond({ requestId, accepted, editedContent })
    setQueue((q) => q.filter((r) => r.requestId !== requestId))
  }, [])

  return {
    current: queue[0] ?? null,
    pending: queue.length,
    respond,
  }
}

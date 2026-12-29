import { useEffect, useState, useCallback } from 'react'
import type { ConfirmationRequest } from '../types/api'
import type { CardOp } from '../lib/eurusCard'

export interface ActiveConfirmation {
  request: ConfirmationRequest
  index: number
  total: number
  // Bumped whenever the voice agent reports a fresh round (timeout) — used
  // by ConfirmationWindow as part of the React `key` so the countdown
  // remounts cleanly. Also bumped on resetBump (user spoke mid-round).
  round: number
  resetCounter: number
  // Mirrors request.voice but updated independently as main pushes
  // questionReady / voice:null updates.
  voice: { timeoutMs: number; questionReady: boolean } | null
}

export function useConfirmationQueue() {
  const [active, setActive] = useState<ActiveConfirmation | null>(null)

  // Subscribe to enqueue events — main sends one whenever the head of the
  // queue changes (new request OR queue position update).
  useEffect(() => {
    const api = window.eurus
    if (!api?.onConfirmationEnqueue) return
    const off = api.onConfirmationEnqueue(({ request, index, total }) => {
      setActive((prev) => {
        // If the same request id is already active, just refresh queue counts.
        if (prev && prev.request.id === request.id) {
          return { ...prev, index, total, request }
        }
        return {
          request,
          index,
          total,
          round: 0,
          resetCounter: 0,
          voice: request.voice ? { ...request.voice } : null,
        }
      })
    })
    return () => { off() }
  }, [])

  // Voice updates from main: round bumps, questionReady flips, reset bumps,
  // or "drop voice mode" signal.
  useEffect(() => {
    const api = window.eurus
    if (!api?.onConfirmationVoiceUpdate) return
    const off = api.onConfirmationVoiceUpdate((upd) => {
      setActive((prev) => {
        if (!prev || prev.request.id !== upd.requestId) return prev
        let next = prev
        if (upd.voice === null) {
          next = { ...next, voice: null }
        }
        if (typeof upd.questionReady === 'boolean' && next.voice) {
          next = { ...next, voice: { ...next.voice, questionReady: upd.questionReady } }
        }
        if (typeof upd.round === 'number') {
          next = { ...next, round: upd.round, resetCounter: 0 }
          if (next.voice) next = { ...next, voice: { ...next.voice, questionReady: false } }
        }
        if (upd.resetBump) {
          next = { ...next, resetCounter: next.resetCounter + 1 }
        }
        return next
      })
    })
    return () => { off() }
  }, [])

  const respond = useCallback((optionId: string | null, text?: string, model?: string, last?: { ops: CardOp[]; rev: number }) => {
    if (!active) return
    window.eurus?.confirmationRespond({ requestId: active.request.id, optionId, text, model, ...last })
    // Optimistic clear — main will send the next enqueue if there's more.
    setActive(null)
  }, [active])

  return { active, respond }
}

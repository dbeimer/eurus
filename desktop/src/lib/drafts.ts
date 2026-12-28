import { useCallback, useSyncExternalStore } from 'react'

// What is being written in each text box (Eurus = 'eurus', an agent = its session id), outside
// React state: a keystroke re-renders only the box that shows it, not the window around it.
// Whoever only needs it in a handler reads `getDraft` at that moment.
const drafts = new Map<string, string>()
const listeners = new Set<() => void>()

export const EURUS_DRAFT = 'eurus'

export const getDraft = (key: string) => drafts.get(key) ?? ''

export function setDraft(key: string, text: string) {
  if (getDraft(key) === text) return
  drafts.set(key, text)
  listeners.forEach((l) => l())
}

const subscribe = (l: () => void) => {
  listeners.add(l)
  return () => { listeners.delete(l) }
}

export function useDraft(key: string): [string, (text: string) => void] {
  const value = useSyncExternalStore(subscribe, () => getDraft(key))
  return [value, useCallback((text: string) => setDraft(key, text), [key])]
}

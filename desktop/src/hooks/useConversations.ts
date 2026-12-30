import { useCallback, useEffect, useState } from 'react'
import { recall, remember } from '../lib/lastSeen'
import { agentRpc as rpc } from '../lib/agentRpc'

// Eurus's saved conversations, for the main window's sidebar. Data over agentRpc; contract:
// eurus-agent/docs/conversations.md.

/** A row of `conversationList`; `at` in epoch seconds, `title` the user's first words. */
export type Item = { id: string; at: number; title: string; summary: string; events: number; current: boolean }
/** One saved message; `summary` marks where the conversation was compacted. */
export type Saved = { role: 'user' | 'assistant' | 'summary' | 'tool'; text: string; at: number; tool?: import('../types/api').SavedTool }

export const hour = (at: number) => new Date(at * 1000).toLocaleTimeString('es', { hour: '2-digit', minute: '2-digit' })
/** «Hoy», «Ayer» or the date: the heading the conversations are grouped under. */
export function dayOf(at: number): string {
  const then = new Date(at * 1000)
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const days = Math.round((midnight(new Date()) - midnight(then)) / 86400000)
  if (days === 0) return 'Hoy'
  if (days === 1) return 'Ayer'
  return then.toLocaleDateString('es', { weekday: 'long', day: 'numeric', month: 'short' })
}
/** A summary is Markdown written for the model; here it reads as plain text. */
const plain = (text: string) => text.replace(/[*_`#>]+/g, '').replace(/[ \t]+/g, ' ').trim()
/** One line that names a conversation: the user's first words, else the first sentence of its
 *  summary (older conversations). */
export function nameOf(c: Item): string {
  if (c.title) return c.title
  const line = c.summary.split('\n').find((l) => l.trim() && !/^\s*(#|\*\*[^*]+\*\*\s*$)/.test(l))
  return plain(line ?? '').split(/(?<=[.!?])\s/)[0] || `Sin título · ${hour(c.at)}`
}

/** A whole conversation: `conversationRead` sends it in parts (an RPC reply stops at 15 KiB). */
export async function readConversation(id: string): Promise<Saved[] | null> {
  let doc = ''
  let offset: number | null = 0
  while (offset !== null) {
    const r: { ok?: boolean; part: string; next?: number } | null = await rpc('conversationRead', { id, offset })
    if (!r?.ok) return null
    doc += r.part
    offset = r.next ?? null
  }
  try { return JSON.parse(doc).messages ?? [] } catch { return null }
}

/** Deletes a saved conversation (never the current one); true once gone. */
export const deleteConversation = (id: string) => rpc('conversationDelete', { id }).then((r) => !!r?.ok)

export function useConversations() {
  const [items, setItems] = useState<Item[] | null>(() => recall<Item[]>('conversations')) // the last list seen; null: never answered

  // A conversation where the user said nothing (only a greeting or events) is left out.
  const [fresh, setFresh] = useState(false)
  const load = useCallback(() => rpc('conversationList').then((r) => {
    if (!r?.conversations) return
    const list = r.conversations.filter((c: Item) => c.title || c.summary || c.current)
    setFresh(true); setItems(list); remember('conversations', list)
  }), [])

  // No events for this list: read it on open, when the window gets the focus, and (while Eurus
  // has not answered: it may not be in the call yet) every few seconds.
  useEffect(() => {
    load()
    window.addEventListener('focus', load)
    return () => window.removeEventListener('focus', load)
  }, [load])
  useEffect(() => {
    if (fresh) return
    const timer = setInterval(load, 3000)
    return () => clearInterval(timer)
  }, [fresh, load])

  return { items, load }
}

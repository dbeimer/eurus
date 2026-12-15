// LiveKit caps an RPC payload at 15 KiB. A long reply to the agent goes out as a ticket
// {ok, chunks, count}; the agent redeems each part with `rpcChunk {id, index}`.
// Mirror of `long_response` in eurus-agent/eurus/bootstrap/worker.py.

export const RPC_LIMIT = 14000 // bytes
const STORE_LIMIT = 8 // pending tickets kept at once

/** Split on character boundaries so each part encodes to at most `limit` bytes. */
export function chunkText(text: string, limit = RPC_LIMIT): string[] {
  const parts: string[] = []
  let part = ''
  let size = 0
  for (const char of text) {
    const width = new TextEncoder().encode(char).length
    if (size + width > limit) {
      parts.push(part)
      part = ''
      size = 0
    }
    part += char
    size += width
  }
  parts.push(part)
  return parts
}

export function longResponse(text: string, store: Map<string, string[]>): string {
  if (new TextEncoder().encode(text).length <= RPC_LIMIT) return text
  while (store.size >= STORE_LIMIT) store.delete(store.keys().next().value as string) // oldest first
  const id = Math.random().toString(36).slice(2) + Date.now().toString(36)
  const parts = chunkText(text)
  store.set(id, parts)
  return JSON.stringify({ ok: true, chunks: id, count: parts.length })
}

/** Serve one part of a ticket; the last read forgets it. Empty string = unknown. */
export function redeemChunk(store: Map<string, string[]>, id: unknown, index: unknown): string {
  const parts = typeof id === 'string' ? store.get(id) : undefined
  if (!parts || typeof index !== 'number' || index < 0 || index >= parts.length) return ''
  if (index === parts.length - 1) store.delete(id as string)
  return parts[index]
}

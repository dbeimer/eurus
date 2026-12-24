// The `eurus-card` block an agent ends its turn with (eurus-agent docs/acp.md), split from its
// text so the card is drawn in its place.

export interface CardOption { id: string; label: string; effect?: string; recommended?: boolean; intent?: 'allow' | 'deny' | 'neutral' }
export interface EurusCard { kind: string; title: string; detail?: string; options: CardOption[] }
export interface CardSplit { before: string; card: EurusCard; after: string }

const BLOCK = /^```eurus-card[ \t]*\n([\s\S]*?)^```[ \t]*$/m

/** null without a complete block. One that cannot be read shows its text, like the host does. */
export function splitCard(text: string): CardSplit | null {
  const found = BLOCK.exec(text)
  if (!found) return null
  let data: Partial<EurusCard> | null = null
  try { data = JSON.parse(found[1]) } catch { /* shown as text */ }
  const card: EurusCard = data && typeof data.title === 'string'
    ? {
        kind: String(data.kind), title: data.title, detail: typeof data.detail === 'string' ? data.detail : undefined,
        options: (Array.isArray(data.options) ? data.options : []).filter((o) => o && (o.label || o.id))
          .map((o) => ({ ...o, id: o.id || o.label, label: o.label || o.id })),
      }
    : { kind: 'input', title: 'El agente pregunta', detail: found[1].trim(), options: [] }
  return { before: text.slice(0, found.index).trim(), card, after: text.slice(found.index + found[0].length).trim() }
}

/** What was chosen, from the message that answered a card (`reply_message` in the agent). */
export function answerOf(reply: string): string | null {
  if (!reply.includes('Respuesta a tu pregunta «')) return null
  const option = /^Opción elegida: (.*?)(?: \(`[^`]*`\))?\.$/m.exec(reply)?.[1]
  const words = /^Con estas palabras: (.*)$/m.exec(reply)?.[1]
  return [option, words].filter(Boolean).join(' — ') || null
}

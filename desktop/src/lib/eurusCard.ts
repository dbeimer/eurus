// The `eurus-card` block an agent ends its turn with (eurus-agent docs/acp.md), split from its
// text so the card is drawn in its place.

export interface CardOption { id: string; label: string; effect?: string; recommended?: boolean; intent?: 'allow' | 'deny' | 'neutral' }
/** An acceptance criterion as Eurus sends it, on a plan card or with its state in a task. */
export interface Criterion { text: string; command?: string | null; by_user?: boolean; state?: 'open' | 'claimed' | 'validated'; validated?: string | null }
/** Cards with fields (kind `form`): docs/acp.md, «Tarjetas con campos». */
export type CardValue = string | number | boolean | string[] | CardRow[]
/** A row of a list (its one column is `text`) or a table: its id, that never changes, and its cells. */
export type CardRow = { id: string } & Record<string, string>
export interface CardColumn { id: string; label: string; options?: string[] }
/** Parts that are only shown: they have no number, no value and never hold the card back. */
const SHOWN = ['note', 'image', 'audio', 'progress', 'checklist', 'flashcards'] as const
export type ShownType = typeof SHOWN[number]
export interface CardPart {
  id: string; label: string
  type: 'one' | 'multi' | 'text' | 'slider' | 'yesno' | 'list' | 'table' | 'order' | 'compare' | 'match' | ShownType
  /** How much of a row it wants; whole without it. */
  span?: 'half' | 'third'
  /** Parts in a row with the same name stack in one column. */
  column?: string
  columns?: CardColumn[]
  /** Of `compare`: `{option: {fact: text}}`. */
  facts?: Record<string, Record<string, string>>
  /** Of what is only shown: a note's text, a file, how far it goes (of `max`) and the task of a checklist. */
  text?: string; path?: string; value?: unknown; task?: string
  /** Of a field that can be corrected: the right answer, other ways of writing it and why. The open
   *  card never shows them: they are read in the history, once it is sent. */
  answer?: CardValue; accept?: string[]; why?: string
  /** Of `match`: what is joined to one of the options each; the value follows their order. */
  items?: string[]
  /** Of images in a row, drawn as one carousel (set when drawn). */
  shots?: CardPart[]
  /** Of `flashcards`: what each one asks and what it hides. */
  cards?: { front: string; back: string }[]
  options?: string[]; /** Of `one` and `multi`: the local image of each option that has one. */ images?: Record<string, string>; min?: number; max?: number; step?: number; optional?: boolean; hint?: string
}
export interface CardOp { op: 'set' | 'add' | 'move' | 'remove' | 'select' | 'undo'; at?: string; value?: CardValue | Record<string, string> | null; before?: string; after?: string }
/** What the ACP host holds of an open one. */
export interface CardForm { rev: number; values: Record<string, CardValue>; selected?: string | null; history?: { by: string }[] }
/** Changes made here that the host has not shown back yet; `rev`: the version that has them. */
export type CardDrafts = Record<string, { value: CardValue; rev?: number }>
export interface EurusCard { parts?: CardPart[]; send?: string; kind: string; title: string; detail?: string; options: CardOption[]; criteria?: Criterion[]; models?: ModelOffer['models']; model?: string; model_reason?: string }
/** What a session can work with: the models its agent offers, the one in use and the proposal. */
export interface ModelOffer { models: { id: string; name: string }[]; current?: string | null; proposed?: string | null; reason?: string | null }
export interface CardSplit { before: string; card: EurusCard; after: string }

/** The values to draw: the host's, with this window's own changes on top until they come back. */
export function shownValues(form: CardForm, drafts: CardDrafts): Record<string, CardValue> {
  const values = { ...form.values }
  for (const [id, d] of Object.entries(drafts)) if (d.rev === undefined || d.rev > form.rev) values[id] = d.value
  return values
}

export const isShown = (part: Pick<CardPart, 'type'>): boolean => (SHOWN as readonly string[]).includes(part.type)

/** An item taken to another place of its list: how it is left, and the operation that says it (always
 *  next to another one, never a position). Null if it stays. `name`: how the host knows each item. */
export function moveItem<T>(part: string, items: T[], from: number, to: number, name: (item: T) => string): { items: T[]; op: CardOp } | null {
  if (from === to || items[from] === undefined || items[to] === undefined) return null
  const left = items.filter((_, i) => i !== from)
  left.splice(to, 0, items[from])
  return { items: left, op: { op: 'move', at: `${part}.${name(items[from])}`, [to < from ? 'before' : 'after']: name(items[to]) } }
}

/** The parts that must be answered and are not (as `cards.missing` in the agent). */
export const missingParts = (parts: CardPart[], values: Record<string, CardValue>): string[] =>
  parts.filter((p) => !isShown(p) && !p.optional && (values[p.id] === undefined || values[p.id] === '' || (Array.isArray(values[p.id]) && !(values[p.id] as unknown[]).length) || (p.type === 'match' && (values[p.id] as unknown[]).includes('')))).map((p) => p.id)

/** A part as it was written, read as the host reads it: names for options and items, rows with
 *  their id, columns with theirs. */
function writtenPart(p: any, i: number): CardPart {
  const name = (o: any) => String(o?.label ?? o?.id ?? o)
  const part: CardPart = { ...p, id: String(p.id || p.label || i), label: String(p.label || (isShown(p) ? '' : p.id || '')) }
  // An agent wrote it: what is not the list it should be is dropped, or drawing it would throw.
  for (const key of ['options', 'items', 'cards', 'columns', 'accept'] as const) if (!Array.isArray(part[key])) delete part[key]
  // Local files only: a remote image would be asked for on drawing, taking what its address says.
  const local = (path: unknown) => (/^~?\//.test(String(path)) ? String(path) : '')
  if (p.type === 'image' || p.type === 'audio') part.path = local(p.path || p.src || '') // `src` is how HTML says it
  if (Array.isArray(p.options)) {
    part.options = p.options.map(name)
    const images = p.options.flatMap((o: any) => (local(o?.image) ? [[name(o), local(o.image)]] : []))
    if (images.length) part.images = Object.fromEntries(images)
    const facts = p.options.flatMap((o: any) => (o?.facts ? [[name(o), o.facts]] : []))
    if (facts.length) part.facts = Object.fromEntries(facts)
  }
  if (Array.isArray(p.items)) part.items = p.items.map(name)
  if (p.type === 'list' || p.type === 'table') {
    const columns: CardColumn[] = p.type === 'list' ? [{ id: 'text', label: '' }]
      : (Array.isArray(p.columns) ? p.columns : []).slice(0, 6).map((c: any) => ({ id: String(c?.id || name(c)), label: name(c), ...(Array.isArray(c?.options) ? { options: c.options.map(name) } : {}) }))
    const rows = p.rows ?? p.value ?? (p.type === 'list' ? p.items : undefined)
    part.columns = columns
    part.value = (Array.isArray(rows) ? rows : []).slice(0, 50).map((r: any, n: number) => {
      const cells = columns.map((c, k) => [c.id, String((Array.isArray(r) ? r[k] : typeof r === 'object' && r ? r[c.id] : k ? '' : r) ?? '')])
      return { ...Object.fromEntries(cells), id: String(n) }
    })
  }
  return part
}

/** What is drawn in the place of a part that cannot be read: it is never left out in silence. */
const unread = (p: any, i: number, text = 'No se pudo leer esta parte.'): CardPart =>
  ({ id: String(i), label: String(p?.label || ''), type: 'note', text, span: p?.span, column: p?.column })

/** The parts of an `info` card, as an agent wrote them, lists and tables with their rows in
 *  `value`. */
export function infoParts(raw: unknown): CardPart[] {
  if (!Array.isArray(raw)) return raw ? [unread(null, 0)] : []
  const parts = raw.slice(0, 12).map((p, i): CardPart => {
    if (!p || !(isShown(p) || p.type === 'list' || p.type === 'table')) return unread(p, i)
    const part = writtenPart({ ...p, id: p.id || String(i) }, i)
    if (p.type === 'flashcards') {
      const cards = (Array.isArray(p.cards) ? p.cards : []).slice(0, 50).filter((c: any) => c?.front && c?.back)
        .map((c: any) => ({ front: String(c.front), back: String(c.back) }))
      return cards.length ? { ...part, cards } : unread(p, i)
    }
    if (p.type === 'note') return typeof p.text === 'string' && p.text.trim() ? part : unread(p, i)
    if (isShown(p)) return part
    const written = (part.value as CardRow[]).some((r) => part.columns!.some((c) => r[c.id]))
    return written ? part : unread(p, i)
  })
  return raw.length > 12 ? [...parts, unread(null, 12, `Partes sin mostrar: ${raw.length - 12}.`)] : parts
}

const BLOCK = /^```eurus-card[ \t]*\n([\s\S]*?)^```[ \t]*$/m

const RESULT = /^```eurus-result[ \t]*\n([\s\S]*?)^```[ \t]*$/m
const RESULT_LABELS = [['changed', 'Cambió'], ['validated', 'Comprobado'], ['pending', 'Falta'], ['deviations', 'Desvíos']]

/** The `eurus-result` block a coding session ends with, drawn as an `info` card. Null if it cannot
 *  be read: it stays as code. */
function splitResult(text: string): CardSplit | null {
  const found = RESULT.exec(text)
  if (!found) return null
  let data: Record<string, unknown> | null = null
  try { data = JSON.parse(found[1]) } catch { /* shown as code */ }
  if (!data?.changed) return null
  const parts = infoParts(RESULT_LABELS.flatMap(([id, label]) => {
    const said = data[id]
    if (!said || (Array.isArray(said) && !said.length)) return []
    return [Array.isArray(said) ? { id, label, type: 'list', rows: said } : { id, label, type: 'note', text: String(said) }]
  }))
  return { before: text.slice(0, found.index).trim(), card: { kind: 'info', title: 'Resultado', options: [], parts }, after: text.slice(found.index + found[0].length).trim() }
}

/** null without a complete block. One that cannot be read shows its text, like the host does. */
export function splitCard(text: string): CardSplit | null {
  const found = BLOCK.exec(text)
  if (!found) return splitResult(text)
  let data: Partial<EurusCard> | null = null
  try { data = JSON.parse(found[1]) } catch { /* shown as text */ }
  const card: EurusCard = data && typeof data.title === 'string'
    ? {
        kind: String(data.kind), title: data.title, detail: typeof data.detail === 'string' ? data.detail : undefined,
        options: (Array.isArray(data.options) ? data.options : []).filter((o) => o && (o.label || o.id))
          .map((o) => ({ ...o, id: o.id || o.label, label: o.label || o.id })),
        // In the history only: the open one comes from the host, already read and repaired.
        send: typeof data.send === 'string' ? data.send : undefined,
        parts: data.kind === 'info' ? infoParts(data.parts) : data.kind === 'form' && Array.isArray(data.parts) ? data.parts.filter((p) => p && (p.label || p.id || isShown(p))).map(writtenPart) : undefined,
        criteria: (Array.isArray(data.criteria) ? data.criteria : []).filter((c) => c && typeof c.text === 'string')
          .map((c) => ({ text: c.text, command: typeof c.command === 'string' ? c.command : undefined, by_user: c.by_user === true })),
      }
    : { kind: 'input', title: 'El agente pregunta', detail: found[1].trim(), options: [] }
  return { before: text.slice(0, found.index).trim(), card, after: text.slice(found.index + found[0].length).trim() }
}

/** The last complete `info` card of a text: the one the voice mode shows. */
export function lastInfoCard(text: string): EurusCard | null {
  const split = splitCard(text)
  if (!split) return null
  return lastInfoCard(split.after) ?? (split.card.kind === 'info' ? split.card : null)
}

/** The finished objects of the list under `key` in JSON that is still being written, and the text
 *  of the one that is not. */
function written(json: string, key: string): { done: unknown[]; open: string } {
  const start = new RegExp(`"${key}"\\s*:\\s*\\[`).exec(json)
  const done: unknown[] = []
  let depth = 0, from = -1, text = false
  for (let i = start ? start.index + start[0].length : json.length; i < json.length; i++) {
    const c = json[i]
    if (text) { if (c === '\\') i++; else if (c === '"') text = false }
    else if (c === '"') text = true
    else if (c === '{' || c === '[') { if (!depth++) from = i }
    else if (c === '}' || c === ']') {
      if (!depth) break // the list closed
      if (!--depth) { try { done.push(JSON.parse(json.slice(from, i + 1))) } catch { /* not drawn */ } from = -1 }
    }
  }
  return { done, open: depth ? json.slice(from) : '' }
}

/** A card whose block is still arriving: what is complete of it, read like a finished one, and the
 *  type of the part being written (empty while unknown). Null without an open block. */
export function partialCard(text: string): { before: string; card: EurusCard; next: string } | null {
  const open = /^```eurus-card[ \t]*\n/m.exec(text)
  if (!open || BLOCK.test(text)) return null
  const body = text.slice(open.index + open[0].length)
  const head = body.split(/"(?:parts|options)"\s*:/)[0]
  const string = (key: string) => {
    const found = new RegExp(`"${key}"\\s*:\\s*("(?:[^"\\\\]|\\\\.)*")`).exec(head)
    try { return found ? String(JSON.parse(found[1])) : '' } catch { return '' }
  }
  const parts = written(body, 'parts')
  const data = { kind: string('kind'), title: string('title'), detail: string('detail') || undefined,
    parts: parts.done, options: /"parts"\s*:/.test(body) ? [] : written(body, 'options').done }
  const card = splitCard('```eurus-card\n' + JSON.stringify(data) + '\n```')!.card
  return { before: text.slice(0, open.index).trim(), card, next: /"type"\s*:\s*"(\w+)"/.exec(parts.open)?.[1] ?? '' }
}

/** The models of a card that starts code; the one it proposes comes with its reason. */
export const modelOffer = (card?: Pick<EurusCard, 'models' | 'model' | 'model_reason'>): ModelOffer | undefined =>
  card?.models && card.models.length > 1
    ? { models: card.models, [card.model_reason ? 'proposed' : 'current']: card.model, reason: card.model_reason } : undefined

type SentPart = { id: string; label: string; value: CardValue | null }
/** The parts of a sent form, from the message that answered it. */
function sentParts(reply: string): SentPart[] | null {
  const sent = reply.includes('Respuesta a tu pregunta «') ? /^Tarjeta enviada: (\[.*\])$/m.exec(reply)?.[1] : undefined
  if (!sent) return null
  try { return JSON.parse(sent) as SentPart[] } catch { return null }
}

/** What a sent form carried, by part. */
export function sentOf(reply: string): Record<string, CardValue> | null {
  const parts = sentParts(reply)
  return parts && Object.fromEntries(parts.filter((p) => p.value !== null).map((p) => [p.id, p.value!]))
}

/** A value as it is read. */
export const saidValue = (v: CardValue): string => {
  const row = (r: string | CardRow) => (typeof r === 'string' ? r : Object.entries(r).filter(([k, x]) => k !== 'id' && x).map(([, x]) => x).join(' – '))
  return Array.isArray(v) ? v.map(row).join(', ') : v === true ? 'Sí' : v === false ? 'No' : String(v)
}

/** Whether what was sent is right; null when the part says no answer. Case, spaces and the final
 *  mark do not count, nor the order of what is chosen among many. */
export function isRight(part: CardPart, value: CardValue | undefined): boolean | null {
  if (part.answer === undefined) return null
  const plain = (v: unknown) => String(v).trim().toLowerCase().replace(/[’]/g, "'").replace(/\s+/g, ' ').replace(/[.!?]+$/, '')
  if (value === undefined) return false
  if (part.type === 'multi') {
    const all = (v: unknown) => (Array.isArray(v) ? v : [v]).map(plain).sort().join('\n')
    return all(value) === all(part.answer)
  }
  return [part.answer, ...(part.accept ?? [])].some((a) => plain(saidValue(a as CardValue)) === plain(saidValue(value)))
}

export const CANCELLED = 'Cancelada'

/** The message is a card's answer and nothing typed with it: hiding it loses nothing. */
export const onlyAnswer = (reply: string): boolean =>
  reply.split('Respuesta a tu pregunta «').length === 2 && /(qué entendiste y sigue|canceló la tarjeta sin responderla)\.$/.test(reply.trim())

/** What was chosen, from the message that answered a card (`reply_message` in the agent). */
export function answerOf(reply: string): string | null {
  if (!reply.includes('Respuesta a tu pregunta «')) return null
  const parts = sentParts(reply) // unreadable ones are told as any other answer
  if (parts) return parts.filter((p) => p.value !== null && p.value !== '').map((p) => `${p.label}: ${saidValue(p.value!)}`).join(' · ') || 'Enviada'
  if (/: el usuario canceló la tarjeta sin responderla\.$/m.test(reply)) return CANCELLED
  const option = /^Opción elegida: (.*?)(?: \(`[^`]*`\))?\.$/m.exec(reply)?.[1]
  const words = /^Con estas palabras: (.*)$/m.exec(reply)?.[1]
  return [option, words].filter(Boolean).join(' — ') || null
}

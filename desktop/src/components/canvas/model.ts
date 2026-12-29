// Pure transformations over an Excalidraw element list (add-architecture-canvas D5).
// No Excalidraw import: these run under `node` in model.check.ts. `ops.ts` wraps them with the API.
import { freeId } from '../../lib/freeId.ts'

export type Box = { x: number; y: number; width: number; height: number }
export type Binding = { elementId: string; focus: number; gap: number }
export type El = Box & {
  id: string
  type: string
  isDeleted?: boolean
  version?: number
  versionNonce?: number
  updated?: number
  boundElements?: readonly { id: string; type: string }[] | null
  containerId?: string | null
  text?: string
  originalText?: string
  points?: readonly (readonly [number, number])[]
  startBinding?: Binding | null
  endBinding?: Binding | null
  strokeStyle?: string
  strokeColor?: string
  backgroundColor?: string
  link?: string | null
  customData?: Record<string, any>
  [k: string]: any
}
export type EurusData = { id?: string; kind?: string; ref?: string }
export type Result = { elements: El[]; selected: string[]; changed: string[] }

export class CanvasError extends Error {
  code: 'not_found' | 'ambiguous' | 'bad_args'
  detail: Record<string, unknown>
  constructor(code: CanvasError['code'], detail: Record<string, unknown> = {}) {
    super(code)
    this.code = code
    this.detail = detail
  }
}

const GAP = 4
const live = (e: El) => !e.isDeleted
export const isArrow = (e: El) => e.type === 'arrow' || e.type === 'line'
export const isNode = (e: El) => live(e) && !isArrow(e) && !(e.type === 'text' && e.containerId) && e.type !== 'selection'
export const eurus = (e: El): EurusData => e.customData?.eurus ?? {}
const norm = (s: string) => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim().replace(/\s+/g, ' ')

/** Visible text of a node: its bound text, or its own if it is a text element. */
export function label(els: El[], e: El): string {
  if (e.type === 'text') return e.text ?? ''
  const t = e.boundElements?.find((b) => b.type === 'text')
  const te = t && els.find((x) => x.id === t.id && live(x))
  return te?.text ?? ''
}

/** The Eurus id, else the Excalidraw id. */
export const publicId = (e: El) => eurus(e).id ?? e.id

export function bump(e: El, patch: Partial<El>): El {
  return { ...e, ...patch, version: (e.version ?? 0) + 1, versionNonce: Math.floor(Math.random() * 2 ** 31), updated: Date.now() }
}

/** Ref → element id: Eurus id, then Excalidraw id, then normalized text. */
export function resolve(els: El[], ref: string): string {
  const all = els.filter(live)
  const byEurus = all.filter((e) => eurus(e).id === ref)
  if (byEurus.length === 1) return byEurus[0].id
  const byId = all.find((e) => e.id === ref)
  if (byId) return byId.id
  const n = norm(ref)
  const byText = all.filter((e) => (isNode(e) || isArrow(e)) && norm(label(els, e) || eurus(e).id || '') === n)
  if (byText.length === 1) return byText[0].id
  if (byText.length > 1 || byEurus.length > 1) {
    const c = byText.length > 1 ? byText : byEurus
    throw new CanvasError('ambiguous', { ref, candidates: c.map((e) => ({ id: publicId(e), label: label(els, e) })) })
  }
  throw new CanvasError('not_found', { ref })
}

export const resolveAll = (els: El[], refs: string[]) => [...new Set(refs.map((r) => resolve(els, r)))]

/** Readable, unique Eurus id from a label: "API Gateway" → "api-gateway", then "-2", "-3"… */
export function newId(els: El[], text: string): string {
  const base = norm(text).replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'el'
  const taken = new Set(els.flatMap((e) => [e.id, eurus(e).id]))
  return freeId(base, (id) => taken.has(id))
}

const center = (b: Box) => ({ x: b.x + b.width / 2, y: b.y + b.height / 2 })

/** Point on the border of `b` (plus GAP) along the line from its center toward `p`. */
export function edgePoint(b: Box, p: { x: number; y: number }) {
  const c = center(b)
  const dx = p.x - c.x
  const dy = p.y - c.y
  if (!dx && !dy) return c
  const t = Math.min(dx ? (b.width / 2 + GAP) / Math.abs(dx) : Infinity, dy ? (b.height / 2 + GAP) / Math.abs(dy) : Infinity)
  return { x: c.x + dx * t, y: c.y + dy * t }
}

/** Straight arrow between the borders of the bound shapes. ponytail: bends are dropped; elbow routing if users miss it. */
function routeArrow(byId: Map<string, El>, a: El): El {
  const pts = a.points ?? [[0, 0], [0, 0]]
  const last = pts[pts.length - 1]
  const s = a.startBinding && byId.get(a.startBinding.elementId)
  const t = a.endBinding && byId.get(a.endBinding.elementId)
  let p0 = { x: a.x, y: a.y }
  let p1 = { x: a.x + last[0], y: a.y + last[1] }
  if (s) p0 = edgePoint(s, t ? center(t) : p1)
  if (t) p1 = edgePoint(t, s ? center(s) : p0)
  return bump(a, { x: p0.x, y: p0.y, points: [[0, 0], [p1.x - p0.x, p1.y - p0.y]], width: Math.abs(p1.x - p0.x), height: Math.abs(p1.y - p0.y) })
}

function arrowsOf(els: El[], ids: Set<string>) {
  return els.filter((e) => live(e) && isArrow(e) && (ids.has(e.startBinding?.elementId ?? '') || ids.has(e.endBinding?.elementId ?? '')))
}

function finish(els: El[], replaced: Map<string, El>, selected: string[], added: El[] = []): Result {
  const elements = els.map((e) => replaced.get(e.id) ?? e).concat(added)
  return { elements, selected, changed: [...replaced.keys(), ...added.map((e) => e.id)] }
}

export type MoveArgs = { dx?: number; dy?: number; to?: { x: number; y: number }; align?: 'left' | 'right' | 'top' | 'bottom' | 'row' | 'column' }

export function move(els: El[], ids: string[], args: MoveArgs): Result {
  const nodes = ids.map((id) => els.find((e) => e.id === id)!).filter((e) => e && !isArrow(e))
  if (!nodes.length) throw new CanvasError('bad_args', { reason: 'no shapes to move' })
  const delta = new Map<string, { dx: number; dy: number }>()
  if (args.align) {
    const minX = Math.min(...nodes.map((n) => n.x))
    const minY = Math.min(...nodes.map((n) => n.y))
    const maxR = Math.max(...nodes.map((n) => n.x + n.width))
    const maxB = Math.max(...nodes.map((n) => n.y + n.height))
    const sorted = [...nodes].sort((a, b) => (args.align === 'column' ? a.y - b.y : a.x - b.x))
    let cursor = args.align === 'column' ? minY : minX
    for (const n of sorted) {
      let dx = 0
      let dy = 0
      if (args.align === 'left') dx = minX - n.x
      if (args.align === 'right') dx = maxR - n.x - n.width
      if (args.align === 'top') dy = minY - n.y
      if (args.align === 'bottom') dy = maxB - n.y - n.height
      if (args.align === 'row') { dx = cursor - n.x; dy = minY - n.y; cursor += n.width + 60 }
      if (args.align === 'column') { dy = cursor - n.y; dx = minX - n.x; cursor += n.height + 60 }
      delta.set(n.id, { dx, dy })
    }
  } else {
    const d = args.to ? { dx: args.to.x - nodes[0].x, dy: args.to.y - nodes[0].y } : { dx: args.dx ?? 0, dy: args.dy ?? 0 }
    for (const n of nodes) delta.set(n.id, d)
  }
  const replaced = new Map<string, El>()
  for (const e of els) {
    const d = delta.get(e.id) ?? (e.containerId ? delta.get(e.containerId) : undefined)
    if (d && (d.dx || d.dy)) replaced.set(e.id, bump(e, { x: e.x + d.dx, y: e.y + d.dy }))
  }
  const byId = new Map(els.map((e) => [e.id, replaced.get(e.id) ?? e]))
  for (const a of arrowsOf(els, new Set(delta.keys()))) replaced.set(a.id, routeArrow(byId, a))
  return finish(els, replaced, nodes.map((n) => n.id))
}

const addBound = (e: El, id: string, type = 'arrow') =>
  bump(e, { boundElements: [...(e.boundElements ?? []).filter((b) => b.id !== id), { id, type }] })
const dropBound = (e: El, ids: Set<string>) => bump(e, { boundElements: (e.boundElements ?? []).filter((b) => !ids.has(b.id)) })

function baseElement(id: string, type: string, x: number, y: number): El {
  return {
    id, type, x, y, width: 0, height: 0, angle: 0, strokeColor: '#1e1e1e', backgroundColor: 'transparent',
    fillStyle: 'solid', strokeWidth: 2, strokeStyle: 'solid', roughness: 1, opacity: 100, groupIds: [], frameId: null,
    index: null, roundness: null, seed: Math.floor(Math.random() * 2 ** 31), version: 1, versionNonce: 0,
    isDeleted: false, boundElements: null, updated: Date.now(), link: null, locked: false,
  }
}

function newArrow(byId: Map<string, El>, id: string, from: string, to: string, style?: string): El {
  const a: El = {
    ...baseElement(id, 'arrow', 0, 0), roundness: { type: 2 }, strokeStyle: style === 'dashed' ? 'dashed' : 'solid',
    points: [[0, 0], [1, 1]], lastCommittedPoint: null, startArrowhead: null, endArrowhead: 'arrow', elbowed: false,
    startBinding: { elementId: from, focus: 0, gap: GAP }, endBinding: { elementId: to, focus: 0, gap: GAP },
  }
  return routeArrow(byId, a)
}

function newLabel(id: string, arrow: El, text: string): El {
  const fontSize = 16
  const width = text.length * fontSize * 0.6 // ponytail: estimated; Excalidraw re-measures on the next edit
  return {
    ...baseElement(id, 'text', arrow.x + arrow.width / 2 - width / 2, arrow.y + arrow.height / 2 - 10),
    width, height: fontSize * 1.25, text, originalText: text, fontSize, fontFamily: 5, textAlign: 'center',
    verticalAlign: 'middle', containerId: arrow.id, autoResize: true, lineHeight: 1.25,
  }
}

export type ConnectArgs = { from?: string[]; to?: string[]; label?: string; style?: 'solid' | 'dashed'; reconnect?: string }

/** `from`/`to` are resolved element ids. */
export function connect(els: El[], args: ConnectArgs): Result {
  const replaced = new Map<string, El>()
  const get = (id: string) => replaced.get(id) ?? els.find((e) => e.id === id)!
  const byId = () => new Map(els.map((e) => [e.id, get(e.id)]))
  if (args.reconnect) {
    const a = get(args.reconnect)
    if (!a || !isArrow(a)) throw new CanvasError('not_found', { ref: args.reconnect })
    const end = args.to?.[0] ? 'endBinding' : args.from?.[0] ? 'startBinding' : null
    if (!end) throw new CanvasError('bad_args', { reason: 'reconnect needs from or to' })
    const target = (end === 'endBinding' ? args.to! : args.from!)[0]
    const old = a[end]?.elementId
    if (old && old !== target) replaced.set(old, dropBound(get(old), new Set([a.id])))
    replaced.set(target, addBound(get(target), a.id))
    replaced.set(a.id, { ...a, [end]: { elementId: target, focus: 0, gap: GAP } })
    replaced.set(a.id, routeArrow(byId(), get(a.id)))
    return finish(els, replaced, [a.id])
  }
  const from = args.from ?? []
  const to = args.to ?? []
  if (!from.length || !to.length) throw new CanvasError('bad_args', { reason: 'from and to are required' })
  const added: El[] = []
  const result: string[] = []
  for (const f of from) for (const t of to) {
    if (f === t) continue
    const dup = els.find((e) => live(e) && isArrow(e) && e.startBinding?.elementId === f && e.endBinding?.elementId === t)
    if (dup) { result.push(dup.id); continue }
    const id = newId([...els, ...added], `${publicId(get(f))}-${publicId(get(t))}`)
    const a = newArrow(byId(), id, f, t, args.style)
    added.push(a)
    replaced.set(f, addBound(get(f), id))
    replaced.set(t, addBound(get(t), id))
    if (args.label) {
      const l = newLabel(`${id}-label`, a, args.label)
      added[added.length - 1] = { ...a, boundElements: [{ id: l.id, type: 'text' }] }
      added.push(l)
    }
    result.push(id)
  }
  return finish(els, replaced, result, added)
}

/** Deletes arrows and their labels, cleaning `boundElements` on the shapes. */
function deleteArrows(els: El[], arrowIds: Set<string>, extra: Set<string> = new Set()): Result {
  const gone = new Set([...arrowIds, ...extra])
  for (const e of els) if (e.containerId && gone.has(e.containerId)) gone.add(e.id)
  const replaced = new Map<string, El>()
  for (const e of els) {
    if (!live(e)) continue
    if (gone.has(e.id)) replaced.set(e.id, bump(e, { isDeleted: true }))
    else if (e.boundElements?.some((b) => gone.has(b.id))) replaced.set(e.id, dropBound(e, gone))
    else if (isArrow(e) && (gone.has(e.startBinding?.elementId ?? '') || gone.has(e.endBinding?.elementId ?? ''))) {
      replaced.set(e.id, bump(e, {
        startBinding: gone.has(e.startBinding?.elementId ?? '') ? null : e.startBinding,
        endBinding: gone.has(e.endBinding?.elementId ?? '') ? null : e.endBinding,
      }))
    }
  }
  return { ...finish(els, replaced, []), changed: [...gone] }
}

export type DisconnectArgs = { ids?: string[]; pairs?: [string, string][]; nodes?: string[] }

/** All refs already resolved to element ids. Pairs match either direction. */
export function disconnect(els: El[], args: DisconnectArgs): Result & { removed: string[] } {
  const arrows = els.filter((e) => live(e) && isArrow(e))
  const ends = (a: El) => [a.startBinding?.elementId, a.endBinding?.elementId]
  const hit = new Set<string>(args.ids ?? [])
  for (const [f, t] of args.pairs ?? []) for (const a of arrows) {
    const [s, e] = ends(a)
    if ((s === f && e === t) || (s === t && e === f)) hit.add(a.id)
  }
  const nodes = new Set(args.nodes ?? [])
  for (const a of arrowsOf(els, nodes)) hit.add(a.id)
  if (!hit.size) throw new CanvasError('not_found', { reason: 'no matching arrows' })
  const r = deleteArrows(els, hit)
  return { ...r, removed: [...hit] }
}

/** Deletes elements, their bound texts and every arrow bound to them. */
export function remove(els: El[], ids: string[]): Result {
  const set = new Set(ids)
  return deleteArrows(els, new Set(arrowsOf(els, set).map((a) => a.id)), set)
}

export type EditPatch = { text?: string; kind?: string; ref?: string | null; id?: string; strokeColor?: string; backgroundColor?: string }

const isUrl = (r: string) => /^https?:/.test(r)
/** Native `link` mirror of a ref: URLs as is, the rest as an `eurus:` link that onLinkOpen intercepts. */
export const linkFor = (ref: string | null | undefined) => (!ref ? null : isUrl(ref) ? ref : `eurus:${ref}`)

export function edit(els: El[], ids: string[], patch: EditPatch): Result {
  const replaced = new Map<string, El>()
  for (const id of ids) {
    const e = els.find((x) => x.id === id)!
    const p: Partial<El> = {}
    if (patch.strokeColor) p.strokeColor = patch.strokeColor
    if (patch.backgroundColor) p.backgroundColor = patch.backgroundColor
    if (patch.kind !== undefined || patch.ref !== undefined || patch.id !== undefined) {
      const data: EurusData = { ...eurus(e) }
      if (patch.kind !== undefined) data.kind = patch.kind
      if (patch.id !== undefined) data.id = patch.id
      if (patch.ref !== undefined) {
        if (patch.ref) data.ref = patch.ref
        else delete data.ref
        p.link = linkFor(patch.ref)
      }
      p.customData = { ...e.customData, eurus: data }
    }
    replaced.set(id, bump(e, p))
    if (patch.text !== undefined) {
      const t = e.type === 'text' ? e : els.find((x) => live(x) && x.containerId === id)
      if (t) replaced.set(t.id, bump(replaced.get(t.id) ?? t, { text: patch.text, originalText: patch.text }))
    }
  }
  return finish(els, replaced, ids)
}

export type SelectMode = 'replace' | 'add' | 'remove' | 'clear'
export function select(current: string[], ids: string[], mode: SelectMode): string[] {
  if (mode === 'clear') return []
  if (mode === 'add') return [...new Set([...current, ...ids])]
  if (mode === 'remove') return current.filter((id) => !ids.includes(id))
  return ids
}

/** Which element is under a scene point: the smallest shape containing it, else an arrow within 8 px. */
export function hit(els: El[], p: { x: number; y: number }): El | null {
  const inside = els.filter((e) => isNode(e) && p.x >= e.x && p.x <= e.x + e.width && p.y >= e.y && p.y <= e.y + e.height)
  if (inside.length) return inside.reduce((a, b) => (a.width * a.height <= b.width * b.height ? a : b))
  for (const a of els.filter((e) => live(e) && isArrow(e))) {
    const pts = a.points ?? []
    for (let i = 1; i < pts.length; i++) {
      const [x1, y1] = [a.x + pts[i - 1][0], a.y + pts[i - 1][1]]
      const [x2, y2] = [a.x + pts[i][0], a.y + pts[i][1]]
      const len2 = (x2 - x1) ** 2 + (y2 - y1) ** 2 || 1
      const t = Math.max(0, Math.min(1, ((p.x - x1) * (x2 - x1) + (p.y - y1) * (y2 - y1)) / len2))
      if (Math.hypot(p.x - (x1 + t * (x2 - x1)), p.y - (y1 + t * (y2 - y1))) <= 8) return a
    }
  }
  return null
}

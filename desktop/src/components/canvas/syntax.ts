// The short, Mermaid-like syntax of the canvas (add-architecture-canvas D4). Pure: runs under node.
// Writing: `parse` + `plan` split lines into updates of existing ids (no move) and new pieces; `ops.ts`
// lays out the new ones with mermaid-to-excalidraw (`toMermaid`). Reading: `summarize`.

import { eurus, isArrow, isNode, label, publicId, type El } from './model.ts'

export type Shape = 'box' | 'round' | 'circle' | 'diamond' | 'db'
export type NodeDecl = { id: string; label?: string; shape?: Shape; kind?: string }
export type EdgeDecl = { from: string; to: string; label?: string; style: 'solid' | 'dashed' }
export type Parsed = { direction: string; nodes: Map<string, NodeDecl>; edges: EdgeDecl[]; refs: Map<string, string>; deletes: string[] }

const SHAPES: [RegExp, Shape][] = [
  [/^\[\((.*)\)\]$/, 'db'],
  [/^\(\((.*)\)\)$/, 'circle'],
  [/^\((.*)\)$/, 'round'],
  [/^\{(.*)\}$/, 'diamond'],
  [/^\[(.*)\]$/, 'box'],
]
const NODE = /^([\p{L}\p{N}_-]+)(\[\(.*?\)\]|\(\(.*?\)\)|\(.*?\)|\{.*?\}|\[.*?\])?(?::::([\p{L}\p{N}_-]+))?$/u
const EDGE = /^(.+?)\s*(-->|-\.->|---)\s*(?:\|([^|]*)\|\s*)?(.+)$/

function node(raw: string, p: Parsed): string {
  const m = NODE.exec(raw.trim())
  if (!m) throw new Error(`línea no válida: ${raw}`)
  const [, id, body, kind] = m
  const prev = p.nodes.get(id) ?? { id }
  if (body) {
    const [re, shape] = SHAPES.find(([re]) => re.test(body))!
    prev.label = re.exec(body)![1].replace(/^"|"$/g, '')
    prev.shape = shape
  }
  if (kind) prev.kind = kind
  p.nodes.set(id, prev)
  return id
}

export function parse(text: string): Parsed {
  const p: Parsed = { direction: 'LR', nodes: new Map(), edges: [], refs: new Map(), deletes: [] }
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    let m: RegExpExecArray | null
    if (!line || line === 'end' || line.startsWith('subgraph') || line.startsWith('classDef')) continue
    if ((m = /^(?:flowchart|graph)\s+(\w+)/.exec(line))) p.direction = m[1]
    else if ((m = /^%%\s*ref\s+(\S+)\s+(\S+)/.exec(line))) p.refs.set(m[1], m[2])
    else if (line.startsWith('%%')) continue
    else if ((m = /^-([\p{L}\p{N}_-]+)$/u.exec(line))) p.deletes.push(m[1])
    else if ((m = EDGE.exec(line))) {
      const from = node(m[1], p)
      const to = node(m[4], p)
      p.edges.push({ from, to, label: m[3]?.trim() || undefined, style: m[2] === '-.->' ? 'dashed' : 'solid' })
    } else node(line, p)
  }
  return p
}

export type Plan = {
  updates: { id: string; text?: string; kind?: string; ref?: string }[] // element ids
  created: NodeDecl[]
  inner: EdgeDecl[] // both ends new: mermaid lays them out
  connects: EdgeDecl[] // an end exists: model.connect after the new ones land
  deletes: string[] // element ids
}

/** Existing pieces are matched by Eurus id only: a line never moves or re-creates them. */
export function plan(p: Parsed, els: El[]): Plan {
  const byEurus = new Map(els.filter((e) => !e.isDeleted && eurus(e).id).map((e) => [eurus(e).id!, e.id]))
  const exists = (id: string) => byEurus.has(id) || els.some((e) => !e.isDeleted && e.id === id)
  const elId = (id: string) => byEurus.get(id) ?? id
  const out: Plan = { updates: [], created: [], inner: [], connects: [], deletes: p.deletes.filter(exists).map(elId) }
  for (const n of p.nodes.values()) {
    if (p.deletes.includes(n.id)) continue
    if (exists(n.id)) {
      const u = { id: elId(n.id), text: n.label, kind: n.kind, ref: p.refs.get(n.id) }
      if (u.text !== undefined || u.kind || u.ref) out.updates.push(u)
    } else out.created.push(n)
  }
  for (const [id, ref] of p.refs) if (!p.nodes.has(id) && exists(id)) out.updates.push({ id: elId(id), ref })
  for (const e of p.edges) {
    if (exists(e.from) || exists(e.to)) out.connects.push({ ...e, from: elId(e.from), to: elId(e.to) })
    else out.inner.push(e)
  }
  return out
}

const WRAP: Record<Shape, [string, string]> = { box: ['[', ']'], round: ['(', ')'], circle: ['((', '))'], diamond: ['{', '}'], db: ['[(', ')]'] }
const quote = (s: string) => (/[()[\]{}|"]/.test(s) ? `"${s.replace(/"/g, "'")}"` : s)

/** Mermaid text for the new pieces only (classes and refs stay out: ops.ts sets customData). */
export function toMermaid(direction: string, nodes: NodeDecl[], edges: EdgeDecl[]): string {
  const lines = [`flowchart ${direction}`]
  for (const n of nodes) {
    const [a, b] = WRAP[n.shape ?? 'box']
    lines.push(`  ${n.id}${a}${quote(n.label ?? n.id)}${b}`)
  }
  for (const e of edges) lines.push(`  ${e.from} ${e.style === 'dashed' ? '-.->' : '-->'}${e.label ? `|${e.label}|` : ''} ${e.to}`)
  return lines.join('\n')
}

const SHAPE_OF: Record<string, Shape> = { rectangle: 'box', ellipse: 'circle', diamond: 'diamond' }

/** The scene in the same syntax: nodes, bound arrows, frames as subgraph, refs and a count of free drawing. */
export function summarize(els: El[]): string {
  const live = els.filter((e) => !e.isDeleted)
  const byId = new Map(live.map((e) => [e.id, e]))
  const lines = ['flowchart LR']
  const refs: string[] = []
  const nodeLine = (e: El) => {
    const d = eurus(e)
    // ponytail: shape comes from the element type, so `[(db)]` reads back as `[db]`; store the shape if that matters.
    const [a, b] = WRAP[SHAPE_OF[e.type] ?? 'box']
    if (d.ref) refs.push(`%% ref ${publicId(e)} ${d.ref}`)
    return `${publicId(e)}${a}${quote(label(els, e) || publicId(e))}${b}${d.kind ? `:::${d.kind}` : ''}`
  }
  const shapes = live.filter((e) => isNode(e) && ['rectangle', 'ellipse', 'diamond'].includes(e.type))
  const frames = live.filter((e) => e.type === 'frame' || e.type === 'magicframe')
  for (const f of frames) {
    lines.push(`  subgraph ${publicId(f)}[${quote(f.name ?? publicId(f))}]`)
    for (const e of shapes.filter((s) => s.frameId === f.id)) lines.push(`    ${nodeLine(e)}`)
    lines.push('  end')
  }
  for (const e of shapes.filter((s) => !frames.some((f) => f.id === s.frameId))) lines.push(`  ${nodeLine(e)}`)
  let loose = 0
  for (const a of live.filter(isArrow)) {
    const s = byId.get(a.startBinding?.elementId ?? '')
    const t = byId.get(a.endBinding?.elementId ?? '')
    if (!s || !t) { loose++; continue }
    const l = label(els, a)
    lines.push(`  ${publicId(s)} ${a.strokeStyle === 'dashed' ? '-.->' : '-->'}${l ? `|${l}|` : ''} ${publicId(t)}`)
  }
  const strokes = live.filter((e) => e.type === 'freedraw').length + loose
  const images = live.filter((e) => e.type === 'image').length
  const texts = live.filter((e) => e.type === 'text' && !e.containerId).length
  lines.push(...refs)
  if (strokes || images || texts) lines.push(`%% dibujos: ${strokes} trazos, ${images} imágenes, ${texts} textos sueltos`)
  return lines.join('\n')
}

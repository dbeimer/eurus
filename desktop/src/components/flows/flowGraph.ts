// Canvas ↔ `FLOW.md` frontmatter (add-agent-flows D10). Pure: no React, no xyflow import, so
// `node scripts/check-flow-graph.ts` runs it as is. The shapes are the subset of xyflow's
// Node/Edge the window uses.

export type Runner = 'acp' | 'llm' | 'shell' | 'judge' | 'eurus'
export type StageData = Record<string, unknown> & { id: string; run: Runner }
export type FlowData = Record<string, unknown> & { name: string; start?: string; stages?: StageData[] }

export interface GraphNode {
  id: string
  type: 'start' | 'stage'
  position: { x: number; y: number }
  data: { stage?: StageData } & Record<string, unknown>
  deletable?: boolean
}
// `ask`: a stage's doubts go to an `eurus` stage (on_question). One edge per asking stage: the
// answer always comes back to whoever asked, so it is not drawn.
export type Port = 'next' | 'ok' | 'fail' | 'ask'
export interface GraphEdge {
  id: string
  source: string
  sourceHandle: Port
  target: string
  targetHandle?: string
}

export const START = '__start'
const GAP_X = 280
const GAP_Y = 150

const edge = (source: string, port: Port, target: string): GraphEdge => ({
  id: `${source}:${port}`,
  source,
  sourceHandle: port,
  target,
  targetHandle: 'in',
})

/** Stage order by distance from `start` along next/on_fail; unreachable ones last. */
function depths(data: FlowData): Map<string, number> {
  const byId = new Map((data.stages ?? []).map((s) => [s.id, s]))
  const out = new Map<string, number>()
  const queue: [string, number][] = data.start ? [[data.start, 0]] : []
  while (queue.length) {
    const [id, d] = queue.shift()!
    const s = byId.get(id)
    if (!s || out.has(id)) continue
    out.set(id, d)
    for (const t of [s.next, s.on_fail]) if (typeof t === 'string') queue.push([t, d + 1])
  }
  let extra = Math.max(-1, ...out.values()) + 1
  for (const id of byId.keys()) if (!out.has(id)) out.set(id, extra++)
  return out
}

export function toGraph(data: FlowData): { nodes: GraphNode[]; edges: GraphEdge[] } {
  const stages = data.stages ?? []
  const depth = depths(data)
  const row = new Map<number, number>() // stages already placed per depth
  const nodes: GraphNode[] = stages.map((raw) => {
    const { ui, next: _n, on_fail: _f, on_question: _q, ...stage } = raw as StageData & { ui?: { x: number; y: number } }
    let position = ui && typeof ui.x === 'number' && typeof ui.y === 'number' ? { x: ui.x, y: ui.y } : null
    if (!position) {
      // ponytail: layered layout by BFS depth; overlapping hand-placed nodes are not avoided
      const d = depth.get(raw.id) ?? 0
      const i = row.get(d) ?? 0
      row.set(d, i + 1)
      position = { x: 240 + i * GAP_X, y: (d + 1) * GAP_Y }
    }
    return { id: raw.id, type: 'stage', position, data: { stage: stage as StageData } }
  })
  const first = nodes.find((n) => n.id === data.start) ?? nodes[0]
  const startPos = first ? { x: first.position.x, y: first.position.y - GAP_Y } : { x: 240, y: 0 }
  nodes.unshift({ id: START, type: 'start', position: startPos, data: {}, deletable: false })

  const ids = new Set(stages.map((s) => s.id))
  const edges: GraphEdge[] = []
  if (data.start && ids.has(data.start)) edges.push(edge(START, 'next', data.start))
  for (const s of stages) {
    if (typeof s.next === 'string' && ids.has(s.next)) edges.push(edge(s.id, 'ok', s.next))
    if (typeof s.on_fail === 'string' && ids.has(s.on_fail)) edges.push(edge(s.id, 'fail', s.on_fail))
    if (typeof s.on_question === 'string' && ids.has(s.on_question)) {
      edges.push({ ...edge(s.id, 'ask', s.on_question), targetHandle: 'ask-in' })
    }
  }
  return { nodes, edges }
}

const empty = (v: unknown) => v === undefined || v === null || v === '' || (Array.isArray(v) && v.length === 0)

/** The frontmatter to save: `base` (name, inputs, judge…) with start and stages from the canvas. */
export function fromGraph(base: FlowData, nodes: GraphNode[], edges: GraphEdge[]): FlowData {
  const out = (id: string, port: Port) => edges.find((e) => e.source === id && e.sourceHandle === port)?.target
  const stages: StageData[] = nodes
    .filter((n) => n.type === 'stage' && n.data.stage)
    .map((n) => {
      const stage: Record<string, unknown> = {}
      for (const [k, v] of Object.entries(n.data.stage!)) if (!empty(v)) stage[k] = v
      stage.id = n.id
      const next = out(n.id, 'ok')
      const onFail = out(n.id, 'fail')
      const ask = out(n.id, 'ask')
      if (next) stage.next = next
      if (onFail) stage.on_fail = onFail
      if (ask) stage.on_question = ask
      stage.ui = { x: Math.round(n.position.x), y: Math.round(n.position.y) }
      return stage as StageData
    })
  const { start: _s, stages: _st, ...rest } = base
  const start = out(START, 'next')
  return { ...rest, ...(start ? { start } : {}), stages } as FlowData
}

/** A port has at most one edge: connecting it again replaces the old one. No self-loops on start. */
export function connect(edges: GraphEdge[], c: { source: string | null; sourceHandle?: string | null; target: string | null }): GraphEdge[] {
  const port = (c.sourceHandle ?? (c.source === START ? 'next' : 'ok')) as Port
  if (!c.source || !c.target || c.target === START) return edges
  const added = port === 'ask' ? { ...edge(c.source, port, c.target), targetHandle: 'ask-in' } : edge(c.source, port, c.target)
  return [...edges.filter((e) => !(e.source === c.source && e.sourceHandle === port)), added]
}

/** Rename a stage everywhere on the canvas (node id and edge ends). */
export function rename(nodes: GraphNode[], edges: GraphEdge[], from: string, to: string) {
  const swap = (id: string) => (id === from ? to : id)
  return {
    nodes: nodes.map((n) => (n.id === from ? { ...n, id: to } : n)),
    edges: edges.map((e) => edge(swap(e.source), e.sourceHandle, swap(e.target))),
  }
}

/** A stage id not used yet: `llm`, `llm-2`, … */
export function freshId(nodes: GraphNode[], base: string): string {
  const used = new Set(nodes.map((n) => n.id))
  if (!used.has(base)) return base
  let i = 2
  while (used.has(`${base}-${i}`)) i++
  return `${base}-${i}`
}

/** Edges a run walked: consecutive stages of its trail joined by an edge (start edge included). */
export function walked(edges: GraphEdge[], trail: string[]): Set<string> {
  const steps: [string, string][] = trail.length ? [[START, trail[0]]] : []
  for (let i = 1; i < trail.length; i++) steps.push([trail[i - 1], trail[i]])
  return new Set(edges.filter((e) => steps.some(([a, b]) => e.source === a && e.target === b)).map((e) => e.id))
}

/** `/<flujo> <texto>` typed in Eurus' box → the launch request Eurus plans (D11); any other text,
 *  `/nada x` included, goes as is. */
export function asFlowCommand(text: string, flows: string[]): string {
  const m = /^\/([A-Za-z0-9_-]+)\s+([\s\S]+)$/.exec(text.trim())
  return m && flows.includes(m[1]) ? `Lanza el flujo ${m[1]}: ${m[2].trim()}` : text
}

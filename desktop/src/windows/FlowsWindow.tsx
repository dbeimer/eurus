import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  applyEdgeChanges,
  applyNodeChanges,
  useReactFlow,
  type Edge,
  type EdgeChange,
  type Node,
  type NodeChange,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Copy, Pause, Play, Plus, Save, Trash2, Workflow, X } from 'lucide-react'
import { EuCard, EuHeader } from '../components/EuWindow'
import { RUNNER_META, RUN_COLORS, nodeTypes, type NodeData } from '../components/flows/FlowNodes'
import { StageInspector, StartInspector, fieldStyle, type FlowOptions, type ProfileModels } from '../components/flows/FlowInspector'
import {
  START, connect, freshId, fromGraph, rename, toGraph, walked,
  type FlowData, type GraphEdge, type GraphNode, type Runner, type StageData,
} from '../components/flows/flowGraph'

// The «Flujos» window (add-agent-flows D10). All data comes from Eurus over agentRpc
// (eurus-agent/docs/flows.md, «RPC de la ventana»); `eurus.flows` tells it when to re-read.

type FlowItem = { name: string; description: string; stages: number; errors: Record<string, string> }
type FlowFile = { name: string; content: string; data: FlowData | null; guide: string; errors: Record<string, string> }
type RunBrief = { run: string; flow: string; stage: string; status: string; turn: number; met: number; total: number }
type Criterion = { text: string; met: boolean; reason: string }
type RunDetail = RunBrief & {
  reason: string; feedback: string; max_turns: number; trail: string[]
  stages: Record<string, { turns: number; output: string; criteria: Criterion[]; output_check?: { met: boolean; reason: string } | null }>
  checks: { command: string; code: number; output: string }[]
  history?: HistoryItem[]
  history_omitted?: number // oldest lines left out to fit the 15 KiB RPC cap
}
// One line of the run's history (eurus-agent flow_rpc `_record`): what went to each node and back.
type HistoryItem = Record<string, unknown> & { t: number; type: string; stage: string }
type Rpc = <T>(method: string, payload?: object) => Promise<T | null>

const NO_OPTIONS: FlowOptions = { runners: ['acp', 'llm', 'shell', 'judge'], sessions: ['current', 'new', 'shared'], profiles: [], providers: [], tools: [] }
const STATUS_ES: Record<string, string> = {
  running: 'en curso', paused: 'en pausa', done: 'terminado', cancelled: 'cancelado', lost: 'interrumpida (Eurus se reinició)',
}

/** Title and body of a history line; `state` lines never reach the window. */
function historyEntry(h: HistoryItem): { title: string; body: string; color?: string } {
  const s = (k: string) => (typeof h[k] === 'string' ? (h[k] as string) : '')
  switch (h.type) {
    case 'launched': return { title: 'Lanzada', body: JSON.stringify(h.inputs, null, 2) }
    case 'action':
      return s('action') === 'ignore' ? { title: '', body: '' }
        : { title: `→ ${h.stage}: ${s('action')}`, body: s('message') }
    case 'output': return { title: `← ${h.stage}: salida${h.command ? ` (código ${h.code})` : ''}`, body: s('text') }
    case 'check': return { title: `${h.code === 0 ? '✓' : '✗'} ${s('command')}`, body: s('output'), color: h.code === 0 ? '#7ee787' : '#f85149' }
    case 'judge':
      return {
        title: `Juez: ${h.failed ? 'respuesta ilegible' : s('verdict')}`,
        body: `${s('reason')}\n\n${s('raw')}`.trim(),
        color: h.failed ? '#f85149' : s('verdict') === 'done' ? '#7ee787' : undefined,
      }
    default: return { title: h.type, body: JSON.stringify(h, null, 2) }
  }
}

const NEW_STAGE: Record<Runner, (o: FlowOptions) => Partial<StageData>> = {
  acp: () => ({ input: '', prompt: '', output: '', session: 'shared' }),
  llm: (o) => ({ input: '', prompt: '', output: '', provider: o.providers[0] ?? '', model: '' }),
  shell: () => ({ command: '' }),
  judge: () => ({ criteria: [] }),
  eurus: () => ({ prompt: '' }),
}

const asNodes = (g: GraphNode[]) => g as unknown as Node[]
const asGraph = (n: Node[]) => n as unknown as GraphNode[]
const edgeStyle = (e: GraphEdge, hot = false): Edge => ({
  ...e,
  type: 'smoothstep',
  animated: hot,
  // A doubt edge carries the question and its answer: one line, labelled both ways.
  ...(e.sourceHandle === 'ask' ? { label: 'duda ⇄ respuesta', labelStyle: { fill: '#ff8cc8', fontSize: 9 }, labelBgStyle: { fill: 'transparent' } } : {}),
  style: {
    stroke: e.sourceHandle === 'fail' ? '#f85149' : e.sourceHandle === 'ok' ? '#7ee787' : e.sourceHandle === 'ask' ? '#ff8cc8' : '#fff',
    strokeDasharray: e.sourceHandle === 'fail' || e.sourceHandle === 'ask' ? '5 4' : undefined,
    strokeWidth: hot ? 2.5 : 1.4,
    opacity: hot === false ? 0.85 : 1,
  },
})

/** Models of each profile from the open code-agent panels (same source as the panel's selector). */
async function profileModels(): Promise<ProfileModels> {
  const out: ProfileModels = {}
  const panels = (await window.eurus?.listPanels().catch(() => [])) ?? []
  for (const p of panels.filter((x) => x.connected)) {
    const r = await window.eurus?.acpGetSessionOptions(p.session).catch(() => null)
    for (const m of r?.options?.models?.availableModels ?? []) {
      for (const key of [r?.profileName ?? p.profileName ?? '', '']) {
        const list = (out[key] ??= [])
        if (!list.some((x) => x.value === m.modelId)) list.push({ value: m.modelId, label: m.name })
      }
    }
  }
  return out
}

const useRpc = (setConnected: (v: boolean) => void): Rpc =>
  useCallback(async <T,>(method: string, payload: object = {}) => {
    const r = (await window.eurus?.agentRpc(method, payload).catch(() => null)) as Record<string, unknown> | null
    const ok = !!r && !('rpcError' in r)
    setConnected(ok)
    return ok ? (r as T) : null
  }, [setConnected])

// ─── Editor ──────────────────────────────────────────────────────────────────

function Editor({ name, isNew, initial, options, models, rpc, onSaved, onDeleted, rev }: {
  name: string
  isNew: boolean
  initial: FlowFile | null
  options: FlowOptions
  models: ProfileModels
  rpc: Rpc
  onSaved: (name: string) => void
  onDeleted: () => void
  rev: number
}) {
  const flow = useReactFlow()
  const [file, setFile] = useState<FlowFile | null>(initial)
  const [base, setBase] = useState<FlowData>(initial?.data ?? { name, description: '', stages: [] })
  const [guide, setGuide] = useState(initial?.guide ?? '')
  const [nodes, setNodes] = useState<Node[]>([])
  const [edges, setEdges] = useState<GraphEdge[]>([])
  const [selected, setSelected] = useState<string | null>(START)
  const [errors, setErrors] = useState<Record<string, string>>(initial?.errors ?? {})
  const [dirty, setDirty] = useState(isNew)
  const [stale, setStale] = useState<FlowFile | null>(null)
  const [view, setView] = useState<'canvas' | 'file'>('canvas')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [message, setMessage] = useState('')

  const load = useCallback((f: FlowFile | null, data: FlowData) => {
    const g = toGraph(data)
    setFile(f)
    setBase(data)
    setGuide(f?.guide ?? '')
    setNodes(asNodes(g.nodes))
    setEdges(g.edges)
    setErrors(f?.errors ?? {})
    setDirty(false)
    setStale(null)
  }, [])

  useEffect(() => {
    load(initial, initial?.data ?? { name, description: '', stages: [] })
    setDirty(isNew)
    setSelected(START)
    requestAnimationFrame(() => flow.fitView({ padding: 0.2 }))
  }, [initial, name, isNew, load, flow])

  // Live reload: Eurus edited the file (by voice). Clean → replace keeping selection and
  // viewport; local changes → offer the choice.
  useEffect(() => {
    if (isNew || !file) return
    void rpc<FlowFile>('flowGet', { name }).then((f) => {
      if (!f || !f.data || f.content === file.content) return
      if (dirty) setStale(f)
      else load(f, f.data)
    })
  }, [rev]) // eslint-disable-line react-hooks/exhaustive-deps

  const change = () => { setDirty(true); setConfirmDelete(false) }
  const onNodesChange = (c: NodeChange[]) => {
    setNodes((ns) => applyNodeChanges(c, ns))
    if (c.some((x) => x.type === 'remove' || (x.type === 'position' && x.dragging === false))) change()
  }
  const onEdgesChange = (c: EdgeChange[]) => {
    setEdges((es) => applyEdgeChanges(c, es as Edge[]) as unknown as GraphEdge[])
    if (c.some((x) => x.type === 'remove')) change()
  }

  const addStage = (run: Runner, position?: { x: number; y: number }) => {
    const id = freshId(asGraph(nodes), run)
    const pos = position ?? flow.screenToFlowPosition({ x: window.innerWidth / 2, y: window.innerHeight / 2 })
    const stage = { id, run, ...NEW_STAGE[run](options) } as StageData
    setNodes((ns) => [...ns, { id, type: 'stage', position: pos, data: { stage } }])
    setSelected(id)
    change()
  }
  const onDrop = (e: React.DragEvent) => {
    const run = e.dataTransfer.getData('application/eurus-flow-runner') as Runner
    if (!run) return
    e.preventDefault()
    addStage(run, flow.screenToFlowPosition({ x: e.clientX, y: e.clientY }))
  }

  const setStageField = (id: string, key: string, value: unknown) => {
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, stage: { ...(n.data as NodeData).stage!, [key]: value } } } : n)))
    change()
  }
  const renameStage = (from: string, to: string) => {
    if (nodes.some((n) => n.id === to)) return setMessage(`Ya hay una etapa '${to}'`)
    const r = rename(asGraph(nodes), edges, from, to)
    setNodes(asNodes(r.nodes))
    setEdges(r.edges)
    setSelected(to)
    change()
  }

  const save = async () => {
    const data = fromGraph({ ...base, name }, asGraph(nodes), edges)
    const r = await rpc<{ success?: boolean; error?: string; errors?: Record<string, string> }>('flowSave', { name, data, guide, create: isNew })
    if (!r) return setMessage('Eurus no está conectado: no se guardó')
    if (!r.success) {
      setErrors(r.errors ?? {})
      return setMessage(`No se guardó: ${Object.keys(r.errors ?? {}).length} error(es)`)
    }
    setMessage('Guardado')
    const f = await rpc<FlowFile>('flowGet', { name })
    if (f?.data) load(f, f.data)
    onSaved(name)
  }
  const remove = async () => {
    if (!confirmDelete) return setConfirmDelete(true)
    const r = await rpc<{ success?: boolean; detail?: string; error?: string }>('flowDelete', { name })
    if (r?.success) onDeleted()
    else setMessage(r?.detail ?? r?.error ?? 'No se pudo borrar')
  }

  // Errors marked on their node: `stages.<id>.<field>`; everything else belongs to Inicio.
  const errorNodes = useMemo(() => {
    const out = new Set<string>()
    for (const k of Object.keys(errors)) {
      const m = /^stages\.([^.]+)\./.exec(k)
      out.add(m ? m[1] : k.startsWith('stages') ? '' : START)
    }
    return out
  }, [errors])
  const shown = nodes.map((n) => ({ ...n, selected: n.id === selected, data: { ...n.data, error: errorNodes.has(n.id) } }))
  const current = nodes.find((n) => n.id === selected)

  return (
    <div style={{ display: 'flex', flex: 1, minWidth: 0, minHeight: 0 }}>
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '6px 10px', borderBottom: '1px solid rgba(255,255,255,0.08)' }}>
          {(Object.keys(RUNNER_META) as Runner[]).map((run) => {
            const M = RUNNER_META[run]
            return (
              <button key={run} className="eu-tab" draggable title={`Arrastra o pulsa para añadir una etapa ${M.label}`}
                onDragStart={(e) => e.dataTransfer.setData('application/eurus-flow-runner', run)} onClick={() => addStage(run)}>
                <M.icon size={12} style={{ color: `rgba(${M.rgb},0.9)` }} /> {M.label}
              </button>
            )
          })}
          <div style={{ flex: 1 }} />
          <span style={{ fontSize: 11, color: 'var(--color-fg-muted)' }}>{message || (dirty ? 'Cambios sin guardar' : '')}</span>
          <button className="eu-tab" data-active={view === 'canvas'} onClick={() => setView('canvas')}>Lienzo</button>
          <button className="eu-tab" data-active={view === 'file'} onClick={() => setView('file')} disabled={!file}>Archivo</button>
          <button className="eu-ghost" onClick={remove} title={confirmDelete ? 'Pulsa otra vez para borrar' : 'Borrar flujo'} disabled={isNew}
            style={confirmDelete ? { color: '#f85149' } : undefined}>
            <Trash2 size={15} strokeWidth={1.5} />
          </button>
          <button className="eu-primary" onClick={save} disabled={!dirty}><Save size={14} /> Guardar</button>
        </div>
        {stale && (
          <div style={{ padding: '6px 10px', fontSize: 12, background: 'rgba(227,179,65,0.12)', display: 'flex', gap: 8, alignItems: 'center' }}>
            Eurus cambió este flujo mientras lo editabas.
            <button className="eu-tab" onClick={() => stale.data && load(stale, stale.data)}>Cargar su versión</button>
            <button className="eu-tab" onClick={() => setStale(null)}>Mantener la mía</button>
          </div>
        )}
        {Object.keys(errors).length > 0 && (
          <div style={{ padding: '6px 10px', fontSize: 11, color: '#f85149', maxHeight: 70, overflow: 'auto' }}>
            {Object.entries(errors).map(([k, v]) => <div key={k}>{k}: {v}</div>)}
          </div>
        )}
        {view === 'file' ? (
          <pre style={{ flex: 1, margin: 0, padding: 12, overflow: 'auto', fontSize: 11, whiteSpace: 'pre-wrap' }}>{file?.content}</pre>
        ) : (
          <div style={{ flex: 1 }} onDrop={onDrop} onDragOver={(e) => e.preventDefault()}>
            <ReactFlow
              nodes={shown}
              edges={edges.map((e) => edgeStyle(e))}
              nodeTypes={nodeTypes}
              onNodesChange={onNodesChange}
              onEdgesChange={onEdgesChange}
              onConnect={(c) => { setEdges((es) => connect(es, c)); change() }}
              onReconnect={(old, c) => { setEdges((es) => connect(es.filter((e) => e.id !== old.id), c)); change() }}
              onNodeClick={(_, n) => setSelected(n.id)}
              onPaneClick={() => setSelected(START)}
              deleteKeyCode={['Backspace', 'Delete']}
              colorMode="dark"
              proOptions={{ hideAttribution: true }}
            >
              <Background gap={20} size={1} />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>
        )}
      </div>
      <div style={{ width: 300, borderLeft: '1px solid rgba(255,255,255,0.08)', padding: 12, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 10 }}>
        {current?.type === 'stage' && (current.data as NodeData).stage ? (
          <StageInspector
            stage={{ ...(current.data as NodeData).stage!, id: current.id }}
            errors={errors}
            options={options}
            models={models}
            onChange={(k, v) => setStageField(current.id, k, v)}
            onRename={(to) => renameStage(current.id, to)}
          />
        ) : (
          <StartInspector
            data={{ ...base, name }}
            guide={guide}
            errors={errors}
            options={options}
            onChange={(k, v) => { setBase((b) => ({ ...b, [k]: v })); change() }}
            onGuide={(g) => { setGuide(g); change() }}
          />
        )}
      </div>
    </div>
  )
}

// ─── Ejecuciones ─────────────────────────────────────────────────────────────

function RunView({ runId, rpc, rev }: { runId: string; rpc: Rpc; rev: number }) {
  const [detail, setDetail] = useState<RunDetail | null>(null)
  const [graph, setGraph] = useState<{ nodes: GraphNode[]; edges: GraphEdge[] } | null>(null)
  const [criterion, setCriterion] = useState('')
  const flow = useReactFlow()
  const fitted = useRef('')

  useEffect(() => {
    void rpc<RunDetail>('flowRun', { run: runId }).then(async (d) => {
      if (!d) return // a failed refresh keeps what was shown
      setDetail(d)
      const f = await rpc<FlowFile>('flowGet', { name: d.flow })
      setGraph(f?.data ? toGraph(f.data) : null)
      if (fitted.current !== runId) {
        fitted.current = runId
        requestAnimationFrame(() => flow.fitView({ padding: 0.2 }))
      }
    })
  }, [runId, rev, rpc, flow])

  const act = async (action: string, extra: object = {}) => {
    await rpc('flowAction', { run: runId, action, ...extra })
    const d = await rpc<RunDetail>('flowRun', { run: runId })
    if (d) setDetail(d)
  }

  if (!detail) return <div style={{ margin: 'auto', fontSize: 13, color: 'var(--color-fg-muted)' }}>Ejecución no disponible</div>
  const hot = graph ? walked(graph.edges, detail.trail) : new Set<string>()
  const nodes = (graph?.nodes ?? []).map((n) => ({
    ...n,
    data: {
      ...n.data,
      runStatus: detail.status,
      ...(detail.stages[n.id] ? { criteria: detail.stages[n.id].criteria, delivered: detail.stages[n.id].output, outputCheck: detail.stages[n.id].output_check } : {}),
      status: n.id === detail.stage ? 'current' : n.id === START || detail.trail.includes(n.id) ? 'visited' : 'pending',
    },
  }))
  const stage = detail.stages[detail.stage]
  // A stage without criteria is verified by the judge stage after it (goal: work → judge).
  const judgeId = graph?.edges.find((e) => e.source === detail.stage && e.sourceHandle === 'ok')?.target
  const judgeNode = graph?.nodes.find((n) => n.id === judgeId && n.data.stage?.run === 'judge')
  const criteria = stage?.criteria.length ? stage.criteria : judgeNode ? detail.stages[judgeNode.id]?.criteria ?? [] : []
  const outputCheck = (judgeNode ? detail.stages[judgeNode.id]?.output_check : stage?.output_check) ?? null
  const live = detail.status === 'running' || detail.status === 'paused'

  return (
    <div style={{ display: 'flex', flex: 1, minWidth: 0 }}>
      <div style={{ flex: 1 }}>
        <ReactFlow
          nodes={asNodes(nodes)}
          edges={(graph?.edges ?? []).map((e) => edgeStyle(e, hot.has(e.id)))}
          nodeTypes={nodeTypes}
          nodesDraggable={false}
          nodesConnectable={false}
          edgesReconnectable={false}
          deleteKeyCode={null}
          colorMode="dark"
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={20} size={1} />
        </ReactFlow>
      </div>
      <div style={{ width: 320, borderLeft: '1px solid rgba(255,255,255,0.08)', padding: 12, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 10, fontSize: 12 }}>
        <div>
          <b>{detail.flow}</b> · {detail.run}{' '}
          <span style={{ color: RUN_COLORS[detail.status] }}>{STATUS_ES[detail.status] ?? detail.status}</span>
        </div>
        <div style={{ color: 'var(--color-fg-muted)' }}>
          Etapa {detail.stage} · turnos {stage?.turns ?? 0} en la etapa, {detail.turn}/{detail.max_turns} en total
        </div>
        {detail.reason && <div style={{ color: RUN_COLORS.paused }}>Motivo: {detail.reason}</div>}
        <div style={{ display: 'flex', gap: 6 }}>
          {detail.status === 'running' && <button className="eu-tab" onClick={() => act('pause')}><Pause size={12} /> Pausar</button>}
          {detail.status === 'paused' && <button className="eu-tab" onClick={() => act('resume')}><Play size={12} /> Reanudar</button>}
          {live && <button className="eu-tab" onClick={() => act('cancel')}><X size={12} /> Cancelar</button>}
        </div>
        <div>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>Criterios ({detail.met}/{detail.total})</div>
          {criteria.map((c, i) => (
            <div key={i} style={{ display: 'flex', gap: 6, marginBottom: 4 }}>
              <span style={{ color: c.met ? '#7ee787' : 'var(--color-fg-muted)' }}>{c.met ? '☑' : '☐'}</span>
              <span>{c.text}{c.reason && <span style={{ color: 'var(--color-fg-muted)' }}> — {c.reason}</span>}</span>
            </div>
          ))}
          {outputCheck && (
            <div style={{ display: 'flex', gap: 6, marginBottom: 4 }}>
              <span style={{ color: outputCheck.met ? '#7ee787' : 'var(--color-fg-muted)' }}>{outputCheck.met ? '☑' : '☐'}</span>
              <span>Salida según sus instrucciones{outputCheck.reason && <span style={{ color: 'var(--color-fg-muted)' }}> — {outputCheck.reason}</span>}</span>
            </div>
          )}
          {live && (
            <form style={{ display: 'flex', gap: 6, marginTop: 4 }} onSubmit={(e) => { e.preventDefault(); if (criterion.trim()) { void act('add', { criterion }); setCriterion('') } }}>
              <input style={fieldStyle} placeholder="Añadir criterio" value={criterion} onChange={(e) => setCriterion(e.target.value)} />
              <button className="eu-ghost" type="submit"><Plus size={14} /></button>
            </form>
          )}
        </div>
        {detail.feedback && (
          <div><div style={{ fontWeight: 600 }}>Último motivo</div><div style={{ whiteSpace: 'pre-wrap', color: 'var(--color-fg-muted)' }}>{detail.feedback}</div></div>
        )}
        {detail.checks.length > 0 && (
          <div>
            <div style={{ fontWeight: 600 }}>Comprobaciones</div>
            {detail.checks.map((c, i) => (
              <details key={i}>
                <summary style={{ color: c.code === 0 ? '#7ee787' : '#f85149' }}>{c.code === 0 ? '✓' : '✗'} {c.command} (código {c.code})</summary>
                <pre style={{ fontSize: 10, whiteSpace: 'pre-wrap' }}>{c.output}</pre>
              </details>
            ))}
          </div>
        )}
        <div>
          <div style={{ fontWeight: 600 }}>Turnos por etapa</div>
          {Object.entries(detail.stages).map(([id, s]) => (
            <details key={id}>
              <summary>{id}: {s.turns} turno(s)</summary>
              <pre style={{ fontSize: 10, whiteSpace: 'pre-wrap' }}>{s.output || '—'}</pre>
            </details>
          ))}
        </div>
        {(detail.history?.length ?? 0) > 0 && (
          <div>
            <div style={{ fontWeight: 600 }}>Historial</div>
            {!!detail.history_omitted && (
              <div style={{ color: 'var(--color-fg-muted)' }}>{detail.history_omitted} línea(s) más antiguas omitidas; el historial completo está en storage/flow_runs/{detail.run}.jsonl</div>
            )}
            {detail.history!.map((h, i) => {
              const e = historyEntry(h)
              if (!e.title) return null
              return (
                <details key={i}>
                  <summary style={{ color: e.color }}>
                    <span style={{ color: 'var(--color-fg-muted)' }}>{new Date(h.t * 1000).toLocaleTimeString()}</span> {e.title}
                  </summary>
                  <pre style={{ fontSize: 10, whiteSpace: 'pre-wrap' }}>{e.body || '—'}</pre>
                </details>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}

// ─── Ventana ─────────────────────────────────────────────────────────────────

const FlowsWindow: React.FC<{ initialFlow?: string | null; initialRun?: string | null }> = ({ initialFlow, initialRun }) => {
  const [connected, setConnected] = useState(true)
  const rpc = useRpc(setConnected)
  const [tab, setTab] = useState<'flows' | 'runs'>(initialRun ? 'runs' : 'flows')
  const [flows, setFlows] = useState<FlowItem[]>([])
  const [runs, setRuns] = useState<RunBrief[]>([])
  const [options, setOptions] = useState<FlowOptions>(NO_OPTIONS)
  const [models, setModels] = useState<ProfileModels>({})
  const [open, setOpen] = useState<{ name: string; isNew: boolean; file: FlowFile | null } | null>(null)
  const [runId, setRunId] = useState<string | null>(initialRun ?? null)
  const [rev, setRev] = useState(0)
  const [newName, setNewName] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    const [l, r] = await Promise.all([rpc<{ flows: FlowItem[] }>('flowList'), rpc<{ runs: RunBrief[] }>('flowRuns')])
    if (l) setFlows(l.flows)
    if (r) setRuns(r.runs)
  }, [rpc])

  const openFlow = useCallback(async (name: string) => {
    const file = await rpc<FlowFile>('flowGet', { name })
    if (file) setOpen({ name, isNew: false, file })
  }, [rpc])

  useEffect(() => {
    void refresh()
    void rpc<FlowOptions>('flowOptions').then((o) => o && setOptions(o))
    void profileModels().then(setModels)
    if (initialFlow) void openFlow(initialFlow)
    const offState = window.eurus?.onFlowsState((value) => {
      if (!value) return setConnected(false)
      try {
        setRev(JSON.parse(value).rev ?? 0)
        setConnected(true)
      } catch { /* malformed attribute: ignore */ }
    })
    const offSelect = window.eurus?.onFlowsSelect(({ flow, run }) => {
      if (run) { setTab('runs'); setRunId(run) }
      else if (flow) { setTab('flows'); void openFlow(flow) }
    })
    return () => { offState?.(); offSelect?.() }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (rev) void refresh() }, [rev, refresh])

  const create = (name: string, data?: FlowData | null, guide = '') => {
    const clean = name.trim()
    if (!/^[a-z0-9_-]+$/.test(clean)) return // Eurus only takes lower case (goal ≠ Goal on disk)
    const base: FlowData = data ? { ...data, name: clean } : { name: clean, description: 'Nuevo flujo', stages: [] }
    setOpen({ name: clean, isNew: true, file: { name: clean, content: '', data: base, guide, errors: {} } })
    setNewName(null)
  }

  const item = (active: boolean): React.CSSProperties => ({
    padding: '7px 10px', borderRadius: 6, cursor: 'pointer', background: active ? 'rgba(255,255,255,0.08)' : undefined,
  })

  return (
    <EuCard>
      <EuHeader
        mark={<Workflow size={16} strokeWidth={1.5} />}
        title="Flujos"
        tabs={
          <>
            <button className="eu-tab" data-active={tab === 'flows'} onClick={() => setTab('flows')}>Flujos</button>
            <button className="eu-tab" data-active={tab === 'runs'} onClick={() => setTab('runs')}>Ejecuciones ({runs.length})</button>
          </>
        }
      />
      {/* The card sets no text colour: everything here inherits the dark theme's light text, and
          native fields (inputs, selects, checkboxes) render dark. */}
      <div className="eu-well eu-bare eu-fill" style={{ display: 'flex', flexDirection: 'column', color: 'var(--color-fg)', colorScheme: 'dark' }}>
        {!connected && (
          // flex none: `.eu-fill > *` would stretch the notice like the main area.
          <div style={{ flex: 'none', display: 'flex', alignItems: 'center', gap: 8, padding: '5px 12px', fontSize: 11.5, color: 'var(--color-fg-muted)', background: 'rgba(248,81,73,0.08)', borderBottom: '1px solid rgba(248,81,73,0.25)' }}>
            <span style={{ width: 6, height: 6, borderRadius: '50%', background: '#f85149', flex: 'none' }} />
            Eurus no está conectado: los flujos y ejecuciones se cargan cuando vuelva.
          </div>
        )}
        <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
          <div style={{ width: 200, borderRight: '1px solid rgba(255,255,255,0.08)', padding: 6, overflow: 'auto', fontSize: 12 }}>
            {tab === 'flows' ? (
              <>
                <div style={{ display: 'flex', gap: 4, marginBottom: 6 }}>
                  <button className="eu-ghost" title="Nuevo flujo" onClick={() => setNewName('')}><Plus size={15} strokeWidth={1.5} /></button>
                  <button className="eu-ghost" title="Duplicar" disabled={!open?.file?.data}
                    onClick={() => open?.file && create(`${open.name}-copia`, open.file.data, open.file.guide)}>
                    <Copy size={14} strokeWidth={1.5} />
                  </button>
                </div>
                {newName !== null && (
                  <form onSubmit={(e) => { e.preventDefault(); create(newName) }}>
                    <input autoFocus style={fieldStyle} placeholder="nombre-del-flujo" value={newName}
                      onChange={(e) => setNewName(e.target.value)} onBlur={() => !newName && setNewName(null)} />
                  </form>
                )}
                {flows.map((f) => (
                  <div key={f.name} style={item(open?.name === f.name)} onClick={() => openFlow(f.name)} title={f.description}>
                    <div style={{ fontWeight: 600 }}>{f.name}</div>
                    <div style={{ fontSize: 10, color: Object.keys(f.errors).length ? '#f85149' : 'var(--color-fg-muted)' }}>
                      {Object.keys(f.errors).length ? 'inválido' : `${f.stages} etapa(s)`}
                    </div>
                  </div>
                ))}
              </>
            ) : (
              <>
                {runs.length === 0 && <div style={{ padding: 8, color: 'var(--color-fg-muted)' }}>Sin ejecuciones</div>}
                {[...runs].reverse().map((r) => (
                  <div key={r.run} style={item(runId === r.run)} onClick={() => setRunId(r.run)}>
                    <div style={{ fontWeight: 600 }}>{r.flow} · {r.run}</div>
                    <div style={{ fontSize: 10, color: RUN_COLORS[r.status] }}>
                      {STATUS_ES[r.status] ?? r.status} · {r.stage} · {r.met}/{r.total}
                    </div>
                  </div>
                ))}
              </>
            )}
          </div>
          <ReactFlowProvider>
            {tab === 'flows' ? (
              open ? (
                <Editor
                  key={`${open.name}:${open.isNew}`}
                  name={open.name}
                  isNew={open.isNew}
                  initial={open.file}
                  options={options}
                  models={models}
                  rpc={rpc}
                  rev={rev}
                  onSaved={(name) => { void refresh(); if (open.isNew) void openFlow(name) }}
                  onDeleted={() => { setOpen(null); void refresh() }}
                />
              ) : (
                <div style={{ margin: 'auto', fontSize: 13, color: 'var(--color-fg-muted)' }}>Elige un flujo o crea uno</div>
              )
            ) : runId ? (
              <RunView key={runId} runId={runId} rpc={rpc} rev={rev} />
            ) : (
              <div style={{ margin: 'auto', fontSize: 13, color: 'var(--color-fg-muted)' }}>Elige una ejecución</div>
            )}
          </ReactFlowProvider>
        </div>
      </div>
    </EuCard>
  )
}

export default FlowsWindow

import React, { useCallback, useEffect, useMemo, useState } from 'react'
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
import { ChevronRight, Copy, Pause, Play, Plus, Square, Trash2, Workflow } from 'lucide-react'
import { EuCard, EuHeader, EuSplit } from '../components/EuWindow'
import { RUNNER_META, nodeTypes, type NodeData } from '../components/flows/FlowNodes'
import { StageInspector, StartInspector, type FlowOptions, type ProfileModels } from '../components/flows/FlowInspector'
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
function historyEntry(h: HistoryItem): { title: string; body: string; failed?: boolean } {
  const s = (k: string) => (typeof h[k] === 'string' ? (h[k] as string) : '')
  switch (h.type) {
    case 'launched': return { title: 'Lanzada', body: JSON.stringify(h.inputs, null, 2) }
    case 'action':
      return s('action') === 'ignore' ? { title: '', body: '' }
        : { title: `→ ${h.stage}: ${s('action')}`, body: s('message') }
    case 'output': return { title: `← ${h.stage}: salida${h.command ? ` (código ${h.code})` : ''}`, body: s('text') }
    case 'check': return { title: `${h.code === 0 ? '✓' : '✗'} ${s('command')}`, body: s('output'), failed: h.code !== 0 }
    case 'judge':
      return {
        title: `Juez: ${h.failed ? 'respuesta ilegible' : s('verdict')}`,
        body: `${s('reason')}\n\n${s('raw')}`.trim(),
        failed: !!h.failed,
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
// Solid = goes on; dashed = back with what is missing (fail) or a doubt and its answer (ask).
const edgeStyle = (e: GraphEdge, hot = false): Edge => {
  const dashed = e.sourceHandle === 'fail' || e.sourceHandle === 'ask'
  return {
    ...e,
    type: 'smoothstep',
    animated: hot,
    ...(e.sourceHandle === 'ask' ? { label: 'duda ⇄ respuesta', labelStyle: { fontSize: 10 }, labelBgStyle: { fill: 'rgb(var(--paper))' } } : {}),
    style: {
      stroke: `rgb(var(--ink) / ${hot ? 1 : dashed ? 0.35 : 0.6})`,
      strokeDasharray: dashed ? '5 4' : undefined,
      strokeWidth: hot ? 2 : 1.2,
    },
  }
}

/** A line of the run that opens to show its text. */
const Fold = ({ title, body, failed }: { title: React.ReactNode; body: string; failed?: boolean }) => (
  <details className="eu-ctx-block">
    <summary style={failed ? { color: 'var(--color-danger)' } : undefined}><ChevronRight size={13} strokeWidth={1.5} /><span className="eu-flow-line">{title}</span></summary>
    <pre>{body || '—'}</pre>
  </details>
)
const Check = ({ met, text, reason }: { met: boolean; text: string; reason?: string }) => (
  <div style={{ display: 'flex', gap: 8, marginBottom: 6, lineHeight: 1.45 }}>
    <span style={{ color: met ? 'rgb(var(--ink))' : 'var(--color-fg-tertiary)' }}>{met ? '✓' : '○'}</span>
    <span>{text}{reason && <span style={{ color: 'var(--color-fg-secondary)' }}> — {reason}</span>}</span>
  </div>
)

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

function Editor({ name, isNew, initial, options, models, rpc, onSaved, onDeleted, onCopy, rev }: {
  name: string
  isNew: boolean
  initial: FlowFile | null
  options: FlowOptions
  models: ProfileModels
  rpc: Rpc
  onSaved: (name: string) => void
  onDeleted: () => void
  onCopy: () => void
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

  const change = () => { setDirty(true); setConfirmDelete(false); setMessage('') }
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

  const stages = nodes.filter((n) => n.type === 'stage').length

  return (
    <>
      <EuHeader
        lights={false}
        title={name}
        subtitle={`${stages} ${stages === 1 ? 'etapa' : 'etapas'}`}
        tabs={
          <>
            <button className="eu-tab" data-active={view === 'canvas'} onClick={() => setView('canvas')}>Lienzo</button>
            <button className="eu-tab" data-active={view === 'file'} onClick={() => setView('file')} disabled={!file}>Archivo</button>
          </>
        }
      >
        <button className="eu-ghost" onClick={onCopy} title="Duplicar flujo" disabled={!file?.data}><Copy size={15} strokeWidth={1.5} /></button>
        <button className="eu-ghost" onClick={remove} title={confirmDelete ? 'Pulsa otra vez para borrar' : 'Borrar flujo'} disabled={isNew}
          style={confirmDelete ? { color: 'var(--color-danger)' } : undefined}>
          <Trash2 size={15} strokeWidth={1.5} />
        </button>
      </EuHeader>
      {stale && (
        <div className="eu-flow-note">
          Eurus cambió este flujo mientras lo editabas.
          <button className="eu-tab" onClick={() => stale.data && load(stale, stale.data)}>Cargar su versión</button>
          <button className="eu-tab" onClick={() => setStale(null)}>Mantener la mía</button>
        </div>
      )}
      {Object.keys(errors).length > 0 && (
        <div className="eu-flow-note" style={{ display: 'block', color: 'var(--color-danger)', maxHeight: 70, overflow: 'auto' }}>
          {Object.entries(errors).map(([k, v]) => <div key={k}>{k}: {v}</div>)}
        </div>
      )}
      <div className="eu-flow">
        {view === 'file' ? (
          <pre style={{ flex: 1, minWidth: 0, margin: 0, padding: '12px 16px 20px', overflow: 'auto', fontSize: 12, lineHeight: 1.55, whiteSpace: 'pre-wrap', userSelect: 'text' }}>{file?.content}</pre>
        ) : (
          <div className="eu-flow-canvas" onDrop={onDrop} onDragOver={(e) => e.preventDefault()}>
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
            <div className="eu-flow-add" role="toolbar" aria-label="Añadir etapa">
              <span>Añadir</span>
              {(Object.keys(RUNNER_META) as Runner[]).map((run) => {
                const M = RUNNER_META[run]
                return (
                  <button key={run} className="eu-tab" draggable title={`Arrastra o pulsa para añadir una etapa ${M.label}`}
                    onDragStart={(e) => e.dataTransfer.setData('application/eurus-flow-runner', run)} onClick={() => addStage(run)}>
                    <M.icon size={13} strokeWidth={1.5} /> {M.label}
                  </button>
                )
              })}
            </div>
          </div>
        )}
        <div className="eu-flow-side">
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
      {(dirty || message) && (
        <div className="eu-save-bar">
          <span role="status" title={message || undefined}>{message || 'Cambios sin guardar'}</span>
          {dirty && <button className="eu-primary" onClick={save}>Guardar</button>}
        </div>
      )}
    </>
  )
}

// ─── Ejecuciones ─────────────────────────────────────────────────────────────

function RunView({ runId, rpc, rev }: { runId: string; rpc: Rpc; rev: number }) {
  const [detail, setDetail] = useState<RunDetail | null>(null)
  const [graph, setGraph] = useState<{ nodes: GraphNode[]; edges: GraphEdge[] } | null>(null)
  const [criterion, setCriterion] = useState('')

  useEffect(() => {
    void rpc<RunDetail>('flowRun', { run: runId }).then(async (d) => {
      if (!d) return // a failed refresh keeps what was shown
      setDetail(d)
      const f = await rpc<FlowFile>('flowGet', { name: d.flow })
      setGraph(f?.data ? toGraph(f.data) : null)
    })
  }, [runId, rev, rpc])

  const act = async (action: string, extra: object = {}) => {
    await rpc('flowAction', { run: runId, action, ...extra })
    const d = await rpc<RunDetail>('flowRun', { run: runId })
    if (d) setDetail(d)
  }

  if (!detail) return <><EuHeader lights={false} title="Ejecución" /><p className="eu-pane-empty">Ejecución no disponible</p></>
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
    <>
      <EuHeader lights={false} title={detail.flow}
        subtitle={`${STATUS_ES[detail.status] ?? detail.status} · etapa ${detail.stage} · turno ${detail.turn} de ${detail.max_turns}`}>
        {detail.status === 'running' && <button className="eu-ghost" onClick={() => act('pause')} title="Pausar"><Pause size={15} strokeWidth={1.5} /></button>}
        {detail.status === 'paused' && <button className="eu-ghost" onClick={() => act('resume')} title="Reanudar"><Play size={15} strokeWidth={1.5} /></button>}
        {live && <button className="eu-ghost" onClick={() => act('cancel')} title="Cancelar ejecución"><Square size={14} strokeWidth={1.5} /></button>}
      </EuHeader>
      <div className="eu-flow">
      <div className="eu-flow-canvas">
        {graph && ( // once there is something to fit
        <ReactFlow
          nodes={asNodes(nodes)}
          edges={(graph?.edges ?? []).map((e) => edgeStyle(e, hot.has(e.id)))}
          nodeTypes={nodeTypes}
          fitView
          fitViewOptions={{ padding: 0.2, maxZoom: 1 }}
          nodesDraggable={false}
          nodesConnectable={false}
          edgesReconnectable={false}
          deleteKeyCode={null}
          colorMode="dark"
          proOptions={{ hideAttribution: true }}
        >
          <Background gap={20} size={1} />
        </ReactFlow>
        )}
      </div>
      <div className="eu-flow-side">
        {detail.reason && <section><h4 className="eu-pane-label">Motivo</h4>{detail.reason}</section>}
        <section>
          <h4 className="eu-pane-label">Criterios<span>{detail.met} de {detail.total}</span></h4>
          {criteria.map((c, i) => <Check key={i} {...c} />)}
          {outputCheck && <Check met={outputCheck.met} text="Salida según sus instrucciones" reason={outputCheck.reason} />}
          {live && (
            <form style={{ display: 'flex', gap: 4, marginTop: 8 }} onSubmit={(e) => { e.preventDefault(); if (criterion.trim()) { void act('add', { criterion }); setCriterion('') } }}>
              <input className="eu-field" placeholder="Añadir criterio" value={criterion} onChange={(e) => setCriterion(e.target.value)} />
              <button className="eu-ghost" type="submit" title="Añadir criterio" style={{ flexShrink: 0 }}><Plus size={15} strokeWidth={1.5} /></button>
            </form>
          )}
        </section>
        {detail.feedback && (
          <section><h4 className="eu-pane-label">Último motivo</h4><div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.5, color: 'var(--color-fg-secondary)' }}>{detail.feedback}</div></section>
        )}
        {detail.checks.length > 0 && (
          <section>
            <h4 className="eu-pane-label">Comprobaciones</h4>
            {detail.checks.map((c, i) => <Fold key={i} failed={c.code !== 0} title={`${c.code === 0 ? '✓' : '✗'} ${c.command} (código ${c.code})`} body={c.output} />)}
          </section>
        )}
        <section>
          <h4 className="eu-pane-label">Turnos por etapa</h4>
          {Object.entries(detail.stages).map(([id, s]) => <Fold key={id} title={`${id} · ${s.turns} ${s.turns === 1 ? 'turno' : 'turnos'}`} body={s.output} />)}
        </section>
        {(detail.history?.length ?? 0) > 0 && (
          <section>
            <h4 className="eu-pane-label">Historial</h4>
            {!!detail.history_omitted && (
              <p className="eu-pane-hint" style={{ margin: '0 0 6px' }}>{detail.history_omitted} línea(s) más antiguas omitidas; el historial completo está en storage/flow_runs/{detail.run}.jsonl</p>
            )}
            {detail.history!.map((h, i) => {
              const e = historyEntry(h)
              return e.title ? <Fold key={i} failed={e.failed} body={e.body}
                title={<><span style={{ color: 'var(--color-fg-tertiary)' }}>{new Date(h.t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span> {e.title}</>} /> : null
            })}
          </section>
        )}
      </div>
      </div>
    </>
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

  const side = (
    <div className="eu-side-lists">
      {!connected && <p>Eurus no está conectado: los flujos y ejecuciones se cargan cuando vuelva.</p>}
      <h4>Flujos<button className="eu-ghost" title="Nuevo flujo" onClick={() => setNewName('')}><Plus size={14} strokeWidth={1.5} /></button></h4>
      {newName !== null && (
        <form style={{ margin: '0 4px 6px' }} onSubmit={(e) => { e.preventDefault(); create(newName) }}>
          <input autoFocus className="eu-field" placeholder="nombre-del-flujo" value={newName}
            onChange={(e) => setNewName(e.target.value)} onBlur={() => !newName && setNewName(null)} />
        </form>
      )}
      {flows.map((f) => {
        const invalid = Object.keys(f.errors).length > 0
        return (
          <button key={f.name} className="eu-side-row" aria-current={(tab === 'flows' && open?.name === f.name) || undefined}
            onClick={() => { setTab('flows'); void openFlow(f.name) }} title={`${f.description}\n${invalid ? 'Tiene errores' : `${f.stages} etapa(s)`}`}>
            <Workflow size={15} strokeWidth={1.5} /><span>{f.name}</span>
            {invalid && <i className="eu-side-state" style={{ background: 'var(--color-danger)' }} role="img" aria-label="Tiene errores" />}
          </button>
        )
      })}
      <h4>Ejecuciones</h4>
      {runs.length === 0 && <p>Ninguna todavía.</p>}
      {[...runs].reverse().map((r) => (
        <button key={r.run} className="eu-side-row" aria-current={(tab === 'runs' && runId === r.run) || undefined}
          onClick={() => { setTab('runs'); setRunId(r.run) }} title={`${r.run}\n${STATUS_ES[r.status] ?? r.status} · etapa ${r.stage} · ${r.met}/${r.total} criterios`}>
          <span>{r.flow} <span style={{ color: 'rgb(var(--ink) / 0.4)' }}>{r.met}/{r.total}</span></span>
          <i className="eu-side-state" data-state={r.status === 'running' ? 'working' : r.status === 'paused' ? 'needs_permission' : undefined} role="img" aria-label={STATUS_ES[r.status] ?? r.status} />
        </button>
      ))}
    </div>
  )

  return (
    <EuCard className="eu-pane">
      {/* The editor and the run bring their own header: it shows their state. */}
      <EuSplit tabbed side={side} sideLabel="Flujos y ejecuciones" header={null}>
        <ReactFlowProvider>
          {tab === 'flows' && open ? (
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
              onCopy={() => open.file && create(`${open.name}-copia`, open.file.data, open.file.guide)}
            />
          ) : tab === 'runs' && runId ? (
            <RunView key={runId} runId={runId} rpc={rpc} rev={rev} />
          ) : (
            <>
              <EuHeader lights={false} title="Flujos" />
              <p className="eu-pane-empty">Elige un flujo de la lista o crea uno nuevo.</p>
            </>
          )}
        </ReactFlowProvider>
      </EuSplit>
    </EuCard>
  )
}

export default FlowsWindow

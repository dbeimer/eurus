import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Bot, Brain, MessageCircleQuestion, Play, Scale, Terminal } from 'lucide-react'
import type { StageData } from './flowGraph'

// Stage status in the runs tab; the editor leaves it undefined.
export type StageStatus = 'current' | 'visited' | 'pending' | undefined
export type NodeData = {
  stage?: StageData
  error?: boolean
  status?: StageStatus
  runStatus?: string
  /** Criteria as a run judged them (runs tab); the editor shows the stage's own texts. */
  criteria?: { text: string; met: boolean; reason?: string }[]
  /** What the stage actually delivered in the run (runs tab). */
  delivered?: string
  /** The judge's check of the output against the output instructions (runs tab). */
  outputCheck?: { met: boolean; reason: string } | null
}

const line: React.CSSProperties = { marginTop: 4, color: 'rgb(var(--ink) / 0.7)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }

export const RUNNER_META = {
  acp: { icon: Bot, label: 'ACP' },
  llm: { icon: Brain, label: 'LLM' },
  shell: { icon: Terminal, label: 'Shell' },
  judge: { icon: Scale, label: 'Juez' },
  eurus: { icon: MessageCircleQuestion, label: 'Eurus' },
} as const

/** Frame of a node (`.eu-flow-node` in index.css): its state is told by brightness, only an error is red. */
const frame = (selected: boolean, data: NodeData) => ({
  className: 'eu-flow-node', 'data-selected': selected, 'data-status': data.status, 'data-error': !!data.error,
})

const portLabel = (left: string): React.CSSProperties => ({
  position: 'absolute', bottom: -19, left, transform: 'translateX(-50%)', fontSize: 10, color: 'rgb(var(--ink) / 0.5)', pointerEvents: 'none',
})
const mark = (met: boolean): React.CSSProperties => ({ color: met ? 'rgb(var(--ink))' : 'rgb(var(--ink) / 0.4)' })

export function StageNode({ id, data, selected }: NodeProps & { data: NodeData }) {
  const stage = data.stage!
  const meta = RUNNER_META[stage.run] ?? RUNNER_META.acp
  const Icon = meta.icon
  const own = Array.isArray(stage.criteria) ? (stage.criteria as string[]) : stage.criteria ? [String(stage.criteria)] : []
  const criteria = data.criteria ?? own.map((text) => ({ text, met: false, reason: '' }))
  const judged = data.criteria !== undefined
  const input = typeof stage.input === 'string' ? stage.input : ''
  const output = typeof stage.output === 'string' ? stage.output : ''
  const delivered = data.delivered?.trim()
  const detail =
    stage.run === 'judge'
      ? `evalúa ${criteria.length} criterio(s)`
      : stage.run === 'eurus'
      ? 'responde dudas o te las pasa'
      : stage.run === 'shell'
      ? String(stage.command ?? '')
      : stage.run === 'llm'
        ? [stage.provider, stage.model].filter(Boolean).join(' · ')
        : String(stage.agent ?? 'perfil por defecto')
  return (
    <div {...frame(!!selected, data)}>
      {stage.run === 'eurus' ? (
        // Only doubts come in; its answer goes back along the same edge, to whoever asked.
        <Handle type="target" position={Position.Left} id="ask-in" />
      ) : (
        <Handle type="target" position={Position.Top} id="in" />
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 7 }}>
        <Icon size={13} strokeWidth={1.5} style={{ color: 'rgb(var(--ink) / 0.6)' }} />
        <span style={{ fontSize: 12.5, fontWeight: 500, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis' }}>{id}</span>
        <small>{meta.label}</small>
      </div>
      <div style={{ color: 'rgb(var(--ink) / 0.5)', marginTop: 3, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        {detail || 'sin configurar'}
      </div>
      {input && <div style={line} title={input}><small>Entrada</small> {input}</div>}
      {(output || delivered) && (
        <div style={line} title={delivered || output}><small>Salida</small> {delivered && stage.run !== 'judge' ? delivered : output}</div>
      )}
      {stage.run === 'judge' && criteria.length > 0 && (
        <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 2 }}>
          {criteria.slice(0, 8).map((c, i) => (
            <div key={i} title={c.reason || c.text} style={{ display: 'flex', gap: 5, lineHeight: 1.4 }}>
              <span style={mark(judged && c.met)}>{!judged ? '•' : c.met ? '✓' : '✗'}</span>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.text}</span>
            </div>
          ))}
          {data.outputCheck && (
            <div title={data.outputCheck.reason} style={{ display: 'flex', gap: 5, lineHeight: 1.4 }}>
              <span style={mark(data.outputCheck.met)}>{data.outputCheck.met ? '✓' : '✗'}</span>
              <span>Salida según sus instrucciones</span>
            </div>
          )}
        </div>
      )}
      {stage.run !== 'eurus' && (
        <>
          <Handle type="source" position={Position.Bottom} id="ok" style={{ left: '30%' }} />
          <Handle type="source" position={Position.Bottom} id="fail" style={{ left: '70%' }} />
          <span style={portLabel('30%')}>✓</span>
          <span style={portLabel('70%')}>✗</span>
        </>
      )}
      {(stage.run === 'acp' || stage.run === 'llm') && (
        <Handle type="source" position={Position.Right} id="ask" title="Dudas: conéctalo a un bloque Eurus (sin conexión, pregunta al usuario)" />
      )}
    </div>
  )
}

export function StartNode({ data, selected }: NodeProps & { data: NodeData }) {
  return (
    <div {...frame(!!selected, data)} style={{ width: 110, display: 'flex', alignItems: 'center', gap: 7, fontSize: 12.5, fontWeight: 500 }}>
      <Play size={13} strokeWidth={1.5} style={{ color: 'rgb(var(--ink) / 0.6)' }} />
      Inicio
      <Handle type="source" position={Position.Bottom} id="next" />
    </div>
  )
}

export const nodeTypes = { stage: StageNode as never, start: StartNode as never }

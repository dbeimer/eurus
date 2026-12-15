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

const ioRow: React.CSSProperties = { display: 'flex', gap: 4, alignItems: 'baseline', fontSize: 9, marginTop: 4, lineHeight: 1.3 }
const ioTag: React.CSSProperties = { flexShrink: 0, fontSize: 8, letterSpacing: '0.06em', textTransform: 'uppercase', color: 'rgba(255,255,255,0.45)' }

export const RUNNER_META = {
  acp: { icon: Bot, label: 'ACP', rgb: '255,195,110' },
  llm: { icon: Brain, label: 'LLM', rgb: '180,150,255' },
  shell: { icon: Terminal, label: 'Shell', rgb: '120,220,170' },
  judge: { icon: Scale, label: 'Juez', rgb: '120,190,255' },
  eurus: { icon: MessageCircleQuestion, label: 'Eurus', rgb: '255,140,200' },
} as const

const ASK = '#ff8cc8'

export const RUN_COLORS: Record<string, string> = {
  running: '#58a6ff',
  paused: '#e3b341',
  done: '#7ee787',
  cancelled: '#8b949e',
  lost: '#8b949e',
}

const port = (left: string, color: string): React.CSSProperties => ({
  left,
  width: 10,
  height: 10,
  background: color,
  border: '1px solid rgba(0,0,0,0.4)',
})
const portLabel = (left: string, color: string): React.CSSProperties => ({
  position: 'absolute',
  bottom: -18,
  left,
  transform: 'translateX(-50%)',
  fontSize: 10,
  color,
  pointerEvents: 'none',
})

function shell(rgb: string, selected: boolean, data: NodeData): React.CSSProperties {
  const ring = data.error
    ? 'rgba(248,81,73,0.9)'
    : data.status === 'current'
      ? RUN_COLORS[data.runStatus ?? 'running']
      : `rgba(${rgb},${selected ? 0.6 : 0.22})`
  return {
    width: 210,
    padding: '10px 12px',
    borderRadius: 10,
    background: 'rgba(15,12,20,0.7)',
    backdropFilter: 'blur(20px)',
    border: `1px solid ${ring}`,
    boxShadow: data.status === 'current' ? `0 0 0 3px ${ring}33` : undefined,
    opacity: data.status === 'pending' ? 0.45 : 1,
    color: 'rgba(255,255,255,0.92)',
  }
}

const OK = '#7ee787'
const FAIL = '#f85149'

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
    <div style={shell(meta.rgb, !!selected, data)}>
      {stage.run === 'eurus' ? (
        // Only doubts come in; its answer goes back along the same edge, to whoever asked.
        <Handle type="target" position={Position.Left} id="ask-in" style={{ width: 10, height: 10, background: ASK }} />
      ) : (
        <Handle type="target" position={Position.Top} id="in" style={{ width: 10, height: 10 }} />
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Icon size={12} strokeWidth={1.6} style={{ color: `rgba(${meta.rgb},0.9)` }} />
        <span style={{ fontSize: 11, fontWeight: 600, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis' }}>{id}</span>
        <span style={{ fontSize: 8, letterSpacing: '0.06em', color: `rgba(${meta.rgb},0.8)` }}>{meta.label}</span>
      </div>
      <div style={{ fontSize: 9, fontFamily: 'ui-monospace, monospace', color: 'rgba(255,255,255,0.55)', marginTop: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
        {detail || <i style={{ color: 'rgba(255,255,255,0.3)' }}>sin configurar</i>}
      </div>
      {input && (
        <div style={ioRow} title={input}>
          <span style={ioTag}>Entrada</span>
          <span style={{ color: 'rgba(255,255,255,0.75)', overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical' }}>
            {input}
          </span>
        </div>
      )}
      {(output || delivered) && (
        <div style={ioRow} title={delivered || output}>
          <span style={ioTag}>Salida</span>
          <span style={{ color: 'rgba(255,255,255,0.75)', overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical' }}>
            {delivered && stage.run !== 'judge' ? delivered : output}
          </span>
        </div>
      )}
      {stage.run === 'judge' && criteria.length > 0 && (
        <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 2 }}>
          {criteria.slice(0, 8).map((c, i) => (
            <div key={i} title={c.reason || c.text} style={{ display: 'flex', gap: 5, fontSize: 10, lineHeight: 1.3 }}>
              <span style={{ color: !judged ? 'rgba(255,255,255,0.4)' : c.met ? OK : FAIL }}>{!judged ? '•' : c.met ? '✓' : '✗'}</span>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.text}</span>
            </div>
          ))}
          {data.outputCheck && (
            <div title={data.outputCheck.reason} style={{ display: 'flex', gap: 5, fontSize: 10, lineHeight: 1.3 }}>
              <span style={{ color: data.outputCheck.met ? OK : FAIL }}>{data.outputCheck.met ? '✓' : '✗'}</span>
              <span>Salida según sus instrucciones</span>
            </div>
          )}
        </div>
      )}
      {stage.run !== 'eurus' && (
        <>
          <Handle type="source" position={Position.Bottom} id="ok" style={port('30%', OK)} />
          <Handle type="source" position={Position.Bottom} id="fail" style={port('70%', FAIL)} />
          <span style={portLabel('30%', OK)}>✓</span>
          <span style={portLabel('70%', FAIL)}>✗</span>
        </>
      )}
      {(stage.run === 'acp' || stage.run === 'llm') && (
        <Handle type="source" position={Position.Right} id="ask" title="Dudas: conéctalo a un bloque Eurus (sin conexión, pregunta al usuario)" style={{ width: 10, height: 10, background: ASK }} />
      )}
    </div>
  )
}

export function StartNode({ data, selected }: NodeProps & { data: NodeData }) {
  return (
    <div style={{ ...shell('255,255,255', !!selected, data), width: 120, display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, fontWeight: 600 }}>
      <Play size={12} strokeWidth={1.8} />
      Inicio
      <Handle type="source" position={Position.Bottom} id="next" style={port('50%', '#fff')} />
    </div>
  )
}

export const nodeTypes = { stage: StageNode as never, start: StartNode as never }

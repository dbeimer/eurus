import React, { useEffect, useRef, useState } from 'react'
import { Eye } from 'lucide-react'
import { EuCard, EuHeader } from '../components/EuWindow'

// The «Contexto en vivo» window (add-context-live-view): read-only. Eurus pushes each change of
// the conversation context (`contextEvent` RPC, joined by the orb) and the window applies it; on
// open it asks `contextSnapshot` and Eurus replays the state as `replay` events (no log line).
// Contract: eurus-agent/docs/context-view.md.

type Block = { name: string; layer: 'stable' | 'volatile'; source: string; used: number | null; cap: number | null; start: number; end: number }
type Prompt = { text: string; blocks: Block[]; cause: string; at: string }
type Attached = { kind: 'image' | 'file'; source: string; bytes?: number | null; at: string }
type Line = { at: string; text: string }
type Message = { event: string; at: string; payload: Record<string, any>; replay?: boolean }

const LAYERS: [Block['layer'], string][] = [['stable', 'Capa estable'], ['volatile', 'Capa volátil']]
const clock = (iso: string) => new Date(iso).toLocaleTimeString('es', { hour12: false })
const size = (n?: number | null) => (n == null ? '' : n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KiB`)

/** The log lines one event adds (several `TOOL_CONTEXT` names make several lines). */
export function describe(m: Message): string[] {
  const p = m.payload
  switch (m.event) {
    case 'PROMPT_BUILT': return [`prompt reconstruido${p.cause ? ` · ${p.cause}` : ''}`]
    case 'CONTEXT_ATTACHED': return [`${p.kind === 'image' ? 'imagen' : 'archivo'} añadido · ${p.source === 'screen' ? 'pantalla' : p.source}`]
    case 'TOOL_CONTEXT':
      return [
        ...(p.added ?? []).map((n: string) => `contexto activado · ${n}`),
        ...(p.removed ?? []).map((n: string) => `contexto liberado · ${n}`),
      ]
    case 'MEMORY_UPDATED': return [`memoria actualizada · ${p.target} (${p.action})`]
    case 'CONVERSATION_RESET': return ['conversación reiniciada']
    default: return []
  }
}

const dim: React.CSSProperties = { color: 'rgba(255,255,255,0.5)' }
const title: React.CSSProperties = { fontSize: 11, letterSpacing: 0.6, textTransform: 'uppercase', ...dim, margin: '0 0 6px' }
const mono: React.CSSProperties = { fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 12 }

const ContextWindow: React.FC = () => {
  const [prompt, setPrompt] = useState<Prompt | null>(null)
  const [attached, setAttached] = useState<Attached[]>([])
  const [log, setLog] = useState<Line[]>([])
  const logEnd = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const off = window.eurus?.onContextEvent((raw) => {
      let m: Message
      try { m = JSON.parse(raw) } catch { return }
      const p = m.payload ?? {}
      if (m.event === 'PROMPT_BUILT') setPrompt({ text: p.text ?? '', blocks: p.blocks ?? [], cause: p.cause ?? '', at: m.at })
      else if (m.event === 'CONTEXT_ATTACHED') setAttached((a) => [...a, { kind: p.kind, source: p.source, bytes: p.bytes, at: m.at }])
      else if (m.event === 'CONVERSATION_RESET') setAttached([])
      if (m.replay) return
      const lines = describe(m).map((text) => ({ at: m.at, text }))
      if (lines.length) setLog((l) => [...l, ...lines])
    })
    window.eurus?.agentRpc('contextSnapshot', {}).catch(() => null) // opened late: Eurus replays
    return off
  }, [])

  useEffect(() => { logEnd.current?.scrollIntoView({ block: 'end' }) }, [log])

  const memory = (prompt?.blocks ?? []).filter((b) => b.cap != null)

  return (
    <EuCard>
      <EuHeader mark={<Eye size={16} strokeWidth={1.5} />} title="Contexto en vivo" subtitle="solo lectura" />
      <div style={{ display: 'flex', flex: 1, minHeight: 0 }}>
        <div style={{ width: 260, padding: 12, overflow: 'auto', borderRight: '1px solid rgba(255,255,255,0.08)' }}>
          <h4 style={title}>Adjuntos de la conversación</h4>
          {attached.length === 0 && <div style={dim}>ninguno</div>}
          {attached.map((a, i) => (
            <div key={i} style={{ marginBottom: 6 }}>
              {a.kind === 'image' ? 'imagen' : 'archivo'} · {a.source === 'screen' ? 'pantalla' : a.source}
              <div style={{ ...dim, fontSize: 11 }}>{[size(a.bytes), clock(a.at)].filter(Boolean).join(' · ')}</div>
            </div>
          ))}
          <h4 style={{ ...title, marginTop: 16 }}>Memoria cargada</h4>
          {memory.length === 0 && <div style={dim}>sin datos</div>}
          {memory.map((b) => (
            <div key={b.name} style={{ marginBottom: 6 }}>
              {b.source}
              <div style={{ ...dim, fontSize: 11 }}>{b.used} caracteres</div>
            </div>
          ))}
        </div>
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}>
          <div style={{ flex: 3, minHeight: 0, overflow: 'auto', padding: 12 }}>
            <h4 style={title}>Prompt publicado{prompt ? ` · ${clock(prompt.at)} · ${prompt.text.length} caracteres` : ''}</h4>
            {!prompt && <div style={dim}>esperando el primer prompt…</div>}
            {prompt && LAYERS.map(([layer, label]) => (
              <section key={layer} style={{ marginBottom: 14 }}>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>{label}</div>
                {prompt.blocks.filter((b) => b.layer === layer).map((b) => (
                  <details key={b.name} style={{ marginBottom: 4 }}>
                    <summary style={{ cursor: 'pointer' }}>
                      {b.name} <span style={dim}>· {b.source}</span>
                      {b.cap != null && b.used != null && <span style={dim}> · {b.used}/{b.cap} ({Math.round((b.used / b.cap) * 100)}%)</span>}
                    </summary>
                    <pre style={{ ...mono, whiteSpace: 'pre-wrap', margin: '6px 0 6px 14px', userSelect: 'text' }}>{prompt.text.slice(b.start, b.end)}</pre>
                  </details>
                ))}
              </section>
            ))}
          </div>
          <div style={{ flex: 1, minHeight: 0, overflow: 'auto', padding: 12, borderTop: '1px solid rgba(255,255,255,0.08)' }}>
            <h4 style={title}>Registro</h4>
            {log.length === 0 && <div style={dim}>sin eventos desde que se abrió la ventana</div>}
            {log.map((l, i) => (
              <div key={i} style={mono}><span style={dim}>{clock(l.at)}</span>  {l.text}</div>
            ))}
            <div ref={logEnd} />
          </div>
        </div>
      </div>
    </EuCard>
  )
}

export default ContextWindow

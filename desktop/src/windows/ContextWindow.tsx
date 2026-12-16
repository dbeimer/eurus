import React, { useEffect, useRef, useState } from 'react'
import { ChevronRight, Search } from 'lucide-react'
import { EuCard, EuHeader, EuSplit } from '../components/EuWindow'
import { Toggle } from '../components/SettingsSection'

// The «Contexto en vivo» window (add-context-live-view): what the current conversation has
// loaded (tools, skills, prompt, log). Saved conversations are in the main window's sidebar. Eurus pushes each change of
// the conversation context (`contextEvent` RPC, joined by the orb) and the window applies it; on
// open it asks `contextSnapshot` and Eurus replays the state as `replay` events (no log line).
// Contract: eurus-agent/docs/context-view.md.

type Block = { name: string; layer: 'stable' | 'volatile'; source: string; used: number | null; cap: number | null; start: number; end: number }
type Prompt = { text: string; blocks: Block[]; cause: string; at: string }
type Attached = { kind: 'image' | 'file'; source: string; bytes?: number | null; at: string }
type Line = { at: string; text: string }
/** One tool of the session: published now (`on`), switched off here (`off`), contexts it waits for. */
type Tool = { name: string; on: boolean; off: boolean; contexts: string[] }
type Tools = { all: Tool[]; contexts: string[] }
/** One skill: read in this conversation (`loaded`) or switched off here (`off`). */
type Skill = { name: string; category: string; description: string; loaded: boolean; off: boolean }
type Message = { event: string; at: string; payload: Record<string, any>; replay?: boolean }

const LAYERS: [Block['layer'], string][] = [['stable', 'Capa estable'], ['volatile', 'Capa volátil']]
const clock = (iso: string) => new Date(iso).toLocaleTimeString('es', { hour12: false })
const GROUPS: [string, (n: string) => boolean][] = [
  ['Eurus', (n) => !n.startsWith('client_') && !n.startsWith('acp_')],
  ['Cliente', (n) => n.startsWith('client_')],
  ['Agentes de código', (n) => n.startsWith('acp_')],
]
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
    case 'SKILLS': {
      const what: Record<string, string> = {
        SKILL_LOADED: 'cargada', SKILL_CREATED: 'creada', SKILL_EDITED: 'editada', SKILL_DELETED: 'borrada', SKILL_ON: 'encendida', SKILL_OFF: 'apagada',
      }
      return what[p.change] ? [`skill ${what[p.change]} · ${p.skill}`] : []
    }
    default: return []
  }
}

type Tab = 'tools' | 'skills' | 'prompt' | 'log'
const SECTIONS: [Tab, string][] = [['tools', 'Tools'], ['skills', 'Skills'], ['prompt', 'Prompt'], ['log', 'Registro']]
type ToolState = 'on' | 'waiting' | 'off'
const FILTERS: [ToolState | 'all', string][] = [['all', 'Todas'], ['on', 'Activas'], ['waiting', 'En espera'], ['off', 'Apagadas']]
const skillState = (s: Skill): ToolState => (s.off ? 'off' : s.loaded ? 'on' : 'waiting')

const stateOf = (t: Tool): ToolState => (t.off ? 'off' : t.on ? 'on' : 'waiting')
const noteOf = (t: Tool) =>
  t.off ? 'apagada' : t.on ? '' : t.contexts.length ? `espera ${t.contexts.join(', ')}` : 'oculta por el contexto activo'
const count = (n: number) => n.toLocaleString('es')
const ContextWindow: React.FC = () => {
  const [prompt, setPrompt] = useState<Prompt | null>(null)
  const [attached, setAttached] = useState<Attached[]>([])
  const [log, setLog] = useState<Line[]>([])
  const [tools, setTools] = useState<Tools | null>(null)
  const [skills, setSkills] = useState<Skill[] | null>(null)
  const [tab, setTab] = useState<Tab>('tools')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<ToolState | 'all'>('all')
  const logEnd = useRef<HTMLDivElement>(null)

  // Shown at once; Eurus answers with a new TOOL_CONTEXT, which is the truth.
  const switchTool = (name: string, enabled: boolean) => {
    setTools((t) => t && { ...t, all: t.all.map((x) => (x.name === name ? { ...x, off: !enabled, on: enabled && x.on } : x)) })
    window.eurus?.agentRpc('toolSet', { name, enabled }).catch(() => null)
  }
  const switchSkill = (name: string, enabled: boolean) => {
    setSkills((all) => all && all.map((x) => (x.name === name ? { ...x, off: !enabled, loaded: enabled && x.loaded } : x)))
    window.eurus?.agentRpc('skillSet', { name, enabled }).catch(() => null)
  }
  useEffect(() => {
    const off = window.eurus?.onContextEvent((raw) => {
      let m: Message
      try { m = JSON.parse(raw) } catch { return }
      const p = m.payload ?? {}
      if (m.event === 'PROMPT_BUILT') setPrompt({ text: p.text ?? '', blocks: p.blocks ?? [], cause: p.cause ?? '', at: m.at })
      else if (m.event === 'CONTEXT_ATTACHED') setAttached((a) => [...a, { kind: p.kind, source: p.source, bytes: p.bytes, at: m.at }])
      else if (m.event === 'TOOL_CONTEXT' && p.tools) setTools({ all: p.tools, contexts: p.active ?? [] })
      else if (m.event === 'SKILLS' && p.skills) setSkills(p.skills)
      else if (m.event === 'CONVERSATION_RESET') setAttached([])
      if (m.replay) return
      const lines = describe(m).map((text) => ({ at: m.at, text }))
      if (lines.length) setLog((l) => [...l, ...lines])
    })
    window.eurus?.agentRpc('contextSnapshot', {}).catch(() => null) // opened late: Eurus replays
    return off
  }, [])

  // Opened before Eurus joined the call: ask again until its state arrives.
  useEffect(() => {
    if (tools) return
    const timer = setInterval(() => window.eurus?.agentRpc('contextSnapshot', {}).catch(() => null), 3000)
    return () => clearInterval(timer)
  }, [tools])

  useEffect(() => { if (tab === 'log') logEnd.current?.scrollIntoView({ block: 'end' }) }, [log, tab])

  const memory = (prompt?.blocks ?? []).filter((b) => b.cap != null)
  const all = tools?.all ?? []
  const active = all.filter((t) => t.on).length
  const needle = query.trim().toLowerCase()
  const shown = all.filter((t) => (filter === 'all' || stateOf(t) === filter) && (!needle || t.name.toLowerCase().includes(needle)))
  const allSkills = skills ?? []
  const shownSkills = allSkills.filter(
    (s) => (filter === 'all' || skillState(s) === filter) && (!needle || `${s.name} ${s.description}`.toLowerCase().includes(needle)),
  )
  const listed = tab === 'tools' || tab === 'skills' // the tabs with a search and filters in the title row
  const states = tab === 'skills' ? allSkills.map(skillState) : all.map(stateOf)
  return (
    <EuCard className="eu-pane">
      <EuSplit
        sideLabel="Secciones del contexto"
        width={168}
        side={SECTIONS.map(([key, label]) => (
          <button key={key} className="eu-tab" data-active={tab === key} onClick={() => setTab(key)}>
            {label}
            {key === 'tools' && tools && <span className="eu-pane-num">{active}/{all.length}</span>}
            {key === 'skills' && skills && <span className="eu-pane-num">{allSkills.filter((s) => s.loaded).length}/{allSkills.length}</span>}
            {key === 'log' && log.length > 0 && <span className="eu-pane-num">{log.length}</span>}
          </button>
        ))}
        header={
          <EuHeader
            lights={false}
            title={SECTIONS.find(([key]) => key === tab)?.[1]}
            subtitle={tools ? 'Contexto en vivo' : 'Contexto en vivo · esperando a Eurus'}
            centerTabs
            tabs={listed && FILTERS.map(([key, label]) => (
              <button key={key} className="eu-tab" data-active={filter === key} onClick={() => setFilter(key)}>
                {tab === 'skills' && key === 'on' ? 'Cargadas' : label}
                <span className="eu-pane-num">{key === 'all' ? states.length : states.filter((s) => s === key).length}</span>
              </button>
            ))}
          >
            {listed && (
              <label className="eu-ctx-search">
                <Search size={13} strokeWidth={1.5} />
                <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={`Filtrar ${tab}`} aria-label={`Filtrar ${tab}`} spellCheck={false} />
              </label>
            )}
          </EuHeader>
        }
      >
          {tab === 'tools' && (
            <>
              <div className="eu-pane-scroll">
                {!tools && <p className="eu-pane-empty">Eurus aún no ha publicado sus tools. Aparecen al conectar la llamada.</p>}
                {tools && (
                  <p className="eu-pane-hint">
                    {tools.contexts.length ? `Contextos activos: ${tools.contexts.join(', ')}.` : 'Ningún contexto activo: solo están publicadas las tools generales.'}
                    {' '}Una tool apagada no se publica aunque su contexto se active.
                  </p>
                )}
                {tools && shown.length === 0 && <p className="eu-pane-empty">Ninguna tool coincide con el filtro.</p>}
                {GROUPS.map(([label, has]) => {
                  const group = shown.filter((t) => has(t.name))
                  if (group.length === 0) return null
                  return (
                    <section key={label}>
                      <h4 className="eu-pane-label">
                        {label}
                        <span>{group.filter((t) => t.on).length} de {group.length} activas</span>
                      </h4>
                      <div className="eu-ctx-tools">
                        {group.map((t) => (
                          <div key={t.name} className="eu-ctx-tool" data-state={stateOf(t)} title={noteOf(t) ? `${t.name} · ${noteOf(t)}` : t.name}>
                            <Toggle on={!t.off} label={`${t.off ? 'Encender' : 'Apagar'} ${t.name}`} onChange={(on) => switchTool(t.name, on)} />
                            <span className="eu-pane-name">{t.name}</span>
                            {noteOf(t) && <span className="eu-pane-note">{noteOf(t)}</span>}
                          </div>
                        ))}
                      </div>
                    </section>
                  )
                })}
              </div>
            </>
          )}

          {tab === 'skills' && (
            <div className="eu-pane-scroll">
              {!skills && <p className="eu-pane-empty">Eurus aún no ha publicado sus skills. Aparecen al conectar la llamada.</p>}
              {skills && (
                <p className="eu-pane-hint">
                  Eurus ve el índice de las skills encendidas y carga una cuando la necesita. Una skill apagada sale del índice y no se puede cargar.
                </p>
              )}
              {skills && shownSkills.length === 0 && <p className="eu-pane-empty">Ninguna skill coincide con el filtro.</p>}
              {[...new Set(shownSkills.map((s) => s.category))].sort().map((category) => {
                const group = shownSkills.filter((s) => s.category === category)
                return (
                  <section key={category}>
                    <h4 className="eu-pane-label">
                      {category === 'uncategorized' ? 'Sin categoría' : category}
                      <span>{group.filter((s) => s.loaded).length} de {group.length} cargadas</span>
                    </h4>
                    {group.map((s) => (
                      <div key={s.name} className="eu-ctx-tool" data-state={skillState(s)} title={s.description}>
                        <Toggle on={!s.off} label={`${s.off ? 'Encender' : 'Apagar'} ${s.name}`} onChange={(on) => switchSkill(s.name, on)} />
                        <span className="eu-pane-name" style={{ flexShrink: 0 }}>{s.name}</span>
                        <span className="eu-pane-note">{s.off ? 'apagada' : s.loaded ? `cargada · ${s.description}` : s.description}</span>
                      </div>
                    ))}
                  </section>
                )
              })}
            </div>
          )}

          {tab === 'prompt' && (
            <div className="eu-pane-scroll">
              {!prompt && <p className="eu-pane-empty">Esperando el primer prompt de Eurus.</p>}
              {prompt && (
                <p className="eu-pane-hint">
                  Publicado a las {clock(prompt.at)} · {count(prompt.text.length)} caracteres{prompt.cause ? ` · ${prompt.cause}` : ''}
                </p>
              )}
              {prompt && LAYERS.map(([layer, label]) => (
                <section key={layer}>
                  <h4 className="eu-pane-label">{label}</h4>
                  {prompt.blocks.filter((b) => b.layer === layer).map((b) => (
                    <details key={b.name} className="eu-ctx-block">
                      <summary>
                        <ChevronRight size={13} strokeWidth={1.5} />
                        <span className="eu-pane-name">{b.name}</span>
                        <span className="eu-pane-note">{b.source}</span>
                        <span className="eu-pane-size">
                          {b.cap != null && b.used != null ? `${count(b.used)} / ${count(b.cap)} · ${Math.round((b.used / b.cap) * 100)}%` : count(b.end - b.start)}
                        </span>
                      </summary>
                      <pre>{prompt.text.slice(b.start, b.end)}</pre>
                    </details>
                  ))}
                </section>
              ))}
              {prompt && (
                <>
                  <section>
                    <h4 className="eu-pane-label">Adjuntos de la conversación</h4>
                    {attached.length === 0 && <p className="eu-pane-hint">Ninguno.</p>}
                    {attached.map((a, i) => (
                      <div key={i} className="eu-pane-row">
                        <span>{a.kind === 'image' ? 'Imagen' : 'Archivo'} · {a.source === 'screen' ? 'pantalla' : a.source}</span>
                        <span className="eu-pane-size">{[size(a.bytes), clock(a.at)].filter(Boolean).join(' · ')}</span>
                      </div>
                    ))}
                  </section>
                  <section>
                    <h4 className="eu-pane-label">Memoria cargada</h4>
                    {memory.length === 0 && <p className="eu-pane-hint">Sin datos.</p>}
                    {memory.map((b) => (
                      <div key={b.name} className="eu-pane-row">
                        <span>{b.source}</span>
                        <span className="eu-pane-size">{count(b.used ?? 0)} caracteres</span>
                      </div>
                    ))}
                  </section>
                </>
              )}
            </div>
          )}

          {tab === 'log' && (
            <div className="eu-pane-scroll">
              {log.length === 0 && <p className="eu-pane-empty">Sin eventos desde que se abrió la ventana.</p>}
              {log.map((l, i) => (
                <div key={i} className="eu-pane-row eu-pane-line">
                  <time>{clock(l.at)}</time>
                  <span>{l.text}</span>
                </div>
              ))}
              <div ref={logEnd} />
            </div>
          )}
      </EuSplit>
    </EuCard>
  )
}

export default ContextWindow

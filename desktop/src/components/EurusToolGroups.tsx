import { useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { Toggle } from './SettingsSection'
import type { GroupChange, GroupRecord, Tool, ToolGroup } from '../hooks/useEurusTools'

// «Contexto en vivo» → Tools: the user's groups first (made here, saved by Eurus with a record of
// each change), then the tools in no group by where they come from. A tool is carried onto a group
// (or onto a tool of it, to take its place), or out of it onto its origin's section; a group's switch turns all its
// tools on or off. MCP tools come grouped by their server. With tool search on, each tool (or a
// whole group) is «directa», published always, or «búsqueda», found per request: the
// tool_search.core list, set here, not typed.
// Pointer events, not HTML5 drag and drop: the native window never fires the latter (same as the
// agents window's boxes).

const ORIGINS: [string, (t: Tool) => boolean][] = [
  ['Eurus', (t) => !t.server && !t.name.startsWith('client_') && !t.name.startsWith('acp_')],
  ['Cliente', (t) => t.name.startsWith('client_')],
  ['Agentes de código', (t) => t.name.startsWith('acp_')],
]

const stateOf = (t: Tool) => (t.off ? 'off' : t.on ? 'on' : 'waiting')
/** Only what the row's switch doesn't already say: an off tool says nothing (its switch does). */
const noteOf = (t: Tool) =>
  t.off || t.on ? '' : t.contexts.length ? `espera ${t.contexts.join(', ')}` : 'oculta por el contexto'
const clock = (iso: string) => new Date(iso).toLocaleTimeString('es', { hour12: false })

/** One line of the record. */
function said(r: GroupRecord): string {
  switch (r.op) {
    case 'create': return `grupo «${r.group}» creado`
    case 'rename': return `grupo «${r.group}» ahora es «${r.to}»`
    case 'delete': return `grupo «${r.group}» borrado`
    case 'move': return r.group ? `${r.tool} → «${r.group}»` : `${r.tool} sale de su grupo`
  }
}

type Props = {
  all: Tool[]
  /** After the search and the state filter. */
  shown: Tool[]
  filtering: boolean
  groups: ToolGroup[]
  history: GroupRecord[]
  switchTools: (names: string[], enabled: boolean) => void
  /** Tool search on: the rows show and set how each tool reaches the model. */
  search: boolean
  setDirect: (names: string[], direct: boolean) => void
  changeGroups: (change: GroupChange) => Promise<boolean>
}

type Carry = { tool: string; x: number; y: number; over: string | null }

/** A group's «directa» / «búsqueda»: applies to all its tools. */
function Mode({ direct, mixed, label, onChange }: { direct: boolean; mixed?: boolean; label: string; onChange: (direct: boolean) => void }) {
  return (
    <span className="eu-tabs eu-ctx-mode" role="radiogroup" aria-label={`Cómo llega ${label} al modelo`}>
      <button className="eu-tab" role="radio" aria-checked={direct && !mixed} data-active={direct && !mixed}
        title="Siempre publicada" onClick={() => onChange(true)}>directa</button>
      <button className="eu-tab" role="radio" aria-checked={!direct && !mixed} data-active={!direct && !mixed}
        title="La encuentra la búsqueda semántica cuando la petición la necesita" onClick={() => onChange(false)}>búsqueda</button>
    </span>
  )
}

/** A row's mode: one small chip, one click switches it (a segmented pair took the name's room). */
function Chip({ direct, name, onChange }: { direct: boolean; name: string; onChange: (direct: boolean) => void }) {
  return (
    <button className="eu-ctx-chip" data-direct={direct} aria-pressed={direct}
      title={direct ? `${name}: siempre publicada. Clic: que la encuentre la búsqueda` : `${name}: la encuentra la búsqueda. Clic: publicarla siempre`}
      onClick={() => onChange(!direct)}>{direct ? 'directa' : 'búsqueda'}</button>
  )
}

export default function ToolGroups({ all, shown, filtering, groups, history, switchTools, search, setDirect, changeGroups }: Props) {
  const [carry, setCarry] = useState<Carry | null>(null)
  const [naming, setNaming] = useState<string | null>(null) // '' = a new group, else the one renamed
  const byName = new Map(all.map((t) => [t.name, t]))
  const visible = new Set(shown.map((t) => t.name))
  const groupOf = new Map(groups.flatMap((g) => g.tools.map((n) => [n, g.name] as const)))
  const sections = [
    ...groups.map((g) => {
      const every = g.tools.flatMap((n) => byName.get(n) ?? [])
      return { key: `g:${g.name}`, group: g.name, label: g.name, every, tools: every.filter((t) => visible.has(t.name)) }
    }),
    ...[
      ...ORIGINS,
      ...[...new Set(all.flatMap((t) => t.server ?? []))].sort()
        .map((server): [string, (t: Tool) => boolean] => [`MCP · ${server}`, (t) => t.server === server]),
    ].map(([label, has]) => {
      const every = all.filter((t) => !groupOf.has(t.name) && has(t))
      return { key: label, group: undefined, label, every, tools: every.filter((t) => visible.has(t.name)) }
    }),
  ]

  const move = (tool: string, group?: string, index?: number) => {
    if (!group && !groupOf.has(tool)) return // already in no group
    if (group && groupOf.get(tool) === group && index == null) return // already there
    changeGroups({ op: 'move', tool, group, index })
  }

  // Carry a tool: past 5 px it follows the pointer; the section (and tool) under it on release is
  // where it goes. A press on its switch or chip is not a carry.
  const grab = (tool: string) => (e: ReactPointerEvent) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest('button, select, input')) return
    e.preventDefault()
    const x0 = e.clientX, y0 = e.clientY
    let moving = false
    let target: { group?: string; index?: number; key: string } | null = null
    const at = (x: number, y: number) => {
      const hits = document.elementsFromPoint(x, y)
      const row = hits.map((n) => n.closest<HTMLElement>('[data-drop-tool]')).find(Boolean)
      const section = hits.map((n) => n.closest<HTMLElement>('[data-drop-key]')).find(Boolean)
      if (!section) return null
      const group = section.dataset.dropGroup || undefined
      const index = group && row?.dataset.dropTool !== tool && row?.dataset.dropIndex ? Number(row.dataset.dropIndex) : undefined
      return { group, index, key: section.dataset.dropKey! }
    }
    const onMove = (ev: PointerEvent) => {
      if (!moving && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 5) return
      if (!moving) {
        document.body.style.userSelect = 'none'
        window.getSelection()?.removeAllRanges()
      }
      moving = true
      document.body.style.cursor = 'grabbing'
      target = at(ev.clientX, ev.clientY)
      setCarry({ tool, x: ev.clientX, y: ev.clientY, over: target?.key ?? null })
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
      setCarry(null)
      if (moving && target) move(tool, target.group, target.index)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
  }

  const name = (value: string) => {
    const v = value.trim()
    if (v && naming === '') changeGroups({ op: 'create', group: v })
    else if (v && naming && v !== naming) changeGroups({ op: 'rename', group: naming, to: v })
    setNaming(null)
  }
  const nameInput = (initial: string) => (
    <input
      className="eu-ctx-group-name" autoFocus defaultValue={initial} placeholder="Nombre del grupo" spellCheck={false}
      onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') setNaming(null) }}
      onBlur={(e) => name(e.target.value)}
    />
  )

  return (
    <>
      <div className="eu-ctx-groups-bar">
        {naming === '' ? nameInput('') : (
          <button className="eu-text-btn" onClick={() => setNaming('')}><Plus size={12} strokeWidth={1.75} /> Nuevo grupo</button>
        )}
      </div>
      {sections.map((s) => {
        const mine = s.group != null
        if (s.tools.length === 0 && (!mine || filtering)) return null
        const live = s.every.filter((t) => !t.off)
        const order = mine ? groups.find((g) => g.name === s.group)!.tools : []
        return (
          <section key={s.key} className="eu-ctx-group" data-over={carry?.over === s.key} data-drop-key={s.key} data-drop-group={s.group ?? ''}>
            <h4 className="eu-pane-label">
              {mine && (
                <Toggle on={live.length > 0} label={`${live.length ? 'Apagar' : 'Encender'} el grupo ${s.label}`}
                  onChange={(on) => switchTools(s.every.map((t) => t.name), on)} />
              )}
              {mine && naming === s.group ? nameInput(s.group!) : (
                <b onDoubleClick={() => mine && setNaming(s.group!)} title={mine ? 'Doble clic para renombrar' : undefined}>{s.label}</b>
              )}
              <span>{s.every.filter((t) => t.on).length} de {s.every.length} activas</span>
              {search && s.every.length > 0 && (() => {
                const direct = s.every.filter((t) => t.direct).length
                return <Mode direct={direct > 0} mixed={direct > 0 && direct < s.every.length} label={`el grupo ${s.label}`}
                  onChange={(d) => setDirect(s.every.map((t) => t.name), d)} />
              })()}
              {mine && (
                <button className="eu-ghost eu-ctx-group-del" title={`Borrar el grupo ${s.label} (sus tools quedan sin grupo)`}
                  onClick={() => changeGroups({ op: 'delete', group: s.group! })}>
                  <Trash2 size={12} strokeWidth={1.5} />
                </button>
              )}
            </h4>
            {s.tools.length === 0 && <p className="eu-ctx-drop">Arrastra tools aquí.</p>}
            <div className="eu-ctx-tools">
              {s.tools.map((t) => (
                <div
                  key={t.name} className="eu-ctx-tool" data-state={stateOf(t)} data-carried={carry?.tool === t.name}
                  data-drop-tool={t.name} data-drop-index={mine ? order.indexOf(t.name) : undefined}
                  title={t.name}
                  onPointerDown={grab(t.name)}
                >
                  <Toggle on={!t.off} label={`${t.off ? 'Encender' : 'Apagar'} ${t.name}`} onChange={(on) => switchTools([t.name], on)} />
                  <span className="eu-pane-name">{t.name}</span>
                  {noteOf(t) && <span className="eu-pane-note">{noteOf(t)}</span>}
                  {search && !t.off && <Chip direct={!!t.direct} name={t.name} onChange={(d) => setDirect([t.name], d)} />}
                </div>
              ))}
            </div>
          </section>
        )
      })}
      {carry && <div className="eu-ctx-carry" style={{ left: carry.x + 12, top: carry.y + 8 }}>{carry.tool}</div>}
      {history.length > 0 && (
        <details className="eu-ctx-record">
          <summary className="eu-pane-label">Registro de grupos<span>{history.length}</span></summary>
          {[...history].reverse().map((r, i) => (
            <div key={i} className="eu-ctx-record-line"><time>{clock(r.at)}</time>{said(r)}</div>
          ))}
        </details>
      )}
    </>
  )
}

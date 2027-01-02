import { useCallback, useEffect, useState } from 'react'
import { Eye, Pencil, Play, Plus, X } from 'lucide-react'
import { dayOf, hour } from '../hooks/useConversations'
import { agentRpc } from '../lib/agentRpc'
import { openRun } from '../lib/openRun'
import { DAYS, FIELD_ERRORS, flip, LEVELS, levelOf, outcomeText, NEW, serverChoices, whenText, type ListedRoutine, type Routine, type RoutineServer } from '../lib/routines'
import DeleteButton from './DeleteButton'
import { Action, hintStyle, Section, Tab, Toggle } from './SettingsSection'

type Listed = { routines: ListedRoutine[]; servers: RoutineServer[]; projects: string[] }

const POLL_MS = 3000
const alertStyle: React.CSSProperties = { ...hintStyle, color: 'var(--color-danger)' }

const lastRun = (r: ListedRoutine) => {
  const at = Date.parse(r.last.at) / 1000
  return r.running || !at ? outcomeText(r) : `${dayOf(at)}, ${hour(at)}: ${outcomeText(r)}`
}

export default function RoutinesTab() {
  const [listed, setListed] = useState<Listed | null | 'loading'>('loading')
  const [editing, setEditing] = useState<Routine | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [opening, setOpening] = useState<string | null>(null)

  const load = useCallback(async () => setListed(await agentRpc<Listed>('routineList')), [])
  useEffect(() => {
    void load()
    const id = window.setInterval(load, POLL_MS)
    return () => window.clearInterval(id)
  }, [load])

  const act = async (method: string, payload: object) => {
    const reply = await agentRpc<{ field?: string }>(method, payload)
    setError(!reply ? 'Eurus no respondió.' : reply.ok ? null : FIELD_ERRORS[reply.field ?? ''] ?? 'No se pudo guardar.')
    await load()
    return !!reply?.ok
  }

  const watch = async (id: string) => {
    setOpening(id)
    setError(await openRun({ id }))
    setOpening(null)
  }

  if (listed === 'loading') return <Tab><p style={hintStyle}>Cargando…</p></Tab>
  if (!listed) return <Tab><p style={hintStyle}>Conecta a Eurus para ver sus rutinas.</p></Tab>

  const form = editing && (
    <RoutineForm key={editing.id ?? 'new'} initial={editing} servers={listed.servers} projects={listed.projects} error={error}
      onCancel={() => { setEditing(null); setError(null) }}
      onSave={async (routine) => { if (await act('routineSave', { routine })) setEditing(null) }} />
  )
  return (
    <Tab>
      <Section title="Rutinas" actions={<Action onClick={() => { setError(null); setEditing(NEW) }}><Plus size={11} strokeWidth={1.5} /> Agregar</Action>}>
        <p style={hintStyle}>Eurus las hace solo, al encenderse o a la hora que elijas mientras esté abierto, y te habla únicamente si hay algo que importe.</p>
        {error && !editing && <p role="alert" style={alertStyle}>{error}</p>}
      </Section>
      {editing && !editing.id && form}
      {listed.routines.map((r) => (editing?.id === r.id ? <div key={r.id}>{form}</div> : (
        <Section key={r.id} title={r.name} actions={<>
          {r.session && <button className="eu-ghost" title="Ver sesión" aria-label={`Ver la última sesión de ${r.name}`} disabled={opening === r.id} onClick={() => watch(r.id)}><Eye size={13} strokeWidth={1.5} /></button>}
          <button className="eu-ghost" title="Ejecutar ahora" aria-label={`Ejecutar ahora ${r.name}`} disabled={r.running} onClick={() => act('routineRun', { id: r.id })}><Play size={13} strokeWidth={1.5} /></button>
          <button className="eu-ghost" title="Editar" aria-label={`Editar ${r.name}`} onClick={() => { setError(null); setEditing(r) }}><Pencil size={13} strokeWidth={1.5} /></button>
          <DeleteButton size={13} what={`la rutina ${r.name}`} onDelete={() => act('routineDelete', { id: r.id })} />
          <Toggle on={r.enabled} label={`Rutina: ${r.name}`} onChange={(enabled) => act('routineSave', { routine: { ...r, enabled } })} />
        </>}>
          <span style={{ fontSize: 11 }}>{r.instruction}</span>
          <span style={hintStyle}>{[whenText(r), r.project, r.level !== 'read' && levelOf(r).label, r.servers.join(', ')].filter(Boolean).join(' · ')}</span>
          <span style={r.last.status === 'error' && !r.running ? alertStyle : hintStyle}>{lastRun(r)}</span>
        </Section>
      )))}
    </Tab>
  )
}

function Chip({ on, title, disabled, onClick, children }: { on: boolean; title?: string; disabled?: boolean; onClick: () => void; children: React.ReactNode }) {
  return <button type="button" className="eu-chip" aria-pressed={on} title={title} disabled={disabled} onClick={onClick}>{children}</button>
}

const rowStyle: React.CSSProperties = { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 6 }

function RoutineForm({ initial, servers, projects, error, onSave, onCancel }: {
  initial: Routine; servers: RoutineServer[]; projects: string[]; error: string | null; onSave: (r: Routine) => Promise<void>; onCancel: () => void
}) {
  const [draft, setDraft] = useState(initial)
  const [time, setTime] = useState('')
  const set = (patch: Partial<Routine>) => setDraft((d) => ({ ...d, ...patch }))
  const choices = serverChoices(servers, initial.servers)
  const at = time && !draft.at.includes(time) ? [...draft.at, time] : draft.at

  return (
    <Section title={initial.id ? 'Editar rutina' : 'Nueva rutina'}>
      <label className="eu-field-label">Nombre
        <input className="eu-field" value={draft.name} maxLength={60} placeholder="GitHub" onChange={(e) => set({ name: e.target.value })} />
      </label>
      <label className="eu-field-label">Qué hace y qué te importa
        <textarea className="eu-field" rows={3} value={draft.instruction} maxLength={400} placeholder="Revisa mis PRs que fallan y los que esperan mi revisión" onChange={(e) => set({ instruction: e.target.value })} />
      </label>
      <label className="eu-field-label">Proyecto
        <select className="eu-field" value={draft.project} onChange={(e) => set({ project: e.target.value, ...(!e.target.value && { level: 'read' }) })}>
          <option value="">Ninguno</option>
          {[...new Set([...projects, initial.project])].filter(Boolean).map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
      </label>
      <div className="eu-field-label">Qué puede hacer mientras corre
        <div style={rowStyle}>
          {LEVELS.map(({ id, label }) => <Chip key={id} on={draft.level === id} disabled={id !== 'read' && !draft.project} onClick={() => set({ level: id })}>{label}</Chip>)}
        </div>
        <span style={hintStyle}>{levelOf(draft).note}{!draft.project && ' Para trabajar, elige un proyecto.'}</span>
        {draft.level === 'auto' && draft.servers.length > 0 && <span role="note" style={alertStyle}>Lo que lea de sus MCP lo escriben otros y podría darle órdenes mientras trabaja sola.</span>}
      </div>
      <div className="eu-field-label">MCP que usa
        <div style={rowStyle}>
          {choices.map(({ id, note }) => <Chip key={id} on={draft.servers.includes(id)} title={note} onClick={() => set({ servers: flip(draft.servers, id) })}>{id}{note && ` (${note})`}</Chip>)}
          {!choices.length && <span style={hintStyle}>Aún no hay ninguno: agrégalo en Ajustes → MCP.</span>}
        </div>
      </div>
      <div className="eu-field-label">Cuándo
        <div style={rowStyle}>
          <Chip on={draft.on_start} onClick={() => set({ on_start: !draft.on_start })}>Al encender</Chip>
          {draft.at.map((t) => <Chip key={t} on title={`Quitar ${t}`} onClick={() => set({ at: draft.at.filter((x) => x !== t) })}>{t} <X size={10} /></Chip>)}
          <input className="eu-field" type="time" aria-label="Hora nueva" value={time} style={{ width: 'auto' }} onChange={(e) => setTime(e.target.value)} />
          <Action disabled={!time} onClick={() => { set({ at }); setTime('') }}><Plus size={11} strokeWidth={1.5} /> Hora</Action>
        </div>
        {at.length > 0 && <div style={rowStyle}>{DAYS.map((d, i) => <Chip key={d} on={!draft.days.length || draft.days.includes(i)} onClick={() => {
          const days = flip(draft.days.length ? draft.days : DAYS.map((_, n) => n), i)
          set({ days: days.length === DAYS.length ? [] : days })
        }}>{d}</Chip>)}</div>}
      </div>
      {error && <p role="alert" style={alertStyle}>{error}</p>}
      <div style={rowStyle}>
        <button className="eu-outline-btn" onClick={() => onSave({ ...draft, at })}>Guardar rutina</button>
        <Action onClick={onCancel}>Cancelar</Action>
      </div>
    </Section>
  )
}

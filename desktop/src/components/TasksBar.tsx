import { useEffect, useState } from 'react'
import { Check, Circle, ListTodo, Plus, RotateCcw, X } from 'lucide-react'
import { taskRpc, useTasks, useTasksState, type Task } from '../hooks/useTasks'
import { groupTasks, looseRuns, searchDone, taskStatus } from '../lib/tasks'

/** The header button of the bar, with how many tasks wait for the user. */
export function TasksToggle({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  const { waiting } = useTasksState()
  const label = `${open ? 'Ocultar' : 'Mostrar'} tareas${waiting ? ` (${waiting} te esperan)` : ''}`
  return (
    <button className="eu-ghost" aria-pressed={open} aria-label={label} title={label} onClick={onToggle}>
      <ListTodo size={15} strokeWidth={1.5} />
      {waiting > 0 && <span style={{ fontSize: 10, fontVariantNumeric: 'tabular-nums' }}>{waiting}</span>}
    </button>
  )
}

/** Completing (or discarding) asks twice when its session is working: the second click stops it. */
export function CompleteButton({ task, onDone, discard }: { task: { ref: string; title: string }; onDone?: () => void; discard?: boolean }) {
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const complete = async () => {
    const r = await taskRpc('taskAction', { action: discard ? 'discard' : 'complete', ref: task.ref, stop: busy })
    if (r?.code === 'busy') return setBusy(true)
    if (r?.ok || r?.code === 'already_done') { setDone(true); onDone?.() }
  }
  const verb = discard ? 'descartar' : 'completar'
  const label = busy ? `Está trabajando: pulsa otra vez para detenerla y ${verb} ${task.title}`
    : discard ? `Descartar sin completar ${task.title}` : `Completar ${task.title}`
  const state = discard ? 'Descartada' : 'Hecha'
  const Icon = discard ? X : busy ? Check : Circle
  if (done) return <span role="status" aria-label={`${task.title}: ${state.toLowerCase()}`} title={state}>{discard ? <X size={14} strokeWidth={1.5} /> : <Check size={14} strokeWidth={1.5} />}</span>
  return (
    <button className="eu-ghost" onClick={() => void complete()} onBlur={() => setBusy(false)} aria-label={label} title={label}
      style={busy ? { color: 'var(--color-danger)' } : undefined}>
      <Icon size={14} strokeWidth={1.5} />
    </button>
  )
}

export type Run = { run: string; flow: string; stage: string; status: string; sessions?: string[] }

export function useFlowRuns(): Run[] {
  const [runs, setRuns] = useState<Run[]>([])
  useEffect(() => window.eurus?.onFlowsState((raw) => {
    try { setRuns(raw ? JSON.parse(raw).runs ?? [] : []) } catch { /* keep the last */ }
  }), [])
  return runs
}

export function RunRow({ run }: { run: Run }) {
  return (
    <button className="eu-info-task" onClick={() => window.eurus?.openFlowsWindow(undefined, run.run)}>
      <span>{run.flow}</span><em>flujo · {run.stage} · {run.status}</em>
    </button>
  )
}

function ProjectSection({ project, count, onAdded, children }: { project: string; count: number; onAdded?: () => void; children: React.ReactNode }) {
  const [adding, setAdding] = useState(false)
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const name = project === 'general' ? 'General' : project
  const close = () => { setAdding(false); setTitle(''); setFailed(false) }
  const add = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!title.trim() || busy) return
    setBusy(true)
    const r = await taskRpc('taskAction', { action: 'add', title, project })
    setBusy(false)
    setFailed(!r?.ok)
    if (r?.ok) { close(); onAdded?.() }
  }
  return (
    <section>
      <h4 style={{ alignItems: 'center', gap: 6 }}>
        {name}<span style={{ marginLeft: 'auto' }}>{count || ''}</span>
        {onAdded && (
          <button className="eu-ghost" style={{ height: 22, margin: '-4px 0' }} aria-label={`Agregar tarea en ${name}`} title={`Agregar tarea en ${name}`}
            aria-expanded={adding} onMouseDown={(e) => e.preventDefault()} onClick={() => (adding ? close() : setAdding(true))}>
            <Plus size={14} strokeWidth={1.5} />
          </button>
        )}
      </h4>
      {adding && (
        <form onSubmit={(e) => void add(e)}>
          <input className="eu-field" autoFocus value={title} onChange={(e) => setTitle(e.target.value)} aria-label={`Nueva tarea en ${name}`} placeholder="Nueva tarea…"
            onBlur={() => { if (!title.trim()) close() }} onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); close() } }} />
        </form>
      )}
      {failed && <p role="alert">No se pudo agregar la tarea.</p>}
      {children}
    </section>
  )
}

export default function TasksBar({ onOpen, current }: { onOpen: (task: Task) => void; current: string | null }) {
  const [tab, setTab] = useState<'active' | 'done'>('active')
  const [query, setQuery] = useState('')
  const { connected } = useTasksState()
  const { tasks, projects, reload } = useTasks(tab === 'done')
  const flowRuns = useFlowRuns()

  const row = (t: Task) => (
    <div key={t.ref} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      {t.done || t.discarded
        ? <button className="eu-ghost" aria-label={`Reabrir ${t.title}`} title={`Reabrir ${t.title}`}
            onClick={() => void taskRpc('taskAction', { action: 'reopen', ref: t.ref }).then(reload)}>
            <RotateCcw size={14} strokeWidth={1.5} />
          </button>
        : <CompleteButton task={t} onDone={reload} />}
      <button className="eu-info-task" style={{ flex: 1, minWidth: 0, margin: 0 }} aria-current={t.ref === current || undefined}
        onClick={() => onOpen(t)} title={`${t.title}\n${t.project}`}>
        <span>{t.title}</span><em>{t.done || t.discarded ? `${t.project} · ${t.done ?? t.discarded}` : taskStatus(t)}</em>
      </button>
      {!t.done && !t.discarded && <CompleteButton task={t} onDone={reload} discard />}
    </div>
  )

  const groups = tasks && tab === 'active' ? groupTasks(tasks) : null
  const runs = looseRuns(flowRuns, tasks ?? [])
  const pending = new Map(groups?.pending)
  const sections = [...new Set([...projects.slice(0, 1), ...pending.keys(), ...projects])]
  return (
    <aside className="eu-info" aria-label="Tareas">
      <div role="tablist" aria-label="Tareas" style={{ display: 'flex', gap: 12 }}>
        {(['active', 'done'] as const).map((id) => (
          <button key={id} role="tab" aria-selected={tab === id} className="eu-text-btn" style={{ opacity: tab === id ? 1 : 0.5 }}
            onClick={() => setTab(id)}>{id === 'active' ? 'Activas' : 'Hechas'}</button>
        ))}
      </div>
      {!connected ? <p>Las tareas aparecerán al conectar con Eurus.</p> : !tasks && <p>Leyendo las tareas…</p>}
      {groups && (
        <>
          {(groups.running.length > 0 || runs.length > 0) && (
            <section>
              <h4>En curso<span>{groups.running.length + runs.length}</span></h4>
              {groups.running.map(row)}
              {runs.map((r) => <RunRow key={r.run} run={r} />)}
            </section>
          )}
          {sections.map((project) => {
            const list = pending.get(project) ?? []
            return (
              <ProjectSection key={project} project={project} count={list.length} onAdded={projects.includes(project) ? reload : undefined}>
                {list.map(row)}
              </ProjectSection>
            )
          })}
          {tasks?.length === 0 && <p>No hay tareas pendientes.</p>}
        </>
      )}
      {tasks && tab === 'done' && (
        <section>
          <input className="eu-field" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Buscar tareas hechas" placeholder="Buscar…" />
          {searchDone(tasks, query).filter((t) => !t.discarded).map(row)}
        </section>
      )}
      {tasks && tab === 'done' && searchDone(tasks, query).some((t) => t.discarded) && (
        <section>
          <h4>Descartadas</h4>
          {searchDone(tasks, query).filter((t) => t.discarded).map(row)}
        </section>
      )}
    </aside>
  )
}

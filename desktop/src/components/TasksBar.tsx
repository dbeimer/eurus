import { useEffect, useState } from 'react'
import { Check, Circle, ListTodo, RotateCcw, X } from 'lucide-react'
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

export default function TasksBar({ onOpen, current }: { onOpen: (task: Task) => void; current: string | null }) {
  const [tab, setTab] = useState<'active' | 'done'>('active')
  const [query, setQuery] = useState('')
  const { connected } = useTasksState()
  const { tasks, reload } = useTasks(tab === 'done')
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
          {groups.pending.map(([project, list]) => (
            <section key={project}><h4>{project}<span>{list.length}</span></h4>{list.map(row)}</section>
          ))}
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

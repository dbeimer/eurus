import { useState } from 'react'
import { taskRpc, useTask, useTasksState, type TaskDetail } from '../hooks/useTasks'
import { STATE_LABEL } from '../hooks/useAgents'
import type { PanelInfo } from '../types/api'
import { CompleteButton, RunRow, useFlowRuns } from './TasksBar'

const name = (path: string) => path.split('/').pop() ?? path

/** A task's documents open in the reading window, which follows the file. They carry the task, so
 *  the window can complete it and review its parts. */
function openDocument(task: TaskDetail, path: string) {
  window.eurus?.contentShow({
    type: 'markdown', title: `${task.title} · ${name(path)}`, path,
    task: { ref: task.ref, title: task.title },
    source: { sourceType: 'panel', sourceId: task.ref },
  })
}

/** Stage, checklist, documents and code sessions of a task; beside its chat, or in its place
 *  while it has no session. */
export default function TaskView({ taskRef, agents, onSession, onDone }: {
  taskRef: string; agents: PanelInfo[]; onSession: (session: string) => void; onDone: () => void
}) {
  const { task, missing, reload } = useTask(taskRef)
  const { connected } = useTasksState()
  const [error, setError] = useState<string | null>(null)
  const runs = useFlowRuns()
  if (!task) {
    return <aside className="eu-info" aria-label="Tarea"><p>{missing ? 'Esta tarea ya no está.' : connected ? 'Leyendo la tarea…' : 'Aparecerá al conectar con Eurus.'}</p></aside>
  }
  const act = async (payload: object) => {
    const r = await taskRpc<{ session?: string }>('taskAction', { ref: task.ref, ...payload })
    setError(r && !r.ok ? r.code ?? 'error' : null)
    reload()
    return r
  }
  const closed = !!(task.done || task.discarded)
  const code = agents.filter((a) => task.codeSessions.includes(a.session))
  const documents = [...new Set([...task.documents, ...task.review.map((r) => r.file)])]
  const session = agents.find((a) => a.session === task.session)
  return (
    <aside className="eu-info" aria-label={`Tarea ${task.title}`}>
      <section>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {!closed && <CompleteButton task={task} onDone={onDone} />}
          <b style={{ flex: 1 }}>{task.title}</b>
          {!closed && <CompleteButton task={task} onDone={onDone} discard />}
        </div>
        <p>{[task.project, task.type, task.stage, task.due, task.done && `hecha ${task.done}`, task.discarded && `descartada ${task.discarded}`].filter(Boolean).join(' · ')}</p>
        {!closed && !session && (
          <button className="eu-outline-btn" onClick={() => void act({ action: 'start' }).then((r) => { if (r?.session) onSession(r.session) })}>
            {task.queued ? 'En cola' : 'Crear sesión'}
          </button>
        )}
        {!!task.deferred && <button className="eu-outline-btn" onClick={() => void act({ action: 'program' })}>Programar</button>}
        {error && <p className="eu-info-error" role="alert">{error}</p>}
      </section>
      {task.checklist.length > 0 && (
        <section>
          <h4>Checklist<span>{task.checklist.filter((p) => p.validated).length}/{task.checklist.length}</span></h4>
          {task.checklist.map((p, index) => (
            <label key={index} style={{ display: 'flex', gap: 6 }} title={p.validated ? `Validado: ${p.validated}` : p.command ?? 'Márcalo si lo compruebas tú'}>
              <input type="checkbox" checked={!!p.validated} disabled={!!p.validated || closed} onChange={() => void act({ action: 'check_point', index })} />
              <span>{p.text}</span>
            </label>
          ))}
          {!closed && <button className="eu-info-link" onClick={() => void act({ action: 'check' })}>Comprobar</button>}
        </section>
      )}
      {documents.length > 0 && (
        <section>
          <h4>Documentos</h4>
          {documents.map((path) => {
            const pending = task.review.filter((r) => r.file === path && !r.accepted).length
            return (
              <button key={path} className="eu-info-link" title={path} onClick={() => openDocument(task, path)}>
                {name(path)}{pending ? ` · ${pending} por revisar` : ''}
              </button>
            )
          })}
        </section>
      )}
      {runs.filter((r) => r.sessions?.some((s) => task.codeSessions.includes(s))).map((r) => <RunRow key={r.run} run={r} />)}
      {code.length > 0 && (
        <section>
          <h4>Sesiones de código</h4>
          {code.map((a) => (
            <button key={a.session} className="eu-info-task" onClick={() => onSession(a.session)}>
              <i data-state={a.state} /><span>{a.title || a.profileName || 'Sesión'}</span><em>{STATE_LABEL[a.state]}</em>
            </button>
          ))}
        </section>
      )}
    </aside>
  )
}

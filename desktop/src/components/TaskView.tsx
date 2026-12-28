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

async function openFile(task: TaskDetail, path: string) {
  const content = await window.eurus?.acpReadFile(path)
  if (content == null) return
  window.eurus?.contentShow({ type: 'text', title: name(path), path, content, source: { sourceType: 'panel', sourceId: task.ref } })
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
  const documents = [...new Set([...task.documents, ...task.review.map((r) => r.file)])].filter((p) => name(p) !== 'contexto.md')
  const attach = async () => {
    const files = (await window.eurus?.filesAttach())?.flatMap((a) => a.path ?? [])
    if (files?.length) await act({ action: 'update', files })
  }
  const session = agents.find((a) => a.session === task.session)
  const linkable = agents.filter((a) => a.kind !== 'task' && a.session !== task.session && !task.codeSessions.includes(a.session))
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
      <section>
        <h4>Contexto</h4>
        <textarea className="eu-field" key={task.detail} defaultValue={task.detail} readOnly={closed} aria-label="Contexto de la tarea" placeholder="Qué se quiere, por qué y qué se sabe…"
          onBlur={(e) => { if (e.target.value.trim() !== (task.detail ?? '')) void act({ action: 'update', detail: e.target.value }) }} />
        {task.contextFiles?.map((path) => (
          <button key={path} className="eu-info-link" title={path} onClick={() => void openFile(task, path)}>{name(path)}</button>
        ))}
        {!closed && <button className="eu-info-link" onClick={() => void attach()}>Adjuntar archivos…</button>}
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
      {runs.filter((r) => task.runs?.includes(r.run) || r.sessions?.some((s) => task.codeSessions.includes(s))).map((r) => <RunRow key={r.run} run={r} />)}
      {task.files && task.files.length > 0 && (
        <section>
          <h4>Archivos<span>{task.files.length}</span></h4>
          {task.files.map((path) => (
            <button key={path} className="eu-info-link" title={path} onClick={() => void openFile(task, path)}>{name(path)}</button>
          ))}
        </section>
      )}
      {code.length > 0 && (
        <section>
          <h4>Sesiones</h4>
          {code.map((a) => (
            <button key={a.session} className="eu-info-task" onClick={() => onSession(a.session)}>
              <i data-state={a.state} /><span>{a.title || a.profileName || 'Sesión'}</span><em>{STATE_LABEL[a.state]}</em>
            </button>
          ))}
        </section>
      )}
      {!closed && linkable.length > 0 && (
        <select className="eu-field" value="" aria-label="Ligar una sesión abierta a esta tarea" onChange={(e) => void act({ action: 'link', session: e.target.value })}>
          <option value="" disabled>Ligar una sesión abierta…</option>
          {linkable.map((a) => <option key={a.session} value={a.session}>{a.title || a.profileName || a.session}</option>)}
        </select>
      )}
    </aside>
  )
}

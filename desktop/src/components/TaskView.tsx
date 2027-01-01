import { useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { taskRpc, useTask, useTasksState, whyNot, type TaskDetail } from '../hooks/useTasks'
import { stageLines } from '../lib/tasks'
import { STATE_LABEL } from '../hooks/useAgents'
import type { PanelInfo } from '../types/api'
import { AsideLead } from './EuWindow'
import Criteria, { CriteriaMeter } from './Criteria'
import { StartCode, StartWithModel } from './ModelPicker'
import { CompleteButton, RunRow, useFlowRuns } from './TasksBar'

const STAGES = [['analysis', 'Análisis'], ['code', 'Código']] as const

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

/** Stage, acceptance criteria, documents and code sessions of a task, in the right bar. */
export default function TaskView({ taskRef, agents, onSession, onBack, onDone }: {
  taskRef: string; agents: PanelInfo[]; onSession: (session: string) => void; onBack: () => void; onDone: () => void
}) {
  const { task, missing, reload } = useTask(taskRef)
  const { connected } = useTasksState()
  const [error, setError] = useState<string | null>(null)
  const runs = useFlowRuns()
  const back = (
    <AsideLead>
      <button className="eu-text-btn" style={{ display: 'flex', alignItems: 'center', gap: 6 }} onClick={onBack} title="Volver a la lista de tareas">
        <ArrowLeft size={14} strokeWidth={1.5} />Tareas
      </button>
    </AsideLead>
  )
  if (!task) {
    return <aside className="eu-info" aria-label="Tarea">{back}<p>{missing ? 'Esta tarea ya no está.' : connected ? 'Leyendo la tarea…' : 'Aparecerá al conectar con Eurus.'}</p></aside>
  }
  const act = async (payload: object) => {
    const r = await taskRpc<{ session?: string; needs_model?: boolean }>('taskAction', { ref: task.ref, ...payload })
    setError(whyNot(r))
    reload()
    return r
  }
  const validated = task.checklist.filter((c) => c.state === 'validated').length
  const closed = !!(task.done || task.discarded)
  const linked = agents.filter((a) => a.session === task.session || task.codeSessions.includes(a.session))
  const documents = [...new Set([...task.documents, ...task.review.map((r) => r.file)])].filter((p) => name(p) !== 'contexto.md')
  const attach = async () => {
    const files = (await window.eurus?.filesAttach())?.flatMap((a) => a.path ?? [])
    if (files?.length) await act({ action: 'update', files })
  }
  const linkable = linked.length ? [] : agents.filter((a) => a.kind !== 'task')
  return (
    <aside className="eu-info" aria-label={`Tarea ${task.title}`}>
      {back}
      <section>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {!closed && <CompleteButton task={task} onDone={onDone} />}
          <b style={{ flex: 1 }}>{task.title}</b>
          {!closed && <CompleteButton task={task} onDone={onDone} discard />}
        </div>
        <p>{[task.project, task.type, task.stage, task.due, task.done && `hecha ${task.done}`, task.discarded && `descartada ${task.discarded}`].filter(Boolean).join(' · ')}</p>
        {!closed && !linked.length && !task.needsModel && (
          <button className="eu-outline-btn" onClick={() => void act({ action: 'start' }).then((r) => { if (r?.session && !r.needs_model) onSession(r.session) })}>
            {task.queued ? 'En cola' : 'Crear sesión'}
          </button>
        )}
        {!closed && task.needsModel && (
          <StartWithModel label="Empezar el análisis" offer={{ models: task.models ?? [], current: task.current, proposed: task.proposed, reason: task.reason }}
            onStart={(model) => act({ action: 'start', model, proposed_model: task.proposed, model_reason: task.reason }).then((r) => { if (r?.session && !r.needs_model) onSession(r.session) })} />
        )}
        {!closed && !!task.deferred && <StartCode task={task} onStart={(model) => act({ action: 'program', model })} />}
        {error && <p className="eu-info-error" role="alert">{error}</p>}
        {linked.map((a) => (
          <button key={a.session} className="eu-info-task" onClick={() => onSession(a.session)}>
            <i data-state={a.state} /><span>{a.title || a.profileName || 'Sesión'}</span><em>{STATE_LABEL[a.state]}</em>
          </button>
        ))}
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
          <h4>Criterios de aceptación<span>{validated}/{task.checklist.length}</span></h4>
          <CriteriaMeter items={task.checklist} />
          <Criteria items={task.checklist} onToggle={closed ? undefined : (index, on) => void act({ action: 'check_point', index, open: !on })} />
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
      {STAGES.map(([key, label]) => {
        const stage = task.stages?.[key]
        return stage && (stage.model || stage.seconds) ? (
          <section key={key}>
            <h4>{label}</h4>
            {stageLines(stage).map((line) => <p key={line}>{line}</p>)}
          </section>
        ) : null
      })}
      {task.files && task.files.length > 0 && (
        <section>
          <h4>Archivos<span>{task.files.length}</span></h4>
          {task.files.map((path) => (
            <button key={path} className="eu-info-link" title={path} onClick={() => void openFile(task, path)}>{name(path)}</button>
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

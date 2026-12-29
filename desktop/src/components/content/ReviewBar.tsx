import { useEffect, useState } from 'react'
import { taskRpc, whyNot, type TaskDetail } from '../../hooks/useTasks'
import { StartCode } from '../ModelPicker'

/** The parts of a plan or spec still to be reviewed: accept, ask for a change or for an
 *  explanation, one by one, or approve what is left (eurus-agent docs/tasks.md). */
export default function ReviewBar({ taskRef, file, content }: { taskRef: string; file: string; content: string }) {
  const [task, setTask] = useState<TaskDetail | null>(null)
  const [asking, setAsking] = useState<{ part: string; verdict: 'change' | 'explain' } | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [rev, setRev] = useState(0)
  // Read again after each action and each change of the file; the timer catches voice approvals.
  useEffect(() => {
    const load = () => void taskRpc<TaskDetail>('taskGet', { ref: taskRef }).then((r) => { if (r?.review) setTask(r) })
    load()
    const id = window.setInterval(load, 4000)
    return () => window.clearInterval(id)
  }, [taskRef, file, content, rev])
  const act = async (payload: object) => {
    const r = await taskRpc('taskAction', { ref: taskRef, ...payload })
    setError(whyNot(r))
    setRev((n) => n + 1)
  }
  const parts = task?.review.filter((p) => p.file === file) ?? []
  if (!task || !parts.length) return null
  const left = parts.filter((p) => !p.accepted)
  return (
    <section aria-label="Revisión por partes" style={{ maxHeight: '45%', overflowY: 'auto', padding: '6px 12px', display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
      {parts.map(({ part, digest, accepted }) => (
        <div key={part}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ flex: 1, minWidth: 0, opacity: accepted ? 0.5 : 1 }}>{accepted ? '✓ ' : ''}{part}</span>
            {!accepted && (
              <>
                <button className="eu-text-btn" aria-label={`Aceptar ${part}`} onClick={() => void act({ action: 'review_part', file, part, digest, verdict: 'ok' })}>Vale</button>
                <button className="eu-text-btn" aria-label={`Pedir un cambio en ${part}`} onClick={() => setAsking({ part, verdict: 'change' })}>Cambiar</button>
                <button className="eu-text-btn" aria-label={`Pedir explicación de ${part}`} onClick={() => setAsking({ part, verdict: 'explain' })}>Explicar</button>
              </>
            )}
          </div>
          {asking?.part === part && (
            <form onSubmit={(e) => { e.preventDefault(); void act({ action: 'review_part', file, part, digest, verdict: asking.verdict, text }); setAsking(null); setText('') }}>
              <input autoFocus className="eu-field" style={{ width: '100%' }} value={text} onChange={(e) => setText(e.target.value)}
                aria-label={asking.verdict === 'change' ? 'Qué cambiar' : 'Qué explicar'} placeholder={asking.verdict === 'change' ? '¿Qué cambio?' : '¿Qué no se entiende?'} />
            </form>
          )}
        </div>
      ))}
      {left.length > 0 && <button className="eu-outline-btn" style={{ alignSelf: 'flex-start' }} onClick={() => void act({ action: 'approve_rest' })}>Aprobar lo que queda</button>}
      {left.length === 0 && !!task.deferred && !task.done && !task.discarded && (
        <>
          <span>Todo aprobado. El código empieza cuando quieras.</span>
          <StartCode task={task} onStart={(model) => act({ action: 'program', model })} />
        </>
      )}
      {error && <p role="alert" style={{ color: 'var(--color-danger)', margin: 0 }}>{error}</p>}
    </section>
  )
}

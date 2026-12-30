import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { useVoiceAssistant } from '@livekit/components-react'
import { agentRpc, type Reply } from '../lib/agentRpc'
import type { Criterion, ModelOffer } from '../lib/eurusCard'
import { recall, remember } from '../lib/lastSeen'

/** A task as Eurus gives it (eurus-agent docs/tasks.md). */
export interface Task {
  ref: string; title: string; type: string; project: string
  due: string | null; overdue: boolean; stage: string | null
  waiting: { card?: { title?: string } } | null
  session: string | null; codeSessions: string[]; runs?: string[]
  criteria?: { validated: number; total: number }
  busy?: boolean; queued?: boolean; done?: string; discarded?: string; warning?: string
  /** Its session is open and waits for the model of the analysis: `models`, `current`, `proposed`, `reason`. */
  needsModel?: boolean; models?: ModelOffer['models']; current?: string | null; proposed?: string | null; reason?: string | null
}

/** What one stage took: without `tokens`, its agent does not report them. */
export interface Stage {
  model?: string; chosen_by?: string; proposed?: string; reason?: string; level?: 'light' | 'medium' | 'high'
  tokens?: { input: number; output: number; cacheRead: number; cacheWrite: number }
  seconds?: number; corrections?: number; result?: string
}

export interface TaskDetail extends Task {
  summary: string
  checklist: Criterion[]
  documents: string[]
  change: string | null
  review: { file: string; part: string; digest: string; accepted: boolean }[]
  /** Code approved and left for later, with what it can be written with. */
  deferred: unknown
  codeModels?: ModelOffer['models']; codeModel?: string | null; codeModelReason?: string | null
  stages?: { analysis?: Stage; code?: Stage }
  files?: string[]
  detail?: string
  contextFiles?: string[]
}

const WHY: Record<string, string> = {
  stale_review: 'El documento cambió: revísalo otra vez',
  model_unavailable: 'Ese modelo ya no está disponible: elige otro',
  documents_missing: 'Aún falta escribir el plan o el resumen',
  waiting_answer: 'Su sesión espera una respuesta tuya: contéstala antes',
  busy: 'Su sesión está trabajando',
}
/** What went wrong with an action, in words; null when nothing did. */
export const whyNot = (r: Reply | null) => (!r ? 'Sin conexión con Eurus' : r.ok ? null : WHY[r.code ?? ''] ?? r.code ?? 'error')

export const taskRpc = <T,>(method: 'taskList' | 'taskGet' | 'taskAction', payload: object) => agentRpc<T>(method, payload)

/** Eurus' `eurus.tasks` attribute: the revision to read again at, and how many wait. */
export function useTasksState(): { connected: boolean; rev: number; waiting: number } {
  const raw = useVoiceAssistant().agentAttributes?.['eurus.tasks']
  let state: { rev?: number; waiting?: number } = {}
  try { state = JSON.parse(raw || '{}') } catch { /* not JSON */ }
  return { connected: !!useVoiceAssistant().agent, rev: state.rev ?? 0, waiting: state.waiting ?? 0 }
}

type TaskList = { tasks: Task[]; projects?: string[]; active?: string | null }

/** `null` until Eurus answers for the first time ever: not the same as no tasks. Before it answers
 *  (or without the call) the list is the last one seen, so the window is never empty while waiting. */
export function useTasks(done: boolean): { tasks: Task[] | null; projects: string[]; active: string | null; reload: () => void } {
  const { connected, rev } = useTasksState()
  const name = `tasks.${done}`
  const [list, setList] = useState<TaskList | null>(() => recall<TaskList>(name))
  const reload = useCallback(() => {
    void taskRpc<TaskList>('taskList', { done }).then((r) => {
      if (r?.tasks) remember(name, { tasks: r.tasks, projects: r.projects, active: r.active })
      setList(r?.tasks ? r : recall<TaskList>(name))
    })
  }, [done, name])
  useEffect(() => { if (connected) reload(); else setList(recall<TaskList>(name)) }, [connected, rev, reload, name])
  return { tasks: list?.tasks ?? null, projects: list?.projects ?? [], active: list?.active ?? null, reload }
}

export function useNewTask(project: string, onAdded: () => void) {
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const clear = () => { setTitle(''); setError(null) }
  const add = async (e: FormEvent) => {
    e.preventDefault()
    if (!title.trim() || busy) return
    setBusy(true)
    const r = await taskRpc('taskAction', { action: 'add', title, project })
    setBusy(false)
    setError(whyNot(r))
    if (r?.ok) { clear(); onAdded() }
  }
  return { title, setTitle, busy, error, add, clear }
}

export function useTask(ref: string) {
  const { connected, rev } = useTasksState()
  return useTaskAt(ref, connected, rev)
}

/** The same in a window without the room, that cannot hear of changes: it asks again now and then. */
export function usePolledTask(ref: string) {
  const [turn, setTurn] = useState(0)
  useEffect(() => {
    const id = window.setInterval(() => setTurn((n) => n + 1), 3000)
    return () => window.clearInterval(id)
  }, [])
  return useTaskAt(ref, true, turn)
}

function useTaskAt(ref: string, connected: boolean, rev: number): { task: TaskDetail | null; missing: boolean; reload: () => void } {
  const [state, setState] = useState<{ task: TaskDetail | null; missing: boolean }>({ task: null, missing: false })
  const reload = useCallback(() => {
    void taskRpc<TaskDetail>('taskGet', { ref }).then((r) => {
      if (r) setState(r.code ? { task: null, missing: true } : { task: r, missing: false })
    })
  }, [ref])
  useEffect(() => { if (connected) reload() }, [connected, rev, reload])
  return { ...state, reload }
}

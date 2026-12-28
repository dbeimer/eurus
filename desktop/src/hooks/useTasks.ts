import { useCallback, useEffect, useState } from 'react'
import { useVoiceAssistant } from '@livekit/components-react'

/** A task as Eurus gives it (eurus-agent docs/tasks.md). */
export interface Task {
  ref: string; title: string; type: string; project: string
  due: string | null; overdue: boolean; stage: string | null
  waiting: { card?: { title?: string } } | null
  session: string | null; codeSessions: string[]; runs?: string[]
  busy?: boolean; queued?: boolean; done?: string; discarded?: string; warning?: string
}

export interface TaskDetail extends Task {
  summary: string
  checklist: { text: string; command?: string; validated?: string; byUser?: boolean }[]
  documents: string[]
  change: string | null
  review: { file: string; part: string; digest: string; accepted: boolean }[]
  deferred: unknown
  files?: string[]
  detail?: string
  contextFiles?: string[]
}

type Reply = { ok?: boolean; code?: string; rpcError?: string }

export async function taskRpc<T>(method: 'taskList' | 'taskGet' | 'taskAction', payload: object): Promise<(T & Reply) | null> {
  const reply = (await window.eurus?.agentRpc(method, payload).catch(() => null)) as (T & Reply) | null
  return !reply || reply.rpcError ? null : reply
}

/** Eurus' `eurus.tasks` attribute: the revision to read again at, and how many wait. */
export function useTasksState(): { connected: boolean; rev: number; waiting: number } {
  const raw = useVoiceAssistant().agentAttributes?.['eurus.tasks']
  let state: { rev?: number; waiting?: number } = {}
  try { state = JSON.parse(raw || '{}') } catch { /* not JSON */ }
  return { connected: !!useVoiceAssistant().agent, rev: state.rev ?? 0, waiting: state.waiting ?? 0 }
}

/** `null` until Eurus answers: not the same as no tasks. */
export function useTasks(done: boolean): { tasks: Task[] | null; projects: string[]; reload: () => void } {
  const { connected, rev } = useTasksState()
  const [tasks, setTasks] = useState<Task[] | null>(null)
  const [projects, setProjects] = useState<string[]>([])
  const reload = useCallback(() => {
    void taskRpc<{ tasks: Task[]; projects?: string[] }>('taskList', { done }).then((r) => { setTasks(r?.tasks ?? null); setProjects(r?.projects ?? []) })
  }, [done])
  useEffect(() => { if (connected) reload(); else setTasks(null) }, [connected, rev, reload])
  return { tasks, projects, reload }
}

export function useTask(ref: string): { task: TaskDetail | null; missing: boolean; reload: () => void } {
  const { connected, rev } = useTasksState()
  const [state, setState] = useState<{ task: TaskDetail | null; missing: boolean }>({ task: null, missing: false })
  const reload = useCallback(() => {
    void taskRpc<TaskDetail>('taskGet', { ref }).then((r) => {
      if (r) setState(r.code ? { task: null, missing: true } : { task: r, missing: false })
    })
  }, [ref])
  useEffect(() => { if (connected) reload() }, [connected, rev, reload])
  return { ...state, reload }
}

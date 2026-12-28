// What the Tasks bar shows, in which order. Pure, so it is checked without a window.
import type { Task } from '../hooks/useTasks'

export const plain = (s: string) => s.normalize('NFKD').replace(/\p{Diacritic}/gu, '').toLowerCase()

export const inProgress = (t: Task) => !!(t.waiting || t.busy || t.queued || t.codeSessions.length)

/** «En curso» (those waiting for the user first) and the rest by project, overdue first. */
export function groupTasks(tasks: Task[]): { running: Task[]; pending: [string, Task[]][] } {
  const running = tasks.filter(inProgress).sort((a, b) => Number(!!b.waiting) - Number(!!a.waiting))
  const byProject = new Map<string, Task[]>()
  for (const t of tasks.filter((t) => !inProgress(t)).sort((a, b) => Number(b.overdue) - Number(a.overdue))) {
    byProject.set(t.project, [...(byProject.get(t.project) ?? []), t])
  }
  return { running, pending: [...byProject] }
}

/** The task a `task` tool call is about, from what it answered: a mention in the chat. */
export function mentionedTask(title: string, output: string): { ref: string; title: string } | null {
  if (title !== 'task') return null
  try {
    const r = JSON.parse(output)
    const task = r?.task ?? r
    return r?.ok !== false && typeof task?.ref === 'string' && typeof task.title === 'string' && !task.done && !task.discarded
      ? { ref: task.ref, title: task.title } : null
  } catch { return null }
}

/** A flow running in one of these tasks' sessions shows inside its task, not on its own. */
export function looseRuns<R extends { sessions?: string[] }>(runs: R[], tasks: Task[]): R[] {
  const owned = new Set(tasks.flatMap((t) => t.codeSessions))
  const own = new Set(tasks.flatMap((t) => t.runs ?? []))
  return runs.filter((r) => !own.has((r as { run?: string }).run ?? '') && !r.sessions?.some((s) => owned.has(s)))
}

export function searchDone(tasks: Task[], query: string): Task[] {
  const words = plain(query).split(/\s+/).filter(Boolean)
  return tasks
    .filter((t) => words.every((w) => plain(`${t.title} ${t.project}`).includes(w)))
    .sort((a, b) => (b.done ?? b.discarded ?? '').localeCompare(a.done ?? a.discarded ?? ''))
}

export const taskStatus = (t: Task) =>
  t.waiting ? `espera: ${t.waiting.card?.title ?? 'tu respuesta'}`
    : [t.stage, t.busy ? 'trabajando' : t.queued ? 'en cola' : null, t.overdue ? 'vencida' : null, t.due, t.warning].filter(Boolean).join(' · ')

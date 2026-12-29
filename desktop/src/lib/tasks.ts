// What the Tasks bar shows, in which order. Pure, so it is checked without a window.
import type { Stage, Task } from '../hooks/useTasks'

export const plain = (s: string) => s.normalize('NFKD').replace(/\p{Diacritic}/gu, '').toLowerCase()
export const wordsOf = (query: string) => plain(query).split(/\s+/).filter(Boolean)
export const hasWords = (text: string, words: string[]) => words.every((w) => plain(text).includes(w))

export const projectName = (project: string) => (project === 'general' ? 'General' : project)

export const inProgress = (t: Task) => !!(t.waiting || t.busy || t.queued || t.needsModel || t.codeSessions.length)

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

/** «1 h 5 min», «3 min», «40 s». */
const lasted = (s: number) => {
  const min = Math.round(s / 60)
  return s < 60 ? `${Math.round(s)} s` : min < 60 ? `${min} min` : `${Math.floor(min / 60)} h${min % 60 ? ` ${min % 60} min` : ''}`
}

/** What a stage took, line by line. An agent that reports no tokens is «sin dato», never 0. */
export function stageLines(s: Stage): string[] {
  const n = (v: number) => v.toLocaleString('es')
  const t = s.tokens
  return [
    [s.model ?? 'modelo sin dato', s.chosen_by].filter(Boolean).join(' · '),
    s.proposed && s.proposed !== s.model ? `Propuesto: ${s.proposed}` : '',
    s.reason ?? '',
    s.level ? `Dificultad ${{ light: 'baja', medium: 'media', high: 'alta' }[s.level]}` : '',
    t ? `Tokens: ${n(t.input)} de entrada, ${n(t.output)} de salida, ${n(t.cacheRead + t.cacheWrite)} de caché` : 'Tokens: sin dato',
    s.seconds ? `Trabajó ${lasted(s.seconds)}` : '',
    s.corrections ? `${s.corrections} ${s.corrections === 1 ? 'corrección' : 'correcciones'}` : '',
    s.result ? `Resultado: ${s.result}` : '',
  ].filter(Boolean)
}

export function searchDone(tasks: Task[], query: string): Task[] {
  const words = wordsOf(query)
  return tasks
    .filter((t) => hasWords(`${t.title} ${t.project}`, words))
    .sort((a, b) => (b.done ?? b.discarded ?? '').localeCompare(a.done ?? a.discarded ?? ''))
}

/** Acceptance criteria validated of the total, when the task has them. */
const progress = (t: Task) => (t.criteria ? `${t.criteria.validated}/${t.criteria.total} criterios` : null)

export const taskStatus = (t: Task) =>
  t.waiting ? [progress(t), `espera: ${t.waiting.card?.title ?? 'tu respuesta'}`].filter(Boolean).join(' · ')
    : [progress(t), t.stage, t.busy ? 'trabajando' : t.needsModel ? 'elige su modelo' : t.queued ? 'en cola' : null, t.overdue ? 'vencida' : null, t.due, t.warning].filter(Boolean).join(' · ')

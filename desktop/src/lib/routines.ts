export interface Routine {
  id?: string; name: string; instruction: string; servers: string[]
  on_start: boolean; at: string[]; days: number[]; enabled: boolean
  /** The name of its project's card; empty, in none. */
  project: string
  /** What it may do while it runs alone. Above `read` it needs a project. */
  level: Level
}
export type Level = 'read' | 'ask' | 'auto'
export const LEVELS: { id: Level; label: string; note: string }[] = [
  { id: 'read', label: 'Solo leer', note: 'Revisa y te cuenta. No cambia archivos ni ejecuta comandos.' },
  { id: 'ask', label: 'Trabajar y preguntar', note: 'Trabaja en el proyecto y espera tu sí en lo que necesita permiso.' },
  { id: 'auto', label: 'Trabajar sola', note: 'Edita y ejecuta sin preguntar: el agente revisa cada acción y solo te consulta lo dudoso.' },
]
export const levelOf = (r: Routine) => LEVELS.find((l) => l.id === r.level) ?? LEVELS[0]
export interface ListedRoutine extends Routine {
  id: string; running: boolean; next: string | null; session: boolean
  last: { at: string; status: '' | 'quiet' | 'told' | 'error'; text: string }
}
export interface RoutineServer { id: string; status: string; reads: number | null }

export const DAYS = ['Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sá', 'Do']
export const NEW: Routine = { name: '', instruction: '', servers: [], on_start: true, at: [], days: [], enabled: true, project: '', level: 'read' }

export const FIELD_ERRORS: Record<string, string> = {
  name: 'Ponle un nombre de hasta 60 caracteres.',
  instruction: 'Escribe qué debe hacer, en hasta 400 caracteres.',
  servers: 'Elige al menos un MCP, o un proyecto.',
  project: 'Ese proyecto ya no existe: elige otro o «Ninguno».',
  level: 'Para trabajar necesita un proyecto: elige uno.',
  at: 'Elige «Al encender» o al menos una hora (hasta 6).',
  limit: 'Ya tienes 8 rutinas: borra una para agregar otra.',
}

export const SESSION_ERRORS: Record<string, string> = {
  no_session: 'Todavía no hay una sesión que ver.',
  expired: 'El agente ya no conserva esa sesión.',
  unavailable: 'El agente no respondió. Inténtalo otra vez.',
}

/** The run a notice comes from, hung from its bubble: the `routine` event of `eurus/tool`
 *  (agent/docs/tool-events.md). `session`, or the tab of Ajustes that fixes it if it had none. */
export interface RoutineRun { id: string; name: string; at: string; session?: string; profile?: string; fix?: 'mcp' | 'routines' }

export const isRoutineRun = (p: { type: string; title?: string; toolCallId?: string }): boolean =>
  p.type === 'tool_call' && p.title === 'routine' && !!p.toolCallId?.startsWith('routine_')

/** The runs of the events of one message; what cannot be read is left out. */
export function parseRuns(outputs: unknown[]): RoutineRun[] {
  return outputs.flatMap((raw) => {
    try {
      const run = JSON.parse(String(raw))
      const opens = typeof run?.session === 'string' || run?.fix === 'mcp' || run?.fix === 'routines'
      return typeof run?.id === 'string' && typeof run.name === 'string' && opens ? [run as RoutineRun] : []
    } catch { return [] }
  })
}

export const runLabel = (run: RoutineRun): string =>
  run.fix === 'mcp' ? 'Revisar conexión' : run.fix ? 'Ver rutina' : 'Ver sesión'

export const flip = <T,>(list: T[], item: T): T[] => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item])

const daysText = (days: number[]) => {
  const key = [...days].sort().join('')
  if (!key || key === '0123456') return 'cada día'
  if (key === '01234') return 'de lunes a viernes'
  return [...days].sort().map((d) => DAYS[d]).join(', ')
}

export function whenText(r: Routine): string {
  const times = r.at.length ? `${[...r.at].sort().join(', ')} ${daysText(r.days)}` : ''
  return [r.on_start ? 'al encender' : '', times].filter(Boolean).join(' · ')
}

export function outcomeText(r: ListedRoutine): string {
  const works = r.level !== 'read'
  if (r.running) return works ? 'Trabajando…' : 'Revisando…'
  if (!r.last.status) return 'Aún no se ha ejecutado'
  return { quiet: 'sin novedades', told: r.last.text, error: `no se pudo ${works ? 'terminar' : 'revisar'}: ${r.last.text}` }[r.last.status]
}

export function serverChoices(servers: RoutineServer[], chosen: string[]): { id: string; note: string }[] {
  const note = (s: RoutineServer) =>
    s.status === 'needs_auth' ? 'falta iniciar sesión' : s.status !== 'ready' ? 'sin conexión' : ''
  const known = servers.map((s) => ({ id: s.id, note: note(s) }))
  return [...known, ...chosen.filter((id) => !servers.some((s) => s.id === id)).map((id) => ({ id, note: 'sin conectar' }))]
}

/** A routine as Eurus gives it (../agent/docs/routines.md). */
export interface Routine {
  id?: string; name: string; instruction: string; servers: string[]
  on_start: boolean; at: string[]; days: number[]; enabled: boolean
}
export interface ListedRoutine extends Routine {
  id: string; running: boolean; next: string | null
  last: { at: string; status: '' | 'quiet' | 'told' | 'error'; text: string }
}
/** `reads`: how many of its tools only read; null while that cannot be known. */
export interface RoutineServer { id: string; status: string; reads: number | null }

export const DAYS = ['Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sá', 'Do']
export const NEW: Routine = { name: '', instruction: '', servers: [], on_start: true, at: [], days: [], enabled: true }

export const FIELD_ERRORS: Record<string, string> = {
  name: 'Ponle un nombre de hasta 60 caracteres.',
  instruction: 'Escribe qué debe revisar, en hasta 400 caracteres.',
  servers: 'Elige al menos un MCP.',
  at: 'Elige «Al encender» o al menos una hora (hasta 6).',
  limit: 'Ya tienes 8 rutinas: borra una para agregar otra.',
}

export const flip = <T,>(list: T[], item: T): T[] => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item])

const daysText = (days: number[]) => {
  const key = [...days].sort().join('')
  if (!key || key === '0123456') return 'cada día'
  if (key === '01234') return 'de lunes a viernes'
  return [...days].sort().map((d) => DAYS[d]).join(', ')
}

/** When it runs, in words. */
export function whenText(r: Routine): string {
  const times = r.at.length ? `${[...r.at].sort().join(', ')} ${daysText(r.days)}` : ''
  return [r.on_start ? 'al encender' : '', times].filter(Boolean).join(' · ')
}

/** What came of its last run. */
export function lastText(r: ListedRoutine, locale?: string): string {
  if (r.running) return 'Revisando…'
  if (!r.last.status) return 'Aún no se ha ejecutado'
  const at = new Date(r.last.at).toLocaleString(locale, { weekday: 'short', hour: '2-digit', minute: '2-digit' })
  const what = { quiet: 'sin novedades', told: r.last.text, error: `no se pudo revisar: ${r.last.text}` }[r.last.status]
  return `${at}: ${what}`
}

/** The servers to choose from: the connected ones and those the routine already names. */
export function serverChoices(servers: RoutineServer[], chosen: string[]): { id: string; note: string }[] {
  const note = (s: RoutineServer) =>
    s.status === 'needs_auth' ? 'falta iniciar sesión' : s.status !== 'ready' ? 'sin conexión' : s.reads === 0 ? 'no indica qué herramientas solo leen' : ''
  const known = servers.map((s) => ({ id: s.id, note: note(s) }))
  return [...known, ...chosen.filter((id) => !servers.some((s) => s.id === id)).map((id) => ({ id, note: 'sin conectar' }))]
}

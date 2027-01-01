export interface Routine {
  id?: string; name: string; instruction: string; servers: string[]
  on_start: boolean; at: string[]; days: number[]; enabled: boolean
}
export interface ListedRoutine extends Routine {
  id: string; running: boolean; next: string | null; session: boolean
  last: { at: string; status: '' | 'quiet' | 'told' | 'error'; text: string }
}
export interface RoutineServer { id: string; status: string; reads: number | null }

export const DAYS = ['Lu', 'Ma', 'Mi', 'Ju', 'Vi', 'Sá', 'Do']
export const NEW: Routine = { name: '', instruction: '', servers: [], on_start: true, at: [], days: [], enabled: true }

export const FIELD_ERRORS: Record<string, string> = {
  name: 'Ponle un nombre de hasta 60 caracteres.',
  instruction: 'Escribe qué debe hacer, en hasta 400 caracteres.',
  servers: 'Elige al menos un MCP.',
  at: 'Elige «Al encender» o al menos una hora (hasta 6).',
  limit: 'Ya tienes 8 rutinas: borra una para agregar otra.',
}

export const SESSION_ERRORS: Record<string, string> = {
  no_session: 'Todavía no hay una sesión que ver.',
  expired: 'El agente ya no conserva esa sesión.',
  unavailable: 'El agente no respondió. Inténtalo otra vez.',
}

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
  if (r.running) return 'Revisando…'
  if (!r.last.status) return 'Aún no se ha ejecutado'
  return { quiet: 'sin novedades', told: r.last.text, error: `no se pudo revisar: ${r.last.text}` }[r.last.status]
}

export function serverChoices(servers: RoutineServer[], chosen: string[]): { id: string; note: string }[] {
  const note = (s: RoutineServer) =>
    s.status === 'needs_auth' ? 'falta iniciar sesión' : s.status !== 'ready' ? 'sin conexión' : ''
  const known = servers.map((s) => ({ id: s.id, note: note(s) }))
  return [...known, ...chosen.filter((id) => !servers.some((s) => s.id === id)).map((id) => ({ id, note: 'sin conectar' }))]
}

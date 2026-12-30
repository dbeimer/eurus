import { useCallback, useEffect, useRef, useState } from 'react'
import { nameOf, type Item } from '../hooks/useConversations'
import { rowLine, RowText } from './SettingsRow'
import { Action, hintStyle, Section, Tab, Toggle } from './SettingsSection'

type Notes = {
  enabled: boolean
  /** Its folder, also with the notes off; empty: none. */
  vault: string
  /** Picked by the user; if not, the one that has the projects. */
  chosen: boolean
  /** The folder of the projects in this session. */
  projects: string
  projects_inside: boolean
  indexing: boolean
  indexed: number
}
type Status = {
  /** Missing in an Eurus started before this setting. */
  notes?: Notes
  state: 'none' | 'indexing' | 'words' | 'ready'
  read: number
  total: number
  sources: number
  pieces: number
  vectors: number
  model: string
  /** [ISO time, level, text], oldest first. */
  log: [string, string, string][]
}
type Source = { name: string; title: string; pieces: number; vectors: number; at: number }
type Piece = { at: number; text: string; vector: boolean }
type Hit = { source: string; title: string; at: number; text: string }

const STATES: Record<Status['state'], [dot: string, label: string]> = {
  none: ['disconnected', 'Sin crear'],
  indexing: ['connecting', 'Indexando'],
  words: ['error', 'Solo por palabras'],
  ready: ['connected', 'Listo'],
}
const HINTS: Record<Status['state'], string> = {
  none: 'Se crea con la primera búsqueda de Eurus en su memoria, o ahora desde aquí.',
  indexing: 'Eurus ya puede buscar por palabras. Por significado, en lo que ya tiene vector.',
  words: 'No hay vectores: Eurus busca solo por palabras. El motivo está en el registro; el modelo se vuelve a cargar al reiniciar Eurus.',
  ready: 'Se pone al día solo en cada búsqueda.',
}

/** The reply, or null when Eurus is not in the call, takes too long or fails. */
async function rpc<T>(method: string, payload: object = {}): Promise<T | null> {
  const reply = (await window.eurus?.agentRpc(method, payload).catch(() => null)) as (T & { ok?: boolean }) | null
  return reply?.ok ? reply : null
}

const count = (n: number, one: string, many: string) => `${n.toLocaleString('es')} ${n === 1 ? one : many}`
const day = (at: number) => new Date(at * 1000).toLocaleString('es', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })

const textStyle: React.CSSProperties = { margin: 0, fontSize: 11, lineHeight: 1.45, color: 'var(--color-fg-muted)', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }

/** Ajustes → Memoria: how the memory index is made, what it holds and what it finds. It asks
 *  Eurus every second while open (eurus/agent/docs/memory.md). */
export default function MemoryTab({ inputStyle, onProjectsMoved }: {
  inputStyle: React.CSSProperties
  /** Another projects folder was saved: it counts after restarting Eurus. */
  onProjectsMoved: () => void
}) {
  const [status, setStatus] = useState<Status | null>()
  const [titles, setTitles] = useState<Record<string, string>>({})
  const [building, setBuilding] = useState(false)

  const misses = useRef(0)
  const load = useCallback(async () => {
    const now = await rpc<Status>('memoryStatus')
    misses.current = now ? 0 : misses.current + 1
    // A late reply is not a lost connection: what was there stays until the third miss.
    setStatus((before) => now ?? (misses.current < 3 && before ? before : null))
  }, [])
  useEffect(() => {
    let timer = 0
    let open = true
    const poll = async () => {
      await load()
      if (open) timer = window.setTimeout(poll, 1000)
    }
    poll()
    return () => { open = false; clearTimeout(timer) }
  }, [load])

  const connected = !!status
  const sources = status?.sources
  useEffect(() => {
    if (!connected) return
    rpc<{ conversations: Item[] }>('conversationList').then((r) => {
      if (r) setTitles(Object.fromEntries(r.conversations.map((c) => [c.id, nameOf(c)])))
    })
  }, [connected, sources])

  if (status === undefined) return <Tab><span style={hintStyle}>Cargando…</span></Tab>
  if (status === null) return <Tab><span style={hintStyle}>Eurus no está conectado.</span></Tab>

  // `title`: the agent's, for a conversation already out of the history.
  const titleOf = (name: string, title: string) => (name === 'archive' ? 'Archivo de memoria' : titles[name] ?? (title || name))
  const build = async (rebuild: boolean) => {
    setBuilding(true)
    await rpc('memoryBuild', { rebuild })
    await load()
    setBuilding(false)
  }
  const { state, read, total, pieces, vectors } = status
  const [dot, label] = STATES[state]
  const reading = total > 0
  const amounts = [
    reading ? `${read} de ${count(total, 'fuente leída', 'fuentes leídas')}` : count(status.sources, 'fuente', 'fuentes'),
    count(pieces, 'fragmento', 'fragmentos'),
    `${vectors.toLocaleString('es')} con vector`,
  ].join(' · ')

  return (
    <Tab>
      <Section title="Índice" dot={dot} state={label}
        actions={
          <button className="eu-outline-btn" disabled={building || state === 'indexing'} onClick={() => build(state !== 'none')}>
            {state === 'none' ? 'Crear índice' : 'Rehacer'}
          </button>
        }>
        {state === 'indexing' && (
          <progress className="eu-progress" aria-label="Progreso del índice"
            {...(reading ? { value: read, max: total } : pieces ? { value: vectors, max: pieces } : {})} />
        )}
        {state !== 'none' && <span style={{ fontSize: 12, color: 'var(--color-fg-2)', fontVariantNumeric: 'tabular-nums' }}>{amounts}</span>}
        <span style={hintStyle}>{HINTS[state]}{status.model && ` Modelo: ${status.model}.`}</span>
      </Section>
      {status.notes && <ObsidianNotes notes={status.notes} reload={load} />}
      {status.notes && <Projects folder={status.notes.projects} onMoved={onProjectsMoved} />}
      <TestSearch inputStyle={inputStyle} titleOf={titleOf} />
      <Indexed pieces={pieces} titleOf={titleOf} />
      <Section title="Registro">
        {status.log.length ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 3, fontFamily: 'ui-monospace, monospace', fontSize: 10.5, lineHeight: 1.45, overflowWrap: 'anywhere' }}>
            {[...status.log].reverse().map(([at, level, text], i) => (
              <span key={status.log.length - i} style={{ color: level === 'info' ? 'var(--color-fg-muted)' : 'var(--color-danger)' }}>
                {at.slice(11)} {text}
              </span>
            ))}
          </div>
        ) : <span style={hintStyle}>Nada desde que se inició Eurus.</span>}
      </Section>
    </Tab>
  )
}

/** Null when it was saved; if not, why. */
async function saveConfig(changes: Record<string, unknown>): Promise<string | null> {
  const reply = (await window.eurus?.agentRpc('setAgentConfig', { changes }).catch(() => null)) as { ok?: boolean; message?: string } | null
  return reply?.ok ? null : `No se guardó: ${reply?.message ?? 'Eurus no respondió.'}`
}

function ObsidianNotes({ notes, reload }: { notes: Notes; reload: () => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { enabled, vault, chosen } = notes

  const set = async (changes: Record<string, unknown>) => {
    setBusy(true)
    setError(await saveConfig(changes))
    await reload()
    setBusy(false)
  }
  const pick = async () => {
    const folder = await window.eurus?.setupPickFolder()
    if (folder) await set({ 'notes.vault': folder })
  }
  const label = 'Usar mis notas de Obsidian'
  const amount = count(notes.indexed, 'nota indexada', 'notas indexadas')
  return (
    <Section title="Notas de Obsidian" dot={enabled && vault ? (notes.indexing ? 'connecting' : 'connected') : 'disconnected'}
      state={!enabled ? 'Apagadas' : !vault ? 'Sin bóveda' : notes.indexing ? `Indexando · ${amount}` : amount}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <RowText title={label} description={enabled
          ? 'Eurus busca en tu bóveda y guarda ahí las notas nuevas.'
          : 'Eurus no lee ni busca en tu bóveda. Las notas de tus proyectos siguen funcionando.'} />
        <Toggle on={enabled} disabled={busy} label={label} onChange={(on) => set({ 'notes.enabled': on })} />
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <RowText title="Bóveda" byline={vault || (chosen ? 'La carpeta elegida no está o ya no es una bóveda.' : 'Ninguna: elige la carpeta que abres con Obsidian.')}
          description={vault ? `${chosen ? 'La elegiste tú.' : 'Detectada: contiene tus proyectos.'}${notes.projects_inside ? '' : ' Tus proyectos están en otra carpeta; se recomienda tenerlos dentro, pero no hace falta.'}` : undefined} />
        {chosen && <Action disabled={busy} onClick={() => set({ 'notes.vault': null })} title="Volver a la bóveda que contiene tus proyectos, si la hay">Quitar</Action>}
        <button className="eu-outline-btn" disabled={busy} onClick={pick}>{vault ? 'Cambiar…' : 'Elegir…'}</button>
      </div>
      {error && <span role="alert" style={{ ...hintStyle, color: 'var(--color-danger)' }}>{error}</span>}
      <span style={hintStyle}>
        Solo se leen las notas de texto (Markdown); las imágenes, los PDF, los audios y los videos no se indexan. Lo que no quieras que lea se excluye en Obsidian → Files and links → Excluded files. Elegir una bóveda no mueve, copia ni borra nada, y los cambios valen al momento, sin reiniciar.
      </span>
    </Section>
  )
}

/** `folder`: the one in use; another one is asked about first, as its projects are other ones. */
function Projects({ folder, onMoved }: { folder: string; onMoved: () => void }) {
  const [picked, setPicked] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const pick = async () => {
    const chosen = await window.eurus?.setupPickFolder()
    setError(null)
    if (chosen) setPicked(chosen === (saved ?? folder) ? null : chosen)
  }
  const save = async () => {
    setBusy(true)
    const failed = await saveConfig({ 'projects.dir': picked })
    setBusy(false)
    setError(failed)
    if (failed) return
    setSaved(picked)
    setPicked(null)
    onMoved()
  }
  return (
    <Section title="Proyectos">
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <RowText title="Carpeta de proyectos" byline={folder}
          description={saved && saved !== folder ? `Al reiniciar Eurus: ${saved}` : undefined} />
        <button className="eu-outline-btn" disabled={busy} onClick={pick}>Cambiar…</button>
      </div>
      {picked && (
        <div role="alert" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <RowText title="¿Usar esta carpeta?" byline={picked}
            description="No se mueve ni se copia nada: los proyectos que no estén en ella dejarán de verse hasta que vuelvas a la anterior." />
          <Action disabled={busy} onClick={() => setPicked(null)}>Cancelar</Action>
          <button className="eu-outline-btn" disabled={busy} onClick={save}>Usarla</button>
        </div>
      )}
      {error && <span role="alert" style={{ ...hintStyle, color: 'var(--color-danger)' }}>{error}</span>}
      <span style={hintStyle}>Puede estar dentro o fuera de la bóveda. El cambio cuenta al reiniciar Eurus; cierra antes las sesiones de tareas abiertas.</span>
    </Section>
  )
}

function TestSearch({ inputStyle, titleOf }: { inputStyle: React.CSSProperties; titleOf: (name: string, title: string) => string }) {
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [found, setFound] = useState<{ hits: Hit[]; by_meaning: boolean } | null>()

  const search = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setFound(await rpc('memorySearch', { query }))
    setBusy(false)
  }
  return (
    <Section title="Probar búsqueda" state={found && (found.by_meaning ? 'Por significado y palabras' : 'Solo por palabras')}>
      <form onSubmit={search} style={{ display: 'flex', gap: 8 }}>
        <input value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Pregunta para buscar en la memoria"
          placeholder="¿Qué quieres encontrar?" style={{ ...inputStyle, flex: 1 }} />
        <button className="eu-outline-btn" disabled={busy || !query.trim()}>{busy ? 'Buscando…' : 'Buscar'}</button>
      </form>
      {found === undefined && <span style={hintStyle}>Lo mismo que encuentra Eurus, sin pasar por la conversación. Si no hay índice, lo crea.</span>}
      {found === null && <span role="alert" style={{ ...hintStyle, color: 'var(--color-danger)' }}>La búsqueda no respondió. Si el índice se está creando, prueba al terminar.</span>}
      {found?.hits.length === 0 && <span style={hintStyle}>No se encontró nada.</span>}
      {found?.hits.map((h, i) => (
        <div key={i} style={{ ...(i ? rowLine : null), paddingTop: i ? 8 : 0 }}>
          <RowText title={titleOf(h.source, h.title)} byline={day(h.at)} />
          <p style={{ ...textStyle, marginTop: 3 }}>{h.text}</p>
        </div>
      ))}
    </Section>
  )
}

/** `pieces`: the index's total; the list is read again when it changes. */
function Indexed({ pieces, titleOf }: { pieces: number; titleOf: (name: string, title: string) => string }) {
  const [sources, setSources] = useState<Source[]>([])
  const [next, setNext] = useState<number | null>(null)
  const [open, setOpen] = useState<string>()

  const load = useCallback(async (offset: number) => {
    const r = await rpc<{ sources: Source[]; next: number | null }>('memorySources', { offset })
    if (!r) return
    setSources((before) => (offset ? [...before, ...r.sources] : r.sources))
    setNext(r.next)
  }, [])
  useEffect(() => { load(0) }, [load, pieces])

  return (
    <Section title="Indexado">
      {!sources.length && <span style={hintStyle}>Todavía no hay nada.</span>}
      <div>
        {sources.map((s, i) => (
          <div key={s.name} style={i ? rowLine : undefined}>
            <button aria-expanded={open === s.name} onClick={() => setOpen(open === s.name ? undefined : s.name)}
              style={{ display: 'flex', width: '100%', padding: '7px 0', background: 'none', border: 'none', cursor: 'pointer' }}>
              <RowText title={titleOf(s.name, s.title)} byline={`${day(s.at)} · ${count(s.pieces, 'fragmento', 'fragmentos')}`} />
            </button>
            {open === s.name && <Pieces key={s.pieces} source={s.name} />}
          </div>
        ))}
      </div>
      {next !== null && <Action onClick={() => load(next)}>Ver más</Action>}
    </Section>
  )
}

function Pieces({ source }: { source: string }) {
  const [pieces, setPieces] = useState<Piece[]>([])
  const [next, setNext] = useState<number | null>(null)

  const load = useCallback(async (offset: number) => {
    const r = await rpc<{ pieces: Piece[]; next: number | null }>('memoryPieces', { source, offset })
    if (!r) return
    setPieces((before) => (offset ? [...before, ...r.pieces] : r.pieces))
    setNext(r.next)
  }, [source])
  useEffect(() => { load(0) }, [load])

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, padding: '0 0 10px 12px' }}>
      {pieces.map((p, i) => (
        <div key={i}>
          <span style={hintStyle}>{day(p.at)} · {p.vector ? 'con vector' : 'sin vector'}</span>
          <p style={textStyle}>{p.text}</p>
        </div>
      ))}
      {next !== null && <Action onClick={() => load(next)}>Ver más</Action>}
    </div>
  )
}

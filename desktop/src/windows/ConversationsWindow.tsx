import React, { useCallback, useEffect, useState } from 'react'
import { History } from 'lucide-react'
import { EuCard, EuHeader, EuSplit } from '../components/EuWindow'

// The «Conversaciones» window: Eurus's saved conversations by day, the summary and events of the
// one picked, and «Retomar». History only: what the current conversation has loaded is
// ContextWindow. Data over agentRpc; contract: eurus-agent/docs/conversations.md.

/** A row of `conversationList`; `at` in epoch seconds, `events` the number of event lines. */
type Item = { id: string; at: number; summary: string; events: number; current: boolean }
/** `conversationRead`: the whole summary and the event lines (`HH:MM tipo: detalle`). */
type Detail = Omit<Item, 'events'> & { events: string[] }

const hour = (at: number) => new Date(at * 1000).toLocaleTimeString('es', { hour: '2-digit', minute: '2-digit' })
/** «Hoy», «Ayer» or the date: the heading the conversations are grouped under. */
function dayOf(at: number): string {
  const then = new Date(at * 1000)
  const midnight = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const days = Math.round((midnight(new Date()) - midnight(then)) / 86400000)
  if (days === 0) return 'Hoy'
  if (days === 1) return 'Ayer'
  return then.toLocaleDateString('es', { weekday: 'long', day: 'numeric', month: 'short' })
}
/** A summary is Markdown written for the model; here it reads as plain text. */
const plain = (text: string) => text.replace(/[*_`#>]+/g, '').replace(/[ \t]+/g, ' ').trim()
const eventsLabel = (n: number) => `${n} ${n === 1 ? 'evento' : 'eventos'}`

const ConversationsWindow: React.FC = () => {
  const [items, setItems] = useState<Item[] | null>(null) // null: Eurus has not answered yet
  const [picked, setPicked] = useState<string | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [resuming, setResuming] = useState(false)

  const load = useCallback(
    () =>
      window.eurus?.agentRpc('conversationList', {})
        .then((r: any) => { if (r?.conversations) setItems(r.conversations) })
        .catch(() => null),
    [],
  )

  // No events for this list: read it on open, when the window gets the focus, and (while Eurus
  // has not answered: it may not be in the call yet) every few seconds.
  useEffect(() => {
    load()
    window.addEventListener('focus', load)
    return () => window.removeEventListener('focus', load)
  }, [load])
  useEffect(() => {
    if (items) return
    const timer = setInterval(load, 3000)
    return () => clearInterval(timer)
  }, [items, load])

  // Nothing picked (or the picked one is gone): the current conversation, else the newest.
  const shown = items?.find((c) => c.id === picked) ?? items?.find((c) => c.current) ?? items?.[0] ?? null
  useEffect(() => {
    if (!shown) { setDetail(null); return }
    let stale = false
    window.eurus?.agentRpc('conversationRead', { id: shown.id })
      .then((r: any) => { if (!stale && r?.ok) setDetail(r) })
      .catch(() => null)
    return () => { stale = true }
  }, [shown?.id, shown?.at])

  // The reply can outlast the RPC (Eurus summarizes the conversation it leaves): whatever it
  // says, the list read afterwards tells which one is current.
  const resume = (id: string) => {
    setResuming(true)
    window.eurus?.agentRpc('conversationResume', { id }).catch(() => null).finally(() => {
      setResuming(false)
      load()
    })
  }

  const days: [string, Item[]][] = []
  for (const c of items ?? []) {
    const label = dayOf(c.at)
    const last = days[days.length - 1]
    if (last?.[0] === label) last[1].push(c)
    else days.push([label, [c]])
  }
  const loaded = detail && shown && detail.id === shown.id ? detail : null

  return (
    <EuCard className="eu-pane">
      <EuSplit
        sideLabel="Conversaciones guardadas"
        side={
          <>
            {days.map(([label, list]) => (
              <React.Fragment key={label}>
                <h4 className="eu-pane-label">{label}</h4>
                {list.map((c) => (
                  <button key={c.id} className="eu-conv-item" aria-current={c.id === shown?.id || undefined} onClick={() => setPicked(c.id)}>
                    <span className="eu-conv-when">
                      {hour(c.at)}
                      {c.current && <span className="eu-conv-tag"><span className="eu-dot" /> actual</span>}
                    </span>
                    <span className="eu-conv-summary">{plain(c.summary) || `Sin resumen · ${eventsLabel(c.events)}`}</span>
                  </button>
                ))}
              </React.Fragment>
            ))}
          </>
        }
        header={
          <EuHeader
            lights={false}
            mark={<History size={16} strokeWidth={1.5} />}
            title={shown ? `${dayOf(shown.at)}, ${hour(shown.at)}` : 'Conversaciones'}
            subtitle={shown ? (shown.current ? 'conversación actual' : eventsLabel(shown.events)) : undefined}
          >
            {shown && !shown.current && (
              <button
                className="eu-primary"
                style={{ height: 28, fontSize: 12 }}
                disabled={resuming}
                onClick={() => resume(shown.id)}
                title="Eurus guarda la conversación actual y sigue con esta"
              >
                {resuming ? 'Retomando…' : 'Retomar'}
              </button>
            )}
          </EuHeader>
        }
      >
        <div className="eu-pane-scroll">
          {!items && <p className="eu-pane-empty">Esperando a Eurus. Las conversaciones aparecen al conectar la llamada.</p>}
          {items && !shown && <p className="eu-pane-empty">Aún no hay conversaciones guardadas. Eurus guarda cada una con su resumen al empezar otra.</p>}
          {loaded && (
            <>
              <section>
                <h4 className="eu-pane-label">Resumen</h4>
                {loaded.summary
                  ? <p className="eu-conv-text">{plain(loaded.summary)}</p>
                  : <p className="eu-pane-hint" style={{ margin: 0 }}>Sin resumen: Eurus lo escribe al cerrar la conversación. Al retomarla lee sus eventos.</p>}
              </section>
              <section>
                <h4 className="eu-pane-label">Eventos<span>{loaded.events.length}</span></h4>
                {loaded.events.length === 0 && <p className="eu-pane-hint" style={{ margin: 0 }}>Ninguno.</p>}
                {loaded.events.map((line, i) => (
                  <div key={i} className="eu-pane-row eu-pane-line">
                    <time>{line.slice(0, 5)}</time>
                    <span>{line.slice(6)}</span>
                  </div>
                ))}
              </section>
            </>
          )}
        </div>
      </EuSplit>
    </EuCard>
  )
}

export default ConversationsWindow

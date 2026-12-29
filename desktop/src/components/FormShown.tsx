import { useRef, useState } from 'react'
import { useMaybeRoomContext } from '@livekit/components-react'
import { ChevronLeft, ChevronRight, Maximize2, Pause, Play } from 'lucide-react'
import { useImageUrl } from '../hooks/useImageUrl'
import { taskRpc, usePolledTask, useTask, whyNot } from '../hooks/useTasks'
import type { CardPart, CardRow } from '../lib/eurusCard'
import Carousel from './Carousel'
import Criteria, { CriteriaMeter } from './Criteria'
import { openMedia } from './openMedia'

/** A local image that keeps its proportions, with the button that enlarges it. */
export function Picture({ path, label }: { path: string; label: string }) {
  const { url, failed, fail } = useImageUrl(path)
  if (failed) return <span className="eu-picture eu-shot-none">Imagen no disponible</span>
  if (!url) return <span className="eu-picture eu-shot-none" />
  return (
    <span className="eu-picture">
      <img src={url} alt={label} onError={fail} />
      <button type="button" className="eu-shot-open" aria-label={`Ampliar ${label || 'la imagen'}`} title="Ampliar"
        onClick={(e) => { e.preventDefault(); void openMedia('image', label || 'Imagen', path) }}><Maximize2 size={12} /></button>
    </span>
  )
}

/** It plays where it is, one at a time; its bytes are asked for on the first click. */
function Audio({ path, label }: { path: string; label: string }) {
  const player = useRef<HTMLAudioElement>(null)
  const [url, setUrl] = useState<string>()
  const [failed, setFailed] = useState(!path)
  const [playing, setPlaying] = useState(false)
  const [at, setAt] = useState(0) // 0 to 1
  const name = label || path.split('/').pop() || 'Audio'
  const toggle = async () => {
    const el = player.current!
    if (playing) return el.pause()
    if (!url) {
      const data = await window.eurus?.filesAudio(path).catch(() => null)
      if (!data) return setFailed(true)
      el.src = data
      setUrl(data)
    }
    await el.play().catch(() => setFailed(true))
  }
  return (
    <>
      <button type="button" className="eu-audio" disabled={failed} aria-label={`${playing ? 'Pausar' : 'Reproducir'} ${name}`} onClick={() => void toggle()}>
        <span>{playing ? <Pause size={12} fill="currentColor" strokeWidth={0} /> : <Play size={12} fill="currentColor" strokeWidth={0} />}</span>
        {name}
        {failed ? <em>Audio no disponible</em> : null}
      </button>
      {at > 0 ? <div className="eu-meter" aria-hidden><i style={{ width: `${at * 100}%` }} /></div> : null}
      <audio ref={player} data-card onPause={() => setPlaying(false)} onEnded={() => setAt(0)}
        onPlay={(e) => { setPlaying(true); document.querySelectorAll<HTMLAudioElement>('audio[data-card]').forEach((a) => { if (a !== e.currentTarget) a.pause() }) }}
        onTimeUpdate={(e) => setAt(e.currentTarget.currentTime / (e.currentTarget.duration || 1))} />
    </>
  )
}

/** The criteria of a task, read from it: the card only names it. */
function Checklist({ part }: { part: CardPart }) {
  return useMaybeRoomContext() ? <InRoom part={part} /> : <Outside part={part} />
}
const InRoom = ({ part }: { part: CardPart }) => <Points part={part} {...useTask(part.task ?? '')} />
const Outside = ({ part }: { part: CardPart }) => <Points part={part} {...usePolledTask(part.task ?? '')} />

function Points({ part, task, missing, reload }: { part: CardPart } & ReturnType<typeof useTask>) {
  const [error, setError] = useState<string | null>(null)
  const items = task?.checklist ?? []
  const toggle = async (index: number, on: boolean) => {
    setError(whyNot(await taskRpc('taskAction', { ref: task?.ref, action: 'check_point', index, open: !on })))
    reload()
  }
  return (
    <>
      <div className="eu-form-label">
        <span>{part.label || task?.title || 'Criterios de aceptación'}</span>
        {items.length ? <output>{items.filter((c) => c.state === 'validated').length}/{items.length}</output> : null}
      </div>
      {items.length ? (
        <>
          <CriteriaMeter items={items} />
          <div className="eu-form-points"><Criteria items={items} onToggle={task?.done || task?.discarded ? undefined : (index, on) => void toggle(index, on)} /></div>
        </>
      ) : <div className="eu-form-left">{task ? 'Esta tarea aún no tiene criterios.' : missing || !part.task ? 'Esta tarea ya no está.' : 'Aparecerá al conectar con Eurus.'}</div>}
      {error ? <div role="alert" className="eu-form-error">{error}</div> : null}
    </>
  )
}

/** One card at a time: it turns over on a click, marking it goes on to the next unmarked one, and
 *  when all of the round are marked it says how it went.
 *  ponytail: what was marked lives only while the card is drawn; keeping it needs the host. */
function Flashcards({ part }: { part: CardPart }) {
  const cards = part.cards ?? []
  const all = cards.map((_, i) => i)
  const [deck, setDeck] = useState(all)
  const [at, setAt] = useState(0)
  const [turned, setTurned] = useState(false)
  const [from, setFrom] = useState<'left' | 'right'>('right')
  const [known, setKnown] = useState<Record<number, boolean>>({})
  if (!cards.length) return null
  const card = cards[deck[at]]
  const sure = deck.filter((i) => known[i]).length
  const missed = deck.filter((i) => known[i] === false)
  const done = deck.every((i) => known[i] !== undefined)
  const go = (to: number) => { if (to < 0 || to >= deck.length) return; setFrom(to < at ? 'left' : 'right'); setAt(to); setTurned(false) }
  const mark = (yes: boolean) => {
    const next = { ...known, [deck[at]]: yes }
    setKnown(next)
    const after = [...deck.keys()].map((k) => (at + 1 + k) % deck.length).find((k) => next[deck[k]] === undefined)
    if (after !== undefined) go(after)
  }
  const restart = (cardsOfRound: number[]) => { setDeck(cardsOfRound); setAt(0); setTurned(false); setFrom('right'); setKnown({}) }
  return (
    <div className="eu-form-part" role="group" aria-label={part.label || 'Flashcards'}
      onKeyDown={(e) => { if (!done && e.key === 'ArrowLeft') go(at - 1); if (!done && e.key === 'ArrowRight') go(at + 1) }}>
      <div className="eu-form-label"><span>{part.label}</span><output>{done ? `${deck.length}/${deck.length}` : `${at + 1}/${deck.length}`}</output></div>
      <div className="eu-meter" aria-hidden><i style={{ width: `${(deck.filter((i) => known[i] !== undefined).length / deck.length) * 100}%` }} /></div>
      {done ? (
        <>
          <div className="eu-flash-done eu-enter" role="status"><strong>{sure} de {deck.length}</strong>{missed.length ? `${missed.length} por repasar` : '¡Todas sabidas!'}</div>
          <div className="eu-flash-bar">
            {missed.length ? <button type="button" className="eu-flash-mark" onClick={() => restart(missed)}>Repasar las que faltan</button> : null}
            <button type="button" className="eu-flash-mark" onClick={() => restart(all)}>Empezar de nuevo</button>
          </div>
        </>
      ) : (
        <>
          <button type="button" key={deck[at]} className="eu-flash eu-enter" data-from={from} data-turned={turned} aria-live="polite" onClick={() => setTurned(!turned)}>
            <span className="eu-flip">
              <span aria-hidden={turned}>{card.front}<small>Toca para voltear</small></span>
              <span aria-hidden={!turned}>{card.back}<small>{card.front}</small></span>
            </span>
          </button>
          <div className="eu-flash-bar">
            <button type="button" aria-label="Anterior" disabled={at === 0} onClick={() => go(at - 1)}><ChevronLeft size={14} /></button>
            <button type="button" className="eu-flash-mark" aria-pressed={known[deck[at]] === false} onClick={() => mark(false)}>Repasar</button>
            <button type="button" className="eu-flash-mark" aria-pressed={known[deck[at]] === true} onClick={() => mark(true)}>La sabía</button>
            <button type="button" aria-label="Siguiente" disabled={at === deck.length - 1} onClick={() => go(at + 1)}><ChevronRight size={14} /></button>
          </div>
        </>
      )}
    </div>
  )
}

/** A part that is only shown: nothing to answer, so it has no number. */
export default function FormShown({ part }: { part: CardPart }) {
  const label = part.label ? <div className="eu-form-label">{part.label}</div> : null
  if (part.type === 'checklist') return <div role="group" className="eu-form-part" aria-label={part.label || 'Criterios de aceptación'}><Checklist part={part} /></div>
  if (part.type === 'flashcards') return <Flashcards part={part} />
  if (part.type === 'audio') return <div className="eu-form-part"><Audio path={part.path ?? ''} label={part.label} /></div>
  if (part.shots) { // several images in a row: the carousel of the options, with nothing to choose
    const names = part.shots.map((p, i) => p.label || `Imagen ${i + 1}`) // the carousel tells them apart by name
    const shots = part.shots.map((p, i) => ({ label: names.indexOf(names[i]) === i ? names[i] : `${names[i]} (${i + 1})`, path: p.path ?? '' }))
    return <div className="eu-form-part"><Carousel label={part.label || 'Imágenes'} images={Object.fromEntries(shots.map((p) => [p.label, p.path]))}
      options={shots.map((p) => ({ label: p.label, checked: false, pick: () => {} }))} /></div>
  }
  if (part.type === 'image') return <div className="eu-form-part">{label}<Picture path={part.path ?? ''} label={part.label} /></div>
  if (part.type === 'list') {
    return <div className="eu-form-part">{label}<ul className="eu-rows">{(part.value as CardRow[]).map((r) => <li key={r.id} className="eu-row"><span className="eu-row-text">{r.text}</span></li>)}</ul></div>
  }
  if (part.type === 'table') {
    const columns = part.columns ?? []
    return (
      <div className="eu-form-part">{label}
        <div className="eu-info-scroll"><table className="eu-info-table">
          <thead><tr>{columns.map((c) => <th key={c.id}>{c.label}</th>)}</tr></thead>
          <tbody>{(part.value as CardRow[]).map((r) => <tr key={r.id}>{columns.map((c) => <td key={c.id}>{r[c.id]}</td>)}</tr>)}</tbody>
        </table></div>
      </div>
    )
  }
  if (part.type === 'progress') {
    const [value, max] = [Number(part.value) || 0, part.max || 100]
    return (
      <div className="eu-form-part">
        <div className="eu-form-label"><span>{part.label}</span><output>{max === 100 ? `${value} %` : `${value}/${max}`}</output></div>
        <div className="eu-meter" role="progressbar" aria-label={part.label || 'Progreso'} aria-valuemin={0} aria-valuemax={max} aria-valuenow={value}><i style={{ width: `${(value / max) * 100}%` }} /></div>
      </div>
    )
  }
  return <div className="eu-form-part">{label}<div className="eu-form-note">{part.text}</div></div>
}

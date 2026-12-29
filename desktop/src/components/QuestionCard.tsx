import { useState, type PointerEvent, type ReactNode } from 'react'
import { ChevronDown, ChevronUp } from 'lucide-react'
import type { CardForm, CardOp, CardOption, CardPart, CardValue, Criterion, ModelOffer } from '../lib/eurusCard'
import AnsweredForm from './AnsweredForm'
import Criteria from './Criteria'
import FormCard from './FormCard'
import FormShown from './FormShown'
import Grid from './Grid'
import ModelPicker from './ModelPicker'

/** The main window never activates on a click (`_setPreventsActivation:`): what is typed in would
 *  not get the keys. Other windows do by themselves. */
function takeKeyboard(e: PointerEvent) {
  if (document.hasFocus() || new URLSearchParams(location.search).get('window') !== 'input') return
  if ((e.target as Element).closest('textarea, input:not([type=radio], [type=checkbox], [type=range]), select, .eu-grip, .eu-form')) window.eurus?.inputFocus()
}

interface Props {
  title?: ReactNode
  /** Where it comes from, on the title's line. */
  origin?: ReactNode
  detail?: string
  /** Of a plan: what the user accepts with it. */
  criteria?: Criterion[]
  /** Of a card that starts code: the models it can be written with. */
  offer?: ModelOffer
  options: CardOption[]
  /** Of a card with fields: them, and what the host holds while it is open. */
  parts?: CardPart[]
  send?: string
  /** Of an `info` card: its parts are only shown, there is nothing to answer. */
  info?: boolean
  /** Of a form in the history: what was sent, by part. */
  sent?: Record<string, CardValue>
  form?: CardForm & { id: string }
  /** Absent: the card is read-only (in the history). */
  onAnswer?: (option: string | null, text?: string, model?: string, last?: { ops: CardOp[]; rev: number }) => void
  /** A question also takes words of one's own; a permission does not. */
  freeText?: boolean
  answered?: string | null
  children?: ReactNode
}

/** A question or a permission: what is asked, its options with what each one does, and the
 *  answer in one's own words. Nothing takes the focus: it never steals what is being typed. */
export default function QuestionCard({ title, origin, detail, criteria, offer, options, parts, info, sent, send, form, onAnswer, freeText, answered, children }: Props) {
  const [text, setText] = useState('')
  const [model, setModel] = useState(offer?.proposed ?? offer?.current ?? undefined)
  const [small, setSmall] = useState(false) // a card with parts, left in its title
  return (
    <div role="group" aria-label={typeof title === 'string' ? title : 'Pregunta'} onPointerDown={takeKeyboard} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--eu-gap)' }}>
      {title || origin ? (
        <div className="eu-asked-head">
          {title ? <div style={{ fontSize: parts ? 14 : 13, fontWeight: parts ? 600 : undefined, color: 'var(--color-fg)', whiteSpace: 'pre-wrap' }}>{title}</div> : null}
          {origin ? <div className="eu-asked-from">{origin}</div> : null}
          {parts ? (
            <button type="button" className="eu-ghost eu-asked-min" aria-expanded={!small} title={small ? 'Mostrar' : 'Minimizar'} aria-label={small ? 'Mostrar la tarjeta' : 'Minimizar la tarjeta'}
              onClick={() => setSmall(!small)}>{small ? <ChevronDown size={14} /> : <ChevronUp size={14} />}</button>
          ) : null}
        </div>
      ) : null}
      {/* Minimised it stays mounted: nothing in it is lost. */}
      <div className="eu-asked-body" hidden={small}>
      {detail ? <div style={{ fontSize: 12, color: 'var(--color-fg-2)', whiteSpace: 'pre-wrap', maxHeight: 220, overflowY: 'auto' }}>{detail}</div> : null}
      {criteria?.length ? (
        <section aria-label="Criterios de aceptación" style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12 }}>
          <span style={{ fontSize: 11, fontWeight: 500, color: 'var(--color-fg-tertiary)' }}>Criterios de aceptación</span>
          <Criteria items={criteria} commands />
        </section>
      ) : null}
      {offer ? <ModelPicker offer={offer} value={model ?? ''} onChange={setModel} disabled={!onAnswer} /> : null}
      {children}
      {options.map((o) => (
        <button key={o.id} type="button" className="eu-option" data-intent={o.intent} disabled={!onAnswer}
          onClick={() => onAnswer?.(o.id, text.trim() || undefined, model)}>
          <span style={{ flex: 1, minWidth: 0, padding: '7px 0' }}>
            {o.label}
            {o.effect ? <span style={{ display: 'block', marginTop: 2, fontSize: 11, lineHeight: 1.35, opacity: 0.65 }}>{o.effect}</span> : null}
          </span>
          {o.recommended ? <span style={{ flexShrink: 0, marginLeft: 12, padding: '2px 8px', borderRadius: 999, border: '0.5px solid currentColor', fontSize: 10, opacity: 0.6 }}>Recomendada</span> : null}
        </button>
      ))}
      {parts && form && onAnswer ? (
        <FormCard requestId={form.id} parts={parts} form={form} send={send || 'Enviar'} onSend={(ops, rev) => onAnswer('send', undefined, undefined, { ops, rev })} onCancel={() => onAnswer('cancel')} />
      ) : null}
      {info && parts?.length ? <div className="eu-form"><Grid parts={parts}>{(p) => <FormShown part={p} />}</Grid></div> : null}
      {parts && !info && !form ? <AnsweredForm parts={parts} sent={sent ?? {}} /> : null}
      {freeText && !parts && onAnswer ? (
        <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) onAnswer(null, text.trim()) }}>
          <input className="eu-field" style={{ width: '100%' }} value={text} onChange={(e) => setText(e.target.value)}
            aria-label="Responder con tus palabras" placeholder="O responde con tus palabras…" />
        </form>
      ) : null}
      {answered && !sent ? <div style={{ fontSize: 12, color: 'var(--color-fg-tertiary)' }}>Respondido: {answered}</div> : null}
      </div>
    </div>
  )
}

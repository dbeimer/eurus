import { useState, type ReactNode } from 'react'
import type { CardOption } from '../lib/eurusCard'

interface Props {
  title?: ReactNode
  detail?: string
  options: CardOption[]
  /** Absent: the card is read-only (in the history). */
  onAnswer?: (option: string | null, text?: string) => void
  /** A question also takes words of one's own; a permission does not. */
  freeText?: boolean
  answered?: string | null
  children?: ReactNode
}

/** A question or a permission: what is asked, its options with what each one does, and the
 *  answer in one's own words. Nothing takes the focus: it never steals what is being typed. */
export default function QuestionCard({ title, detail, options, onAnswer, freeText, answered, children }: Props) {
  const [text, setText] = useState('')
  return (
    <div role="group" aria-label={typeof title === 'string' ? title : 'Pregunta'} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {title ? <div style={{ fontSize: 13, color: 'var(--color-fg)', whiteSpace: 'pre-wrap' }}>{title}</div> : null}
      {detail ? <div style={{ fontSize: 12, color: 'var(--color-fg-2)', whiteSpace: 'pre-wrap', maxHeight: 220, overflowY: 'auto' }}>{detail}</div> : null}
      {children}
      {options.map((o) => (
        <button key={o.id} type="button" className="eu-option" data-intent={o.intent} disabled={!onAnswer}
          onClick={() => onAnswer?.(o.id, text.trim() || undefined)}>
          <span style={{ flex: 1, minWidth: 0, padding: '7px 0' }}>
            {o.label}
            {o.effect ? <span style={{ display: 'block', marginTop: 2, fontSize: 11, lineHeight: 1.35, opacity: 0.65 }}>{o.effect}</span> : null}
          </span>
          {o.recommended ? <span style={{ flexShrink: 0, marginLeft: 12, padding: '2px 8px', borderRadius: 999, border: '0.5px solid currentColor', fontSize: 10, opacity: 0.6 }}>Recomendada</span> : null}
        </button>
      ))}
      {freeText && onAnswer ? (
        <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) onAnswer(null, text.trim()) }}>
          <input className="eu-field" style={{ width: '100%' }} value={text} onChange={(e) => setText(e.target.value)}
            aria-label="Responder con tus palabras" placeholder="O responde con tus palabras…" />
        </form>
      ) : null}
      {answered ? <div style={{ fontSize: 12, color: 'var(--color-fg-tertiary)' }}>Respondido: {answered}</div> : null}
    </div>
  )
}

import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react'
import MatchField from './MatchField'
import { Check, Command, CornerDownLeft } from 'lucide-react'
import { isShown, missingParts, shownValues, type CardDrafts, type CardForm, type CardOp, type CardPart, type CardRow, type CardValue } from '../lib/eurusCard'
import Carousel, { type Choice } from './Carousel'
import Grid from './Grid'
import FormShown, { Picture } from './FormShown'
import RowsField, { OrderField } from './FormRows'
import TextField from './TextField'

interface Props {
  requestId: string
  parts: CardPart[]
  form: CardForm
  send: string
  onSend: (ops: CardOp[], rev: number) => void
  /** Discards the card unanswered. */
  onCancel: () => void
}

/** A card with fields. The ACP host holds what is chosen: a click shows at once and sends only that
 *  change; what others change (Eurus by voice, another window) arrives with a new `rev`. */
export default function FormCard({ requestId, parts, form, send, onSend, onCancel }: Props) {
  const [drafts, setDrafts] = useState<CardDrafts>({})
  const [failed, setFailed] = useState(false)
  const queue = useRef<Promise<unknown>>(Promise.resolve()) // one change after another, in order
  const typing = useRef(new Map<string, string>()) // texts not sent yet, by where they go
  const rev = useRef(form.rev)
  rev.current = form.rev
  const values = shownValues(form, drafts)

  const change = useCallback((ops: CardOp[], part?: string, sent?: CardValue) => {
    queue.current = queue.current.then(async () => {
      const result = await window.eurus?.confirmationCard({ requestId, rev: rev.current, ops }).catch(() => null)
      setFailed(!result?.ok)
      if (part) {
        setDrafts((drafts) => {
          const { [part]: mine, ...rest } = drafts
          if (!mine || mine.value !== sent) return drafts // changed again meanwhile: that one's answer decides
          return result?.ok ? { ...rest, [part]: { ...mine, rev: result.rev } } : rest
        })
      }
    })
  }, [requestId])

  const set = (part: CardPart, value: CardValue | undefined, op: CardOp) => {
    if (value === undefined) return change([op])
    setDrafts((d) => ({ ...d, [part.id]: { value } }))
    change([op], part.id, value)
  }

  const typed = useCallback((): CardOp[] => {
    const ops = [...typing.current].map(([at, value]): CardOp => ({ op: 'set', at, value }))
    typing.current.clear()
    return ops
  }, [])
  const flush = useCallback(() => {
    const ops = typed()
    if (ops.length) change(ops)
  }, [change, typed])
  useEffect(() => flush, [flush]) // the card moves to another window: what was typed goes with it

  const [written, setWritten] = useState<Record<string, boolean>>({}) // texts with something typed, for «missing»
  const empty = missingParts(parts, values).filter((id) => !written[id])

  const asked = parts.filter((p) => !isShown(p))

  const submit = () => { const ops = typed(); void queue.current.then(() => onSend(ops, rev.current)) }

  return (
    // Focusable so ⌘↵ also works after clicking an option, which takes no focus in WebKit.
    <div className="eu-form" tabIndex={-1} onKeyDown={(e) => {
      if (e.repeat || e.nativeEvent.isComposing) return
      const sends = e.key === 'Enter' && (e.metaKey || e.ctrlKey) && !empty.length
      if (!sends && e.key !== 'Escape') return
      e.preventDefault()
      e.stopPropagation() // Esc elsewhere closes or stops things
      if (sends) submit()
      else onCancel()
    }}>
      <Grid parts={parts}>{(part) => isShown(part) ? <FormShown part={part} /> : (
        <PartField n={asked.indexOf(part) + 1} part={part} value={values[part.id]} name={`${requestId}-${part.id}`} selected={form.selected}
          onSet={(value, op) => set(part, value, op)}
          onDraft={(value) => setDrafts((d) => ({ ...d, [part.id]: { value } }))}
          onType={(at, text) => { typing.current.set(at, text); setWritten((w) => ({ ...w, [at]: !!text })) }}
          onFlush={flush} />
      )}</Grid>
      {failed ? <div role="status" className="eu-form-error">No se pudo aplicar el cambio.</div> : null}
      <div className="eu-form-foot">
        <button type="button" className="eu-text-btn" title="Esc" onClick={onCancel}>Cancelar <kbd aria-hidden>esc</kbd></button>
        <span>
          {empty.length ? <span className="eu-form-left">{empty.length === 1 ? 'Falta 1 campo' : `Faltan ${empty.length} campos`}</span> : null}
          <button type="button" className="eu-primary" title="⌘↵" disabled={!!empty.length} onClick={submit}>
            {send}<kbd aria-hidden><Command size={11} /><CornerDownLeft size={11} /></kbd>
          </button>
        </span>
      </div>
    </div>
  )
}


interface FieldProps {
  n: number
  part: CardPart
  value: CardValue | undefined
  name: string
  selected?: string | null
  onSet: (value: CardValue | undefined, op: CardOp) => void
  onDraft: (value: CardValue) => void
  onType: (at: string, text: string) => void
  onFlush: () => void
}

function PartField({ n, part, value, name, selected, onSet, onDraft, onType, onFlush }: FieldProps) {
  const id = `${name}-field`
  const whole = (v: CardValue) => onSet(v, { op: 'set', at: part.id, value: v })
  const choices = (options: Choice[], type: 'radio' | 'checkbox', numbered = true) => part.images ? <Carousel options={options} images={part.images} type={type} name={name} label={part.label} /> : (
    <div className="eu-choices">
      {options.map((o, i) => (
        <label key={o.label} className="eu-choice">
          <input type={type} name={name} checked={o.checked} onChange={(e) => o.pick(e.target.checked)} />
          {numbered ? <span className="eu-form-n">{String.fromCharCode(65 + i)}</span> : null}
          {o.label}
          {type === 'checkbox' ? <Check className="eu-choice-mark" size={12} strokeWidth={2.5} aria-hidden /> : null}
        </label>
      ))}
    </div>
  )
  let field
  if (part.type === 'one') {
    field = choices((part.options ?? []).map((label) => ({ label, checked: value === label, pick: () => whole(label) })), 'radio')
  } else if (part.type === 'multi') {
    const chosen = Array.isArray(value) ? value as string[] : []
    field = choices((part.options ?? []).map((label) => ({
      label, checked: chosen.includes(label),
      pick: (on) => onSet((part.options ?? []).filter((o) => (o === label ? on : chosen.includes(o))), { op: 'set', at: `${part.id}.${label}`, value: on }),
    })), 'checkbox')
  } else if (part.type === 'yesno') {
    field = choices([true, false].map((v) => ({ label: v ? 'Sí' : 'No', checked: value === v, pick: () => whole(v) })), 'radio', false)
  } else if (part.type === 'compare') {
    field = <Compare part={part} name={name} value={value} onPick={whole} />
  } else if (part.type === 'order') {
    field = <OrderField part={part} value={Array.isArray(value) ? value as string[] : part.options ?? []} onEdit={onSet} />
  } else if (part.type === 'list' || part.type === 'table') {
    field = <RowsField part={part} value={Array.isArray(value) ? value as CardRow[] : []} selected={selected} onEdit={onSet} onType={onType} onFlush={onFlush} />
  } else if (part.type === 'match') {
    field = <MatchField part={part} value={value} onSet={whole} />
  } else if (part.type === 'slider') {
    field = <Slider id={id} part={part} value={typeof value === 'number' ? value : undefined} onDraft={onDraft} onSet={whole} />
  } else {
    field = <TextField id={id} value={typeof value === 'string' ? value : ''} hint={part.hint} onType={(text) => onType(part.id, text)} onFlush={onFlush} />
  }
  // A sentence with `___` is completed where the gap is.
  const gap = part.type === 'text' ? /_{3,}/.exec(part.label) : null
  if (gap) {
    return (
      <div role="group" className="eu-form-part" aria-label={`${n}. ${part.label}`} aria-current={selected === part.id || undefined}>
        <div className="eu-form-label eu-sentence">
          <span className="eu-form-n">{n}</span>
          <label htmlFor={id}>
            {part.label.slice(0, gap.index)}
            <TextField id={id} inline line value={typeof value === 'string' ? value : ''} hint={part.hint} onType={(text) => onType(part.id, text)} onFlush={onFlush} />
            {part.label.slice(gap.index + gap[0].length)}
          </label>
          {part.optional ? <span className="eu-form-left">Opcional</span> : null}
        </div>
      </div>
    )
  }
  const labelled = part.type === 'text' || part.type === 'slider'
  // What is chosen completes the sentence that has a gap for it.
  const hole = part.type === 'one' || part.type === 'multi' ? /_{3,}/.exec(part.label) : null
  const picked = Array.isArray(value) ? value.join(', ') : typeof value === 'string' ? value : ''
  const sentence = hole && picked
    ? <>{part.label.slice(0, hole.index)}<span className="eu-filled">{picked}</span>{part.label.slice(hole.index + hole[0].length)}</>
    : part.label
  return (
    <div role="group" className="eu-form-part" aria-label={`${n}. ${part.label}`} aria-current={selected === part.id || undefined}>
      <div className="eu-form-label">
        <span className="eu-form-n">{n}</span>
        <label htmlFor={labelled ? id : undefined}>{sentence}</label>
        {part.optional ? <span className="eu-form-left">Opcional</span> : null}
        {part.type === 'slider' ? <output htmlFor={id} data-empty={value === undefined || value === null || undefined}>{typeof value === 'number' ? value : 'Sin elegir'}</output> : null}
      </div>
      {field}
    </div>
  )
}

/** Options side by side, each fact at the same height in all of them. */
function Compare({ part, name, value, onPick }: { part: CardPart; name: string; value?: CardValue; onPick: (option: string) => void }) {
  const options = part.options ?? []
  const chosen = useRef<HTMLLabelElement>(null)
  useEffect(() => { chosen.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' }) }, [value]) // by voice it may be out of view
  const facts = [...new Set(options.flatMap((o) => Object.keys(part.facts?.[o] ?? {})))]
  return (
    <div className="eu-compare" style={{ gridTemplateRows: `repeat(${1 + Number(!!part.images) + facts.length}, auto)` }}>
      {options.map((o, i) => (
        <label key={o} ref={value === o ? chosen : undefined}>
          <input type="radio" name={name} checked={value === o} onChange={() => onPick(o)} aria-label={o} />
          <span className="eu-compare-name"><span className="eu-form-n">{i + 1}</span><b>{o}</b>{value === o ? <Check size={14} strokeWidth={2.5} aria-hidden /> : null}</span>
          {part.images ? <Picture path={part.images[o] ?? ''} label={o} /> : null}
          {facts.map((f) => <span key={f} className="eu-compare-fact"><small>{f}</small>{part.facts?.[o]?.[f] ?? '—'}</span>)}
        </label>
      ))}
    </div>
  )
}

/** Sent when let go, not while it moves. Untouched, it shows no value. */
function Slider({ id, part, value, onDraft, onSet }: { id: string; part: CardPart; value?: number; onDraft: (v: number) => void; onSet: (v: number) => void }) {
  const moved = useRef<number | null>(null)
  const settle = () => { if (moved.current !== null) { onSet(moved.current); moved.current = null } }
  const min = part.min ?? 0
  const max = part.max ?? 100
  const fill = value === undefined || max <= min ? 0 : (value - min) / (max - min)
  return (
    <div>
      <input id={id} type="range" className="eu-range" data-empty={value === undefined || undefined} min={min} max={max} step={part.step} value={value ?? min}
        onChange={(e) => { moved.current = parseFloat(e.target.value); onDraft(moved.current) }}
        onPointerUp={(e) => { if (value === undefined && moved.current === null) moved.current = parseFloat(e.currentTarget.value); settle() }}
        onKeyUp={settle} onBlur={settle}
        aria-valuetext={value === undefined ? 'Sin responder' : undefined}
        style={{ '--fill': fill } as CSSProperties} />
      <div className="eu-range-ends" aria-hidden><span>{min}</span><span>{max}</span></div>
    </div>
  )
}

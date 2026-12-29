import { Check, X } from 'lucide-react'
import { isRight, isShown, saidValue, type CardPart, type CardValue } from '../lib/eurusCard'
import FormShown from './FormShown'
import Grid from './Grid'

/** A sent form as it was left: what was written or chosen in its place, and its correction. */
export default function AnsweredForm({ parts, sent }: { parts: CardPart[]; sent: Record<string, CardValue> }) {
  const asked = parts.filter((p) => !isShown(p))
  // Each pair of a `match` counts on its own.
  const marks = asked.flatMap((p) => p.type === 'match' && Array.isArray(p.answer)
    ? p.answer.map((a, i) => String((sent[p.id] as string[] | undefined)?.[i] ?? '') === String(a))
    : [isRight(p, sent[p.id])]).filter((m) => m !== null)
  return (
    <div className="eu-form">
      <Grid parts={parts}>{(part) => isShown(part) ? <FormShown part={part} /> : <Answered n={asked.indexOf(part) + 1} part={part} value={sent[part.id]} />}</Grid>
      {marks.length && Object.keys(sent).length ? <div className="eu-score eu-enter" role="status"><strong>{marks.filter(Boolean).length} de {marks.length}</strong> correctas</div> : null}
    </div>
  )
}

function Answered({ n, part, value }: { n: number; part: CardPart; value?: CardValue }) {
  const right = value === undefined ? null : isRight(part, value)
  const wrong = right === false
  const options = (part.type === 'one' || part.type === 'multi') ? (part.options ?? []) : []
  const chosen = (Array.isArray(value) ? value : value === undefined ? [] : [value]).map(String)
  const good = part.answer === undefined ? [] : (Array.isArray(part.answer) ? part.answer : [part.answer]).map(String)
  const gap = part.type === 'text' || options.length ? /_{3,}/.exec(part.label) : null
  const filled = <span className="eu-filled" data-right={right ?? undefined}>{value === undefined ? '\u2003\u2003' : saidValue(value)}</span>
  const fix = wrong && part.answer !== undefined && (gap || !options.length) ? <span className="eu-fix">{saidValue(part.answer)}</span> : null
  if (part.type === 'match') return <Matched n={n} part={part} value={value} />
  return (
    <div className="eu-form-part">
      <div className={gap ? 'eu-form-label eu-sentence' : 'eu-form-label'}>
        <span className="eu-form-n">{n}</span>
        <span>{gap ? <>{part.label.slice(0, gap.index)}{filled}{fix}{part.label.slice(gap.index + gap[0].length)}</> : part.label}</span>
        {right === true ? <Check className="eu-mark" size={13} strokeWidth={2.5} aria-label="Correcta" /> : wrong ? <X className="eu-mark" size={13} strokeWidth={2.5} aria-label="Incorrecta" /> : null}
      </div>
      {options.length ? (
        <ul className="eu-picked">
          {options.map((o, i) => {
            const picked = chosen.includes(o)
            const isGood = good.includes(o)
            return <li key={o} data-picked={picked || undefined} data-wrong={(picked && good.length > 0 && !isGood) || undefined} data-good={(wrong && isGood) || undefined} data-right={(picked && isGood) || undefined}><span className="eu-form-n">{String.fromCharCode(65 + i)}</span>{o}</li>
          })}
        </ul>
      ) : gap || value === undefined ? null : <div>{filled}{fix}</div>}
      {wrong && part.why ? <div className="eu-why">{part.why}</div> : null}
    </div>
  )
}

/** The pairs as they were joined: a wrong one struck through, with its option beside. */
function Matched({ n, part, value }: { n: number; part: CardPart; value?: CardValue }) {
  const options = part.options ?? []
  const answer = Array.isArray(part.answer) ? part.answer.map(String) : []
  return (
    <div className="eu-form-part">
      <div className="eu-form-label"><span className="eu-form-n">{n}</span><span>{part.label}</span></div>
      <ul className="eu-matched">
        {(part.items ?? []).map((item, i) => {
          const chosen = Array.isArray(value) ? String(value[i] ?? '') : ''
          const right = value === undefined || answer[i] === undefined ? undefined : chosen === answer[i]
          return (
            <li key={item} data-right={right}>
              <span className="eu-letter">{chosen ? String.fromCharCode(65 + options.indexOf(chosen)) : ''}</span>
              {item}<span aria-hidden>→</span><span className="eu-filled" data-right={right}>{chosen || '\u2003\u2003'}</span>
              {right === false ? <span className="eu-fix">{answer[i]}</span> : null}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

import { useState } from 'react'
import type { CardPart, CardValue } from '../lib/eurusCard'

const letter = (i: number) => String.fromCharCode(65 + i)

/** Joining pairs: an item on the left is marked, then its option on the right; the item's box takes
 *  the option's letter and the next empty one is marked. */
export default function MatchField({ part, value, onSet }: { part: CardPart; value?: CardValue; onSet: (v: string[]) => void }) {
  const items = part.items ?? []
  const options = part.options ?? []
  const joined = items.map((_, i) => (Array.isArray(value) ? String(value[i] ?? '') : ''))
  const [at, setAt] = useState<number | null>(null)
  const active = at ?? Math.max(0, joined.indexOf(''))
  const join = (option: string) => {
    const next = joined.map((o, i) => (i === active ? option : o === option ? '' : o))
    const free = next.indexOf('')
    setAt(free < 0 ? active : free)
    onSet(next)
  }
  return (
    <div className="eu-match">
      <ul>
        {items.map((item, i) => (
          <li key={item}>
            <button type="button" aria-pressed={i === active} data-done={!!joined[i] || undefined} onClick={() => setAt(i)}>
              <span className="eu-letter">{joined[i] ? letter(options.indexOf(joined[i])) : ''}</span>{item}
            </button>
          </li>
        ))}
      </ul>
      <ul>
        {options.map((o, i) => (
          <li key={o}>
            <button type="button" data-done={joined.includes(o) || undefined} onClick={() => join(o)}>
              <span className="eu-letter">{letter(i)}</span>{o}
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

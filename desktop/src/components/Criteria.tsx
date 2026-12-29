import { Check, Circle, CircleDashed } from 'lucide-react'
import type { Criterion } from '../lib/eurusCard'

const STATE = { open: 'Pendiente', claimed: 'Por validar', validated: 'Validado' }

/** How many are validated. */
export function CriteriaMeter({ items }: { items: Criterion[] }) {
  const validated = items.filter((c) => c.state === 'validated').length
  return (
    <div className="eu-meter" role="progressbar" aria-label="Criterios validados" aria-valuemin={0} aria-valuemax={items.length} aria-valuenow={validated}>
      <i style={{ width: `${(validated / items.length) * 100}%` }} />
    </div>
  )
}

/** The acceptance criteria of a task, in its view and on the card that agrees them. Only what is
 *  validated is ticked; the user's own are the only ones they can tick. */
export default function Criteria({ items, commands, onToggle }: {
  items: Criterion[]
  /** Shows each command: on the card they are being accepted. In the view, only on hover. */
  commands?: boolean
  onToggle?: (index: number, validated: boolean) => void
}) {
  return (
    <ul className="eu-criteria">
      {items.map((c, index) => {
        const state = c.state ?? 'open'
        const Icon = state === 'validated' ? Check : state === 'claimed' ? CircleDashed : Circle
        const hint = [STATE[state], c.validated && `por ${c.validated}`, c.command].filter(Boolean).join(' · ')
        return (
          <li key={index} data-state={state}>
            {c.by_user && onToggle ? (
              <label title={hint}>
                <input type="checkbox" checked={state === 'validated'} onChange={(e) => onToggle(index, e.target.checked)} />
                <span>{c.text}</span>
              </label>
            ) : (
              <div title={hint}>
                <Icon size={13} strokeWidth={1.75} role="img" aria-label={STATE[state]} />
                <span>{c.text}{commands && c.command ? <code>{c.command}</code> : null}</span>
              </div>
            )}
            {c.by_user ? <em>lo compruebas tú</em> : state === 'claimed' ? <em>por validar</em> : null}
          </li>
        )
      })}
    </ul>
  )
}

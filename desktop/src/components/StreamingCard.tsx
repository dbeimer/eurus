import { isShown, type CardValue, type EurusCard } from '../lib/eurusCard'
import QuestionCard from './QuestionCard'

/** How many lines of each width stand for a part that is still being written, by its type. */
const SHELLS: Record<string, number[]> = {
  one: [70, 18, 18, 18], multi: [70, 18, 18, 18], match: [60, 40, 40, 40, 40], text: [80],
  table: [90, 90, 90], flashcards: [100], image: [100],
}

/** A card while its block arrives: its title and finished parts, then the shape of the next one. */
export default function StreamingCard({ card, next }: { card: EurusCard; next: string }) {
  // A form is drawn as it will be answered, fields and all, but nothing in it can be touched yet.
  const form = card.kind === 'form' ? { id: 'streaming', rev: 0, values: Object.fromEntries(
    (card.parts ?? []).filter((p) => !isShown(p) && p.value !== undefined).map((p) => [p.id, p.value as CardValue])) } : undefined
  return (
    <div className="eu-well eu-enter eu-generating" aria-busy style={{ padding: 'var(--eu-gap)', margin: 'var(--eu-gap) 0' }}>
      <div inert>
        <QuestionCard title={card.title || undefined} detail={card.detail} options={card.options}
          parts={card.parts?.length ? card.parts : undefined} info={card.kind === 'info'} form={form} onAnswer={form ? () => {} : undefined} />
      </div>
      <div className="eu-shell" data-type={next || undefined} aria-label="Generando la tarjeta">
        {(SHELLS[next] ?? [60, 35]).map((width, i) => <i key={i} style={{ width: `${width}%` }} />)}
      </div>
    </div>
  )
}

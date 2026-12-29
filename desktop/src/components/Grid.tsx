import type { ReactNode } from 'react'
import type { CardPart } from '../lib/eurusCard'

/** Images that follow each other, with no place of their own in the grid, are one carousel. */
function gallery(parts: CardPart[]): CardPart[] {
  const out: CardPart[] = []
  const loose = (p?: CardPart) => p?.type === 'image' && !p.span && !p.column
  for (const part of parts) {
    const last = out[out.length - 1]
    if (loose(part) && loose(last)) out[out.length - 1] = { ...last, label: '', shots: [...(last.shots ?? [last]), part] }
    else out.push(part)
  }
  return out
}

/** A card's parts in its grid: in order, those that follow each other with the same `column` stack
 *  in one, where `span` again shares a row. The styles are `.eu-form` in index.css. */
export default function Grid({ parts, children }: { parts: CardPart[]; children: (part: CardPart) => ReactNode }) {
  const runs: CardPart[][] = []
  for (const part of gallery(parts)) {
    const last = runs[runs.length - 1]
    if (part.column && last?.[0].column === part.column) last.push(part)
    else runs.push([part])
  }
  const slot = (part: CardPart) => <div key={part.id} className="eu-slot" data-span={part.span}>{children(part)}</div>
  return <>{runs.map((run) => run[0].column ? <div key={run[0].id} className="eu-stack">{run.map(slot)}</div> : slot(run[0]))}</>
}

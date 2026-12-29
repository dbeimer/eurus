import { useCallback, useEffect, useRef, useState } from 'react'
import { Check, ChevronLeft, ChevronRight, Maximize2 } from 'lucide-react'
import { useImageUrl } from '../hooks/useImageUrl'
import { openMedia } from './openMedia'

/** `label` names it and its image. */
export interface Choice { label: string; checked: boolean; pick: (on: boolean) => void }

/** Options with an image, in a row that scrolls sideways. What is chosen by voice comes into view. */
export default function Carousel({ options, images, type, name, label }: { options: Choice[]; images: Record<string, string>; /** Without it the images are only shown. */ type?: 'radio' | 'checkbox'; name?: string; label: string }) {
  const row = useRef<HTMLDivElement>(null)
  const [ends, setEnds] = useState({ left: true, right: true }) // nothing more on that side
  const measure = useCallback(() => {
    const el = row.current
    if (el) setEnds({ left: el.scrollLeft < 2, right: el.scrollLeft + el.clientWidth > el.scrollWidth - 2 })
  }, [])
  const target = useRef<HTMLElement | null>(null) // kept in the middle until the user scrolls
  const reveal = useCallback(() => {
    const [el, shot] = [row.current, target.current]
    if (el && shot) el.scrollTo({ left: shot.offsetLeft - (el.clientWidth - shot.offsetWidth) / 2 })
  }, [])
  useEffect(() => {
    // Each image takes its own width once it loads.
    const seen = new ResizeObserver(() => { reveal(); measure() })
    if (row.current) for (const el of [row.current, ...row.current.children]) seen.observe(el)
    return () => seen.disconnect()
  }, [measure, reveal])
  const before = useRef<string[]>([])
  const chosen = options.filter((o) => o.checked).map((o) => o.label)
  const key = chosen.join('\n')
  useEffect(() => {
    const added = options.findIndex((o) => o.checked && !before.current.includes(o.label))
    before.current = chosen
    target.current = (row.current?.children[added] as HTMLElement | undefined) ?? null
    reveal()
  }, [key]) // eslint-disable-line react-hooks/exhaustive-deps
  const free = () => { target.current = null }
  const move = (way: 1 | -1) => { free(); row.current?.scrollBy({ left: way * row.current.clientWidth * 0.8 }) }
  return (
    <div className="eu-shots" role="group" aria-label={label}>
      <div className="eu-shots-row" ref={row} onScroll={measure} onWheel={free} onPointerDown={free}>
        {options.map((o, i) => <Shot key={o.label} n={i + 1} option={o} path={images[o.label]} type={type} name={name} />)}
      </div>
      {ends.left ? null : <button type="button" className="eu-shots-move" data-way="left" aria-label="Ver las anteriores" onClick={() => move(-1)}><ChevronLeft size={16} /></button>}
      {ends.right ? null : <button type="button" className="eu-shots-move" data-way="right" aria-label="Ver las siguientes" onClick={() => move(1)}><ChevronRight size={16} /></button>}
    </div>
  )
}

function Shot({ n, option, path, type, name }: { n: number; option: Choice; path?: string; type?: 'radio' | 'checkbox'; name?: string }) {
  const { url, failed, fail } = useImageUrl(path ?? '')
  return (
    <div className="eu-shot">
      <label>
        {type ? <input type={type} name={name} checked={option.checked} onChange={(e) => option.pick(e.target.checked)} /> : null}
        {url && !failed ? <img src={url} alt="" onError={fail} /> : <span className="eu-shot-none">{failed ? (path ? 'Imagen no disponible' : 'Sin imagen') : null}</span>}
        <span className="eu-shot-label">
          <span className="eu-form-n">{n}</span>
          <span>{option.label}</span>
        </span>
        {option.checked ? <Check className="eu-shot-mark" size={20} strokeWidth={2.5} aria-hidden /> : null}
      </label>
      {url && !failed && path ? (
        <button type="button" className="eu-shot-open" aria-label={`Ampliar ${option.label}`} title="Ampliar"
          onClick={() => void openMedia('image', option.label, path)}><Maximize2 size={12} /></button>
      ) : null}
    </div>
  )
}

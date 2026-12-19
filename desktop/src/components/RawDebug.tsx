import { useState, useRef } from 'react'
import { createPortal } from 'react-dom'
import { Braces } from 'lucide-react'
import JsonTree from './JsonTree'

const PANEL_HEIGHT = 360

/** What a chunk is about, in a few words. */
function previewOf(data: unknown): string {
  const u = data as { content?: { text?: string }; title?: string; status?: string; sessionUpdate?: string } | null
  const t = u?.content?.text ?? u?.title ?? u?.status ?? u?.sessionUpdate
  return typeof t === 'string' ? t.slice(0, 60) : ''
}

/** The events behind one part of a message, as they arrived (`.eu-raw` in index.css). */
export default function RawDebug({ data, chunks }: { data: unknown; chunks?: unknown[] }) {
  const [pos, setPos] = useState<{ top: number; right: number } | null>(null) // null = closed
  const btnRef = useRef<HTMLButtonElement>(null)
  const many = chunks && chunks.length > 1

  const toggle = (e: React.MouseEvent) => {
    e.stopPropagation()
    const rect = btnRef.current!.getBoundingClientRect()
    setPos(pos ? null : {
      top: window.innerHeight - rect.bottom < PANEL_HEIGHT + 8 ? Math.max(8, rect.top - PANEL_HEIGHT - 4) : rect.bottom + 4,
      right: Math.max(8, Math.min(window.innerWidth - rect.right, window.innerWidth - 488)),
    })
  }

  return (
    <>
      <button ref={btnRef} className="eu-raw-btn" onClick={toggle} aria-expanded={!!pos} title="Datos del evento">
        <Braces size={12} />
        {many && chunks.length}
      </button>
      {pos && createPortal(
        <>
          <div style={{ position: 'fixed', inset: 0, zIndex: 59 }} onClick={() => setPos(null)} />
          <div className="eu-raw" style={{ ...pos, maxHeight: PANEL_HEIGHT }}>
            {many ? chunks.map((chunk, i) => (
              <details key={i}>
                <summary><span className="thought-arrow">{'\u25B6'}</span><b>Evento {i + 1}</b><span>{previewOf(chunk)}</span></summary>
                <JsonTree data={chunk} />
              </details>
            )) : <JsonTree data={data} />}
          </div>
        </>,
        document.body,
      )}
    </>
  )
}

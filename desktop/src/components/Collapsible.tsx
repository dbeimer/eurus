import { useState, type ReactNode } from 'react'
import { lineCount, previewOf, shouldFold } from '../lib/turnWindow'

/** Long text folds to a preview; `children(text)` is only mounted while open. */
export default function Collapsible({ text, children }: { text: string; children: (text: string) => ReactNode }) {
  const [open, setOpen] = useState(false)
  if (!shouldFold(text)) return <>{children(text)}</>
  return (
    <div>
      <button
        onClick={() => setOpen(!open)}
        style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: 0, fontSize: '10px', color: 'var(--color-fg-muted)' }}
      >
        {lineCount(text)} líneas · {open ? 'plegar' : 'desplegar'}
      </button>
      {open ? children(text) : <pre style={{ margin: 0, fontSize: '10px', color: 'var(--color-fg-tertiary)', whiteSpace: 'pre-wrap' }}>{previewOf(text)}</pre>}
    </div>
  )
}

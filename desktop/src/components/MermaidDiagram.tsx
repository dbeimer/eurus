import { useEffect, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import CodeBlock from './CodeBlock'

// Pele colors come from the app theme, so diagrams follow light/dark without re-rendering.
const theme = {
  '--pele-bg': 'transparent',
  '--pele-fg': 'var(--color-fg)',
  '--pele-muted': 'var(--color-fg-secondary)',
  '--pele-line': 'var(--color-fg-2)',
  '--pele-surface': 'var(--color-surface)',
  '--pele-surface-alt': 'var(--color-surface-alt)',
  '--pele-border': 'var(--color-edge-secondary)',
  '--pele-accent': 'var(--color-accent)',
  '--pele-font': 'inherit',
} as CSSProperties

export default function MermaidDiagram({ code }: { code: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    const el = ref.current
    if (!el) return
    let cancelled = false
    let destroy: (() => void) | undefined
    setFailed(false)
    // pele/lazy is itself loaded on demand, and it fetches each diagram type as its own Vite chunk.
    import('pele/lazy')
      .then(({ mountAsync }) => mountAsync(el, code))
      .then((mounted) => {
        if (cancelled) return mounted.destroy()
        destroy = () => mounted.destroy()
        if (mounted.error) setFailed(true)
      })
      .catch(() => { if (!cancelled) setFailed(true) })
    return () => { cancelled = true; destroy?.() }
  }, [code])

  return (
    <>
      {/* ponytail: invalid or half-streamed diagrams fall back to the source code block */}
      {failed && <CodeBlock code={code} lang="mermaid" />}
      <div ref={ref} style={{ ...theme, margin: '8px 0', overflowX: 'auto', display: failed ? 'none' : undefined }} />
    </>
  )
}

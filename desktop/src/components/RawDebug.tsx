import { useState, useRef } from 'react'
import { createPortal } from 'react-dom'
import JsonTree from './JsonTree'

function ChunkSection({ index, data }: { index: number; data: unknown }) {
  const [open, setOpen] = useState(false)
  const preview = (() => {
    try {
      const u = data as Record<string, unknown>
      const c = u?.content as Record<string, unknown> | undefined
      const t = c?.text ?? u?.title ?? u?.status ?? u?.sessionUpdate
      return typeof t === 'string' ? t.slice(0, 40) : null
    } catch {
      return null
    }
  })()
  return (
    <div style={{ borderBottom: '1px solid var(--color-edge-faint)' }}>
      <button
        onClick={() => setOpen((o) => !o)}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '8px',
          width: '100%',
          padding: '6px 2px',
          background: 'transparent',
          border: 'none',
          cursor: 'pointer',
          fontFamily: 'inherit',
          fontSize: '10.5px',
          textAlign: 'left',
          color: 'var(--color-fg-tertiary)',
          transition: 'color 0.15s',
        }}
      >
        <span style={{ fontWeight: 600, color: 'var(--color-accent)', fontSize: '10px', letterSpacing: '0.04em', flexShrink: 0 }}>
          chunk {index + 1}
        </span>
        {preview && (
          <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--color-fg-tertiary)', fontSize: '10px' }}>
            {preview}
          </span>
        )}
        <span style={{ flexShrink: 0, fontSize: '9px', color: 'var(--color-fg-tertiary)' }}>
          {open ? '\u25B2' : '\u25BC'}
        </span>
      </button>
      {open && <JsonTree data={data} />}
    </div>
  )
}

export default function RawDebug({ data, chunks }: { data: unknown; chunks?: unknown[] }) {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState({ top: 0, right: 0 })
  const btnRef = useRef<HTMLButtonElement>(null)

  const handleToggle = (e: React.MouseEvent) => {
    e.stopPropagation()
    if (!open && btnRef.current) {
      const rect = btnRef.current.getBoundingClientRect()
      const spaceBelow = window.innerHeight - rect.bottom
      const panelMaxHeight = 400
      setPos({
        top:
          spaceBelow < panelMaxHeight
            ? Math.max(4, rect.top - panelMaxHeight - 4)
            : rect.bottom + 4,
        right: window.innerWidth - rect.right,
      })
    }
    setOpen((o) => !o)
  }

  const hasChunks = chunks && chunks.length > 1

  return (
    <div style={{ position: 'relative', flexShrink: 0, alignSelf: 'flex-start' }}>
      <button
        ref={btnRef}
        onClick={handleToggle}
        title="Raw event data"
        style={{
          background: 'transparent',
          border: '1px solid var(--color-edge-soft)',
          color: 'var(--color-fg-tertiary)',
          fontFamily: 'inherit',
          fontSize: '9px',
          padding: '1px 5px',
          borderRadius: '3px',
          cursor: 'pointer',
          opacity: 0.35,
          whiteSpace: 'nowrap',
          transition: 'opacity 0.15s, color 0.15s, background 0.15s, border-color 0.15s',
        }}
        onMouseEnter={(e) => {
          const el = e.currentTarget
          el.style.opacity = '1'
          el.style.color = 'var(--color-accent)'
          el.style.background = 'var(--color-accent-bg)'
          el.style.borderColor = 'var(--color-accent-border)'
        }}
        onMouseLeave={(e) => {
          const el = e.currentTarget
          el.style.opacity = '0.35'
          el.style.color = 'var(--color-fg-tertiary)'
          el.style.background = 'transparent'
          el.style.borderColor = 'var(--color-edge-soft)'
        }}
      >
        {hasChunks ? `{ } \u00d7${chunks.length}` : '{ }'}
      </button>
      {open &&
        createPortal(
          <>
            <div
              style={{ position: 'fixed', inset: 0, zIndex: 59 }}
              onClick={() => setOpen(false)}
            />
            <div
              style={{
                position: 'fixed',
                zIndex: 60,
                background: 'var(--eu-glass), var(--color-surface)',
                backdropFilter: 'blur(24px)',
                border: '1px solid var(--color-edge-secondary)',
                borderRadius: '8px',
                padding: '12px 14px',
                fontSize: '11px',
                lineHeight: 1.6,
                color: 'var(--color-fg-2)',
                minWidth: '300px',
                maxWidth: '480px',
                maxHeight: '360px',
                overflow: 'auto',
                whiteSpace: 'pre',
                boxShadow: '0 12px 40px var(--color-overlay)',
                scrollbarWidth: 'thin',
                top: pos.top,
                right: pos.right,
              }}
            >
              {hasChunks ? (
                chunks.map((chunk, i) => <ChunkSection key={i} index={i} data={chunk} />)
              ) : (
                <JsonTree data={data} />
              )}
            </div>
          </>,
          document.body,
        )}
    </div>
  )
}

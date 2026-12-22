import { useState, useMemo } from 'react'
import { computeUnifiedDiff } from '../lib/diff'

interface DiffViewProps {
  path: string
  oldText: string | null
  newText: string
  initialExpanded?: boolean
  maxHeight?: string
}

export default function DiffView({ path, oldText, newText, initialExpanded = false, maxHeight = '300px' }: DiffViewProps) {
  const [expanded, setExpanded] = useState(initialExpanded)

  const lines = useMemo(() => {
    const diff = computeUnifiedDiff(oldText ?? '', newText)
    if (!diff) return null
    return diff.split('\n')
  }, [oldText, newText])

  const filename = path.split('/').pop() ?? path

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
      <button
        onClick={() => setExpanded((e) => !e)}
        style={{
          background: 'transparent',
          border: '1px solid var(--color-edge-secondary)',
          color: 'var(--color-fg-tertiary)',
          fontFamily: 'inherit',
          fontSize: '10px',
          padding: '2px 8px',
          borderRadius: '6px',
          cursor: 'pointer',
          textAlign: 'left',
          width: 'fit-content',
          transition: 'color 0.15s, background 0.15s',
        }}
        onMouseEnter={(e) => {
          ;(e.target as HTMLElement).style.color = 'var(--color-fg)'
          ;(e.target as HTMLElement).style.background = 'var(--color-surface-hover)'
        }}
        onMouseLeave={(e) => {
          ;(e.target as HTMLElement).style.color = 'var(--color-fg-tertiary)'
          ;(e.target as HTMLElement).style.background = 'transparent'
        }}
      >
        {expanded ? '\u25B2' : '\u25BC'} {filename}
      </button>
      {expanded && (
        <div
          style={{
            borderRadius: '8px',
            overflow: 'hidden',
            border: '1px solid var(--color-edge-soft)',
            maxHeight,
            overflowY: 'auto',
            scrollbarWidth: 'thin',
          }}
        >
          {!lines && (
            <span style={{ display: 'block', padding: '6px 10px', fontSize: '11px', color: 'var(--color-fg-tertiary)' }}>
              Sin cambios
            </span>
          )}
          {lines?.map((line, i) => {
            let bg = 'transparent'
            let color = 'var(--color-fg-2)'
            let fontStyle: 'normal' | 'italic' = 'normal'
            if (line.startsWith('+')) {
              bg = 'rgba(34,197,94,0.12)'
              color = 'var(--color-diff-add)'
            } else if (line.startsWith('-')) {
              bg = 'rgba(239,68,68,0.12)'
              color = 'var(--color-diff-del)'
            } else if (line.startsWith('@@')) {
              bg = 'rgb(var(--ink) / 0.04)'
              color = 'var(--color-fg-tertiary)'
              fontStyle = 'italic'
            }
            return (
              <div
                key={i}
                style={{
                  display: 'block',
                  padding: '1px 12px',
                  whiteSpace: 'pre',
                  fontFamily: 'monospace',
                  fontSize: '11.5px',
                  lineHeight: 1.6,
                  minWidth: '100%',
                  background: bg,
                  color,
                  fontStyle,
                }}
              >
                {line || '\u00a0'}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

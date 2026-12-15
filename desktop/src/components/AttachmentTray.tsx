import { FileText, X } from 'lucide-react'
import type { Attachment } from '../types/acp'

/** The files waiting to go with the next message: each one can be removed, or all at once. */
export default function AttachmentTray({ items, onRemove, onClear }: {
  items: Attachment[]
  onRemove: (index: number) => void
  onClear: () => void
}) {
  if (!items.length) return null
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '6px 12px', overflowX: 'auto', scrollbarWidth: 'thin', flexShrink: 0 }}>
      <span style={{ fontSize: 12, color: 'var(--color-fg-muted)', whiteSpace: 'nowrap', flexShrink: 0 }}>
        {items.length === 1 ? '1 adjunto' : `${items.length} adjuntos`}
      </span>
      {items.map((a, i) => (
        <div key={`${a.path ?? a.name}-${i}`} title={a.path ?? a.name} style={{
          position: 'relative', flexShrink: 0, display: 'flex', alignItems: 'center', gap: 6,
          height: 36, maxWidth: 180, padding: a.data ? 0 : '0 8px', borderRadius: 6,
          border: '1px solid var(--color-edge-soft)', fontSize: 12, color: 'var(--color-fg-2)',
        }}>
          {a.data
            ? <img src={`data:${a.mimeType};base64,${a.data}`} alt={a.name} style={{ width: 36, height: 34, objectFit: 'cover', borderRadius: 5 }} />
            : <><FileText size={14} strokeWidth={1.5} style={{ flexShrink: 0 }} />
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{a.name}</span></>}
          <button onClick={() => onRemove(i)} title={`Quitar ${a.name}`} aria-label={`Quitar ${a.name}`} style={{
            position: 'absolute', top: -5, right: -5, width: 16, height: 16, borderRadius: '50%',
            background: 'var(--color-danger)', border: 'none', color: '#fff', cursor: 'pointer', padding: 0,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}>
            <X size={10} strokeWidth={2} />
          </button>
        </div>
      ))}
      {items.length > 1 && (
        <button onClick={onClear} style={{
          background: 'transparent', border: 'none', color: 'var(--color-fg-muted)', cursor: 'pointer',
          fontSize: 12, whiteSpace: 'nowrap', flexShrink: 0, padding: '4px',
        }}>
          Quitar todos
        </button>
      )}
    </div>
  )
}

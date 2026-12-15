import { useState } from 'react'
import { ArrowLeft, Check, RotateCcw, Trash2, X } from 'lucide-react'
import type { PdfAnchor, PdfComment } from '../../types/content'
import type { AnchorHit } from '../../lib/pdfText'

export interface Draft { page: number; anchor: PdfAnchor }

interface PdfCommentsPanelProps {
  comments: PdfComment[]
  hits: Map<string, AnchorHit>
  active: string | null
  draft: Draft | null
  error: string | null
  onPick: (id: string | null) => void
  onClose: () => void
  onCreate: (kind: PdfComment['kind'], text: string, proposal: string) => void
  onCancelDraft: () => void
  onReply: (id: string, text: string) => void
  onStatus: (id: string, status: PdfComment['status']) => void
  onDelete: (id: string) => void
}

const AUTHOR = { user: 'Tú', assistant: 'Asistente', agent: 'Agente' } as const
const STATUS = { open: 'Abierto', applied: 'Aplicado', resolved: 'Resuelto' } as const
const DOT = { open: '#f5b400', correction: '#e5484d', applied: '#30a46c', resolved: '#8b8d98' }

/** Color key shared with the page paint (see PdfContent `colorOf`). */
export function colorOf(c: PdfComment, hit?: AnchorHit): keyof typeof DOT {
  if (c.status === 'resolved') return 'resolved'
  if (c.status === 'applied' || hit?.status === 'looksApplied') return 'applied'
  return c.kind === 'correction' ? 'correction' : 'open'
}

export function anchorLabel(a: PdfAnchor): string {
  if (a.type === 'text') return `“${a.quote}”`
  if (a.type === 'image') return `Imagen ${a.index}`
  return a.text ? `Región: “${a.text.slice(0, 80)}${a.text.length > 80 ? '…' : ''}”` : 'Región'
}

const when = (at: string) => {
  const d = new Date(at)
  return Number.isNaN(d.getTime()) ? at : d.toLocaleString('es', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

const btn: React.CSSProperties = {
  display: 'inline-flex', alignItems: 'center', gap: 4, padding: '3px 8px', fontSize: 11,
  background: 'transparent', color: 'var(--color-fg-muted)', border: '1px solid var(--color-edge-soft)',
  borderRadius: 6, cursor: 'pointer',
}
const field: React.CSSProperties = {
  width: '100%', boxSizing: 'border-box', fontSize: 12, padding: '6px 8px', resize: 'vertical',
  background: 'var(--color-surface-alt)', color: 'var(--color-fg)', border: '1px solid var(--color-edge-soft)',
  borderRadius: 6, fontFamily: 'inherit', outline: 'none',
}

export default function PdfCommentsPanel(props: PdfCommentsPanelProps) {
  const { comments, hits, active, draft, error, onPick, onClose } = props
  const current = comments.find((c) => c.id === active) || null
  const pageOf = (c: PdfComment) => { const h = hits.get(c.id); return h && h.status !== 'orphan' ? h.page : c.page }
  const sorted = [...comments].sort((a, b) => pageOf(a) - pageOf(b) || Number(a.id.slice(1)) - Number(b.id.slice(1)))

  return (
    <div
      onMouseDown={(e) => e.stopPropagation()}
      onMouseUp={(e) => e.stopPropagation()}
      style={{
        height: '100%', width: 'min(300px, 45%)', flexShrink: 0,
        display: 'flex', flexDirection: 'column', fontSize: 12, color: 'var(--color-fg)',
        background: 'var(--eu-glass), color-mix(in srgb, var(--color-surface) 94%, transparent)',
        backdropFilter: 'blur(16px) saturate(160%)', WebkitBackdropFilter: 'blur(16px) saturate(160%)',
        borderLeft: '1px solid var(--color-edge-faint)',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '40px 12px 8px' }}>
        {(current || draft) && (
          <button title="Volver" style={{ ...btn, border: 'none', padding: 2 }} onClick={() => (draft ? props.onCancelDraft() : onPick(null))}>
            <ArrowLeft size={14} />
          </button>
        )}
        <span style={{ fontWeight: 600, flex: 1 }}>
          {draft ? 'Nuevo comentario' : current ? `p. ${pageOf(current)} · ${current.kind === 'correction' ? 'Corrección' : 'Comentario'}` : `Comentarios (${comments.length})`}
        </span>
        <button title="Cerrar" style={{ ...btn, border: 'none', padding: 2 }} onClick={onClose}><X size={14} /></button>
      </div>
      {error && <div style={{ margin: '0 12px 8px', color: '#e5484d', fontSize: 11 }}>No se pudo guardar: {error}</div>}
      <div style={{ flex: 1, overflow: 'auto', padding: '0 12px 12px' }}>
        {draft ? <NewComment draft={draft} onCreate={props.onCreate} onCancel={props.onCancelDraft} />
          : current ? <Thread c={current} hit={hits.get(current.id)} {...props} />
          : sorted.length === 0
            ? <p style={{ color: 'var(--color-fg-muted)', lineHeight: 1.5 }}>Sin comentarios. Selecciona texto, o usa Alt + arrastrar para una zona y Alt + clic para una imagen.</p>
            : sorted.map((c) => {
              const hit = hits.get(c.id)
              return (
                <button
                  key={c.id}
                  onClick={() => onPick(c.id)}
                  style={{
                    display: 'block', width: '100%', textAlign: 'left', padding: '8px 0', cursor: 'pointer',
                    background: 'transparent', border: 'none', borderBottom: '1px solid var(--color-edge-faint)', color: 'inherit',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--color-fg-muted)', fontSize: 11 }}>
                    <span style={{ width: 7, height: 7, borderRadius: 4, background: DOT[colorOf(c, hit)] }} />
                    p. {pageOf(c)} · {c.kind === 'correction' ? 'Corrección' : 'Comentario'} · {STATUS[c.status]}
                    {hit?.status === 'orphan' && <em>· sin ubicar</em>}
                    {hit?.status === 'looksApplied' && c.status === 'open' && <em>· parece aplicada</em>}
                  </div>
                  <div style={{ marginTop: 3, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--color-fg-secondary)' }}>
                    {anchorLabel(c.anchor)}
                  </div>
                  {c.thread[0] && (
                    <div style={{ marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.thread[0].text}</div>
                  )}
                </button>
              )
            })}
      </div>
    </div>
  )
}

function NewComment({ draft, onCreate, onCancel }: { draft: Draft; onCreate: PdfCommentsPanelProps['onCreate']; onCancel: () => void }) {
  const [kind, setKind] = useState<PdfComment['kind']>('comment')
  const [text, setText] = useState('')
  const [proposal, setProposal] = useState(draft.anchor.type === 'text' ? draft.anchor.quote : '')
  const ready = text.trim() || (kind === 'correction' && proposal.trim())
  const tab = (k: PdfComment['kind'], label: string) => (
    <button
      onClick={() => setKind(k)}
      style={{ ...btn, flex: 1, justifyContent: 'center', ...(kind === k ? { background: 'var(--color-surface-active)', color: 'var(--color-fg)' } : {}) }}
    >
      {label}
    </button>
  )
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ color: 'var(--color-fg-muted)' }}>p. {draft.page} · {anchorLabel(draft.anchor)}</div>
      <div style={{ display: 'flex', gap: 6 }}>{tab('comment', 'Comentario')}{tab('correction', 'Corrección')}</div>
      {kind === 'correction' && (
        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, color: 'var(--color-fg-muted)' }}>
          {draft.anchor.type === 'text' ? 'Debería decir' : 'Cambio propuesto'}
          <textarea rows={2} value={proposal} onChange={(e) => setProposal(e.target.value)} style={field} />
        </label>
      )}
      <textarea
        autoFocus rows={3} value={text} placeholder={kind === 'correction' ? 'Motivo (opcional)' : 'Comentario'}
        onChange={(e) => setText(e.target.value)} style={field}
      />
      <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
        <button style={btn} onClick={onCancel}>Cancelar</button>
        <button
          disabled={!ready}
          style={{ ...btn, color: 'var(--color-fg)', opacity: ready ? 1 : 0.5 }}
          onClick={() => onCreate(kind, text.trim(), kind === 'correction' ? proposal.trim() : '')}
        >
          Guardar
        </button>
      </div>
    </div>
  )
}

function Thread({ c, hit, onReply, onStatus, onDelete }: { c: PdfComment; hit?: AnchorHit } & PdfCommentsPanelProps) {
  const [reply, setReply] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const send = () => { if (reply.trim()) { onReply(c.id, reply.trim()); setReply('') } }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--color-fg-muted)', fontSize: 11 }}>
        <span style={{ width: 7, height: 7, borderRadius: 4, background: DOT[colorOf(c, hit)] }} />
        {STATUS[c.status]}
        {hit?.status === 'orphan' && <em>· no se encuentra en el PDF actual</em>}
        {hit?.status === 'looksApplied' && c.status === 'open' && <em>· parece aplicada</em>}
      </div>
      {c.anchor.type === 'text' && c.kind === 'correction' && c.proposal ? (
        <div style={{ lineHeight: 1.5 }}>
          <span style={{ textDecoration: 'line-through', color: '#e5484d' }}>{c.anchor.quote}</span>{' '}
          <span style={{ color: '#30a46c' }}>{c.proposal}</span>
        </div>
      ) : (
        <div style={{ color: 'var(--color-fg-secondary)', lineHeight: 1.5 }}>
          {anchorLabel(c.anchor)}
          {c.proposal && <div style={{ color: '#30a46c', marginTop: 4 }}>→ {c.proposal}</div>}
        </div>
      )}
      {c.thread.map((e, i) => (
        <div key={i} style={{ borderLeft: '2px solid var(--color-edge-soft)', paddingLeft: 8 }}>
          <div style={{ color: 'var(--color-fg-muted)', fontSize: 11 }}>
            {AUTHOR[e.author] ?? e.author}{e.name ? ` (${e.name})` : ''} · {when(e.at)}
          </div>
          <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.5, marginTop: 2 }}>{e.text}</div>
        </div>
      ))}
      <textarea
        rows={2} value={reply} placeholder="Responder (Enter envía)" style={field}
        onChange={(e) => setReply(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send() } }}
      />
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
        {c.status === 'open' ? (
          <>
            {c.kind === 'correction' && <button style={btn} onClick={() => onStatus(c.id, 'applied')}><Check size={12} />Aplicada</button>}
            <button style={btn} onClick={() => onStatus(c.id, 'resolved')}><Check size={12} />Resolver</button>
          </>
        ) : (
          <button style={btn} onClick={() => onStatus(c.id, 'open')}><RotateCcw size={12} />Reabrir</button>
        )}
        <span style={{ flex: 1 }} />
        <button
          style={{ ...btn, ...(confirmDelete ? { color: '#e5484d', borderColor: '#e5484d' } : {}) }}
          onClick={() => (confirmDelete ? onDelete(c.id) : setConfirmDelete(true))}
          onMouseLeave={() => setConfirmDelete(false)}
        >
          <Trash2 size={12} />{confirmDelete ? '¿Borrar?' : ''}
        </button>
      </div>
    </div>
  )
}

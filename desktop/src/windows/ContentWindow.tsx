import { useState, useEffect, useCallback, lazy, Suspense } from 'react'
import type { ReactNode } from 'react'
import { Loader2, Copy, Check, MessageSquare } from 'lucide-react'
import { useNativeDrag } from '../hooks/useNativeDrag'
import { EuCard, EuHeader } from '../components/EuWindow'
import TextContent from '../components/content/TextContent'
import DiffContent from '../components/content/DiffContent'
import ImageContent from '../components/content/ImageContent'
import GalleryContent from '../components/content/GalleryContent'
import Model3DContent from '../components/content/Model3DContent'
import MediaContent from '../components/content/MediaContent'
import PdfContent from '../components/content/PdfContent'
import type { ContentWindowData, EditorContextState } from '../types/content'
import PinButton from '../components/PinButton'

// Excalidraw only loads for design windows (add-architecture-canvas).
const CanvasWindow = lazy(() => import('./CanvasWindow'))

interface ContentWindowProps {
  contentId: string
}

export default function ContentWindow({ contentId }: ContentWindowProps) {
  const [data, setData] = useState<ContentWindowData | null>(null)
  const [editedContent, setEditedContent] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [commentsOpen, setCommentsOpen] = useState(false)
  const [footerSlot, setFooterSlot] = useState<HTMLDivElement | null>(null)
  const drag = useNativeDrag()

  const isText = data?.type === 'text'
  const isMarkdown = data?.type === 'markdown'
  const dirty = editedContent != null && editedContent !== data?.content

  const lang = data?.type === 'pdf' ? 'pdf' : data?.path ? (data.path.split('.').pop() || 'plaintext') : 'plaintext'

  const handleEditorStateChange = useCallback((state: EditorContextState | null) => {
    if (!data) return
    window.eurus?.contentReportEditorContext(contentId, {
      contentId,
      path: data.path || null,
      language: lang,
      isPreview: state === null,
      editor: state,
    })
  }, [contentId, data?.path, lang, data])

  const handleSave = async () => {
    if (!data?.path || editedContent == null) return
    await window.eurus?.contentSaveFile(data.path, editedContent)
    setData((prev) => prev ? { ...prev, content: editedContent } : prev)
    setEditedContent(null)
  }

  // The window then follows the new file (its temp file goes); the backend sends the new path.
  const handleSaveAs = async () => {
    const result = await window.eurus?.contentSaveAs(contentId, null, editedContent)
    if (result?.success) setEditedContent(null)
  }
  const isTemp = !!data?.path?.includes('/.eurus/tmp/')

  const handleCopy = () => {
    const content = editedContent ?? data?.content ?? ''
    if (!content) return
    navigator.clipboard.writeText(content)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const handleEditorChange = (value: string) => {
    setEditedContent(value)
  }

  useEffect(() => {
    window.eurus?.contentGetData(contentId).then((d) => {
      if (d) setData(d)
    })
  }, [contentId])

  useEffect(() => {
    const off = window.eurus?.onContentUpdate((partial) => {
      setData((prev) => {
        if (!prev) return prev
        const next = { ...prev, ...partial }
        // File watcher update — only sync if user hasn't made local edits
        if (partial.content != null && editedContent == null) {
          // Content updated externally, no local edits — will re-render with new content
        }
        return next
      })
    })
    return () => { off?.() }
  }, [editedContent])

  useEffect(() => {
    const off = window.eurus?.onContentStateChange((change) => {
      if (change.id === contentId) {
        setData((prev) => prev ? { ...prev, state: change.state } : prev)
      }
    })
    return () => { off?.() }
  }, [contentId])

  if (!data) {
    return (
      <EuCard style={{ alignItems: 'center', justifyContent: 'center' }}>
        <Loader2 size={20} style={{ animation: 'spin 1s linear infinite', color: 'var(--color-fg-muted)' }} />
      </EuCard>
    )
  }

  if (data.type === 'canvas') {
    return <Suspense fallback={<EuCard />}><CanvasWindow data={data} /></Suspense>
  }

  const sourceLabel = data.source?.sourceType === 'livekit' ? 'assistant' : undefined

  // Images, audio, video and PDF share the chromeless window: content fills it, title and path
  // fade in on hover.
  if (data.type === 'image' || data.type === 'gallery' || data.type === 'audio' || data.type === 'video' || data.type === 'pdf') {
    return (
      <ImageWindow
        data={data}
        sourceLabel={sourceLabel}
        drag={drag}
        actions={data.type === 'pdf' && (
          <button
            title="Comentarios"
            onClick={() => setCommentsOpen((v) => !v)}
            style={{
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              background: commentsOpen ? 'rgba(255,255,255,0.28)' : 'rgba(255,255,255,0.12)', border: 'none',
              color: '#fff', cursor: 'pointer', padding: '3px', borderRadius: '4px', backdropFilter: 'blur(8px)',
            }}
          >
            <MessageSquare size={14} strokeWidth={1.5} />
          </button>
        )}
      >
        {data.type === 'pdf' && data.content != null && (
          <PdfContent
            content={data.content}
            contentId={contentId}
            initialPage={data.page}
            panelOpen={commentsOpen}
            onPanelOpenChange={setCommentsOpen}
            onEditorStateChange={handleEditorStateChange}
          />
        )}
        {data.type === 'gallery' && <GalleryContent images={data.images ?? []} />}
        {(data.type === 'audio' || data.type === 'video') && data.content != null && (
          <MediaContent
            kind={data.type}
            content={data.content}
            mimeType={data.mimeType}
            path={data.path}
            onSize={(w, h) => window.eurus?.contentResize(data.id, w, h)}
          />
        )}
      </ImageWindow>
    )
  }

  return (
    <EuCard>
      <EuHeader title={data.title}>
        {sourceLabel && <span className="eu-badge">{sourceLabel}</span>}
        <span className="eu-badge">{data.type}</span>
        {(isText || isMarkdown) && (
          <button className="eu-ghost" onClick={handleCopy} title="Copiar" data-active={copied}>
            {copied ? <Check size={15} strokeWidth={1.5} /> : <Copy size={15} strokeWidth={1.5} />}
          </button>
        )}
      </EuHeader>

      <div className="eu-well eu-fill">
        <div style={{ overflow: 'auto' }}>
          {renderContent(data, handleEditorChange, handleEditorStateChange, footerSlot)}
        </div>
      </div>

      {(dirty || isTemp) && (
        <div className="eu-actions" style={{ justifyContent: 'flex-end', padding: '0 8px 8px' }}>
          <button className="eu-text-btn" onClick={handleSaveAs} title={isTemp ? 'Archivo temporal: guárdalo donde quieras' : undefined}>Guardar como…</button>
          {dirty && data.path && (
            <button className="eu-primary" onClick={handleSave}>
              <Check size={15} strokeWidth={2.25} /> Guardar
            </button>
          )}
        </div>
      )}

      {(data.path || isText || isMarkdown) && (
        <div className="eu-footer">
          <span title={data.path} style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis' }}>{data.path}</span>
          <div ref={setFooterSlot} style={{ display: 'contents' }} />
        </div>
      )}
    </EuCard>
  )
}

interface ImageWindowProps {
  data: ContentWindowData
  sourceLabel?: string
  drag: ReturnType<typeof useNativeDrag>
  /** Audio/video player; images render from `data`. */
  children?: ReactNode
  /** Extra header buttons, before close. */
  actions?: ReactNode
}

function ImageWindow({ data, sourceLabel, drag, children, actions }: ImageWindowProps) {
  const [hover, setHover] = useState(false)
  const src = /^(data:|https?:)/.test(data.content || '')
    ? data.content!
    : `data:${data.mimeType || 'image/png'};base64,${data.content || ''}`

  useEffect(() => {
    if (data.type !== 'image' || !data.content) return
    const img = new Image()
    img.onload = () => {
      window.eurus?.contentResize(data.id, img.naturalWidth, img.naturalHeight)
    }
    img.src = src
  }, [data.id, data.type, data.content, src])

  return (
    <div
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        position: 'relative',
        width: '100%', height: '100%',
        borderRadius: '12px',
        overflow: 'hidden',
      }}
    >
      {data.type === 'image'
        ? <ImageContent content={data.content || ''} mimeType={data.mimeType} />
        : children}

      {/* Header overlay */}
      <div
        {...drag}
        style={{
          position: 'absolute', top: 0, left: 0, right: 0,
          display: 'flex', alignItems: 'center', gap: '8px',
          height: 'var(--eu-titlebar)', // same band as the lights: the title is centred on them
          padding: '0 12px 0 var(--eu-lights)',
          background: 'linear-gradient(to bottom, rgba(0,0,0,0.55), rgba(0,0,0,0))',
          opacity: hover ? 1 : 0,
          transition: 'opacity 160ms ease',
          pointerEvents: hover ? 'auto' : 'none',
          cursor: 'grab',
          userSelect: 'none',
        }}
      >
        <span style={{
          fontSize: '12px', fontWeight: 600,
          color: '#fff',
          textShadow: '0 1px 2px rgba(0,0,0,0.4)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          flex: 1,
        }}>
          {data.title}
        </span>

        {sourceLabel && (
          <span style={{
            fontSize: '10px', padding: '1px 6px',
            borderRadius: '4px',
            background: 'rgba(255,255,255,0.15)',
            color: 'rgba(255,255,255,0.85)',
            backdropFilter: 'blur(8px)',
          }}>
            {sourceLabel}
          </span>
        )}

        {actions}
        <PinButton size={14} style={{ padding: '3px', borderRadius: '4px', background: 'rgba(255,255,255,0.12)', backdropFilter: 'blur(8px)' }} />
      </div>

      {/* Path footer overlay */}
      {data.path && data.type !== 'video' && (
        <div style={{
          position: 'absolute', bottom: 0, left: 0, right: 0,
          padding: '8px 12px',
          background: 'linear-gradient(to top, rgba(0,0,0,0.55), rgba(0,0,0,0))',
          fontSize: '10px',
          color: 'rgba(255,255,255,0.85)',
          textShadow: '0 1px 2px rgba(0,0,0,0.4)',
          overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
          opacity: hover ? 1 : 0,
          transition: 'opacity 160ms ease',
          pointerEvents: 'none',
        }}>
          {data.path}
        </div>
      )}
    </div>
  )
}

function renderContent(
  data: ContentWindowData,
  onEditorChange?: (value: string) => void,
  onEditorStateChange?: (state: EditorContextState | null) => void,
  footer?: HTMLElement | null,
) {
  if (data.content == null && data.type !== 'diff') {
    return (
      <div style={{
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        height: '100%', color: 'var(--color-fg-muted)',
      }}>
        <Loader2 size={16} style={{ animation: 'spin 1s linear infinite' }} />
      </div>
    )
  }

  switch (data.type) {
    case 'text':
      return <TextContent content={data.content || ''} path={data.path} onChange={onEditorChange} onEditorStateChange={onEditorStateChange} footer={footer} />
    case 'markdown':
      return <TextContent content={data.content || ''} path={data.path} isMarkdown onChange={onEditorChange} onEditorStateChange={onEditorStateChange} footer={footer} />
    case 'diff':
      return <DiffContent oldText={data.oldText ?? ''} newText={data.newText ?? ''} path={data.path ?? ''} />
    case 'image':
      return <ImageContent content={data.content || ''} mimeType={data.mimeType} />
    case '3d':
      return <Model3DContent content={data.content || ''} path={data.path} mimeType={data.mimeType} />
    default:
      return <TextContent content={data.content || ''} onChange={onEditorChange} onEditorStateChange={onEditorStateChange} footer={footer} />
  }
}

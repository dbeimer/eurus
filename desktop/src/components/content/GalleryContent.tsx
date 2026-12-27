import { useEffect, useState } from 'react'
import ImageContent from './ImageContent'

interface GalleryContentProps {
  /** data: URLs, already loaded by main (same as ImageContent's `content`). */
  images: string[]
  /** The image open at full size, or null in the grid: what the window's share button takes. */
  onOpenChange?: (src: string | null) => void
}

/** Grid of images; a click opens one with ImageContent's zoom and pan, Esc or ← → navigate. */
export default function GalleryContent({ images: all, onOpenChange }: GalleryContentProps) {
  const images = [...new Set(all)] // the same image twice is shown once
  const [open, setOpen] = useState<number | null>(null)

  const shown = open == null ? null : images[open]
  useEffect(() => { onOpenChange?.(shown) }, [shown, onOpenChange])

  useEffect(() => {
    if (open == null) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(null)
      else if (e.key === 'ArrowRight') setOpen((i) => (i! + 1) % images.length)
      else if (e.key === 'ArrowLeft') setOpen((i) => (i! - 1 + images.length) % images.length)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, images.length])

  if (open != null) {
    return (
      <div style={{ position: 'relative', width: '100%', height: '100%' }}>
        <ImageContent key={open} content={images[open]} />
        <button
          onClick={() => setOpen(null)}
          title="Volver a la galería (Esc)"
          style={{
            position: 'absolute', bottom: 10, left: '50%', transform: 'translateX(-50%)',
            background: 'rgba(0,0,0,0.55)', color: '#fff', border: 'none', borderRadius: 999,
            padding: '4px 12px', fontSize: 12, cursor: 'pointer', backdropFilter: 'blur(8px)',
          }}
        >
          {open + 1} / {images.length} · galería
        </button>
      </div>
    )
  }

  return (
    <div
      style={{
        width: '100%', height: '100%', overflowY: 'auto', padding: 8, boxSizing: 'border-box',
        display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(140px, 1fr))',
        gridAutoRows: 140, gap: 6, background: 'var(--color-surface)',
      }}
    >
      {images.map((src, i) => (
        <img
          key={i}
          src={src}
          alt=""
          draggable={false}
          onClick={() => setOpen(i)}
          style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 8, cursor: 'zoom-in' }}
        />
      ))}
    </div>
  )
}

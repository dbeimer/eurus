import { useRef, useCallback } from 'react'

interface ImageContentProps {
  content: string
  mimeType?: string
}

export default function ImageContent({ content, mimeType }: ImageContentProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const scaleRef = useRef(1)
  const txRef = useRef(0)
  const tyRef = useRef(0)
  const dragging = useRef(false)
  const lastPos = useRef({ x: 0, y: 0 })
  const imgRef = useRef<HTMLImageElement>(null)

  const src = /^(data:|https?:)/.test(content)
    ? content
    : `data:${mimeType || 'image/png'};base64,${content}`

  const applyTransform = useCallback(() => {
    if (!imgRef.current) return
    imgRef.current.style.transform = `translate(${txRef.current}px, ${tyRef.current}px) scale(${scaleRef.current})`
  }, [])

  const handleWheel = useCallback((e: React.WheelEvent) => {
    e.preventDefault()
    const delta = e.deltaY > 0 ? 0.9 : 1.1
    const next = Math.min(10, Math.max(0.1, scaleRef.current * delta))
    scaleRef.current = next
    applyTransform()
  }, [applyTransform])

  const handleMouseDown = useCallback((e: React.MouseEvent) => {
    if (e.button !== 0) return
    dragging.current = true
    lastPos.current = { x: e.clientX, y: e.clientY }
  }, [])

  const handleMouseMove = useCallback((e: React.MouseEvent) => {
    if (!dragging.current) return
    txRef.current += e.clientX - lastPos.current.x
    tyRef.current += e.clientY - lastPos.current.y
    lastPos.current = { x: e.clientX, y: e.clientY }
    applyTransform()
  }, [applyTransform])

  const handleMouseUp = useCallback(() => {
    dragging.current = false
  }, [])

  const handleDoubleClick = useCallback(() => {
    scaleRef.current = 1
    txRef.current = 0
    tyRef.current = 0
    applyTransform()
  }, [applyTransform])

  return (
    <div
      ref={containerRef}
      onWheel={handleWheel}
      onMouseDown={handleMouseDown}
      onMouseMove={handleMouseMove}
      onMouseUp={handleMouseUp}
      onMouseLeave={handleMouseUp}
      onDoubleClick={handleDoubleClick}
      style={{
        width: '100%',
        height: '100%',
        overflow: 'hidden',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        cursor: dragging.current ? 'grabbing' : 'grab',
      }}
    >
      <img
        ref={imgRef}
        src={src}
        alt=""
        draggable={false}
        style={{
          // The window has the image's shape, so the image fills it and scales with it.
          width: '100%',
          height: '100%',
          objectFit: 'contain',
          transformOrigin: 'center center',
          willChange: 'transform',
          userSelect: 'none',
        }}
      />
    </div>
  )
}

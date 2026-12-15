import React, { useEffect, useState } from 'react'
import { Pin, PinOff } from 'lucide-react'

// Pins the window it lives in to every macOS Space; main resolves the window from the sender.
// `className` (e.g. "eu-ghost") replaces the inline look; `data-active` carries the pinned state.
const PinButton: React.FC<{ size?: number; style?: React.CSSProperties; className?: string }> = ({ size = 12, style, className }) => {
  const [pinned, setPinned] = useState(false)

  useEffect(() => {
    window.eurus?.getPinned().then(setPinned)
    return window.eurus?.onWindowPinned(setPinned) // pinned by voice
  }, [])

  if (window.eurus?.platform !== 'darwin') return null

  return (
    <button
      onClick={(e) => { e.stopPropagation(); window.eurus?.setPinned(!pinned).then(setPinned) }}
      onPointerDown={(e) => e.stopPropagation()}
      title={pinned ? 'Dejar en este escritorio' : 'Fijar en todos los escritorios'}
      aria-pressed={pinned}
      className={`eu-winctl ${className ?? ''}`}
      data-active={pinned}
      style={className ? style : {
        background: 'transparent',
        border: 'none',
        color: pinned ? 'var(--color-fg)' : 'var(--color-fg-muted)',
        cursor: 'pointer',
        display: 'flex',
        padding: 4,
        ...style,
      }}
    >
      {pinned ? <Pin size={size} strokeWidth={1.5} /> : <PinOff size={size} strokeWidth={1.5} />}
    </button>
  )
}

export default PinButton

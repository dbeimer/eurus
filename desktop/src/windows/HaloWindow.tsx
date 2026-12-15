import React from 'react'
import { useSharedState } from '../hooks/useSharedState'
import type { VoiceState } from '../types/api'

// Thin glow on the inner edge of one display. Pure CSS: the compositor
// animates color/opacity transitions and nothing re-renders at rest, so an
// idle halo costs no frames. The window is click-through (app/windows.rs).
const LOOK: Record<VoiceState, { color: string; spread: number; opacity: number; pulse?: boolean }> = {
  disconnected: { color: 'rgba(148, 163, 184, 0.35)', spread: 3, opacity: 0.35 },
  idle: { color: 'rgba(96, 165, 250, 0.7)', spread: 4, opacity: 0.8 },
  listening: { color: 'rgba(34, 197, 94, 0.9)', spread: 7, opacity: 1, pulse: true },
  thinking: { color: 'rgba(245, 158, 11, 0.85)', spread: 6, opacity: 1 },
  speaking: { color: 'rgba(168, 85, 247, 0.9)', spread: 8, opacity: 1, pulse: true },
}

const HaloWindow: React.FC = () => {
  const { voiceState = 'disconnected' } = useSharedState()
  const look = LOOK[voiceState] ?? LOOK.disconnected
  return (
    <>
      <style>{`
        html, body, #root { background: transparent !important; margin: 0; overflow: hidden; }
        @keyframes halo-pulse { 50% { opacity: 0.55; } }
      `}</style>
      <div
        style={{
          position: 'fixed',
          inset: 0,
          pointerEvents: 'none',
          boxShadow: `inset 0 0 ${look.spread * 6}px ${look.spread}px ${look.color}`,
          opacity: look.opacity,
          transition: 'box-shadow 300ms ease, opacity 300ms ease',
          animation: look.pulse ? 'halo-pulse 2.4s ease-in-out infinite' : 'none',
        }}
      />
    </>
  )
}

export default HaloWindow

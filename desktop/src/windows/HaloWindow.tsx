import React from 'react'
import { useSharedState } from '../hooks/useSharedState'
import type { VoiceState } from '../types/api'

// Thin glow on the inner edge of one display. Pure CSS: the compositor
// animates color/opacity transitions and nothing re-renders at rest, so an
// idle halo costs no frames. White on dark, dark on light (--ink): a white glow vanishes on a light desktop. The window is click-through (app/windows.rs).
const LOOK: Record<VoiceState, { color: string; spread: number; opacity: number; pulse?: boolean }> = {
  disconnected: { color: 'rgb(var(--ink) / 0.2)', spread: 3, opacity: 0.35 },
  idle: { color: 'rgb(var(--ink) / 0.3)', spread: 4, opacity: 0.8 },
  listening: { color: 'rgb(var(--ink) / 0.6)', spread: 7, opacity: 1, pulse: true },
  asleep: { color: 'rgb(var(--ink) / 0.6)', spread: 7, opacity: 1, pulse: true }, // as before: the halo does not tell
  thinking: { color: 'rgb(var(--ink) / 0.45)', spread: 6, opacity: 1 },
  speaking: { color: 'rgb(var(--ink) / 0.85)', spread: 8, opacity: 1, pulse: true },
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

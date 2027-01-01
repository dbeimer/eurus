import React, { useEffect, useRef } from 'react'
import { useSharedState } from '../hooks/useSharedState'
import type { VoiceState } from '../types/api'
import { THINK_CHANNEL } from '../hooks/useSounds'

// Thin glow on the inner edge of one display. Pure CSS: the compositor
// animates color/opacity transitions and nothing re-renders at rest, so an
// idle halo costs no frames. White on dark, dark on light (--ink): a white glow vanishes on a light desktop. The window is click-through (app/windows.rs).
// Each state reads without text: asleep is still and faint, listening breathes, thinking is
// steady, working beats fast, speaking is the brightest, failed is still and warm.
const LOOK: Record<VoiceState, { color: string; spread: number; opacity: number; pulse?: boolean | 'fast' }> = {
  disconnected: { color: 'rgb(var(--ink) / 0.2)', spread: 3, opacity: 0.35 },
  idle: { color: 'rgb(var(--ink) / 0.3)', spread: 4, opacity: 0.8 },
  listening: { color: 'rgb(var(--ink) / 0.6)', spread: 7, opacity: 1, pulse: true },
  asleep: { color: 'rgb(var(--ink) / 0.3)', spread: 4, opacity: 0.6 },
  thinking: { color: 'rgb(var(--ink) / 0.45)', spread: 6, opacity: 1 },
  working: { color: 'rgb(var(--ink) / 0.6)', spread: 6, opacity: 1, pulse: 'fast' },
  failed: { color: 'rgb(214 96 64 / 0.75)', spread: 7, opacity: 1 },
  speaking: { color: 'rgb(var(--ink) / 0.85)', spread: 8, opacity: 1, pulse: true },
}

const HaloWindow: React.FC = () => {
  const { voiceState = 'disconnected' } = useSharedState()
  const look = LOOK[voiceState] ?? LOOK.disconnected
  // Thinking: a light that travels the edge, brighter and wider with each peak of the thinking
  // sound (the orb's window plays it and sends its level). Without a level (sound off) it
  // travels calm and steady. The level only moves a CSS variable: nothing re-renders.
  const trail = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const channel = new BroadcastChannel(THINK_CHANNEL)
    channel.onmessage = (e) => trail.current?.style.setProperty('--think', String(e.data ?? 0.22))
    return () => channel.close()
  }, [])
  return (
    <>
      <style>{`
        html, body, #root { background: transparent !important; margin: 0; overflow: hidden; }
        @keyframes halo-pulse { 50% { opacity: 0.55; } }
        @property --halo-turn { syntax: "<angle>"; inherits: false; initial-value: 0deg; }
        @keyframes halo-travel { to { --halo-turn: 360deg; } }
        .halo-trail {
          position: fixed; inset: 0; pointer-events: none; --think: 0.22;
          padding: calc(3px + var(--think) * 9px);
          background: conic-gradient(from var(--halo-turn), transparent 0 55%, rgb(var(--ink) / calc(0.35 + var(--think) * 0.65)) 78%, transparent 92%);
          -webkit-mask: linear-gradient(#000 0 0) content-box exclude, linear-gradient(#000 0 0);
          mask: linear-gradient(#000 0 0) content-box exclude, linear-gradient(#000 0 0);
          filter: blur(calc(5px + var(--think) * 6px));
          animation: halo-travel 3.2s linear infinite;
          transition: opacity 300ms ease;
        }
        @media (prefers-reduced-motion: reduce) { .halo-trail { animation: none; } }
      `}</style>
      <div ref={trail} className="halo-trail" style={{ opacity: voiceState === 'thinking' ? 1 : 0, animationPlayState: voiceState === 'thinking' ? 'running' : 'paused' }} />
      <div
        style={{
          position: 'fixed',
          inset: 0,
          pointerEvents: 'none',
          boxShadow: `inset 0 0 ${look.spread * 6}px ${look.spread}px ${look.color}`,
          opacity: look.opacity,
          transition: 'box-shadow 300ms ease, opacity 300ms ease',
          animation: look.pulse ? `halo-pulse ${look.pulse === 'fast' ? 0.9 : 2.4}s ease-in-out infinite` : 'none',
        }}
      />
    </>
  )
}

export default HaloWindow

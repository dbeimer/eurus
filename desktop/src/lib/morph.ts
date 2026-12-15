import { useLayoutEffect, useRef, type RefObject } from 'react'

// Spring easing as a CSS linear() curve (Web Animations API), sampled from a damped spring.
// ponytail: two fixed springs; tune zeta (bounce) / omega (speed) if a direction feels off.
function spring(zeta: number, omega: number, ms: number): string {
  // zeta < 1 overshoots; zeta = 1 settles without overshoot (critically damped).
  const points = Array.from({ length: 41 }, (_, i) => {
    if (i === 40) return 1
    const t = ((i / 40) * ms) / 1000
    const decay = Math.exp(-zeta * omega * t)
    const x = zeta < 1
      ? 1 - decay * (Math.cos(omega * Math.sqrt(1 - zeta * zeta) * t)
        + (zeta / Math.sqrt(1 - zeta * zeta)) * Math.sin(omega * Math.sqrt(1 - zeta * zeta) * t))
      : 1 - decay * (1 + omega * t)
    return +x.toFixed(4)
  })
  const curve = `linear(${points.join(', ')})`
  // Older WebKit without linear(): a bezier instead of a thrown TypeError.
  return CSS.supports('animation-timing-function', curve) ? curve : 'cubic-bezier(0.22, 1, 0.36, 1)'
}
// Back to text: a light bounce. Into the call: the cube grows, where any overshoot reads as a
// pop, so no bounce, a little slower, and the new controls wait for the cube to lead.
const LIVELY = { duration: 650, easing: spring(0.82, 12, 650), fadeDelay: 60 }
const CALM = { duration: 760, easing: spring(1, 10, 760), fadeDelay: 180 }
const FADE = { duration: 260, easing: 'cubic-bezier(0.45, 0, 0.55, 1)' }

type Snap = Map<string, { x: number; y: number; transform: string }>

function measure(root: HTMLElement): Snap {
  const snap: Snap = new Map()
  for (const el of root.querySelectorAll<HTMLElement>('[data-flip]')) {
    const r = el.getBoundingClientRect()
    snap.set(el.dataset.flip!, { x: r.left, y: r.top, transform: getComputedStyle(el).transform })
  }
  return snap
}

/**
 * Morphs `root` between two views when `view` changes (FLIP): elements tagged `data-flip="key"`
 * in both views slide from their old place with a spring (`data-flip-transform` ones animate
 * their own CSS transform instead, e.g. a scaled element); the rest cross-fade with a snapshot
 * of the outgoing view. `animate=false` switches without motion; `calm` = no overshoot.
 */
export function useMorph(root: RefObject<HTMLElement | null>, view: string, animate: boolean, calm = false) {
  const last = useRef<{ view: string; snap: Snap } | null>(null)
  const ghost = useRef<HTMLElement | null>(null)
  // During render, before React replaces it: a static copy of the outgoing view to fade out.
  if (last.current && last.current.view !== view && animate && root.current && !ghost.current) {
    ghost.current = root.current.cloneNode(true) as HTMLElement
  }
  useLayoutEffect(() => {
    const el = root.current
    if (!el) return
    const snap = measure(el)
    const prev = last.current
    last.current = { view, snap }
    const old = ghost.current
    ghost.current = null
    if (!prev || prev.view === view || !animate || matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const motion = calm ? CALM : LIVELY
    // Shared elements: from where they were to where they are.
    for (const node of el.querySelectorAll<HTMLElement>('[data-flip]')) {
      const key = node.dataset.flip!
      const from = prev.snap.get(key)
      const to = snap.get(key)!
      if (!from) continue
      const keyframes = 'flipTransform' in node.dataset
        ? [{ transform: from.transform }, { transform: to.transform }]
        : [{ transform: `translate(${from.x - to.x}px, ${from.y - to.y}px)` }, { transform: 'none' }]
      node.animate(keyframes, { duration: motion.duration, easing: motion.easing })
    }
    // Everything else: the new view fades in while the snapshot of the old one fades out.
    for (const child of el.children) {
      if (!(child as HTMLElement).dataset?.flipTransform) {
        child.animate([{ opacity: 0 }, { opacity: 1 }], { ...FADE, delay: motion.fadeDelay, fill: 'backwards' })
      }
    }
    if (old) {
      old.querySelectorAll('[data-flip-transform], canvas').forEach((n) => n.remove())
      old.removeAttribute('data-leaving')
      old.dataset.ghost = ''
      Object.assign(old.style, { position: 'absolute', inset: '0', pointerEvents: 'none', zIndex: '2' })
      el.appendChild(old)
      old.animate([{ opacity: 1 }, { opacity: 0 }], { ...FADE, fill: 'forwards' }).finished
        .finally(() => old.remove())
    }
  }, [root, view, animate, calm])
}

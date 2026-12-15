// Context-window usage published by Eurus as the participant attribute `eurus.context.used`
// ("0.37"); the cube fills with it. Contract: eurus-agent/docs/architecture.md.

/** Attribute text → fraction in [0, 1]; missing or non-numeric → 0. */
export function contextFill(value: string | undefined): number {
  const n = parseFloat(value ?? '')
  return Number.isNaN(n) ? 0 : Math.min(1, Math.max(0, n))
}

/** How many of the `pool` extra particles to draw for `fraction`; monotone, 0 → 0, 1 → pool. */
export function contextParticles(fraction: number, pool: number): number {
  return Math.round(fraction * pool)
}

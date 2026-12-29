export const RETRY_DELAYS_MS = [0, 3_000, 15_000]
export const STABLE_MS = 60_000

export function createRetries(now: () => number = Date.now) {
  let used = 0
  let connectedAt: number | null = null
  return {
    connected() { connectedAt = now() },
    reset() { used = 0; connectedAt = null },
    next(): number | null {
      if (connectedAt !== null && now() - connectedAt >= STABLE_MS) used = 0
      connectedAt = null
      return RETRY_DELAYS_MS[used++] ?? null
    },
  }
}

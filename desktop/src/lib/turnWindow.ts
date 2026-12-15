/** Turn window: only the recent turns are painted; older ones appear on demand. */
export const TURN_STEP = 40
export const FOLD_LINES = 80
export const FOLD_PREVIEW = 12

export const visibleSlice = <T,>(messages: T[], count: number): T[] =>
  count >= messages.length ? messages : messages.slice(messages.length - count)

export const nextCount = (count: number, total: number): number => Math.min(count + TURN_STEP, total)

export const lineCount = (text: string): number => text.split('\n').length
export const shouldFold = (text: string): boolean => lineCount(text) > FOLD_LINES
export const previewOf = (text: string): string => text.split('\n').slice(0, FOLD_PREVIEW).join('\n')

/** Target size for a thumbnail: longest side at most `max`, never enlarged. */
export function thumbSize(w: number, h: number, max = 512): { w: number; h: number } {
  const k = Math.min(1, max / Math.max(w, h))
  return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)) }
}

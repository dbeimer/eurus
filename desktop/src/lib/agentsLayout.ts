// Pure rules of the multi-agent window: which tab a session belongs to and how a tab's boxes are
// ordered and laid out. Check: node scripts/check-agents-layout.ts
export interface Boxed {
  session: string
  cwd: string | null
  repo?: string
}

/** Tab of a session: its project. A worktree belongs to the repository it came from. */
export const projectOf = (b: Boxed): string => b.repo ?? b.cwd ?? ''

/** One tab per project, in order of first appearance (`boxes` come in opening order). */
export function tabsOf(boxes: Boxed[]): string[] {
  return [...new Set(boxes.map(projectOf))]
}

/**
 * The sidebar's groups. A session with a task goes to the task's project (its analysis works in the
 * task's folder, not the project's); the others, by folder.
 */
export function projectGroups<T extends { cwd: string | null; repo?: string | null; task?: string | null }>(sessions: T[], home: string): { key: string; name: string; sessions: T[] }[] {
  const trim = (p: string) => p.replace(/\/+$/, '')
  const last = (key: string, n: number) => key.split('/').slice(-n).join('/')
  const folder = (s: T) => {
    const path = trim(s.repo || s.cwd || '')
    // A routine without a project works in Eurus' own folder.
    return path === trim(home) || path === `${trim(home)}/.eurus/llm` ? '' : path
  }
  const folders = sessions.filter((s) => !s.task).map(folder)
  const by = new Map<string, T[]>()
  for (const s of sessions) {
    const project = s.task?.split('/')[0]
    // ponytail: the project's folder is matched by its name; carry the card's `ruta` if they ever differ.
    const key = !project ? folder(s) : project === 'general' ? '' : folders.find((f) => last(f, 1) === project) ?? project
    by.set(key, [...(by.get(key) ?? []), s])
  }
  const names = [...by.keys()].map((k) => last(k, 1))
  return [...by].map(([key, list]) => ({
    key, sessions: list,
    name: !key ? 'General' : last(key, names.filter((x) => x === last(key, 1)).length > 1 ? 2 : 1),
  })).sort((a, b) => Number(!a.key) - Number(!b.key) || a.name.localeCompare(b.name, 'es'))
}

/**
 * The boxes of one tab in display order. With three, the first one gets the wide top box: the
 * session bridged to Eurus, else the oldest. The rest keep their opening order.
 */
export function arrange<T extends Boxed>(boxes: T[], bridge: string | null): T[] {
  const big = boxes.length === 3 ? boxes.findIndex((b) => b.session === bridge) : -1
  if (big <= 0) return boxes
  return [boxes[big], ...boxes.filter((_, i) => i !== big)]
}

/** CSS grid for `n` boxes: 1 fills, 2 side by side, 3 one wide on top and two below, 4+ a grid. */
export function gridFor(n: number): { columns: number; wideFirst: boolean } {
  return { columns: n <= 1 ? 1 : 2, wideFirst: n === 3 }
}

/** Rows of the grid for `n` boxes (the wide box of three takes a row of its own). */
export const rowsFor = (n: number): number => {
  const { columns, wideFirst } = gridFor(n)
  return wideFirst ? 2 : Math.max(1, Math.ceil(n / columns))
}

/**
 * Tracks (fr) after dragging the line between track `i` and `i + 1` by `delta` px, out of
 * `usable` px: only those two change, each keeps at least `min` px, the rest stay as they are.
 */
export function resize(tracks: number[], i: number, delta: number, usable: number, min: number): number[] {
  const total = tracks.reduce((a, b) => a + b, 0)
  const pair = tracks[i] + tracks[i + 1]
  const floor = Math.min((min / usable) * total, pair / 2)
  const a = Math.min(Math.max(tracks[i] + (delta / usable) * total, floor), pair - floor)
  return tracks.map((t, k) => (k === i ? a : k === i + 1 ? pair - a : t))
}

/** `boxes` in the order the user left them; sessions it does not know go last, as they came. */
export function ordered<T extends Boxed>(boxes: T[], order: string[]): T[] {
  const at = (b: T) => { const i = order.indexOf(b.session); return i < 0 ? order.length : i }
  return [...boxes].sort((a, b) => at(a) - at(b))
}

/** `order` with sessions `a` and `b` swapped. */
export function swap(order: string[], a: string, b: string): string[] {
  return order.map((s) => (s === a ? b : s === b ? a : s))
}

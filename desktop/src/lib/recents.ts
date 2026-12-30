const KEPT = 40

export function readRecents<T>(key: string): T[] {
  try { return JSON.parse(localStorage.getItem(key) ?? '[]') } catch { return [] }
}

export function keepRecent<T>(key: string, item: T, same: (other: T) => boolean) {
  localStorage.setItem(key, JSON.stringify([item, ...readRecents<T>(key).filter((x) => !same(x))].slice(0, KEPT)))
}

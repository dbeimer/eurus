// The last answer Eurus gave to a list, kept so a window shows it at once instead of waiting
// for the call (manifesto 4.5). Only what the window already showed; never credentials.
// ponytail: localStorage, whole value per key; a real store if a list outgrows a few hundred KB.

const key = (name: string) => `eurus.lastSeen.${name}`

export function recall<T>(name: string): T | null {
  try { return JSON.parse(localStorage.getItem(key(name)) ?? 'null') as T | null } catch { return null }
}

export function remember(name: string, value: unknown): void {
  try { localStorage.setItem(key(name), JSON.stringify(value)) } catch { /* full or unavailable: no cache */ }
}

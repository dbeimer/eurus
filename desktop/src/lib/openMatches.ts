import type { ClipboardData, InstalledApp } from '../types/api'

const APPS_SHOWN = 4
const FILES_SHOWN = 5

export const withoutVerb = (text: string) => text.trim().replace(/^(abre|abrir|open)\s+/i, '')
export const plain = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase().trim()

function closeness(name: string, query: string): number {
  const words = name.split(/[\s.\-_]+/)
  if (name.startsWith(query)) return 3
  if (name.includes(` ${query}`)) return 2
  return query.length > 1 && words.map((w) => w[0]).join('').startsWith(query) ? 1 : 0
}

export function matchApps(apps: InstalledApp[], text: string, recent: string[]): InstalledApp[] {
  const query = plain(withoutVerb(text))
  if (!query) return []
  const age = ({ path }: InstalledApp) => recent.includes(path) ? recent.indexOf(path) : recent.length
  return apps
    .map((app) => ({ app, near: Math.max(closeness(plain(app.name), query), closeness(plain(app.file), query)) }))
    .filter(({ near }) => near > 0)
    .sort((a, b) => b.near - a.near || age(a.app) - age(b.app) || a.app.name.length - b.app.name.length)
    .slice(0, APPS_SHOWN)
    .map(({ app }) => app)
}

export function matchFiles<T extends { path: string }>(hits: T[], text: string): T[] {
  const words = plain(withoutVerb(text)).split(/\s+/)
  return hits
    .filter(({ path }) => {
      const name = plain(path.replace(/\/$/, '').split('/').pop() ?? '')
      return words.every((w) => name.includes(w))
    })
    .slice(0, FILES_SHOWN)
}

/** What `clp …` looks for among the copied things ('' = all of them), or null without it. */
export const clipQuery = (text: string): string | null => {
  const m = /^clp(?:\s+([\s\S]*))?$/i.exec(text.trimStart())
  return m && (m[1] ?? '').trim()
}

// ponytail: only the start of a very long copy is searched, so typing stays quick
const CLIP_SEARCHED = 10_000

export function matchClips(clips: ClipboardData[], query: string): ClipboardData[] {
  const words = plain(query).split(/\s+/)
  return clips.filter(({ type, content }) => {
    const text = type === 'image' ? 'imagen' : plain(content.slice(0, CLIP_SEARCHED))
    return words.every((w) => text.includes(w))
  })
}

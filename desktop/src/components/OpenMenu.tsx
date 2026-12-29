import { useEffect, useState } from 'react'
import { AppWindow, ArrowUp } from 'lucide-react'
import type { InstalledApp } from '../types/api'
import { matchApps, matchFiles, withoutVerb } from '../lib/openMatches'
import { keepRecent, readRecents } from '../lib/recents'
import { fileIcon, marked, useSlashMenu, type Hit, type SlashCommand } from './SlashMenu'

const RECENT_KEY = 'eu-open-recent'
const NOT_TO_OPEN = /^\/|\n|(?:^|\s)@\S*$/
const FILE_QUERY_MIN = 3
const TYPING_PAUSE_MS = 120

export function useOpenMenu(value: string, enabled: boolean, ask: () => void, onOpened: () => void) {
  const [apps, setApps] = useState<InstalledApp[]>([])
  const [files, setFiles] = useState<Hit[]>([])
  const [leftWith, setLeftWith] = useState<string | null>(null)
  const query = enabled && value !== leftWith && !NOT_TO_OPEN.test(value) ? value.trim() : ''

  useEffect(() => {
    const leave = () => setLeftWith(value)
    window.addEventListener('blur', leave)
    return () => window.removeEventListener('blur', leave)
  }, [value])

  useEffect(() => {
    if (enabled) window.eurus?.appsList().then(setApps).catch(() => {})
  }, [enabled, !query])

  const target = withoutVerb(query)
  useEffect(() => {
    if (target.length < FILE_QUERY_MIN) return setFiles([])
    let current = true
    const timer = setTimeout(() => {
      window.eurus?.filesSearch('~', target).then((hits) => { if (current) setFiles(matchFiles(hits, target)) }).catch(() => {})
    }, TYPING_PAUSE_MS)
    return () => { current = false; clearTimeout(timer) }
  }, [target])

  const appItems: SlashCommand[] = matchApps(apps, query, readRecents<string>(RECENT_KEY))
    .map((app) => ({ id: app.path, name: app.name, hint: 'app', icon: <AppWindow size={14} strokeWidth={1.5} aria-hidden /> }))
  const fileItems: SlashCommand[] = files.map(({ path, marks }) => {
    const chars = Array.from(path.replace(/\/$/, ''))
    const cut = chars.lastIndexOf('/') + 1
    const name = chars.slice(cut).join('')
    return { id: `~/${path}`, name, label: marked(name, marks, cut), detail: chars.slice(0, cut).join(''), icon: fileIcon(path) }
  })
  const askItem: SlashCommand = { name: 'Preguntar a Eurus', hint: '⌘↩', icon: <ArrowUp size={14} strokeWidth={1.5} aria-hidden /> }
  const found = appItems.length + fileItems.length > 0

  return useSlashMenu(query, found ? [...appItems, askItem, ...fileItems] : [], ({ id }) => {
    if (!id) return ask()
    if (id.endsWith('.app')) keepRecent(RECENT_KEY, id, (other) => other === id)
    window.eurus?.openPath(id)
    onOpened()
  }, '')
}

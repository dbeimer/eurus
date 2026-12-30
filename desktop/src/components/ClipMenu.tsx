import { useRef, type KeyboardEvent } from 'react'
import type { ClipboardData } from '../types/api'
import { TYPE_ICONS, truncate } from '../constants/clipboard'
import { clipQuery, matchClips } from '../lib/openMatches'
import { useSlashMenu, type SlashCommand } from './SlashMenu'

const LINE_MAX = 90

export const imageBlob = (dataUrl: string) =>
  new Blob([Uint8Array.from(atob(dataUrl.slice(dataUrl.indexOf(',') + 1)), (c) => c.charCodeAt(0))], { type: 'image/png' })

const copy = ({ type, content }: ClipboardData) => type === 'image'
  ? navigator.clipboard.write([new ClipboardItem({ 'image/png': imageBlob(content) })])
  : navigator.clipboard.writeText(content)

/** `clp …`: what was copied lately. ↩ copies it again (`onCopied`), ⌘↩ takes it to the message. */
export function useClipMenu(value: string, enabled: boolean, clips: ClipboardData[], onCopied: () => void, onTake: (clip: ClipboardData) => void) {
  const query = enabled ? clipQuery(value) : null
  const toMessage = useRef(false)
  const found = query === null ? [] : matchClips(clips, query)
  const items: SlashCommand[] = found.map((clip, i) => {
    const Icon = TYPE_ICONS[clip.type] ?? TYPE_ICONS.text
    return clip.type === 'image'
      ? { id: String(i), name: 'Imagen', icon: <img src={clip.content} alt="" /> }
      : { id: String(i), name: truncate(clip.content.trim().slice(0, 500).replace(/\s+/g, ' '), LINE_MAX), icon: <Icon size={14} strokeWidth={1.5} aria-hidden /> }
  })
  const none: SlashCommand = { name: query ? 'Nada copiado con ese texto' : 'Aún no has copiado nada' }

  const { menu, onKeyDown } = useSlashMenu(query === null ? '' : value, items.length ? items : [none], ({ id }) => {
    const clip = id === undefined ? undefined : found[Number(id)]
    if (!clip) return
    if (toMessage.current) return onTake(clip)
    copy(clip).then(onCopied, (err) => console.warn('[clipboard] copy failed:', err))
  }, '', (c) => {
    const clip = c?.id === undefined ? undefined : found[Number(c.id)]
    return clip?.type === 'image' ? <div className="eu-slash-preview"><img src={clip.content} alt="" /></div> : null
  })
  return {
    open: query !== null,
    menu,
    onKeyDown: (e: KeyboardEvent) => {
      toMessage.current = e.metaKey
      const used = onKeyDown(e)
      toMessage.current = false
      return used
    },
  }
}

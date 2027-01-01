import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { isWork } from '../hooks/useAgents'
import type { PanelInfo } from '../types/api'
import { readRecents, keepRecent } from '../lib/recents'
import { Box, File, FileAudio, FileBraces, FileCode, FileImage, FileSpreadsheet, FileText, FileVideo, Folder, MessagesSquare, Shapes } from 'lucide-react'

export interface SlashCommand {
  name: string; description?: string; hint?: string | null; id?: string
  /** Drawn instead of `name` / `description` (the `@` menu marks the matched letters). */
  label?: ReactNode; detail?: ReactNode; icon?: ReactNode
}

/**
 * The `/` menu of a text box, the same for Eurus and for a code agent's session: it opens above
 * the box (its nearest positioned ancestor) while `value` is a lone `/word`. Arrows move,
 * Tab/Enter/click take one, Esc hides it until the text changes. `onKeyDown` says if it used the key.
 */
/** The `@word` being written at the end of a text: `@path`, or `@"path with spaces` (open quote). */
const MENTION_END = /(?:^|\s)@(?:"([^"]*)|(\S*))$/
/** `@path` as written in the text: in quotes when it has spaces (`open`: no closing quote yet). */
const at = (path: string, open = false) => /\s/.test(path) ? `@"${path}${open ? '' : '"'}` : `@${path}`

const TRIGGERS = { '/': /^\/(\S*)$/, '@': MENTION_END, '': /^([\s\S]+)$/ }
const MENU_LABELS = { '/': 'Comandos', '@': 'Archivos', '': 'Abrir o preguntar' }

export function useSlashMenu(value: string, commands: SlashCommand[], onPick: (command: SlashCommand) => void, prefix: keyof typeof TRIGGERS = '/',
  preview?: (command: SlashCommand) => ReactNode): {
  menu: ReactNode
  onKeyDown: (e: KeyboardEvent) => boolean
} {
  const listRef = useRef<HTMLDivElement>(null)
  const [selected, setSelected] = useState(0)
  const [dismissed, setDismissed] = useState<string | null>(null)
  // `/` is the whole text; `@` is the word being written at the end.
  const m = TRIGGERS[prefix].exec(value)
  const query = (m?.[1] ?? m?.[2])?.toLowerCase()
  const starts = (c: SlashCommand) => Number(c.name.toLowerCase().startsWith(query ?? ''))
  // `@` lists come already ranked (useMentions); `/` ones are filtered here.
  const matches = query === undefined || value === dismissed ? [] : prefix !== '/' ? commands : commands
    .filter((c) => c.name.toLowerCase().includes(query))
    .sort((a, b) => starts(b) - starts(a))
  const active = Math.min(selected, matches.length - 1)
  useEffect(() => setSelected(0), [query])
  useEffect(() => { if (value !== dismissed) setDismissed(null) }, [value, dismissed])
  useEffect(() => {
    (listRef.current?.children[active] as HTMLElement | undefined)?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const onKeyDown = (e: KeyboardEvent) => {
    if (!matches.length || e.nativeEvent.isComposing) return false
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') setSelected((active + (e.key === 'ArrowDown' ? 1 : matches.length - 1)) % matches.length)
    else if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) onPick(matches[active])
    else if (e.key === 'Escape') setDismissed(value)
    else return false
    e.preventDefault()
    return true
  }

  const menu = matches.length > 0 && (
    <div className="eu-slash-wrap">
    {preview?.(matches[active])}
    <div ref={listRef} className="eu-slash" role="listbox" aria-label={MENU_LABELS[prefix]}>
      {matches.map((c, i) => (
        <div key={c.id ?? c.name} role="option" aria-selected={i === active} title={c.description}
          onMouseEnter={() => setSelected(i)}
          onMouseDown={(e) => { e.preventDefault(); onPick(c) }}>
          {c.icon}
          <b>{c.label ?? `${prefix === '/' ? '/' : ''}${c.name}`}</b>
          {c.hint && <i>{c.hint}</i>}
          {(c.detail ?? c.description) && <span>{c.detail ?? c.description}</span>}
        </div>
      ))}
    </div>
    </div>
  )
  return { menu, onKeyDown }
}

const KINDS: [typeof File, string][] = [
  [FileImage, 'png jpg jpeg gif webp svg heic avif bmp ico tif tiff'],
  [FileVideo, 'mp4 mov webm mkv avi m4v'],
  [FileAudio, 'mp3 wav m4a aac flac ogg opus'],
  [Box, 'glb gltf obj fbx stl usdz'],
  [Shapes, 'excalidraw'],
  [FileBraces, 'json jsonc yaml yml toml lock xml plist'],
  [FileSpreadsheet, 'csv tsv xls xlsx numbers'],
  [FileText, 'md mdx txt rtf pdf log doc docx pages'],
  [FileCode, 'ts tsx js jsx mjs cjs py rs go swift kt java c h cpp cc cs rb php sh zsh bash fish css scss html vue svelte sql lua dart zig'],
]

/** The icon of a file by its extension (a folder ends with `/`). */
export function fileIcon(name: string): ReactNode {
  const Icon = name.endsWith('/') ? Folder
    : KINDS.find(([, exts]) => exts.split(' ').includes(name.split('.').pop()!.toLowerCase()))?.[0] ?? File
  return <Icon size={14} strokeWidth={1.5} aria-hidden />
}

/** A session's `@name`, the same as its card's file name (`sessions::reference` in Rust). */
const sessionSlug = (title: string) =>
  Array.from(title.replace(/[^\p{L}\p{N} -]/gu, ' ')).slice(0, 48).join('').split(/\s+/).filter(Boolean).join('-')

interface Mention extends SlashCommand { id: string; insert: string; attach?: string; open?: boolean; session?: string }
export type Hit = { path: string; dir: boolean; marks: number[] }
type Recent = { root: string; name: string; insert: string; attach: string }

/** `text` with the letters at `marks` (char positions, from `offset`) in <mark>. */
export function marked(text: string, marks: number[], offset = 0): ReactNode {
  if (!marks.length) return text
  const set = new Set(marks)
  return Array.from(text).map((ch, i) => set.has(i + offset) ? <mark key={i}>{ch}</mark> : ch)
}

// What was taken lately, first in the menu (per folder, the newest first).
const RECENT_KEY = 'eu-mention-recent'
const RECENT_MAX = 6
const recents = () => readRecents<Recent>(RECENT_KEY)
const remember = (r: Recent) => keepRecent(RECENT_KEY, r, (x) => x.root === r.root && x.attach === r.attach)

// `~` written out, as attachments have their paths (files:attach expands it): compared with them.
let home: string | null = null
const expand = (path: string) => home && /^~(\/|$)/.test(path) ? home + path.slice(1) : path

// Thumbnails of images, read once per path (files:attach gives them in base64); the last few only.
const THUMBS_KEPT = 8
const thumbs = new Map<string, Promise<string | null>>()
const IMAGE = /\.(png|jpe?g|gif|webp|svg|avif|bmp|ico|tiff?|heic)$/i
function Thumb({ path }: { path: string }) {
  const [src, setSrc] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    const cached = thumbs.get(path) ?? (window.eurus?.filesAttach([path]) ?? Promise.resolve([]))
      .then(([a]) => a?.data && a.mimeType ? `data:${a.mimeType};base64,${a.data}` : null).catch(() => null)
    thumbs.delete(path)
    thumbs.set(path, cached) // newest last
    while (thumbs.size > THUMBS_KEPT) thumbs.delete(thumbs.keys().next().value!)
    cached.then((s) => { if (live) setSrc(s) })
    return () => { live = false; setSrc(null) }
  }, [path])
  return src && <div className="eu-slash-preview"><img src={src} alt="" /></div>
}

/**
 * `@` in a text box, like in code editors. `@` alone: what was taken lately, the files already
 * attached, the open content windows that show a file, the live sessions and the top of `cwd`
 * (the session's folder; home for Eurus). `@text`: those plus a fuzzy search over every file and
 * folder below (Rust `files:search`, Helix's matcher). `@dir/` lists that folder, `./` first to
 * take the folder itself; `@~/…` and `@/…` work from there; `@file:10-40` keeps the lines in the
 * text. Taking an entry writes `@path` and attaches what was not yet; deleting that `@path` from
 * the text takes the attachment off again. Images show a thumbnail while selected.
 */
export function useMentions(value: string, setValue: (v: string) => void, opts: {
  attached: { name: string; path?: string }[]; attach: (paths: string[]) => void; cwd?: string | null
  /** Takes off an attachment the menu added, once its `@path` is gone from the text. */
  detach?: (path: string) => void
  /** The session this box writes to: left out of the sessions. */
  self?: string
}) {
  const end = MENTION_END.exec(value)
  const raw = end ? end[1] ?? end[2] : undefined
  const range = raw && /:(\d+(?:-\d+)?)$/.exec(raw)?.[1]
  const token = range ? raw!.slice(0, -range.length - 1) : raw
  const root = (opts.cwd || '~').replace(/\/$/, '')
  const absolute = /^[~/]/.test(token ?? '')
  const dir = token?.slice(0, token.lastIndexOf('/') + 1) ?? ''
  const listing = token !== undefined && !range && (token === '' || token === '~' || token.endsWith('/'))
  // Where the paths are relative to, and what is searched there.
  const base = absolute ? (dir ? dir.replace(/\/$/, '') || '/' : '~') : root
  const query = absolute ? token!.slice(dir.length) : token ?? ''
  const listed = absolute ? base : dir ? `${root}/${dir.replace(/\/$/, '')}` : root

  const [hits, setHits] = useState<Hit[]>([])
  const [windows, setWindows] = useState<{ title: string; path?: string }[]>([])
  const [sessions, setSessions] = useState<PanelInfo[]>([])
  const last = useRef(0)
  useEffect(() => {
    if (token === undefined) return
    const n = ++last.current
    const done = (h: Hit[]) => { if (n === last.current) setHits(h) }
    if (listing) {
      if (token === '') window.eurus?.filesSearch(base, '').catch(() => {}) // builds the index while you type
      window.eurus?.acpListDir(listed)
        .then((es) => done(es.filter((e) => !e.name.startsWith('.')).map((e) => ({ path: `${absolute ? '' : dir}${e.name}${e.isDirectory ? '/' : ''}`, dir: e.isDirectory, marks: [] }))))
        .catch(() => done([]))
    } else {
      window.eurus?.filesSearch(base, query).then(done).catch(() => done([]))
    }
  }, [token === undefined, listing, listed, base, query]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (token === undefined) return
    if (home === null) window.eurus?.homeDir().then((h) => { home = h }).catch(() => {})
    window.eurus?.listContentWindows().then((r) => setWindows(r.windows)).catch(() => {})
    window.eurus?.listPanels(true).then((list) => setSessions(list.filter(isWork))).catch(() => {})
  }, [token === undefined]) // eslint-disable-line react-hooks/exhaustive-deps

  // Attachments this menu added, by the `@path` that stands for them in the text.
  const added = useRef(new Map<string, string>())
  useEffect(() => {
    if (!value.trim()) { added.current.clear(); return } // sent (or cleared): they went with it
    for (const [insert, path] of added.current) {
      if (!new RegExp(`(^|\\s)${insert.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(\\s|:|$)`).test(value)) {
        added.current.delete(insert)
        opts.detach?.(path)
      }
    }
  }, [value]) // eslint-disable-line react-hooks/exhaustive-deps

  const q = token?.toLowerCase()
  const near = (name: string) => q !== undefined && !absolute && !dir && name.toLowerCase().includes(q)
  const has = (path?: string) => !!path && opts.attached.some((a) => a.path === path)
  const own: Mention[] = [
    ...recents().filter((r) => r.root === root && near(r.name) && !has(r.attach)).slice(0, RECENT_MAX)
      .map((r) => ({ id: `rec:${r.attach}`, name: r.name, hint: 'reciente', icon: fileIcon(r.name), insert: r.insert, attach: r.attach })),
    ...opts.attached.filter((a) => near(a.name))
      .map((a) => ({ id: `att:${a.path ?? a.name}`, name: a.name, hint: 'adjunto', icon: fileIcon(a.name), insert: at(a.name), attach: a.path })),
    ...windows.flatMap((w) => {
      const name = w.path?.split('/').pop()
      return w.path && name && near(name) && !has(w.path)
        ? [{ id: `win:${w.path}`, name, hint: 'ventana', icon: fileIcon(name), insert: at(name), attach: w.path }] : []
    }),
    ...sessions.flatMap((p) => {
      const name = p.title || p.profileName || 'Sesión'
      const card = p.title || 'Sesión sin título' // the card's name in Rust (sessions::reference)
      return p.session !== opts.self && (near(name) || near(p.profileName ?? '')) ? [{
        id: `ses:${p.session}`, name, hint: 'sesión', icon: <MessagesSquare size={14} strokeWidth={1.5} aria-hidden />,
        description: [p.profileName, p.cwd?.split('/').pop()].filter(Boolean).join(' · '),
        insert: `@${sessionSlug(card)}`, session: p.session,
      }] : []
    }),
  ]
  const files: Mention[] = token === undefined ? [] : hits.map((h) => {
    const rel = h.path.replace(/\/$/, '')
    const chars = Array.from(rel) // marks count characters, not UTF-16 units
    const cut = chars.lastIndexOf('/') + 1
    const name = chars.slice(cut).join('') + (h.dir ? '/' : '')
    const parent = chars.slice(0, cut).join('')
    const full = expand(`${absolute ? (base === '/' ? '' : base) : root}/${rel}`)
    return {
      id: `path:${h.path}`, name, icon: fileIcon(name),
      label: marked(name, h.marks, cut), detail: parent && marked(parent, h.marks),
      insert: at(`${absolute ? full : rel}${h.dir ? '/' : ''}`, h.dir),
      attach: h.dir ? undefined : full, open: h.dir,
    }
  })
  // The same file once: a recent or attached one before its search hit.
  const seen = new Set<string>()
  const items: Mention[] = [
    ...(dir && listing ? [{ id: 'dir:.', name: './', hint: 'esta carpeta', icon: fileIcon('./'), insert: at(dir), attach: `${expand(listed)}/` }] : []), // final `/`: a folder (content.rs)
    ...own, ...files,
  ].filter((m) => !m.attach || (!seen.has(m.attach) && !!seen.add(m.attach)))

  return useSlashMenu(value, items, (c) => {
    const m = items.find((x) => x.id === c.id)
    if (!m) return
    const insert = m.insert + (range && m.attach && !m.open ? `:${range}` : '')
    const own = m.attach && !has(m.attach)
    if (own) {
      opts.attach([m.attach!])
      added.current.set(m.insert, m.attach!)
      if (!m.open && m.id !== 'dir:.') remember({ root, name: m.name, insert: m.insert, attach: m.attach! })
    }
    if (m.session) window.eurus?.sessionReference(m.session).then((path) => {
      opts.attach([path])
      added.current.set(m.insert, path)
    }).catch(() => {})
    setValue(value.replace(/@(?:"[^"]*|\S*)$/, insert + (m.open ? '' : ' '))) // a folder stays open to walk into
  }, '@', (c) => {
    const m = items.find((x) => x.id === c.id)
    return m?.attach && IMAGE.test(m.attach) ? <Thumb path={m.attach} /> : null
  })
}

/**
 * The `@name` of an attached file (or folder, or session card) on a soft rounded background, in a
 * sent message or under the text being written (`ghost`: no padding, so the text keeps its place).
 * Matched by its last segment, without quotes, `:10-40` or the extension.
 */
export function withMentions(text: string, names: string[], ghost = false): ReactNode {
  if (!names.length || !text.includes('@')) return text
  const known = new Set(names.flatMap((n) => [n, n.replace(/\.[^./]+$/, '')]))
  return text.split(/(@"[^"]+"(?::\d+(?:-\d+)?)?|@\S+)/g).map((piece, i) => {
    if (i % 2 === 0) return piece
    const word = piece.startsWith('@"') ? piece : piece.replace(/[),.;!?]+$/, '')
    const last = word.slice(1).replace(/:\d+(-\d+)?$/, '').replace(/^"|"$/g, '').replace(/\/$/, '').split('/').pop() ?? ''
    if (!known.has(last)) return piece
    return <span key={i}><span className={ghost ? 'eu-mention-ghost' : 'eu-mention'}>{word}</span>{piece.slice(word.length)}</span>
  })
}

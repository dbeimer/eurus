// Media a tool call returned, from any tool (ACP agents' or Eurus'): ACP image/audio/resource
// blocks, data: URIs, and URLs or local paths found anywhere in its output — by extension, or
// by the JSON key that holds them (`thumbnail`, `image_url`, `video`...) for links without one.
import type { ToolCallPart } from '../types/acp'

export type MediaKind = 'image' | 'audio' | 'video'

export interface ToolMedia {
  kind: MediaKind
  src: string      // URL / data: URI, or the local path when `local`
  thumb?: string   // images: a lighter preview when the tool gave one
  local?: boolean  // a file on this machine: the content window reads it by path
}

const EXT: Record<MediaKind, string> = {
  image: 'png|jpe?g|webp|gif|avif|bmp|svg',
  audio: 'mp3|wav|m4a|aac|ogg|oga|flac|opus',
  video: 'mp4|webm|mov|m4v|mkv',
}
const ANY_EXT = Object.values(EXT).join('|')
const KEY_HINT: [MediaKind, RegExp][] = [
  ['image', /image|img|thumb|photo|picture|poster|cover|avatar|icon/i],
  ['audio', /audio|sound|music|voice|speech/i],
  ['video', /video|clip|movie/i],
]
const URL_RE = /https?:\/\/[^\s"'\\<>()[\]]+/g
const DATA_RE = /data:(image|audio|video)\/[\w.+-]+;base64,[A-Za-z0-9+/=]+/g
const PATH_RE = new RegExp(String.raw`(?:^|[\s"'(=:])((?:~|/)[^\s"'<>|*?]+\.(?:${ANY_EXT}))(?=$|[\s"'),;:]|\.(?:\s|$))`, 'gim')
const PREVIEW = /preview|thumb/i

function kindOf(urlOrPath: string, key = ''): MediaKind | null {
  const path = urlOrPath.split(/[?#]/)[0].toLowerCase()
  for (const k of Object.keys(EXT) as MediaKind[]) {
    if (new RegExp(`\\.(?:${EXT[k]})$`).test(path)) return k
  }
  return KEY_HINT.find(([, re]) => re.test(key))?.[0] ?? null
}

function collect(v: unknown, key: string, found: ToolMedia[], depth: number) {
  if (depth > 8 || v == null) return
  if (typeof v === 'string') {
    // A JSON string inside text output (MCP tools return their JSON as text): walk it as JSON.
    const t = v.trim()
    if ((t[0] === '{' || t[0] === '[') && t.length < 2_000_000) {
      try { return collect(JSON.parse(t), key, found, depth + 1) } catch { /* plain text */ }
    }
    for (const m of v.matchAll(DATA_RE)) found.push({ kind: m[1] as MediaKind, src: m[0] })
    const text = v.replace(DATA_RE, '')
    // A whole value under a telling key may be an extension-less link (search results).
    const whole = /^https?:\/\/\S+$/.test(t) ? kindOf(t, key) : null
    if (whole) found.push({ kind: whole, src: t })
    else for (const url of text.match(URL_RE) ?? []) {
      const k = kindOf(url)
      if (k) found.push({ kind: k, src: url })
    }
    for (const m of text.replace(URL_RE, ' ').matchAll(PATH_RE)) {
      const k = kindOf(m[1])
      if (k) found.push({ kind: k, src: m[1], local: true })
    }
    return
  }
  if (Array.isArray(v)) return v.forEach((x) => collect(x, key, found, depth + 1))
  if (typeof v !== 'object') return
  const o = v as { type?: string; data?: string; mimeType?: string; uri?: string; blob?: string }
  const mimeKind = o.mimeType?.split('/')[0] as MediaKind | undefined
  if ((o.type === 'image' || o.type === 'audio') && o.data) {
    return void found.push({ kind: o.type, src: `data:${o.mimeType || `${o.type}/*`};base64,${o.data}` })
  }
  if (o.blob && mimeKind && mimeKind in EXT) {
    return void found.push({ kind: mimeKind, src: `data:${o.mimeType};base64,${o.blob}` })
  }
  if (o.uri && mimeKind && mimeKind in EXT) {
    const local = o.uri.startsWith('file://')
    return void found.push({ kind: mimeKind, src: local ? decodeURI(o.uri.slice(7)) : o.uri, local })
  }
  for (const [k, x] of Object.entries(o)) collect(x, k, found, depth + 1)
}

// Deduped, in order. A generation that ships `content.png` + `preview_content.webp` in one
// folder becomes one image (preview as thumb), so polling the same job never repeats it.
export function toolMedia(parts: ToolCallPart[]): ToolMedia[] {
  const found: ToolMedia[] = []
  for (const p of parts) collect([p.content, p.rawOutput], '', found, 0)
  const out: ToolMedia[] = []
  const seen = new Set<string>()
  const split = (src: string) => {
    const path = src.split('?')[0]
    const cut = path.lastIndexOf('/')
    return { dir: path.slice(0, cut), preview: PREVIEW.test(path.slice(cut)) }
  }
  for (const m of found) {
    const bare = m.src.split('?')[0]
    if (seen.has(bare)) continue
    seen.add(bare)
    if (m.kind === 'image' && !m.local && /^https?:/.test(m.src)) {
      // Pair a preview with its full image only within one folder, never two full images.
      const { dir, preview } = split(m.src)
      const mate = out.find((o) => o.kind === 'image' && /^https?:/.test(o.src) && split(o.src).dir === dir
        && (preview ? !o.thumb && !split(o.src).preview : o.thumb === o.src))
      if (mate) {
        if (preview) mate.thumb = m.src
        else mate.src = m.src
        continue
      }
      if (preview) m.thumb = m.src
    }
    out.push(m)
  }
  return out
}

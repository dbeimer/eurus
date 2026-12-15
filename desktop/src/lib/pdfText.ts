// Pure text helpers for the PDF viewer (selection cleanup and search).
// Kept free of DOM and pdf.js so `node --test` can import them directly.
import type { TextAnchor } from '../types/content'

export const MAX_SELECTION_CHARS = 4000

/** Case- and accent-insensitive form used for search. */
export function foldText(s: string): string {
  return s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
}

/** pdf.js text items as one string: pieces joined as-is, line ends as a space (as pdf.js's own find does). */
export function pageText(items: ({ str?: string; hasEOL?: boolean } | object)[]): string {
  return items.map((it) => ('str' in it ? (it.str ?? '') + (it.hasEOL ? ' ' : '') : '')).join('')
}

type TextItem = { str?: string; hasEOL?: boolean; height?: number; transform?: number[] }

/**
 * Page text for reading aloud: like `pageText`, but a line end becomes a paragraph break when
 * the font size changes (heading ↔ body) or the vertical gap exceeds the line height, so the
 * reader does not run a title straight into the paragraph below it.
 */
export function readingText(items: (TextItem | object)[]): string {
  let out = ''
  let prev: TextItem | null = null
  let eol = false
  for (const raw of items) {
    if (!('str' in raw)) continue
    const it = raw as TextItem
    if (!it.str) {
      eol ||= !!it.hasEOL // pdf.js emits empty items carrying a line end
      continue
    }
    if (prev && eol) {
      const h = Math.max(prev.height ?? 0, it.height ?? 0)
      const gap = Math.abs((prev.transform?.[5] ?? 0) - (it.transform?.[5] ?? 0))
      const resized = h > 0 && Math.abs((prev.height ?? 0) - (it.height ?? 0)) > h * 0.15
      out += resized || gap > h * 1.6 ? '\n\n' : ' '
    }
    out += it.str
    prev = it
    eol = !!it.hasEOL
  }
  return out
}

function cleanSelection(text: string | null | undefined): string {
  return (text ?? '').replace(/(\w)-\s*\n\s*(\w)/g, '$1$2').replace(/\s+/g, ' ').trim()
}

/** Join end-of-line hyphenation, collapse whitespace, trim and cap. Empty → null. */
export function normalizeSelection(text: string | null | undefined, max = MAX_SELECTION_CHARS): string | null {
  const clean = cleanSelection(text)
  if (!clean) return null
  return clean.length > max ? clean.slice(0, max) : clean
}

/** True when `normalizeSelection` would cut the text, so the agent can ask for less. */
export function selectionTruncated(text: string | null | undefined, max = MAX_SELECTION_CHARS): boolean {
  return cleanSelection(text).length > max
}

function countIn(haystack: string, needle: string): number {
  let n = 0
  for (let i = haystack.indexOf(needle); i !== -1; i = haystack.indexOf(needle, i + needle.length)) n++
  return n
}

/**
 * Find `query` in page texts (index 0 = page 1), starting at the page after `currentPage`
 * and wrapping around (the current page is checked last). Returns the page and the total
 * number of matches in the document, or null when there is none.
 */
export function findInPages(
  pages: string[],
  query: string,
  currentPage: number,
): { page: number; matches: number } | null {
  const q = foldText(query.replace(/\s+/g, ' ').trim())
  if (!q || !pages.length) return null
  const folded = pages.map((p) => foldText(p.replace(/\s+/g, ' ')))
  const matches = folded.reduce((sum, p) => sum + countIn(p, q), 0)
  if (!matches) return null
  for (let k = 1; k <= pages.length; k++) {
    const idx = (currentPage - 1 + k) % pages.length
    if (folded[idx].includes(q)) return { page: idx + 1, matches }
  }
  return null
}

/**
 * Every non-overlapping match of `query` in `text`, as [start, end) indices into `text`.
 * Same folding as `findInPages`: case, accents and runs of whitespace are ignored.
 */
export function matchRanges(text: string, query: string): [number, number][] {
  const q = foldText(query.replace(/\s+/g, ' ').trim())
  if (!q) return []
  let folded = ''
  const map: number[] = []
  for (let i = 0; i < text.length; i++) {
    if (/\s/.test(text[i])) {
      if (folded && !folded.endsWith(' ')) { folded += ' '; map.push(i) }
      continue
    }
    for (const ch of foldText(text[i])) { folded += ch; map.push(i) }
  }
  const out: [number, number][] = []
  for (let i = folded.indexOf(q); i !== -1; i = folded.indexOf(q, i + q.length)) {
    out.push([map[i], map[i + q.length - 1] + 1])
  }
  return out
}

/** Short passage around a match, so the agent can read what it found. */
export function snippetAround(text: string, [start, end]: [number, number]): string {
  const from = Math.max(0, start - 80)
  const to = Math.min(text.length, end + 160)
  const body = text.slice(from, to).replace(/\s+/g, ' ').trim()
  return `${from > 0 ? '…' : ''}${body}${to < text.length ? '…' : ''}`
}

const squash = (s: string) => foldText(s.replace(/\s+/g, ' '))

/** How many characters of `prefix`/`suffix` agree with the text around a match. */
function contextScore(text: string, [start, end]: [number, number], a: TextAnchor): number {
  const before = squash(text.slice(Math.max(0, start - 80), start))
  const after = squash(text.slice(end, end + 80))
  const pre = squash(a.prefix ?? '')
  const suf = squash(a.suffix ?? '')
  let n = 0
  while (n < pre.length && n < before.length && pre[pre.length - 1 - n] === before[before.length - 1 - n]) n++
  let m = 0
  while (m < suf.length && m < after.length && suf[m] === after[m]) m++
  return n + m
}

export type AnchorHit =
  | { status: 'found' | 'looksApplied'; page: number; occurrence: number }
  | { status: 'orphan' }

/**
 * Locate a text anchor in page texts (index 0 = page 1). Every match in the document is
 * scored by its surrounding context; ties go to the page closest to `page` (the last known
 * one). `occurrence` is the match's order on its page, so the caller can pick the same
 * match in the text layer. When the quote is gone and `proposal` is present, it looks for
 * the proposal instead (a correction that seems applied).
 */
export function resolveTextAnchor(
  pages: string[],
  anchor: TextAnchor,
  page: number,
  proposal?: string,
): AnchorHit {
  let best: { page: number; occurrence: number; score: number; dist: number } | null = null
  for (let i = 0; i < pages.length; i++) {
    const hits = matchRanges(pages[i], anchor.quote)
    for (let occurrence = 0; occurrence < hits.length; occurrence++) {
      const score = contextScore(pages[i], hits[occurrence], anchor)
      const dist = Math.abs(i + 1 - page)
      if (!best || score > best.score || (score === best.score && dist < best.dist)) {
        best = { page: i + 1, occurrence, score, dist }
      }
    }
  }
  if (best) return { status: 'found', page: best.page, occurrence: best.occurrence }
  if (proposal?.trim()) {
    const hit = resolveTextAnchor(pages, { ...anchor, quote: proposal }, page)
    if (hit.status === 'found') return { ...hit, status: 'looksApplied' }
  }
  return { status: 'orphan' }
}

/** Text anchor for text[start, end): the quote plus ~ctx characters on each side, cut at word boundaries. */
export function textAnchorFrom(text: string, start: number, end: number, ctx = 30): TextAnchor {
  const from = Math.max(0, start - ctx)
  const to = Math.min(text.length, end + ctx)
  let prefix = text.slice(from, start)
  let suffix = text.slice(end, to)
  if (from > 0 && /\S/.test(text[from - 1])) prefix = prefix.replace(/^\S*/, '')
  if (to < text.length && /\S/.test(text[to])) suffix = suffix.replace(/\S*$/, '')
  const tidy = (s: string) => s.replace(/\s+/g, ' ')
  return { type: 'text', quote: tidy(text.slice(start, end)).trim(), prefix: tidy(prefix).trimStart(), suffix: tidy(suffix).trimEnd() }
}

type Matrix = [number, number, number, number, number, number]
const mul = (m: Matrix, n: Matrix): Matrix => [
  m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
  m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
  m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5],
]

/**
 * Boxes of the images painted on a page, as page fractions [x0, y0, x1, y1] (top-left
 * origin), sorted top to bottom then left to right. `opList` is pdf.js `getOperatorList()`,
 * `OPS` its op codes and `viewport` any viewport of the page. Images under `minArea` of the
 * page (icons, rules) are dropped.
 */
export function imageBoxes(
  opList: { fnArray: number[]; argsArray: unknown[][] },
  OPS: Record<string, number>,
  viewport: { width: number; height: number; transform: number[] },
  minArea = 0.02,
): [number, number, number, number][] {
  const paint = new Set([OPS.paintImageXObject, OPS.paintInlineImageXObject, OPS.paintImageMaskXObject, OPS.paintImageXObjectRepeat])
  const stack: Matrix[] = []
  let ctm: Matrix = viewport.transform as Matrix
  const boxes: [number, number, number, number][] = []
  opList.fnArray.forEach((fn, i) => {
    const args = opList.argsArray[i] ?? []
    if (fn === OPS.save) stack.push(ctm)
    else if (fn === OPS.restore) ctm = stack.pop() ?? ctm
    else if (fn === OPS.transform) ctm = mul(ctm, args as Matrix)
    else if (fn === OPS.paintFormXObjectBegin) { stack.push(ctm); if (Array.isArray(args[0])) ctm = mul(ctm, args[0] as Matrix) }
    else if (fn === OPS.paintFormXObjectEnd) ctm = stack.pop() ?? ctm
    else if (paint.has(fn)) {
      // Images are drawn into the unit square of the current matrix.
      const pts = [[0, 0], [1, 0], [0, 1], [1, 1]].map(([x, y]) => [ctm[0] * x + ctm[2] * y + ctm[4], ctm[1] * x + ctm[3] * y + ctm[5]])
      const xs = pts.map((p) => p[0] / viewport.width)
      const ys = pts.map((p) => p[1] / viewport.height)
      const box: [number, number, number, number] = [
        Math.max(0, Math.min(...xs)), Math.max(0, Math.min(...ys)), Math.min(1, Math.max(...xs)), Math.min(1, Math.max(...ys)),
      ]
      if ((box[2] - box[0]) * (box[3] - box[1]) >= minArea) boxes.push(box)
    }
  })
  return boxes.sort((a, b) => a[1] - b[1] || a[0] - b[0])
}

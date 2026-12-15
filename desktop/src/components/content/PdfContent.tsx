import { useEffect, useRef, useState } from 'react'
import { Loader2, MessageSquarePlus } from 'lucide-react'
import type { PDFDocumentProxy } from 'pdfjs-dist/legacy/build/pdf.mjs'
// Legacy build: pdfjs-dist 6 needs Map.getOrInsertComputed (missing in older engines).
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'
import type { EditorContextState, PdfAnchor, PdfComment, PdfCommand, PdfCommandResult, PdfCommentsAction } from '../../types/content'
import {
  findInPages, imageBoxes, matchRanges, pageText, normalizeSelection, readingText, resolveTextAnchor, selectionTruncated, snippetAround, textAnchorFrom,
  type AnchorHit,
} from '../../lib/pdfText'
import PdfCommentsPanel, { colorOf, type Draft } from './PdfComments'

interface PdfContentProps {
  /** Base64 PDF bytes, loaded by the main process. */
  content: string
  /** Content window id, for the comments IPC. */
  contentId: string
  initialPage?: number
  panelOpen?: boolean
  onPanelOpenChange?: (open: boolean) => void
  onEditorStateChange?: (state: EditorContextState | null) => void
}

const pdfjsPromise = import('pdfjs-dist/legacy/build/pdf.mjs').then((pdfjs) => {
  pdfjs.GlobalWorkerOptions.workerSrc = workerUrl
  return pdfjs
})

/** Search hits or a passage Eurus points at; painted with the CSS Custom Highlight API. */
interface Mark { page: number; query: string; kind: 'find' | 'mark'; scroll: boolean }
type Rect = [number, number, number, number]
type Selected = Draft & { text: string | null; truncated: boolean }

const COLORS = ['open', 'correction', 'applied', 'resolved', 'active'] as const

function base64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
  return bytes
}

/**
 * A page's text layer as one string with maps back to DOM nodes. Spans are joined as-is and
 * line ends (<br>) become a space, like `pageText`, so ligature pieces ("Plani"+"fi"+"cación")
 * read as one word.
 */
function layerText(host: Element | null | undefined) {
  const nodes: Text[] = []
  const starts: number[] = []
  let text = ''
  for (const el of host?.querySelectorAll('.textLayer span, .textLayer br') ?? []) {
    if (el.tagName === 'BR') { if (nodes.length) text += ' '; continue }
    if (el.firstElementChild || !el.firstChild) continue
    nodes.push(el.firstChild as Text)
    starts.push(text.length)
    text += (el.firstChild as Text).data
  }
  if (!nodes.length) return null
  // Text index → (node, offset); a line-end space maps to the end of its node.
  const at = (i: number) => {
    let k = starts.length - 1
    while (k > 0 && starts[k] > i) k--
    return [nodes[k], Math.min(i - starts[k], nodes[k].data.length)] as const
  }
  const range = ([a, b]: [number, number]) => {
    const r = new Range()
    r.setStart(...at(a))
    r.setEnd(...at(b))
    return r
  }
  const indexOf = (node: Node, offset: number) => {
    const k = nodes.indexOf(node as Text)
    return k < 0 ? -1 : starts[k] + offset
  }
  return { text, nodes, range, indexOf }
}

/** Page-fraction rect of a range (or of client rects), relative to the page host. */
function fractionRect(rects: DOMRect[], host: Element): Rect | null {
  const h = host.getBoundingClientRect()
  const r = rects.filter((x) => x.width && x.height)
  if (!r.length || !h.width) return null
  return [
    (Math.min(...r.map((x) => x.left)) - h.left) / h.width, (Math.min(...r.map((x) => x.top)) - h.top) / h.height,
    (Math.max(...r.map((x) => x.right)) - h.left) / h.width, (Math.max(...r.map((x) => x.bottom)) - h.top) / h.height,
  ]
}

export default function PdfContent({
  content, contentId, initialPage = 1, panelOpen = false, onPanelOpenChange, onEditorStateChange,
}: PdfContentProps) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const pageRefs = useRef<(HTMLDivElement | null)[]>([])
  const rendered = useRef<Set<number>>(new Set())
  const ratios = useRef<Map<number, number>>(new Map())
  const docRef = useRef<PDFDocumentProxy | null>(null)
  const textsRef = useRef<string[] | null>(null)
  const imagesRef = useRef<Map<number, Rect[]>>(new Map())
  const textReady = useRef<Set<number>>(new Set())
  const markRef = useRef<Mark | null>(null)
  const currentRef = useRef(initialPage)
  const firstLoad = useRef(true)
  const pageWidthRef = useRef(1)
  const onStateRef = useRef(onEditorStateChange)
  onStateRef.current = onEditorStateChange
  const [pageCount, setPageCount] = useState(0)
  const [loadSeq, setLoadSeq] = useState(0)
  const [aspect, setAspect] = useState('1 / 1.414')
  const [error, setError] = useState<string | null>(null)

  // Comments: file data, where each one landed in the current PDF, and what is painted per page.
  const [comments, setComments] = useState<PdfComment[]>([])
  const [hits, setHits] = useState<Map<string, AnchorHit>>(new Map())
  const [active, setActive] = useState<string | null>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [floatAt, setFloatAt] = useState<{ x: number; y: number } | null>(null)
  const commentsRef = useRef(comments)
  commentsRef.current = comments
  const hitsRef = useRef(hits)
  hitsRef.current = hits
  const activeRef = useRef(active)
  activeRef.current = active
  const painted = useRef<Map<number, { id: string; color: string; range?: Range; rect?: Rect }[]>>(new Map())
  const selRef = useRef<Selected | null>(null)
  const dragging = useRef(false)

  const emit = (page = currentRef.current) => {
    const count = docRef.current?.numPages ?? 0
    const sel = selRef.current
    onStateRef.current?.({
      cursorLine: 0, cursorColumn: 0, selectionStartLine: 0, selectionEndLine: 0, lineCount: 0,
      page, pageCount: count, selectedText: sel?.text ?? null, truncated: sel?.truncated ?? false,
      selection: sel ? { page: sel.page, anchor: sel.anchor } : null,
      images: (imagesRef.current.get(page) ?? []).map((r, i) => ({ index: i + 1, rect: r.map((v) => Math.round(v * 100) / 100) })),
      activeComment: activeRef.current,
    })
  }

  const goTo = (page: number) => {
    currentRef.current = page
    pageRefs.current[page - 1]?.scrollIntoView({ block: 'start' })
    emit(page)
  }

  const getTexts = async () => {
    const doc = docRef.current
    if (!doc) return []
    if (!textsRef.current) {
      const all: string[] = []
      for (let n = 1; n <= doc.numPages; n++) {
        all.push(pageText((await (await doc.getPage(n)).getTextContent()).items))
      }
      textsRef.current = all
    }
    return textsRef.current
  }

  const ensureImages = async (n: number) => {
    const doc = docRef.current
    if (!doc || imagesRef.current.has(n) || n < 1 || n > doc.numPages) return imagesRef.current.get(n) ?? []
    const pdfjs = await pdfjsPromise
    const page = await doc.getPage(n)
    const boxes = imageBoxes(await page.getOperatorList(), pdfjs.OPS, page.getViewport({ scale: 1 }))
    imagesRef.current.set(n, boxes)
    return boxes
  }

  const clearMarks = () => {
    markRef.current = null
    CSS.highlights.delete('pdf-find')
    CSS.highlights.delete('pdf-mark')
  }

  // Paint the active mark on page n once its text layer exists; scroll to it the first time.
  const applyMark = (n: number) => {
    const mark = markRef.current
    const layer = layerText(pageRefs.current[n - 1])
    if (!mark || mark.page !== n || !layer) return
    let found = matchRanges(layer.text, mark.query)
    if (mark.kind === 'mark') found = found.slice(0, 1)
    const ranges = found.map(layer.range)
    CSS.highlights.delete(mark.kind === 'find' ? 'pdf-mark' : 'pdf-find')
    CSS.highlights.set(`pdf-${mark.kind}`, new Highlight(...ranges))
    const root = scrollRef.current
    if (mark.scroll && ranges[0] && root) {
      mark.scroll = false
      const top = ranges[0].getBoundingClientRect().top - root.getBoundingClientRect().top
      root.scrollBy({ top: top - root.clientHeight / 3, behavior: 'smooth' })
    }
  }

  // Rebuild the global highlight registries from what every page painted.
  const syncHighlights = () => {
    for (const color of COLORS) {
      const ranges = [...painted.current.values()].flat()
        .filter((p) => p.range && (color === 'active' ? p.id === activeRef.current : p.color === color))
        .map((p) => p.range!)
      CSS.highlights.set(`pdf-c-${color}`, new Highlight(...ranges))
    }
  }

  // Paint the comments that landed on page n: text as highlights, images and regions as boxes.
  const paintComments = (n: number) => {
    const host = pageRefs.current[n - 1]
    if (!host) return
    host.querySelectorAll('.pdf-c-box').forEach((el) => el.remove())
    const layer = textReady.current.has(n) ? layerText(host) : null
    const out: { id: string; color: string; range?: Range; rect?: Rect }[] = []
    for (const c of commentsRef.current) {
      const hit = hitsRef.current.get(c.id)
      if (!hit || hit.status === 'orphan' || hit.page !== n) continue
      const color = colorOf(c, hit)
      const a = c.anchor
      const quote = hit.status === 'looksApplied' ? c.proposal : a.type === 'text' ? a.quote : a.type === 'region' ? a.text : undefined
      const textRange = () => {
        const m = layer && quote ? matchRanges(layer.text, quote)[hit.occurrence] : undefined
        return m && layer ? layer.range(m) : undefined
      }
      let rect: Rect | null | undefined
      if (a.type === 'text') {
        const range = textRange()
        if (range) out.push({ id: c.id, color, range })
        continue
      }
      if (a.type === 'image') rect = imagesRef.current.get(n)?.[a.index - 1]
      else if (a.rect && n === c.page) rect = a.rect
      else { const range = textRange(); rect = range ? fractionRect([...range.getClientRects()], host) : null }
      if (!rect) continue
      out.push({ id: c.id, color, rect })
      const box = document.createElement('div')
      box.className = `pdf-c-box ${color}${c.id === activeRef.current ? ' active' : ''}`
      Object.assign(box.style, {
        left: `${rect[0] * 100}%`, top: `${rect[1] * 100}%`,
        width: `${(rect[2] - rect[0]) * 100}%`, height: `${(rect[3] - rect[1]) * 100}%`,
      })
      host.appendChild(box)
    }
    painted.current.set(n, out)
    syncHighlights()
  }

  const repaintAll = () => {
    for (const n of rendered.current) paintComments(n)
    syncHighlights()
  }

  // Where each comment lands in the current PDF (text re-anchoring; images by order on the page).
  const resolveAll = async () => {
    const doc = docRef.current
    if (!doc) return
    const texts = await getTexts()
    const next = new Map<string, AnchorHit>()
    for (const c of commentsRef.current) {
      const a = c.anchor
      let hit: AnchorHit = { status: 'orphan' }
      if (a.type === 'text') {
        hit = resolveTextAnchor(texts, a, c.page, c.kind === 'correction' && c.status === 'open' ? c.proposal : undefined)
      } else if (a.type === 'image') {
        if ((await ensureImages(c.page)).length >= a.index) hit = { status: 'found', page: c.page, occurrence: 0 }
      } else {
        const byText = a.text ? resolveTextAnchor(texts, { type: 'text', quote: a.text }, c.page) : null
        if (byText?.status === 'found') hit = byText
        else if (a.rect && c.page <= doc.numPages) hit = { status: 'found', page: c.page, occurrence: 0 }
      }
      next.set(c.id, hit)
    }
    hitsRef.current = next
    setHits(next)
    repaintAll()
  }

  const loadComments = async () => {
    const r = await window.eurus?.contentPdfComments(contentId, 'load')
    if (r?.ok) { setComments(r.data.comments); setSaveError(null) }
    else if (r) setSaveError(r.code)
  }

  const act = async (action: PdfCommentsAction, args: Record<string, unknown>) => {
    const r = await window.eurus?.contentPdfComments(contentId, action, args)
    if (r?.ok) { setComments(r.data.comments); setSaveError(null) }
    else setSaveError(r?.code ?? 'no_response')
    return r
  }

  const openComment = (id: string | null) => {
    setActive(id)
    activeRef.current = id
    setDraft(null)
    if (id) onPanelOpenChange?.(true)
    repaintAll()
    emit()
  }

  // Load the document and size every page placeholder from page 1.
  useEffect(() => {
    let cancelled = false
    let doc: PDFDocumentProxy | null = null
    ;(async () => {
      try {
        const pdfjs = await pdfjsPromise
        doc = await pdfjs.getDocument({ data: base64ToBytes(content) }).promise
        if (cancelled) { void doc.loadingTask.destroy(); return }
        // ponytail: every page takes page 1's aspect ratio; per-page sizes if mixed PDFs look off
        const vp = (await doc.getPage(1)).getViewport({ scale: 1 })
        pageWidthRef.current = vp.width
        docRef.current = doc
        textsRef.current = null
        imagesRef.current.clear()
        rendered.current.clear()
        textReady.current.clear()
        painted.current.clear()
        clearMarks()
        setAspect(`${vp.width} / ${vp.height}`)
        setPageCount(doc.numPages)
        setLoadSeq((s) => s + 1)
      } catch (err) {
        if (!cancelled) setError(String((err as Error)?.message || err))
      }
    })()
    return () => { cancelled = true; void doc?.loadingTask.destroy(); docRef.current = null }
  }, [content])

  // Jump to the start page once the placeholders exist; a reload (the PDF changed on disk)
  // stays on the page the user was reading.
  useEffect(() => {
    if (!loadSeq) return
    const target = firstLoad.current ? initialPage : currentRef.current
    firstLoad.current = false
    goTo(Math.min(Math.max(1, target), pageCount))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadSeq])

  // Comments file: load now and whenever it changes on disk.
  useEffect(() => {
    void loadComments()
    const off = window.eurus?.onContentPdfCommentsChanged(() => { void loadComments() })
    return () => { off?.() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [contentId])

  useEffect(() => {
    if (loadSeq) resolveAll().catch((err) => console.error('[pdf] comments failed', err))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [comments, loadSeq])

  useEffect(() => () => { for (const color of COLORS) CSS.highlights.delete(`pdf-c-${color}`) }, [])

  const renderPage = async (n: number) => {
    const doc = docRef.current
    const host = pageRefs.current[n - 1]
    if (!doc || !host || rendered.current.has(n) || n < 1 || n > doc.numPages) return
    rendered.current.add(n)
    textReady.current.delete(n)
    const pdfjs = await pdfjsPromise
    const page = await doc.getPage(n)
    // Page width follows the window; the canvas fills it via CSS.
    const viewport = page.getViewport({ scale: host.clientWidth / pageWidthRef.current })
    const dpr = window.devicePixelRatio || 1
    const canvas = document.createElement('canvas')
    canvas.width = Math.floor(viewport.width * dpr)
    canvas.height = Math.floor(viewport.height * dpr)
    const textDiv = document.createElement('div')
    textDiv.className = 'textLayer'
    host.replaceChildren(canvas, textDiv)
    await page.render({
      canvas,
      viewport,
      transform: dpr !== 1 ? [dpr, 0, 0, dpr, 0, 0] : undefined,
    }).promise
    await new pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container: textDiv, viewport }).render()
    if (!textDiv.isConnected) return
    textReady.current.add(n)
    applyMark(n)
    await ensureImages(n)
    paintComments(n)
    if (n === currentRef.current) emit()
  }

  // Track the visible page and render visible pages ±1.
  useEffect(() => {
    if (!loadSeq || !scrollRef.current) return
    const observer = new IntersectionObserver((entries) => {
      for (const e of entries) {
        const n = Number((e.target as HTMLElement).dataset.page)
        if (e.isIntersecting) {
          ratios.current.set(n, e.intersectionRatio)
          for (const k of [n - 1, n, n + 1]) renderPage(k).catch((err) => console.error('[pdf] render failed, page', k, err))
        } else {
          ratios.current.delete(n)
        }
      }
      let best = currentRef.current
      let bestRatio = -1
      for (const [n, r] of ratios.current) if (r > bestRatio) { best = n; bestRatio = r }
      if (best !== currentRef.current) {
        currentRef.current = best
        emit(best)
        ensureImages(best).then(() => emit()).catch(() => {})
      }
    }, { root: scrollRef.current, threshold: [0, 0.25, 0.5, 0.75, 1] })
    pageRefs.current.slice(0, pageCount).forEach((el) => el && observer.observe(el))
    return () => observer.disconnect()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadSeq])

  // Resize: the text layer follows at once through the CSS scale; canvases re-render sharp
  // once the window settles.
  useEffect(() => {
    const root = scrollRef.current
    if (!loadSeq || !root) return
    let timer: ReturnType<typeof setTimeout> | undefined
    const ro = new ResizeObserver(() => {
      const w = pageRefs.current[0]?.clientWidth || root.clientWidth
      root.style.setProperty('--total-scale-factor', String(w / pageWidthRef.current))
      clearTimeout(timer)
      timer = setTimeout(() => {
        rendered.current.clear()
        for (const n of ratios.current.keys()) {
          for (const k of [n - 1, n, n + 1]) renderPage(k).catch((err) => console.error('[pdf] render failed, page', k, err))
        }
      }, 150)
    })
    ro.observe(root)
    return () => { ro.disconnect(); clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadSeq])

  /** Remember a selection (text, region or image): editor context + the floating "Comentar" button. */
  const select = (sel: Selected | null, at: { x: number; y: number } | null) => {
    selRef.current = sel
    setFloatAt(sel ? at : null)
    emit()
  }

  const clearRegion = () => document.querySelectorAll('.pdf-c-drag').forEach((el) => el.remove())

  const pointIn = (e: { clientX: number; clientY: number }, host: Element) => {
    const h = host.getBoundingClientRect()
    return [(e.clientX - h.left) / h.width, (e.clientY - h.top) / h.height] as const
  }
  const wrapPoint = (x: number, y: number) => {
    const w = wrapRef.current!.getBoundingClientRect()
    return { x: x - w.left, y: y - w.top }
  }

  // Alt + drag draws a region; Alt + click picks an image. Plain mousedown clears marks.
  const handleMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return
    clearRegion()
    if (!e.altKey) { clearMarks(); setFloatAt(null); return }
    const host = (e.target as Element).closest<HTMLElement>('[data-page]')
    if (!host) return
    e.preventDefault()
    window.getSelection()?.removeAllRanges()
    dragging.current = true
    const page = Number(host.dataset.page)
    const [x0, y0] = pointIn(e, host)
    const box = document.createElement('div')
    box.className = 'pdf-c-drag'
    host.appendChild(box)
    let rect: Rect = [x0, y0, x0, y0]
    const move = (ev: MouseEvent) => {
      const [x, y] = pointIn(ev, host)
      rect = [Math.max(0, Math.min(x0, x)), Math.max(0, Math.min(y0, y)), Math.min(1, Math.max(x0, x)), Math.min(1, Math.max(y0, y))]
      Object.assign(box.style, {
        left: `${rect[0] * 100}%`, top: `${rect[1] * 100}%`,
        width: `${(rect[2] - rect[0]) * 100}%`, height: `${(rect[3] - rect[1]) * 100}%`,
      })
    }
    const up = async (ev: MouseEvent) => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      dragging.current = false
      const at = wrapPoint(ev.clientX, ev.clientY)
      if (rect[2] - rect[0] < 0.01 && rect[3] - rect[1] < 0.01) {
        box.remove()
        const images = await ensureImages(page)
        const index = images.findIndex((r) => x0 >= r[0] && x0 <= r[2] && y0 >= r[1] && y0 <= r[3])
        if (index < 0) return
        const anchor: PdfAnchor = { type: 'image', index: index + 1 }
        const [l, t, r, b] = images[index]
        Object.assign(box.style, { left: `${l * 100}%`, top: `${t * 100}%`, width: `${(r - l) * 100}%`, height: `${(b - t) * 100}%` })
        host.appendChild(box)
        select({ page, anchor, text: null, truncated: false }, at)
        return
      }
      // Text whose centre falls inside the rectangle helps re-anchor the region later.
      const words = [...host.querySelectorAll<HTMLElement>('.textLayer span')].filter((s) => {
        if (s.firstElementChild || !s.textContent?.trim()) return false
        const b = s.getBoundingClientRect()
        const [cx, cy] = pointIn({ clientX: b.left + b.width / 2, clientY: b.top + b.height / 2 }, host)
        return cx >= rect[0] && cx <= rect[2] && cy >= rect[1] && cy <= rect[3]
      }).map((s) => s.textContent!.trim())
      const joined = words.join(' ').replace(/\s+/g, ' ').trim()
      const text = joined.length > 200 ? joined.slice(0, 200).replace(/\s+\S*$/, '') : joined
      const anchor: PdfAnchor = { type: 'region', rect: rect.map((v) => Math.round(v * 1000) / 1000) as Rect, ...(text ? { text } : {}) }
      select({ page, anchor, text: text ?? null, truncated: false }, at)
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  }

  // Text selection → anchor + editor context; a plain click on a comment opens its thread.
  const handleMouseUp = (e: React.MouseEvent) => {
    if (e.altKey || dragging.current) return
    const sel = window.getSelection()
    const raw = sel?.toString()
    const text = normalizeSelection(raw)
    const startNode = sel?.rangeCount ? sel.getRangeAt(0).startContainer : null
    const host = (startNode instanceof Element ? startNode : startNode?.parentElement)?.closest<HTMLElement>('[data-page]')
    if (text && sel && host) {
      const page = Number(host.dataset.page)
      const r = sel.getRangeAt(0)
      const layer = layerText(host)
      const a = layer?.indexOf(r.startContainer, r.startOffset) ?? -1
      const b = layer?.indexOf(r.endContainer, r.endOffset) ?? -1
      const anchor: PdfAnchor = layer && a >= 0 && b > a ? textAnchorFrom(layer.text, a, b) : { type: 'text', quote: text }
      const box = r.getBoundingClientRect()
      select({ page, anchor, text, truncated: selectionTruncated(raw) }, wrapPoint(box.right, box.bottom))
      return
    }
    select(null, null)
    // Click: boxes first (they let pointer events through), then highlighted text.
    const pageHost = (e.target as Element).closest<HTMLElement>('[data-page]')
    if (!pageHost) return
    const n = Number(pageHost.dataset.page)
    const [x, y] = pointIn(e, pageHost)
    const items = painted.current.get(n) ?? []
    const box = items.find((p) => p.rect && x >= p.rect[0] && x <= p.rect[2] && y >= p.rect[1] && y <= p.rect[3])
    const caret = document.caretPositionFromPoint?.(e.clientX, e.clientY)
    const inText = caret && items.find((p) => p.range?.isPointInRange(caret.offsetNode, caret.offset))
    const hit = inText || box
    if (hit) openComment(hit.id)
  }

  // Commands from Eurus (updateContent with page / find / highlight).
  useEffect(() => {
    const handle = async (cmd: PdfCommand): Promise<PdfCommandResult> => {
      const doc = docRef.current
      if (!doc) return { ok: false, code: 'not_ready' }
      const total = doc.numPages
      const show = (mark: Mark) => {
        markRef.current = mark
        // Same page: only scroll to the mark, so a reading followed sentence by sentence
        // does not jump back to the top of the page each time.
        if (mark.page !== currentRef.current) goTo(mark.page)
        if (textReady.current.has(mark.page)) applyMark(mark.page)
      }
      if (cmd.text) {
        // Reading tool: the page text goes to the reader, never to the model.
        const page = Number(cmd.page) || currentRef.current
        if (!Number.isInteger(page) || page < 1 || page > total) {
          return { ok: false, code: 'page_out_of_range', pageCount: total }
        }
        const text = readingText((await (await doc.getPage(page)).getTextContent()).items)
        if (!text.trim()) return { ok: false, code: 'no_text', page, pageCount: total }
        return { ok: true, page, pageCount: total, text }
      }
      if (cmd.highlight) {
        // The passage Eurus points at: from `page` (or the current one) onwards, wrapping.
        const all = await getTexts()
        const start = Number(cmd.page) || currentRef.current
        for (let k = 0; k < total; k++) {
          const n = ((start - 1 + k) % total) + 1
          if (matchRanges(all[n - 1], cmd.highlight).length) {
            show({ page: n, query: cmd.highlight, kind: 'mark', scroll: true })
            return { ok: true, page: n, pageCount: total }
          }
        }
        return { ok: false, code: 'not_found', pageCount: total }
      }
      if (cmd.find) {
        const all = await getTexts()
        const hit = findInPages(all, cmd.find, currentRef.current)
        if (!hit) return { ok: false, code: 'not_found', pageCount: total }
        show({ page: hit.page, query: cmd.find, kind: 'find', scroll: true })
        const first = matchRanges(all[hit.page - 1], cmd.find)[0]
        return {
          ok: true, page: hit.page, matches: hit.matches, pageCount: total,
          ...(first ? { snippet: snippetAround(all[hit.page - 1], first) } : {}),
        }
      }
      clearMarks()
      const page = Number(cmd.page)
      if (!Number.isInteger(page) || page < 1 || page > total) {
        return { ok: false, code: 'page_out_of_range', pageCount: total }
      }
      goTo(page)
      return { ok: true, page, pageCount: total }
    }
    const off = window.eurus?.onContentPdfCommand((reqId, cmd) => {
      handle(cmd)
        .catch(() => ({ ok: false, code: 'not_ready' }) as PdfCommandResult)
        .then((r) => window.eurus?.contentPdfResult(reqId, r))
    })
    return () => { off?.() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (error) {
    return <div style={{ padding: 16, fontSize: 12, color: 'var(--color-fg-muted)' }}>No se pudo abrir el PDF: {error}</div>
  }
  if (!pageCount) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%' }}>
        <Loader2 size={16} style={{ animation: 'spin 1s linear infinite', color: 'var(--color-fg-muted)' }} />
      </div>
    )
  }

  const startDraft = () => {
    const sel = selRef.current
    if (!sel) return
    setDraft({ page: sel.page, anchor: sel.anchor })
    setActive(null)
    setFloatAt(null)
    onPanelOpenChange?.(true)
  }

  return (
    <div ref={wrapRef} style={{ position: 'relative', height: '100%', display: 'flex' }}>
      <div
        ref={scrollRef}
        onMouseUp={handleMouseUp}
        onMouseDown={handleMouseDown}
        style={{ height: '100%', overflow: 'auto', flex: 1, minWidth: 0 }}
      >
        {Array.from({ length: pageCount }, (_, i) => (
          <div
            key={i}
            ref={(el) => { pageRefs.current[i] = el }}
            data-page={i + 1}
            className="pdf-page"
            style={{ aspectRatio: aspect }}
          />
        ))}
      </div>

      {floatAt && !draft && (
        <button
          onMouseDown={(e) => e.stopPropagation()}
          onClick={startDraft}
          style={{
            position: 'absolute', zIndex: 4,
            left: Math.min(floatAt.x, (wrapRef.current?.clientWidth ?? 0) - 110), top: floatAt.y + 6,
            display: 'flex', alignItems: 'center', gap: 5, padding: '4px 10px', fontSize: 12, cursor: 'pointer',
            background: 'var(--color-surface)', color: 'var(--color-fg)', border: '1px solid var(--color-edge-soft)',
            borderRadius: 999, boxShadow: '0 4px 14px rgba(0,0,0,0.18)',
          }}
        >
          <MessageSquarePlus size={13} />Comentar
        </button>
      )}

      {(panelOpen || draft) && (
        <PdfCommentsPanel
          comments={comments}
          hits={hits}
          active={active}
          draft={draft}
          error={saveError}
          onPick={(id) => {
            openComment(id)
            const hit = id ? hitsRef.current.get(id) : null
            if (hit && hit.status !== 'orphan') goTo(hit.page)
          }}
          onClose={() => { setDraft(null); openComment(null); onPanelOpenChange?.(false) }}
          onCancelDraft={() => setDraft(null)}
          onCreate={async (kind, text, proposal) => {
            if (!draft) return
            const r = await act('add', { kind, anchor: draft.anchor, page: draft.page, text, proposal, author: 'user' })
            if (r?.ok) {
              setDraft(null)
              clearRegion()
              window.getSelection()?.removeAllRanges()
              select(null, null)
              openComment(r.data.comments[r.data.comments.length - 1]?.id ?? null)
            }
          }}
          onReply={(id, text) => void act('reply', { id, text, author: 'user' })}
          onStatus={(id, status) => void act('set_status', { id, status })}
          onDelete={async (id) => { const r = await act('delete', { id }); if (r?.ok) openComment(null) }}
        />
      )}
    </div>
  )
}

export type ContentWindowType = 'text' | 'diff' | 'image' | 'audio' | 'video' | 'markdown' | 'stream' | 'url' | '3d' | 'pdf' | 'gallery' | 'canvas'

export interface ContentSource {
  sourceType: 'panel' | 'livekit'
  sourceId: string
}

export type ContentWindowState = 'open' | 'paused' | 'closed'

export interface ContentWindowData {
  id: string
  type: ContentWindowType
  title: string
  source: ContentSource
  state: ContentWindowState
  content?: string
  path?: string
  /** Gallery: the image files to show, and their data: URLs once main loaded them (same order). */
  paths?: string[]
  images?: string[]
  oldText?: string
  newText?: string
  mimeType?: string
  metadata?: Record<string, unknown>
  /** PDF: page the viewer opens on, and whether it was resumed from the last session. */
  page?: number
  resumed?: boolean
  createdAt: number
}

export interface EditorContextState {
  cursorLine: number
  cursorColumn: number
  selectionStartLine: number
  selectionEndLine: number
  selectedText: string | null
  lineCount: number
  /** PDF windows: visible page (1-based) and total pages. Line fields stay 0. */
  page?: number
  pageCount?: number
  /** PDF windows: true when selectedText was cut to the maximum length. */
  truncated?: boolean
  /** PDF windows: the current selection as an anchor ready to comment on, or null. */
  selection?: { page: number; anchor: PdfAnchor } | null
  /** PDF windows: images on the visible page, in anchor order, as page fractions. */
  images?: { index: number; rect: number[] }[]
  /** PDF windows: id of the comment open in the panel, or null. */
  activeComment?: string | null
}

export interface PdfCommand {
  page?: number
  find?: string
  /** Passage to mark, searched from `page` (or the current page) onwards. */
  highlight?: string
  /** Reading tool: return the text of `page` (or the visible page) without navigating. */
  text?: boolean
}

export interface PdfCommandResult {
  ok: boolean
  code?: 'page_out_of_range' | 'not_found' | 'not_a_pdf_window' | 'timeout' | 'not_ready' | 'no_text'
  page?: number
  pageCount?: number
  matches?: number
  /** find: text around the first match on `page`. */
  snippet?: string
  /** text: the page text. */
  text?: string
}

export interface CandidateSession {
  sessionId: string
  cwd: string
  connected: boolean
}

export interface ContentEditorContext {
  contentId: string
  path: string | null
  language: string
  isPreview: boolean
  editor: EditorContextState | null
  source?: ContentSource
  candidateSessions?: CandidateSession[]
}

/** PDF comment anchors, as stored in `<name>.comments.json`. Rects are page fractions [x0, y0, x1, y1]. */
export type TextAnchor = { type: 'text'; quote: string; prefix?: string; suffix?: string }
export type ImageAnchor = { type: 'image'; index: number }
export type RegionAnchor = { type: 'region'; rect?: [number, number, number, number]; text?: string }
export type PdfAnchor = TextAnchor | ImageAnchor | RegionAnchor

export interface PdfThreadEntry { author: 'user' | 'assistant' | 'agent'; name?: string; at: string; text: string }
export interface PdfComment {
  id: string
  kind: 'comment' | 'correction'
  status: 'open' | 'applied' | 'resolved'
  /** Last known page. */
  page: number
  anchor: PdfAnchor
  proposal?: string
  thread: PdfThreadEntry[]
}
export interface PdfCommentsFile { version: number; pdf: string; comments: PdfComment[] }
export type PdfCommentsAction = 'load' | 'add' | 'reply' | 'set_status' | 'delete'
export type PdfCommentsResult = { ok: true; data: PdfCommentsFile } | { ok: false; code: string }

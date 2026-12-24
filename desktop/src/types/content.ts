export type ContentWindowType = 'text' | 'diff' | 'image' | 'audio' | 'video' | 'markdown' | 'stream' | 'url' | '3d' | 'gallery' | 'canvas'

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
  createdAt: number
  /** A task's document: it can be completed here, and its parts reviewed. */
  task?: { ref: string; title: string }
}

export interface EditorContextState {
  cursorLine: number
  cursorColumn: number
  selectionStartLine: number
  selectionEndLine: number
  selectedText: string | null
  lineCount: number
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

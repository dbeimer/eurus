export interface ImageAttachment {
  data: string       // base64
  mimeType: string
  name?: string      // the file's name, for the `@name` it is mentioned by
}

/** A file attached to a message: images carry their bytes; `path` is missing for pasted ones. */
export interface Attachment {
  name: string
  path?: string
  data?: string      // base64, images only
  mimeType?: string
}

export interface TextPart {
  type: 'text'
  text: string
}

export interface ThoughtPart {
  type: 'thought'
  text: string
}

export type ToolCallContentItem =
  | { type: 'diff'; path: string; oldText?: string; newText: string }
  | { type: 'terminal'; terminalId: string }
  | { type: 'content'; content: import('../types/api').ContentBlock }

export interface ToolCallPart {
  type: 'tool_call'
  toolCallId: string
  title: string
  status: string
  content?: ToolCallContentItem[]
  locations?: { path: string; line?: number }[]
  kind?: string
  // Arguments the LLM passed to the tool. ACP exposes this via the
  // `tool_call` and `tool_call_update` `rawInput` field; the graph
  // shows it verbatim in the debug view.
  rawInput?: unknown
  // Some agents emit a `rawOutput` companion alongside `content[]`.
  rawOutput?: unknown
  // Claude Code details carried in `_meta.claudeCode`: the real tool name (`Agent`,
  // `SubagentHandback`, ...) and, for tools run inside a subagent, its parent call id.
  meta?: { toolName?: string; parentToolUseId?: string }
  // For `Agent` calls: which subagent was delegated to, how long it has run and its report.
  subagent?: string
  elapsedSeconds?: number
  report?: string
}

export interface FsPart {
  type: 'fs_read' | 'fs_write'
  path: string
  oldText?: string
  newText?: string
}

export interface SystemPart {
  type: 'system'
  text: string
}

export type Part = (TextPart | ThoughtPart | ToolCallPart | FsPart | SystemPart) & {
  _raw?: unknown
  _chunks?: unknown[]
}

export interface Message {
  id: string
  role: 'user' | 'agent' | 'system'
  parts: Part[]
  images?: ImageAttachment[]
  files?: string[]   // names of the other attached files, shown apart from the text
  stopReason?: string
  /** When it started (Eurus transcript only): orders restored and live messages. */
  ts?: number
}

export interface PlanEntry {
  content: string
  status: 'pending' | 'in_progress' | 'completed'
  priority?: string
}

export interface AcpUsage {
  used: number
  size: number
  cost?: { amount: number; currency: string }
}

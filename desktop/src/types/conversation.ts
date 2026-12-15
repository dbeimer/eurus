// Conversation graph types — used by the conversation map visualization.
// A graph is a tree of "turns". Each turn bundles everything that happened
// between the user's input and the agent's full response (tool calls,
// permissions, content opened). The Eurus master graph can link to ACP
// subgraphs via `linkedAcpSession` on a turn.

export interface ToolCall {
  id: string
  name: string
  status: 'pending' | 'in_progress' | 'completed' | 'failed' | 'cancelled'
  kind?: string          // raw event kind: 'tool_call' | 'fs_read' | 'fs_write'
  toolKind?: string      // ACP tool kind: 'read' | 'write' | 'edit' | 'execute' | etc.
  title?: string
  paths?: string[]
  text?: string          // free-form detail (preview, description, output snippet)
  bytes?: number         // for fs_write
  rawInput?: unknown     // arguments the LLM passed to the tool
  content?: unknown      // tool result content (ACP `content[]` array, kept verbatim)
  ts: number             // timestamp of the latest update
}

export interface PermissionEvent {
  id: string
  question: string
  decision: 'allow' | 'deny' | 'pending'
  toolCallId?: string
}

export interface OpenedContent {
  id: string
  type: 'image' | 'text' | 'markdown' | 'diff' | 'panel'
  title: string
}

export interface LinkedAcpSession {
  sessionId: string  // → ConversationGraph.id of the ACP graph
  profile: string
  summary?: string
}

export interface ConversationNode {
  id: string
  graphId: string
  timestamp: number
  parentId: string | null
  userInput: { text: string; source: 'voice' | 'text' } | null
  assistantResponse: { text: string; streaming: boolean } | null
  toolCalls: ToolCall[]
  permissions: PermissionEvent[]
  openedContent: OpenedContent[]
  linkedAcpSession?: LinkedAcpSession
  status: 'in_progress' | 'completed' | 'cancelled' | 'error'
}

export interface ConversationGraph {
  id: string
  rootNodeId: string | null
  nodes: ConversationNode[]
  createdAt: number
}

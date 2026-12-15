// Config graph model. Single source of truth that the React Flow UI renders
// and that the IPC layer mutates. Designed to extend across three phases:
//
//   Phase 1 (this file's current scope) — kinds with source 'config' are
//     bidirectional: editing a node writes back to the settings store.
//   Phase 2 — kinds with source 'static' are read-only, derived from parsing
//     the source code (IPC channels, hooks, windows, MCP tools).
//   Phase 3 — kinds with source 'runtime' are read-only, derived from live
//     state (active ACP sessions, in-flight tool calls, voice agent status).
//
// Adding a new kind never requires refactoring existing kinds.

export type NodeSource = 'config' | 'static' | 'runtime'

export type NodeKind =
  | 'acp-profile'
  | 'mcp-server'
  | 'brain'
  | 'eurus-mcp'
  | 'ipc-channel'
  | 'tool'
  | 'bridge-endpoint'
  | 'window'
  | 'component'
  | 'hook'
  | 'backend-module'
  | 'storage-file'
  | 'external-service'
  | 'session'
  | 'tool-call'
  | 'voice-agent'

export type EdgeKind =
  | 'uses-acp'
  | 'uses-mcp'
  | 'exposes-tool'
  | 'sends-ipc'
  | 'listens-ipc'
  | 'uses-hook'
  | 'uses-component'
  | 'calls-endpoint'
  | 'requires-module'
  | 'handles-ipc'
  | 'emits-ipc'
  | 'reads-writes'
  | 'persists-to'
  | 'connects-to'
  | 'spawns'
  | 'has-session'
  | 'logical'

// Node data interfaces extend Record<string, unknown> so they satisfy
// React Flow's Node["data"] constraint without a cast at the call site.
export interface AcpProfileNodeData extends Record<string, unknown> {
  profileId: string
  name: string
  command: string
  args: string[]
  env: Record<string, string>
  active: boolean
}

export interface McpServerNodeData extends Record<string, unknown> {
  serverId: string
  type: 'stdio' | 'http'
  command?: string
  args?: string[]
  url?: string
  env?: Record<string, string>
  headers?: Record<string, string>
  disabled: boolean
  toolsCached?: Array<{ name: string; description?: string }>
}

export interface BrainNodeData extends Record<string, unknown> {
  acpProfileId: string | null
  modelId: string | null
  cwd: string | null
  mcpServerIds: string[]
}

export interface EurusMcpNodeData extends Record<string, unknown> {
  builtin: true
  // Populated from the MCP tool table (Phase 2).
  tools?: Array<{ name: string; description?: string }>
}

// Optional metadata derived from `@graph-*` JSDoc tags on top of the
// definition. The parser auto-detects everything else; tags only enrich.
export interface GraphAnnotations {
  group?: string
  summary?: string
  hidden?: boolean
  edges?: Array<{ to: string; kind?: string }>
}

// Phase 2 — nodes derived from static parsing of the source code.
// Read-only: all data fields come from the parser.

export interface IpcChannelNodeData extends Record<string, unknown> {
  channel: string
  exposures: Array<{ exposedAs: string; direction: 'invoke' | 'send' | 'listen' }>
  hasMainHandler: boolean
  handlerKind?: 'handle' | 'on' | 'send'
  handlerLine?: number
  annotations?: GraphAnnotations
}

export interface ToolParam {
  name: string
  type: string
  description?: string
  required: boolean
}

export interface ToolNodeData extends Record<string, unknown> {
  toolName: string
  description?: string
  serverId: string
  params: ToolParam[]
  bridgeMethod?: string
  bridgePath?: string
  annotations?: GraphAnnotations
}

export interface BridgeEndpointNodeData extends Record<string, unknown> {
  method: string
  path: string
  depsCalls: string[]
  annotations?: GraphAnnotations
}

export interface WindowNodeData extends Record<string, unknown> {
  windowName: string
  filePath: string
  hooks: string[]
  components: string[]
  annotations?: GraphAnnotations
}

export interface ComponentNodeData extends Record<string, unknown> {
  componentName: string
  filePath: string
  subPath: string
  hooks: string[]
  components: string[]
  annotations?: GraphAnnotations
}

export interface BackendModuleNodeData extends Record<string, unknown> {
  moduleName: string
  filePath: string
  requires: string[]
  exports: string[]
  handlersCount: number
  emitsCount: number
  internalEvents: string[]
  annotations?: GraphAnnotations
}

export interface StorageFileNodeData extends Record<string, unknown> {
  label: string
  description?: string
  pathHint?: string
  annotations?: GraphAnnotations
}

export interface ExternalServiceNodeData extends Record<string, unknown> {
  serviceName: string
  serviceKind: 'voice-agent' | 'livekit-cloud' | 'mcp-server-remote'
  description?: string
  pathHint?: string
  files?: string[]
  annotations?: GraphAnnotations
}

export interface HookNodeData extends Record<string, unknown> {
  hookName: string
  filePath: string
  apiMethods: string[]
  annotations?: GraphAnnotations
}

interface NodeBase {
  id: string
  position?: { x: number; y: number }
}

export type ConfigGraphNode =
  | (NodeBase & { kind: 'acp-profile'; source: 'config'; data: AcpProfileNodeData })
  | (NodeBase & { kind: 'mcp-server'; source: 'config'; data: McpServerNodeData })
  | (NodeBase & { kind: 'brain'; source: 'config'; data: BrainNodeData })
  | (NodeBase & { kind: 'eurus-mcp'; source: 'static'; data: EurusMcpNodeData })
  | (NodeBase & { kind: 'ipc-channel'; source: 'static'; data: IpcChannelNodeData })
  | (NodeBase & { kind: 'tool'; source: 'static'; data: ToolNodeData })
  | (NodeBase & { kind: 'bridge-endpoint'; source: 'static'; data: BridgeEndpointNodeData })
  | (NodeBase & { kind: 'window'; source: 'static'; data: WindowNodeData })
  | (NodeBase & { kind: 'component'; source: 'static'; data: ComponentNodeData })
  | (NodeBase & { kind: 'hook'; source: 'static'; data: HookNodeData })
  | (NodeBase & { kind: 'backend-module'; source: 'static'; data: BackendModuleNodeData })
  | (NodeBase & { kind: 'storage-file'; source: 'static'; data: StorageFileNodeData })
  | (NodeBase & { kind: 'external-service'; source: 'static'; data: ExternalServiceNodeData })

export interface ConfigGraphEdge {
  id: string
  source: string
  target: string
  kind: EdgeKind
  edgeSource: NodeSource
}

export interface ConfigGraph {
  nodes: ConfigGraphNode[]
  edges: ConfigGraphEdge[]
}

// IPC payloads. The main process validates that `kind` matches the targeted node.
export type NodePatch =
  | { kind: 'acp-profile'; patch: Partial<Omit<AcpProfileNodeData, 'profileId'>> }
  | { kind: 'mcp-server'; patch: Partial<Omit<McpServerNodeData, 'toolsCached'>> & { newServerId?: string } }
  | { kind: 'brain'; patch: Partial<BrainNodeData> }

export type CreateNodeRequest =
  | { kind: 'acp-profile'; data: { name: string; command: string; args?: string[]; env?: Record<string, string> } }
  | { kind: 'mcp-server'; data: { serverId: string; type: 'stdio' | 'http'; command?: string; args?: string[]; url?: string; env?: Record<string, string>; headers?: Record<string, string>; disabled?: boolean } }

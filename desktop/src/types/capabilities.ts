// Client capability manifest types.
//
// Shape is frozen by the OpenSpec change `client-capability-handshake`:
// the desktop client SHALL respond to the `getCapabilities` RPC with a
// payload conforming to `ClientManifest`. Each tool entry maps a
// namespaced LLM-visible tool to the LiveKit RPC method that executes it
// on the client. Do not modify this shape without updating the spec and
// the agent-side parser.

export interface ClientCapability {
  namespace: string
  name: string
  description: string
  input_schema: object // JSON Schema
  rpc_method: string
  metadata?: Record<string, unknown>
  // Client contract (eurus-agent/docs/client-contexts.md): contexts the tool belongs to,
  // and rules that activate or release contexts when it finishes.
  context?: string | string[]
  activates?: ContextRule[]
  releases?: ContextRule[]
  clients?: ClientType[]
  target?: 'window' // acts on a window of a type in `context`; `windowId` optional
  // Offered to the other clients in the room (eurus-agent/docs/client-contexts.md).
  shared?: boolean
}

// One entry of Eurus's `eurus.shared_tools` attribute (eurus-agent/docs/client-contexts.md).
export interface SharedTool {
  name: string // published name, what `eurus.shared_enabled` lists
  owner: string // client id
  ownerIdentity: string
  namespace: string
  tool: string
  description: string
}

// What the orb reports to Settings: other clients' shared tools (null = no catalog: no Eurus
// in the room or an older Eurus) and the names this client enabled.
export interface SharedToolsState {
  tools: SharedTool[] | null
  enabled: string[]
}

// A window type (eurus-agent/docs/windows.md); its `context` follows `windows.<type>`.
export interface WindowTypeDecl {
  type: string
  label: string
  context?: string
}

// Equality only, on `ok`, `code` and `args.<key>`.
export interface ContextRule {
  when?: Record<string, string | number | boolean | null>
  contexts: string[]
}

export interface ClientType {
  form: string // desktop | mobile | cli | '*'
  os: string // macos | linux | windows | ios | android | '*'
}

export interface ClientInfo {
  id: string
  form: string
  os: string
  version: string
}

export interface ClientContext {
  name: string
  description: string
  state?: string // published as the participant attribute `eurus.state.<state>`
  exclude?: string[]
  clients?: ClientType[]
}

export type ClientPlatform = 'desktop' | 'mobile' | 'web'

export interface ClientManifest {
  platform: ClientPlatform
  version: string
  client_id: string
  client?: ClientInfo
  contexts?: ClientContext[]
  window_types?: WindowTypeDecl[]
  tools: ClientCapability[]
}

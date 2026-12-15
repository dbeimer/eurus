export type AssistantState = 'idle' | 'listening' | 'working' | 'showing' | 'hearing'

export type ClipboardContentType = 'text' | 'url' | 'path' | 'code' | 'color' | 'image'

export interface ClipboardData {
  type: ClipboardContentType
  content: string
}


export interface PanelData {
  id: string
  title?: string
  content?: string
  isChat?: boolean
  /** The default assistant: never moves to the `agents` window. */
  isDefaultAssistant?: boolean
  cwd?: string
  initialMessage?: string
  turnId?: string
  editorContext?: import('./content').ContentEditorContext | null
  attachments?: import('./acp').Attachment[] | null
  x?: number
  y?: number
}

// Snapshot of the window layer, published as `eurus.state.windows` (eurus-agent/docs/windows.md).
/** One line of the Eurus transcript as saved on disk (restore-desktop-state). */
export interface SavedMessage {
  role: 'user' | 'agent'
  text: string
  at: number
}

export interface WindowSnapshot {
  v: 1
  epoch: string
  rev: number
  active: string | null
  windows: Array<{
    id: string
    type: string
    title: string
    actions: string[]
    pinned: boolean
    maximized: boolean
  }>
}

export interface Position {
  x: number
  y: number
}

export type VoiceState = 'disconnected' | 'idle' | 'listening' | 'thinking' | 'speaking'
export type Presentation = 'orb' | 'immersive'
/** How code-agent sessions are shown: boxes in one window, or one floating window each. */
export type SessionsView = 'agents' | 'floating'
/** A session shown in the multi-agent window (the shape of `listAcpSessions`). */
export interface AgentBox {
  session: string
  cwd: string | null
  repo?: string
  branch?: string
  profileName?: string | null
  state: 'idle' | 'working' | 'needs_permission' | 'error'
}
// The orb's LiveKit room as Settings sees it; `error` = why the last attempt failed.
export interface LiveKitState { status: 'disconnected' | 'connecting' | 'connected' | 'error'; error: string | null }
// launcher.rs: the last startup's steps and the health it keeps (null until its first check).
// server.up = serverUrl answers; local = the app can start it; ours = the app started it.
export interface LauncherHealth {
  server: { up: boolean; local: boolean; ours: boolean }
  agent: { name: string | null; up: boolean; ours: boolean }
}
export interface LauncherStatus { lines: string[]; running: boolean; failed: boolean; health: LauncherHealth | null }

export interface SharedState {
  assistantState: AssistantState
  voiceState?: VoiceState
  clipboardHistory: ClipboardData[]
}

export interface ModelInfo {
  modelId: string
  name: string
  description?: string | null
}

export interface ModelState {
  availableModels: ModelInfo[]
  currentModelId: string
}

export interface EffortState {
  available: { id: string; name: string }[]
  current: string | null
}

export interface AcpOptionState {
  models: ModelState | null
  effort: EffortState | null
  agent?: EffortState | null
  mode?: EffortState | null
}

export interface AcpSessionOptions {
  session?: string
  profileName?: string | null
  cwd?: string | null
  options?: AcpOptionState | null
  profiles?: string[]
  error?: string
}

export interface AcpCapabilities {
  loadSession: boolean
  listSessions: boolean
  image: boolean
  audio: boolean
  embeddedContext: boolean
}

// Content blocks for ACP prompts
export interface TextContentBlock {
  type: 'text'
  text: string
}

export interface ImageContentBlock {
  type: 'image'
  data: string       // base64 encoded
  mimeType: string
  uri?: string
}

export interface ResourceLinkBlock {
  type: 'resource_link'
  uri: string
  name: string
  mimeType?: string | null
  description?: string | null
}

export interface EmbeddedResourceBlock {
  type: 'resource'
  resource: {
    text?: string
    blob?: string      // base64
    uri: string
    mimeType?: string | null
  }
}

export type ContentBlock = TextContentBlock | ImageContentBlock | ResourceLinkBlock | EmbeddedResourceBlock

export interface AcpInitResult {
  protocolVersion: string
  sessionId: string
  cwd: string
  profileName: string
  models: ModelState | null
  effort?: EffortState | null
  agent?: EffortState | null
  mode?: EffortState | null
  capabilities: AcpCapabilities | null
  // Set when a reloaded panel comes back to its live session: show `replay`, do not send.
  reattached?: boolean
  busy?: boolean
  replay?: { sessionUpdate: string; [k: string]: unknown }[]
  replayTrimmed?: boolean
}

export interface PanelInfo {
  session: string
  title?: string | null
  cwd: string | null
  profileName: string | null
  connected: boolean
  isActive: boolean
  busy: boolean
  // Priority order: starting > needs_permission > working > error > idle.
  state: PanelState
  plan: { done: number; total: number } | null
  stopReason: string | null
}

export type PanelState = 'starting' | 'needs_permission' | 'working' | 'error' | 'idle'

export interface AgentSessionInfo {
  sessionId: string
  cwd: string
  title?: string | null
  updatedAt?: string | null
}

export interface ActivePanelInfo {
  panelId: string
  profileName: string | null
  cwd: string | null
  connected: boolean
  isDefault?: boolean
}

export interface AcpCommand {
  name: string
  description: string
  hint?: string | null
}

export interface PermissionOption {
  kind: string
  name: string
  optionId: string
}

export interface ToolCallLocation {
  path: string
  line?: number | null
}

export interface PermissionToolCall {
  toolCallId?: string
  title: string
  kind?: string | null
  rawInput?: unknown
  status?: string | null
  content?: Array<{ type: string; [key: string]: unknown }> | null
  locations?: ToolCallLocation[] | null
}

export interface PermissionRequest {
  requestId?: string
  toolCall: PermissionToolCall
  options: PermissionOption[]
}

export interface VoiceToolCallPayload {
  // Filled by the backend from the sending panel's label; the panel leaves it out.
  session?: string
  toolCallId?: string
  title?: string
  kind?: string
  status?: string
  locations?: { path: string; line?: number }[]
  // `subagent_completed`: the subagent's final report, for the voice agent to summarize.
  report?: string
}







export interface AgentProfile {
  id: string
  name: string
  command: string
  args: string[]
  env: Record<string, string>
  /** Its dot in panels and the dock (#rrggbb); unset = the agent's usual color, if known. */
  color?: string
}

export interface LiveKitConfig {
  serverUrl: string
  apiKey: string
  apiSecret: string
  /** Voice agent the room token asks for by name; the app launches it ('' = none). */
  agentName: string
  voiceAgents?: VoiceAgent[]
  /** The app starts `livekit-server --dev` (port 7880, every interface) unless it already runs. */
  localServer?: boolean
}

export interface VoiceAgent {
  name: string
  cwd: string
  command: string
}

export interface McpServerStdio {
  command: string
  args?: string[]
  env?: Record<string, string>
  disabled?: boolean
}

export interface McpServerHttp {
  type: 'http'
  url: string
  headers?: Record<string, string>
  disabled?: boolean
}

export type McpServerEntry = McpServerStdio | McpServerHttp

export interface BrainConfig {
  acpProfileId: string | null
  modelId: string | null
  cwd: string | null
  mcpServerIds: string[]
}

export type VibrancyMode =
  | 'none'
  | 'under-window'
  | 'sidebar'
  | 'hud'
  | 'fullscreen-ui'
  | 'popover'
  | 'menu'
  | 'header'
  | 'sheet'
  | 'window'
  | 'tooltip'
  | 'content'
  | 'under-page'

export interface AppearanceConfig {
  backgroundIntensity: number  // 0..1 — alpha of dark overlay over native vibrancy
  noiseIntensity?: number      // 0..1 — opacity of the grain layer over the blur
  vibrancy: VibrancyMode
}

export interface AppSettings {
  profiles: AgentProfile[]
  activeProfileId: string
  livekit?: LiveKitConfig
  mcpServers?: Record<string, McpServerEntry>
  brainConfig?: BrainConfig
  appearance?: AppearanceConfig
}

export interface EurusAPI {
  getState: () => Promise<SharedState>
  onStateUpdated: (callback: (state: SharedState) => void) => () => void
  getPanelData: (id: string) => Promise<PanelData | null>
  windowDrag: (delta: { dx: number; dy: number }) => void
  windowDragEnd: () => void
  windowClose: () => void
  /** Opens an http(s)/mailto link in the default browser / mail app. */
  openExternal: (url: string) => void
  setPinned: (pinned: boolean) => Promise<boolean>
  getPinned: () => Promise<boolean>
  platform: string
  /** keepSize: from the long voice view, already the text size; the view fits itself. */
  inputExpand: (keepSize?: boolean) => void
  inputCollapse: () => void
  inputHearing: (long?: boolean) => void
  inputResize: (width: number, height: number) => void
  onInputSendToVoice: (callback: (text: string) => void) => () => void
  // Whether Eurus can take the orb's typed text (the orb sends it nowhere else).
  routingGet: () => Promise<{ voiceAvailable: boolean }>
  onRoutingChanged: (callback: (info: { voiceAvailable: boolean }) => void) => () => void
  brainEvent?: (payload: { kind: string; path?: string; [k: string]: unknown }) => void
  onInputFocus: (callback: (focused: boolean) => void) => () => void
  onInputMic: (callback: (action: 'on' | 'toggle' | 'text' | 'mute' | 'unmute') => void) => () => void
  /** The system mic mute (AirPods follow it); macOS only. */
  setInputMuted: (muted: boolean) => void
  /** During a call the app records the mic too, so macOS sends it the AirPods press. */
  setCallCapture: (on: boolean) => void
  onActiveWindowUpdated: (callback: (bounds: { x: number; y: number; w: number; h: number } | null) => void) => () => void
  onActivePanelChanged: (callback: (info: ActivePanelInfo | null) => void) => () => void
  sendMessage: (message: string, opts?: { fromVoice?: boolean; waitForResponse?: boolean; context?: ClipboardData[] }) => void
  chatNew: () => void

  // ACP
  acpCancel: () => Promise<void>
  acpCancelSession: (sessionId: string) => Promise<{ success: boolean; error?: string }>
  acpInitialize: (cwd?: string) => Promise<AcpInitResult>
  acpSendMessage: (content: string | ContentBlock[], opts?: { turnId?: string }) => Promise<{ stopReason: string }>
  onAcpTurnEnded: (callback: (payload: { stopReason: string }) => void) => () => void
  acpSetModel: (modelId: string) => Promise<AcpOptionState | null>
  acpSetConfigOption: (configId: string, value: string) => Promise<AcpOptionState | null>
  acpGetCommands: () => Promise<AcpCommand[]>
  acpSelectDirectory: () => Promise<string | null>
  acpGetCwd: () => Promise<string>
  /** Sessions with an open panel; `all`: every session of the ACP host (the drawer). */
  listPanels: (all?: boolean) => Promise<PanelInfo[]>
  listAppWindows: () => Promise<{ id: string; title: string; focused: boolean }[]>
  closeAppWindow: (id: string) => Promise<{ ok: boolean; code: string }>
  showAppWindow: (id: string) => Promise<{ ok: boolean; code: string }>
  onPanelsChanged: (callback: () => void) => () => void
  acpReadFile: (filePath: string) => Promise<string>
  /** Dropped paths as attachments; without paths, the file picker first. */
  filesAttach: (paths?: string[]) => Promise<import('./acp').Attachment[]>
  acpListDir: (dirPath: string) => Promise<{ name: string; isDirectory: boolean }[]>
  acpListAgentSessions: (cwd?: string) => Promise<AgentSessionInfo[]>
  acpLoadAgentSession: (sessionId: string) => Promise<void>
  acpResetSession: () => Promise<{ sessionId: string; models: { availableModels: { modelId: string; name: string; description?: string }[]; currentModelId: string } | null; effort?: EffortState | null; agent?: EffortState | null }>
  acpGetSessionOptions: (session?: string) => Promise<AcpSessionOptions>
  acpSetSessionOption: (session: string, configId: string, value: string) => Promise<{ session?: string; options?: AcpOptionState | null; error?: string }>
  onAcpUpdate: (callback: (update: unknown) => void) => () => void
  onAcpPermission: (callback: (data: PermissionRequest) => void) => () => void
  onAcpError: (callback: (msg: string) => void) => () => void
  closePanel: (sessionId: string) => void
  closeContentBySource: (sourceId: string) => Promise<{ closedCount: number }>
  contentSaveFile: (filePath: string, content: string) => Promise<{ success: boolean }>
  /** Moves the window's text to `dest` (no dest: save dialog); the window follows the new file. */
  contentSaveAs: (id: string, dest?: string | null, content?: string | null) => Promise<{ success: boolean; filePath: string | null; error?: string }>
  contentReportEditorContext: (contentId: string, context: import('./content').ContentEditorContext) => void
  editorGetActiveContext: () => Promise<import('./content').ContentEditorContext | null>

  // Generic RPC to Eurus from any window (relayed through the input window; null without agent)
  agentRpc: (method: string, payload: object) => Promise<unknown>
  onAgentRpc: (callback: (id: number, method: string, payload: object) => void) => () => void
  agentRpcResult: (id: number, result: unknown) => void
  // LiveKit connection: the input window owns the room and reports its state; Settings drives it.
  // 'reconnect' = fresh room (new Eurus session, `session` settings apply), conversation resumed
  livekitStatus: (state: LiveKitState) => void
  // Startup of the local LiveKit server and the voice agent (launcher.rs): one line per step.
  launcherStatus: () => Promise<LauncherStatus>
  onLauncherLog: (callback: (status: LauncherStatus) => void) => () => void
  launcherCommand: (target: 'server' | 'agent', action: 'start' | 'restart' | 'stop') => void
  livekitGetStatus: () => Promise<LiveKitState>
  onLivekitStatus: (callback: (state: LiveKitState) => void) => () => void
  livekitCommand: (action: 'connect' | 'disconnect' | 'reconnect') => void
  onLivekitCommand: (callback: (action: 'connect' | 'disconnect' | 'reconnect') => void) => () => void
  // Shared tools (add-shared-client-tools): the orb owns the room and reports Eurus's catalog and
  // this client's enabled list; Settings shows them and sends a new list back.
  sharedState: (state: import('./capabilities').SharedToolsState) => void
  sharedGetState: () => Promise<import('./capabilities').SharedToolsState>
  onSharedState: (callback: (state: import('./capabilities').SharedToolsState) => void) => () => void
  sharedSetEnabled: (names: string[]) => void
  onSharedSetEnabled: (callback: (names: string[]) => void) => () => void

  // Voice mode bridge (InputWindow ↔ main ↔ PanelWindow)
  voiceSetActive: (active: boolean) => void
  voiceState: (state: VoiceState) => void
  presentationGet: () => Promise<Presentation>
  presentationSet: (mode: Presentation) => Promise<{ ok: boolean; code: string }>
  onPresentationChanged: (callback: (mode: Presentation) => void) => () => void
  appRelaunch: () => void
  voiceGetActive: () => Promise<boolean>
  onVoiceActiveChanged: (callback: (active: boolean) => void) => () => void

  // Brain (Eurus internal Claude) diagnostic events
  brainEvent: (payload: unknown) => void
  onBrainEvent: (callback: (payload: unknown) => void) => () => void

  // Slash command menu
  slashShow: (items: AcpCommand[], selectedIndex: number) => void
  slashHide: () => void
  slashItemClicked: (index: number) => void
  onSlashRender: (callback: (data: { items: AcpCommand[]; selectedIndex: number }) => void) => () => void
  onSlashSelected: (callback: (cmd: AcpCommand) => void) => () => void
  onSlashCommandsUpdated: (callback: (commands: AcpCommand[]) => void) => () => void

  // Settings
  getSettings: () => Promise<AppSettings>
  saveSettings: (settings: AppSettings) => Promise<void>
  openSettingsWindow: () => void
  getBrainConfig: () => Promise<BrainConfig>
  setBrainConfig: (value: BrainConfig) => Promise<{ success: boolean }>
  onSettingsChanged: (cb: (settings: AppSettings) => void) => () => void
  panelShow: (panelId: string) => void
  mcpProbe: (config: McpServerEntry) => Promise<{ tools?: { name: string; description: string }[]; error?: string }>

  // LiveKit
  // Main display as a base64 JPEG (≤1280 px wide); throws `permission_denied` | `unavailable`
  screenCapture: () => Promise<string>
  livekitGetConnectionDetails: () => Promise<{ serverUrl: string; participantToken: string }>

  // Content windows
  contentShow: (data: Omit<import('./content').ContentWindowData, 'id' | 'state' | 'createdAt'>) => Promise<string | null>
  contentUpdate: (id: string, partial: Partial<Pick<import('./content').ContentWindowData, 'content' | 'title' | 'path' | 'oldText' | 'newText' | 'mimeType' | 'metadata'>>) => void
  contentClose: (id: string) => void
  contentResize: (id: string, width: number, height: number) => void
  contentGetData: (id: string) => Promise<import('./content').ContentWindowData | null>
  contentPdfCommand: (id: string, cmd: import('./content').PdfCommand) => Promise<import('./content').PdfCommandResult>
  contentPdfResult: (reqId: number, result: import('./content').PdfCommandResult) => void
  onContentPdfCommand: (cb: (reqId: number, cmd: import('./content').PdfCommand) => void) => () => void
  /** add-architecture-canvas: open/create a diagram; the voice tools reach its window with canvasCommand (answered with contentPdfResult). */
  canvasShow: (name?: string | null, path?: string | null) => Promise<{ id: string | null; path: string }>
  canvasCommand: (id: string, cmd: { op: string; args?: Record<string, unknown> }) => Promise<{ ok: boolean; code?: string; [k: string]: unknown }>
  onCanvasCommand: (cb: (reqId: number, cmd: { op: string; args?: Record<string, unknown> }) => void) => () => void
  canvasOpenRef: (diagram: string, ref: string) => Promise<{ ok: boolean; id?: string; path: string }>
  canvasBrokenRefs: (diagram: string, refs: string[]) => Promise<string[]>
  contentPdfComments: (id: string, action: import('./content').PdfCommentsAction, args?: Record<string, unknown>) => Promise<import('./content').PdfCommentsResult>
  onContentPdfCommentsChanged: (cb: () => void) => () => void
  contentPause: (id: string) => void
  contentResume: (id: string) => void
  listContentWindows: () => Promise<{
    windows: Array<{
      id: string
      type: import('./content').ContentWindowType
      title: string
      state: import('./content').ContentWindowState
      source: import('./content').ContentSource
      path?: string
      sourceLabel?: string
      createdAt: number
    }>
    activeContentWindowId: string | null
  }>
  onContentUpdate: (callback: (partial: Partial<import('./content').ContentWindowData>) => void) => () => void
  onContentStateChange: (callback: (data: { id: string; state: import('./content').ContentWindowState }) => void) => () => void
  onContentFocused: (callback: (data: { id: string }) => void) => () => void
  onContentOpened: (callback: (data: { id: string; type: import('./content').ContentWindowType; title: string }) => void) => () => void
  onContentClosed: (callback: (data: { id: string }) => void) => () => void

  // Native confirm dialog
  showConfirm: (question: string) => Promise<boolean>

  // Agent edit card (writeTextFile defer + accept/reject)
  onAcpEditPending: (cb: (req: AgentEditRequest) => void) => () => void
  acpEditRespond: (payload: { requestId: string; accepted: boolean; editedContent?: string }) => void
  /** The core resolved that edit elsewhere (another client, Eurus, a cancel): drop its card. */
  onAcpEditResolved: (cb: (payload: { requestId: string }) => void) => () => void
  /** Tool `acp.show`: show that core session's panel or box. */
  acpShow: (session: string) => Promise<{ ok: boolean; session: string }>

  // Git / Code Review
  gitSubscribe: (cwd: string) => Promise<{ ok: true; snapshot: GitSnapshot } | { ok: false; reason: string }>
  gitUnsubscribe: () => Promise<{ ok: boolean }>
  gitGetDiff: (filePath: string) => Promise<{ ok: true; diff: string } | { ok: false; reason: string }>
  gitGetFileContents: (filePath: string) => Promise<{ ok: true; original: string; current: string } | { ok: false; reason: string }>
  gitApplyHunk: (patchText: string, mode: 'stage' | 'discard' | 'unstage') => Promise<{ ok: boolean; reason?: string }>
  gitRevertFile: (filePath: string) => Promise<{ ok: boolean; reason?: string }>
  onGitStatus: (cb: (snapshot: GitSnapshot) => void) => () => void

  // Unified ConfirmationWindow queue
  onConfirmationEnqueue: (cb: (payload: { request: ConfirmationRequest; index: number; total: number }) => void) => () => void
  onConfirmationVoiceUpdate: (cb: (payload: ConfirmationVoiceUpdate) => void) => () => void
  confirmationRespond: (payload: { requestId: string; optionId: string | null }) => void
  confirmationCancelCurrent: () => void
  confirmationRequestFromBrain: (payload: {
    requestId: string
    question?: string
    toolCall?: PermissionToolCall
    options: PermissionOption[]
  }) => Promise<{ decision: 'answered' | 'cancelled'; optionId: string | null }>

  // Config graph (bidirectional config UI)
  configGraphGet: () => Promise<import('./configGraph').ConfigGraph>
  configGraphUpdateNode: (payload: {
    id: string
    kind: import('./configGraph').NodeKind
    patch: Record<string, unknown>
  }) => Promise<{ ok: boolean }>
  configGraphCreateNode: (
    payload: import('./configGraph').CreateNodeRequest,
  ) => Promise<{ ok: boolean; id: string }>
  configGraphDeleteNode: (payload: { id: string }) => Promise<{ ok: boolean }>
  onConfigGraphChanged: (cb: () => void) => () => void
  openConfigGraphWindow: () => void

  // Specs window (OpenSpec per project; listed in main through the openspec CLI)
  openSpecsWindow: (root?: string | null) => void
  // Terminal windows (add-native-terminal). `id` = 'eurus' | 'eurus:<name>' | 'session:<panelId>'.
  // The shells live in the agent; output reaches a window on its own binary channel
  // (`terminal_attach`), fed by the orb (src/lib/terminalClient.ts).
  terminalShow: (id: string) => Promise<{ id: string }>
  terminalInput: (id: string, text: string) => Promise<null>
  terminalResize: (id: string, cols: number, rows: number) => Promise<null>
  /** Orb → Rust: output of `id` (base64) for its windows. */
  terminalFeed: (id: string, data: string) => void
  /** Orb → Rust: the shell ended. */
  terminalClosed: (id: string) => void
  /** Rust → orb: a window shows `id`; open the stream from the agent. */
  onTerminalAttach: (cb: (p: { id: string; cwd: string | null }) => void) => () => void
  /** Rust → orb: no window shows `id` any more. */
  onTerminalDetach: (cb: (p: { id: string }) => void) => () => void
  /** Rust → orb: call the agent (`terminalInput`, `terminalResize`, `terminalClose`). */
  onTerminalOp: (cb: (p: { method: string; payload: Record<string, unknown> }) => void) => () => void
  // «Flujos» window (add-agent-flows D10); its data comes from Eurus over agentRpc
  openFlowsWindow: (flow?: string | null, run?: string | null) => void
  flowsState: (value: string | null) => void
  onFlowsState: (cb: (value: string | null) => void) => () => void
  settingsState: (value: string | null) => void
  onSettingsState: (cb: (value: string | null) => void) => () => void
  // «Contexto en vivo» window (add-context-live-view): Eurus' `contextEvent` RPC, joined by the orb
  openContextWindow: () => void
  // «Conversaciones» window: Eurus's saved conversations; its data comes over agentRpc
  openConversationsWindow: () => void
  contextEvent: (value: string) => void
  onContextEvent: (cb: (value: string) => void) => () => void
  onFlowsSelect: (cb: (sel: { flow: string | null; run: string | null }) => void) => () => void
  onSpecsAddRoot: (cb: (root: string) => void) => () => void
  specsList: (root?: string | null) => Promise<import('./specs').SpecsListResult>
  specsListText: (payload?: { root?: string | null; archived?: boolean }) => Promise<string>
  specsView: (payload: { root?: string | null; change?: string; spec?: string; artifact?: string; tree?: string }) => Promise<import('./specs').SpecsViewResult>
  /** A proactive notice Eurus just finished saying; Rust shows a notification if `input` is unfocused. */
  proactiveNotice: (payload: NoticePayload) => void
  /** The user clicked a notification. */
  onNoticeOpened: (cb: (payload: NoticePayload) => void) => () => void
  specsFocus: (payload: import('./specs').SpecsFocus | null) => void
  onSpecsFocus: (cb: (payload: import('./specs').SpecsFocus | null) => void) => () => void
  /** viewer-focus: the active design window's state, published by the orb as `eurus.state.viewer`. */
  viewerFocus: (payload: Record<string, unknown> | null) => void
  onViewerFocus: (cb: (payload: Record<string, unknown> | null) => void) => () => void
  windowsGet: () => Promise<WindowSnapshot>
  transcriptGet: () => Promise<SavedMessage[]>
  transcriptSet: (messages: SavedMessage[]) => void
  onWindowsSnapshot: (cb: (snapshot: WindowSnapshot) => void) => () => void
  windowAction: (id: string, action: string, args?: Record<string, unknown>) => Promise<{ ok: boolean; code: string }>
  onWindowPinned: (cb: (pinned: boolean) => void) => () => void
  specsWatch: (paths: string[]) => void
  onSpecsChanged: (cb: (event: { path: string }) => void) => () => void
  specsTalk: () => void
  specsGetTabs: () => Promise<import('./specs').SpecsTabs>
  specsSetTabs: (tabs: import('./specs').SpecsTabs) => Promise<void>
  specsRealpath: (p: string) => Promise<string | null>
  // Multi-agent window
  agentsList: () => Promise<{ panels: AgentBox[]; bridge: string | null }>
  onAgentsChanged: (cb: () => void) => () => void
  onAgentsBridge: (cb: (session: string | null) => void) => () => void
  /** Eurus focused a box (`client_window_focus`): show its tab. */
  onAgentsFocus: (cb: (session: string) => void) => () => void
  /** Eurus told the app which session it is bridged to (null = none). */
  acpBridge: (session: string | null) => void
  /** This session box was focused: it is the one in use. */
  panelFocused: () => void
  sessionsViewGet: () => Promise<SessionsView>
  sessionsViewSet: (mode: SessionsView) => Promise<{ ok: boolean }>
}

export interface AgentEditRequest {
  requestId: string
  path: string
  oldText: string
  newText: string
  isNew: boolean
}

export interface GitFileStatus {
  path: string
  origPath?: string
  // Two-letter porcelain v2 status: x = index, y = worktree.
  // Common values: ' ' M A D R C T U ? !
  x: string
  y: string
  kind: 'changed' | 'renamed' | 'unmerged' | 'untracked' | 'ignored'
}

export interface GitSnapshot {
  cwd: string
  branch: string | null
  head: string | null
  files: GitFileStatus[]
}

export interface ConfirmationOption {
  id: string
  label: string
  intent?: 'allow' | 'deny' | 'neutral'
}

export interface ConfirmationRequestDetails {
  title?: string
  kind?: string
  locations?: { path: string; line?: number }[]
  rawInput?: unknown
}

export interface ConfirmationRequest {
  id: string
  source: 'acp-tool' | 'voice-agent'
  question: string
  details?: ConfirmationRequestDetails
  options: ConfirmationOption[]
  voice?: {
    timeoutMs: number
    questionReady: boolean
  }
}

// Partial update payload sent from main as the voice round progresses.
// Any subset of fields may be present.
export interface ConfirmationVoiceUpdate {
  requestId: string
  // round bump (new countdown round on timeout)
  round?: number
  // resetCounter bump signal (user spoke mid-round; remount countdown)
  resetBump?: boolean
  // questionReady flipped to true (TTS finished or 5s fallback)
  questionReady?: boolean
  // explicit `voice: null` means: drop voice mode, fall back to buttons
  voice?: null
  resetCounter?: number
}

declare global {
  interface Window {
    eurus?: EurusAPI
  }
}

export interface NoticePayload {
  source: string
  kind: string
  key: string | string[]
  text?: string
  ref: string | null
}

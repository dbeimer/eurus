export type AssistantState = 'idle' | 'listening' | 'working' | 'showing'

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
  fromAgents?: boolean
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
  role: 'user' | 'agent' | 'tool'
  text: string
  at: number
  /** role `tool`: one tool call, as Eurus saves it (`context_files.tool`). */
  tool?: SavedTool
}

/** A tool call kept in a transcript or a saved conversation (eurus-agent/docs/tool-events.md). */
export interface SavedTool {
  id: string
  name: string
  args?: unknown
  status: string
  output?: string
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

export type VoiceState = 'disconnected' | 'idle' | 'asleep' | 'listening' | 'thinking' | 'working' | 'speaking' | 'failed'
export type Presentation = 'orb' | 'immersive'
/** A session shown in the multi-agent window (the shape of `listAcpSessions`). */
export interface AgentBox {
  session: string
  cwd: string | null
  repo?: string
  branch?: string
  profileName?: string | null
  state: 'idle' | 'working' | 'needs_permission' | 'error'
  /** A turn is running, whoever started it (this app, Eurus, the iPhone, a terminal outside). */
  busy?: boolean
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
  repo?: string | null
  branch?: string | null
  /** `task` (analysis, confined), `code` or `routine` (until somebody writes in it, once it ran); `task` is the
   *  `<project>/<id>` it belongs to. */
  kind?: string | null
  task?: string | null
  mosaic?: boolean
}

export type PanelState = 'starting' | 'needs_permission' | 'working' | 'waiting_answer' | 'error' | 'idle'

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

/** Eurus' voice in the agents outside Eurus (src-tauri/src/voice_agents.rs). */
export interface VoiceAgents {
  /** What to paste in an agent that is not in the list. */
  command: string
  agents: { id: string; name: string; available: boolean; state: 'absent' | 'installed' | 'outdated' }[]
}

export interface McpServerStdio {
  command: string
  args?: string[]
  env?: Record<string, string>
  disabled?: boolean
  /** Also given to the code agents; an active server is always Eurus's. */
  codeAgents?: boolean
}

export interface McpServerHttp {
  type: 'http'
  url: string
  headers?: Record<string, string>
  disabled?: boolean
  /** Also given to the code agents; an active server is always Eurus's. */
  codeAgents?: boolean
  /** Sign in with OAuth in the app (`oauth.rs`); tokens live in the Keychain, never here. */
  auth?: 'oauth'
  /** Only for servers without dynamic registration: a client registered by hand. */
  oauth?: { clientId?: string; scopes?: string[] }
}

/** One OAuth connection (an MCP server with `auth: 'oauth'`). */
export interface OAuthStatus {
  id: string
  status: 'connected' | 'pending' | 'needs_auth' | 'disconnected'
  /** While pending: the authorization page, to copy if the browser did not open. */
  url?: string | null
  /** The last sign-in failure. */
  error?: string | null
  hasSecret?: boolean
}

export type McpServerEntry = McpServerStdio | McpServerHttp

export interface BrainConfig {
  acpProfileId: string | null
  modelId: string | null
  cwd: string | null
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
  eurusTools?: boolean
  brainConfig?: BrainConfig
  appearance?: AppearanceConfig
  barShortcut?: string
  voiceShortcut?: string
}

export interface SetupCheck {
  agentDir: string | null
  brew: boolean
  items: { id: 'livekit' | 'uv' | 'agent' | 'deps'; ok: boolean; detail: string; fix: string | null }[]
}

export interface AgentAuth {
  supported: boolean
  kind?: 'claude' | 'chatgpt'
  installed?: boolean
  signedIn?: boolean
  pending?: boolean
  models?: BrainModel[]
}
export interface BrainModel { id: string; name: string; efforts?: string[] }
export interface SetupConfig {
  values: Record<string, string | boolean | null>
  keys: Record<string, boolean>
  /** Where each speech engine keeps its voice (`pipeline.phonon.voice`, …). */
  voicePaths: Record<string, string>
  choices: Record<string, string[]>
}

export interface InstalledApp { name: string; file: string; path: string }

export interface EurusAPI {
  getState: () => Promise<SharedState>
  onStateUpdated: (callback: (state: SharedState) => void) => () => void
  getPanelData: (id: string) => Promise<PanelData | null>
  windowDrag: (delta: { dx: number; dy: number }) => void
  /** The window follows the mouse until the button goes up. */
  windowDragStart: () => void
  windowDragEnd: () => void
  windowClose: () => void
  /** Opens an http(s)/mailto link in the default browser / mail app. */
  openExternal: (url: string) => void
  setPinned: (pinned: boolean) => Promise<boolean>
  getPinned: () => Promise<boolean>
  platform: string
  /** keepSize: from the long voice view, already the text size; the view fits itself. */
  // The main window: its normal size (taking the keyboard unless `focus` is false) / the compact view
  inputExpand: (focus?: boolean) => void
  /** The keyboard for the main window without leaving the compact view (typing in it). */
  inputFocus: () => void
  inputCollapse: () => void
  captureDone: () => void
  /** The height the compact view's content needs; ignored in the normal window. */
  inputFit: (height: number) => void
  barTalk: () => void
  barDone: (how: 'back' | 'answer' | 'hungup') => void
  onBarCalled: (callback: (called: boolean) => void) => () => void
  /** `free`: also take it from Spotlight, which the user accepted. */
  setShortcut: (key: 'barShortcut' | 'voiceShortcut', accel: string, free: boolean) => Promise<{ error?: 'spotlight' | 'taken' | 'denied' | 'invalid' }>
  appsList: () => Promise<InstalledApp[]>
  /** A data URL; null when it has none. */
  appIcon: (path: string) => Promise<string | null>
  openPath: (path: string) => void
  onInputSendToVoice: (callback: (text: string) => void) => () => void
  // Whether Eurus can take the orb's typed text (the orb sends it nowhere else).
  routingGet: () => Promise<{ voiceAvailable: boolean }>
  onRoutingChanged: (callback: (info: { voiceAvailable: boolean }) => void) => () => void
  brainEvent?: (payload: { kind: string; path?: string; [k: string]: unknown }) => void
  onInputFocus: (callback: (focused: boolean) => void) => () => void
  onInputMic: (callback: (action: 'on' | 'talk' | 'toggle' | 'text' | 'mute' | 'unmute') => void) => () => void
  /** The system mic mute (AirPods follow it); macOS only. */
  setInputMuted: (muted: boolean) => void
  /** During a call the app records the mic too, so macOS sends it the AirPods press. */
  setCallCapture: (on: boolean) => void
  /** Pauses what the Mac plays; false brings back only what this paused. macOS only. */
  setMediaHold: (on: boolean) => void
  onActiveWindowUpdated: (callback: (bounds: { x: number; y: number; w: number; h: number } | null) => void) => () => void
  onActivePanelChanged: (callback: (info: ActivePanelInfo | null) => void) => () => void
  sendMessage: (message: string, opts?: { fromVoice?: boolean; waitForResponse?: boolean }) => void
  /** A new code-agent session; `cwd`: its project (the default one otherwise). */
  chatNew: (cwd?: string) => void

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
  /** Looks for a newer release (src-tauri/src/app/update.rs); null if this is the latest. */
  checkUpdate: () => Promise<UpdateInfo | null>
  /** The newer release found by the last check, or null. */
  getUpdate: () => Promise<UpdateInfo | null>
  /** Downloads, checks and installs the pending update; the app restarts. */
  installUpdate: () => Promise<void>
  onUpdateState: (cb: (info: UpdateInfo | null) => void) => () => void
  onPanelsChanged: (callback: () => void) => () => void
  acpReadFile: (filePath: string) => Promise<string>
  /** Dropped paths as attachments; without paths, the file picker first. */
  filesAttach: (paths?: string[]) => Promise<import('./acp').Attachment[]>
  /** A local audio file as a data URL; null if it cannot be read. */
  filesAudio: (path: string) => Promise<string | null>
  acpListDir: (dirPath: string) => Promise<{ name: string; isDirectory: boolean }[]>
  /** The user's home folder (`~` in `@` paths, written out as attachments have it). */
  homeDir: () => Promise<string>
  /** A session as a file to attach (`@`): what it is and its last replies. Returns its path. */
  sessionReference: (id: string) => Promise<string>
  /** Fuzzy search over the files and folders below `root` (`~` allowed): the best 30, with the matched letters. */
  filesSearch: (root: string, query: string) => Promise<{ path: string; dir: boolean; marks: number[] }[]>
  acpListAgentSessions: (cwd?: string) => Promise<AgentSessionInfo[]>
  acpLoadAgentSession: (sessionId: string) => Promise<void>
  acpResetSession: () => Promise<{ sessionId: string; models: { availableModels: { modelId: string; name: string; description?: string }[]; currentModelId: string } | null; effort?: EffortState | null; agent?: EffortState | null }>
  acpGetSessionOptions: (session?: string) => Promise<AcpSessionOptions>
  acpSetSessionOption: (session: string, configId: string, value: string) => Promise<{ session?: string; options?: AcpOptionState | null; error?: string }>
  acpAuth: (profile: string, login: boolean) => Promise<AgentAuth>
  /** The MCP servers a session gets; switching one loads the same agent session again without it. */
  acpGetSessionMcp: (session: string) => Promise<{ servers: { name: string; on: boolean }[] }>
  acpSetSessionMcp: (session: string, name: string, on: boolean) => Promise<{ servers: { name: string; on: boolean }[] }>
  onAcpUpdate: (callback: (update: unknown) => void) => () => void
  onAcpPermission: (callback: (data: PermissionRequest) => void) => () => void
  onAcpError: (callback: (msg: string) => void) => () => void
  closePanel: (sessionId: string) => void
  /** Ends a code-agent session in the ACP host (deleted from the sidebar's list). */
  endSession: (sessionId: string) => void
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
  // Starts the server and the chosen agent if needed; whether the agent is connected to LiveKit.
  launcherEnsure: () => Promise<boolean>
  onLauncherLog: (callback: (status: LauncherStatus) => void) => () => void
  launcherCommand: (target: 'server' | 'agent', action: 'start' | 'restart' | 'stop') => void
  setupCheck: (dir?: string | null) => Promise<SetupCheck>
  setupInstall: (id: string, dir?: string | null) => Promise<{ ok: boolean; error?: string | null }>
  onSetupLine: (callback: (id: string, line: string) => void) => () => void
  setupPickFolder: () => Promise<string | null>
  /** Without `input`: what the agent has now. With it: validate and save (`ok` false + `error`). */
  setupConfig: (dir: string, input?: { values: Record<string, unknown>; keys: Record<string, string> }) => Promise<SetupConfig & { ok?: boolean; error?: string }>
  setupFinish: (dir: string, livekit: { local: boolean; url?: string; apiKey?: string; apiSecret?: string }) => Promise<void>
  /** The voices a speech engine offers here (ElevenLabs: the account's, with its key). */
  setupVoices: (dir: string, provider: string, keys: Record<string, string>) => Promise<{ ok: boolean; voices?: { id: string; name: string; note: string }[]; error?: string }>
  /** Starts saying `text` in that voice; its audio comes on `onSetupAudio` with the returned id. A newer line cuts it. */
  setupSay: (dir: string, req: { provider: string; voice: string | null; text: string; keys: Record<string, string> }) => Promise<number>
  setupHush: (dir: string) => Promise<void>
  /** Chunks of a line as they are synthesized (16-bit PCM in base64), then `done` or `error`. */
  onSetupAudio: (callback: (msg: { id: number; pcm?: string; rate?: number; channels?: number; done?: boolean; error?: string }) => void) => () => void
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
  /** Merges these keys over the stored ones. */
  saveSettings: (settings: Partial<AppSettings>) => Promise<void>
  openSettingsWindow: () => void
  getBrainConfig: () => Promise<BrainConfig>
  setBrainConfig: (value: BrainConfig) => Promise<{ success: boolean }>
  onSettingsChanged: (cb: (settings: AppSettings) => void) => () => void
  /** The main window stops showing a code agent's session. */
  agentViewEnd: () => void
  panelShow: (panelId: string, mosaic?: boolean) => void
  /** A routine's session in the main window. */
  routineShow: (session: string) => void
  onAgentViewOpen: (cb: (payload: { session: string | null; error?: string }) => void) => () => void
  mcpProbe: (config: McpServerEntry & { id?: string; timeoutSecs?: number }) => Promise<{ tools?: { name: string; description: string }[]; error?: string; needsAuth?: boolean }>
  voiceAgents: () => Promise<VoiceAgents>
  /** Install, update or reinstall (`on`), or remove. */
  voiceAgentSet: (id: string, on: boolean) => Promise<VoiceAgents>
  oauthStatus: (id: string) => Promise<OAuthStatus>
  /** Every OAuth server of the settings. */
  oauthStatusAll: () => Promise<OAuthStatus[]>
  oauthConnect: (id: string, clientSecret?: string) => Promise<OAuthStatus>
  oauthPaste: (id: string, url: string) => Promise<{ ok: boolean }>
  oauthDisconnect: (id: string) => Promise<OAuthStatus>
  /** A current access token; never the refresh token. */
  oauthToken: (id: string, refresh?: boolean) => Promise<{ ok: true; access_token: string; expires_at: number | null } | { ok: false; code: 'needs_auth' | 'error'; error?: string }>
  onOAuthStatus: (callback: (status: OAuthStatus) => void) => () => void

  // LiveKit
  livekitGetConnectionDetails: (how?: 'rejoin' | 'resume') => Promise<{ serverUrl: string; participantToken: string; rejoined: boolean }>

  // Content windows
  contentShow: (data: Omit<import('./content').ContentWindowData, 'id' | 'state' | 'createdAt'>) => Promise<string | null>
  contentUpdate: (id: string, partial: Partial<Pick<import('./content').ContentWindowData, 'content' | 'title' | 'path' | 'oldText' | 'newText' | 'mimeType' | 'metadata'>>) => void
  contentClose: (id: string) => void
  contentResize: (id: string, width: number, height: number) => void
  contentGetData: (id: string) => Promise<import('./content').ContentWindowData | null>
  /** Answer to a `content:<kind>-command` sent to this window (canvasCommand), routed by request id. */
  contentCommandResult: (reqId: number, result: { ok: boolean; code?: string; [k: string]: unknown }) => void
  /** add-architecture-canvas: open/create a diagram; the voice tools reach its window with canvasCommand (answered with contentCommandResult). */
  canvasShow: (name?: string | null, path?: string | null) => Promise<{ id: string | null; path: string }>
  canvasCommand: (id: string, cmd: { op: string; args?: Record<string, unknown> }) => Promise<{ ok: boolean; code?: string; [k: string]: unknown }>
  onCanvasCommand: (cb: (reqId: number, cmd: { op: string; args?: Record<string, unknown> }) => void) => () => void
  canvasOpenRef: (diagram: string, ref: string) => Promise<{ ok: boolean; id?: string; path: string }>
  canvasBrokenRefs: (diagram: string, refs: string[]) => Promise<string[]>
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
  confirmationRespond: (payload: { requestId: string; optionId: string | null; text?: string; model?: string; ops?: import('../lib/eurusCard').CardOp[]; rev?: number }) => void
  /** Changes to an open card with fields, all or none; it stays open. */
  confirmationCard: (payload: { requestId: string; rev: number; ops: import('../lib/eurusCard').CardOp[] }) => Promise<{ ok: boolean; rev?: number; error?: string }>
  confirmationQuestions: () => Promise<ConfirmationRequest[]>
  onQuestionsState: (cb: (open: ConfirmationRequest[]) => void) => () => void
  confirmationSurface: (chat: boolean) => void
  /** Whether a session's panel is in view: its questions are answered there. */
  confirmationPanel: (session: string, inView: boolean) => void
  /** Show a task in the main window (`<project>/<id>`). */
  tasksOpen: (ref: string, focus?: string) => void
  onTasksOpen: (cb: (payload: { ref: string; focus?: string }) => void) => () => void
  confirmationCancelCurrent: () => void
  confirmationRequestFromBrain: (payload: {
    requestId: string
    question?: string
    toolCall?: PermissionToolCall
    card?: { title: string; detail?: string }
    options: PermissionOption[]
  }) => Promise<{ decision: 'answered' | 'cancelled'; optionId: string | null }>

  /** The settings file changed (an external edit included). */
  onConfigChanged: (cb: () => void) => () => void
  // «Flujos» window (add-agent-flows D10); its data comes from Eurus over agentRpc
  openFlowsWindow: (flow?: string | null, run?: string | null) => void
  flowsState: (value: string | null) => void
  onFlowsState: (cb: (value: string | null) => void) => () => void
  settingsState: (value: string | null) => void
  onSettingsState: (cb: (value: string | null) => void) => () => void
  // «Contexto en vivo» window: Eurus' `contextEvent` RPC, joined by the orb
  openContextWindow: () => void
  contextEvent: (value: string) => void
  onContextEvent: (cb: (value: string) => void) => () => void
  // «Conversaciones» window: Eurus's saved conversations; its data comes over agentRpc
  /** Eurus asked to show the history (`client_window` show conversations): the sidebar opens. */
  onSidebarOpen: (cb: () => void) => () => void
  /** An item of the app's menu bar that acts on this window (src-tauri/src/app/menu.rs). */
  onMenuCommand: (cb: (id: string) => void) => () => void
  /** Finder's «Enviar a Eurus»: file paths to attach to the conversation (app/finder.rs). */
  /** «Enviar a Eurus» / «Compartir › Eurus»: files to attach and, from the share sheet, text or a link for the box. */
  onFilesSend: (cb: (paths: string[], text?: string | null) => void) => () => void
  onFlowsSelect: (cb: (sel: { flow: string | null; run: string | null }) => void) => () => void
  /** A proactive notice Eurus just finished saying; Rust shows a notification if `input` is unfocused. */
  proactiveNotice: (payload: NoticePayload) => void
  /** The user clicked a notification. */
  onNoticeOpened: (cb: (payload: NoticePayload) => void) => () => void
  /** viewer-focus: the active design window's state, published by the orb as `eurus.state.viewer`. */
  viewerFocus: (payload: Record<string, unknown> | null) => void
  onViewerFocus: (cb: (payload: Record<string, unknown> | null) => void) => () => void
  windowsGet: () => Promise<WindowSnapshot>
  transcriptGet: () => Promise<SavedMessage[]>
  transcriptSet: (messages: SavedMessage[]) => void
  onWindowsSnapshot: (cb: (snapshot: WindowSnapshot) => void) => () => void
  /** Where the user is: the app they have in front, published as `eurus.state.place`. */
  placeGet: () => Promise<{ app: string; window?: string | null } | null>
  onPlace: (cb: (place: { app: string; window?: string | null } | null) => void) => () => void
  windowAction: (id: string, action: string, args?: Record<string, unknown>) => Promise<{ ok: boolean; code: string }>
  onWindowPinned: (cb: (pinned: boolean) => void) => () => void
  // Multi-agent window
  agentsList: () => Promise<{ panels: AgentBox[]; bridge: string | null }>
  onAgentsChanged: (cb: () => void) => () => void
  onAgentsBridge: (cb: (session: string | null) => void) => () => void
  /** Eurus focused a box (`client_window` focus): show its tab. */
  onAgentsFocus: (cb: (session: string) => void) => () => void
  /** Eurus told the app which session it is bridged to (null = none). */
  acpBridge: (session: string | null) => void
  /** This session box was focused: it is the one in use. */
  panelFocused: () => void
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
  effect?: string
  recommended?: boolean
}

export interface ConfirmationRequestDetails {
  title?: string
  kind?: string
  locations?: { path: string; line?: number }[]
  rawInput?: unknown
}

export interface UpdateInfo {
  version: string
  current: string
  /** A few lines of the release notes (its merged PRs). */
  notes: string[]
}

export interface ConfirmationRequest {
  id: string
  source: 'acp-tool' | 'voice-agent' | 'question'
  question: string
  /** A question of a code agent: its session and card. */
  panelId?: string
  card?: import('../lib/eurusCard').EurusCard
  /** Of a card with fields: what the ACP host holds. */
  form?: import('../lib/eurusCard').CardForm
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
  routine?: import('../lib/routines').RoutineRun
}

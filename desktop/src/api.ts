// window.eurus: the API every window talks to the Rust backend through.
// send = fire-and-forget (app/ipc.rs on_send), invoke = request/reply (on_invoke),
// on = messages from Rust (host::emit) over one ordered channel per window.
import { invoke as tauriInvoke, Channel } from '@tauri-apps/api/core'
import type { EurusAPI } from './types/api'

// Renderer errors go to the terminal running the app.
const reportError = (text: string) =>
  tauriInvoke('ipc_send', { channel: '__renderer-error', args: [text], u: [] }).catch(() => {})
window.addEventListener('error', (e) => reportError(`${e.message}\n${e.error?.stack ?? ''}`))
window.addEventListener('unhandledrejection', (e) => reportError(`${e.reason}\n${e.reason?.stack ?? ''}`))

type Callback = (...args: any[]) => void
type Incoming = { channel: string; args?: unknown[]; u?: number[] }
type Reply = { ok: boolean; value?: unknown; error?: string }

// JSON turns undefined into null; positional args keep their undefined slots.
function pack(args: unknown[]) {
  const u: number[] = []
  args.forEach((a, i) => { if (a === undefined) u.push(i) })
  return { args: args.map((a) => (a === undefined ? null : a)), u }
}

const ua = navigator.userAgent
const platform = ua.includes('Mac') ? 'darwin' : ua.includes('Windows') ? 'win32' : 'linux'

// A window gets one API (`window.eurus`). The multi-agent window builds one more per session box:
// `asLabel` ("panel-<id>") makes the backend treat its calls, and route its events, as that panel's.
export function createApi(asLabel?: string) {
  const extra = asLabel ? { asLabel } : {}
  function send(channel: string, ...args: unknown[]) {
    tauriInvoke('ipc_send', { channel, ...pack(args), ...extra }).catch((err) => console.error('[ipc]', channel, err))
  }

  // The reply's shape is whatever EurusAPI declares for the method.
  async function invoke(channel: string, ...args: unknown[]): Promise<any> {
    const reply = await tauriInvoke<Reply>('ipc_invoke', { channel, ...pack(args), ...extra })
    if (!reply.ok) throw new Error(reply.error)
    return reply.value
  }

  const listeners = new Map<string, Set<Callback>>()

  // Subscribes to a channel; returns the unsubscribe function.
  function on(channel: string, callback: Callback) {
    if (!listeners.has(channel)) listeners.set(channel, new Set())
    listeners.get(channel)!.add(callback)
    return () => { listeners.get(channel)?.delete(callback) }
  }

  const api: EurusAPI = {
    // State
    getState: () => invoke('state:get'),
    onStateUpdated: (cb) => on('state:updated', cb),

    // Panel data
    getPanelData: (id) => invoke('panel:get-data', id),

    // Window manipulation
    windowDrag: (delta) => send('window:drag', delta),
    windowDragStart: () => send('window:drag-start'),
    windowDragEnd: () => send('window:drag-end'),
    windowClose: () => send('window:close'),
    openExternal: (url) => send('link:open', url),
    // Spaces pinning (macOS); resolves the sender window in the backend
    setPinned: (pinned) => invoke('window:set-pinned', pinned),
    getPinned: () => invoke('window:get-pinned'),
    platform,

    // Input window expand/collapse/resize
    inputExpand: (focus = true) => send('input:expand', { focus }),
    inputFocus: () => send('input:focus'),
    inputCollapse: () => send('input:collapse'),
    captureDone: () => send('capture:done'),
    inputFit: (height) => send('input:fit', height),
    barTalk: () => send('bar:talk'),
    barDone: (how) => send('bar:done', how),
    onBarCalled: (cb) => on('bar:called', cb),
    setShortcut: (key, accel, free) => invoke('shortcut:set', key, accel, free),
    appsList: () => invoke('apps:list'),
    appIcon: (path) => invoke('apps:icon', path),
    openPath: (path) => send('path:open', path),
    onInputSendToVoice: (cb) => on('input:send-to-voice', cb),

    // Routing override (input chip → which target receives the typed message)
    routingGet: () => invoke('routing:get'),
    onRoutingChanged: (cb) => on('routing:changed', cb),

    onInputFocus: (cb) => on('input:focus', cb),
    onInputMic: (cb) => on('input:mic', cb),
    setInputMuted: (muted) => send('input:muted', muted),
    setCallCapture: (on) => send('input:capture', on),
    setMediaHold: (on) => send('media:hold', on),

    // Messages
    sendMessage: (message, opts) => send('message:send', message, opts),
    chatNew: (cwd) => send('chat:new', cwd),

    // ACP
    acpCancel: () => invoke('acp:cancel'),
    acpCancelSession: (sessionId) => invoke('acp:cancel-session', sessionId),
    acpInitialize: (cwd) => invoke('acp:initialize', cwd),
    acpSendMessage: (text, opts) => invoke('acp:sendMessage', text, opts),
    onAcpTurnEnded: (cb) => on('acp:turn-ended', cb),
    acpSetModel: (modelId) => invoke('acp:setModel', modelId),
    acpSetConfigOption: (configId, value) => invoke('acp:setConfigOption', configId, value),
    acpSelectDirectory: () => invoke('acp:selectDirectory'),
    acpGetCwd: () => invoke('acp:getCwd'),
    acpGetCommands: () => invoke('acp:getCommands'),
    listPanels: (all) => invoke('panels:list', all === true),
    // App windows (agents, flows, settings) for the agent's window tools.
    listAppWindows: () => invoke('app-windows:list'),
    closeAppWindow: (id) => invoke('app-windows:close', id),
    showAppWindow: (id) => invoke('app-windows:show', id),
    checkUpdate: () => invoke('update:check'),
    getUpdate: () => invoke('update:get'),
    installUpdate: () => invoke('update:install'),
    onUpdateState: (cb) => on('update:state', cb),
    onPanelsChanged: (cb) => on('panels:changed', cb),
    acpListAgentSessions: (cwd) => invoke('acp:listAgentSessions', cwd),
    acpLoadAgentSession: (sessionId) => invoke('acp:loadAgentSession', sessionId),
    acpResetSession: () => invoke('acp:resetSession'),
    acpGetSessionOptions: (session) => invoke('acp:getSessionOptions', session),
    acpSetSessionOption: (session, configId, value) => invoke('acp:setSessionOption', session, configId, value),
    acpAuth: (profile, login) => invoke('acp:auth', profile, login),
    acpGetSessionMcp: (session) => invoke('acp:getSessionMcp', session),
    acpSetSessionMcp: (session, name, on) => invoke('acp:setSessionMcp', session, name, on),
    acpReadFile: (filePath) => invoke('acp:readFile', filePath),
    filesAttach: (paths) => invoke('files:attach', paths ?? null),
    filesAudio: (path) => invoke('files:audio', path),
    acpListDir: (dirPath) => invoke('acp:listDir', dirPath),
    filesSearch: (root, query) => invoke('files:search', root, query),
    homeDir: () => invoke('app:home'),
    sessionReference: (id) => invoke('sessions:reference', id),

    onAcpUpdate: (cb) => on('acp:update', cb),
    onAcpPermission: (cb) => on('acp:permission', cb),
    onAcpError: (cb) => on('acp:error', cb),

    // Agent inline-diff card (Warp-style: tool-call awaits this response)
    onAcpEditPending: (cb) => on('acp:edit-pending', cb),
    acpEditRespond: (payload) => send('acp:edit-respond', payload),
    onAcpEditResolved: (cb) => on('acp:edit-resolved', cb),
    acpShow: (session) => invoke('acp:show', session),


    // Images forwarded to panel from InputWindow
    closePanel: (sessionId) => send('panel:close', sessionId),
    endSession: (sessionId) => send('panel:end', sessionId),
    closeContentBySource: (sourceId) => invoke('content:close-by-source', sourceId),
    contentSaveFile: (filePath, content) => invoke('content:save-file', filePath, content),
    contentSaveAs: (id, dest, content) => invoke('content:save-as', id, dest ?? null, content ?? null),
    contentReportEditorContext: (contentId, context) => send('content:editor-context', contentId, context),
    editorGetActiveContext: () => invoke('editor:get-active-context'),

    // Generic RPC to Eurus from any window; the input window answers it (null without agent)
    agentRpc: (method, payload) => invoke('agent:rpc', method, payload),
    onAgentRpc: (cb) => on('agent:rpc', cb),
    agentRpcResult: (id, result) => send('agent:rpc-result', id, result),
    // LiveKit connection: the input window owns the room and reports its state; Settings drives it.
    // 'reconnect' = fresh room (new Eurus session, `session` settings apply), conversation resumed
    livekitStatus: (state) => send('livekit:status', state),
    launcherStatus: () => invoke('launcher:status'),
    launcherEnsure: () => invoke('launcher:ensure'),
    onLauncherLog: (cb) => on('launcher:log', cb),
    launcherCommand: (target, action) => send('launcher:command', target, action),
    // First-run setup (setup.rs): requirements, installs, the agent's pipeline, the end.
    setupCheck: (dir) => invoke('setup:check', dir ?? ''),
    setupInstall: (id, dir) => invoke('setup:install', id, dir ?? ''),
    onSetupLine: (cb) => on('setup:line', cb),
    setupPickFolder: () => invoke('setup:pick-folder'),
    setupConfig: (dir, input) => invoke('setup:config', dir, input ?? null),
    setupFinish: (dir, livekit) => invoke('setup:finish', dir, livekit),
    setupVoices: (dir, provider, keys) => invoke('setup:voices', dir, provider, keys),
    setupSay: (dir, req) => invoke('setup:say', dir, req),
    setupHush: (dir) => invoke('setup:hush', dir),
    onSetupAudio: (cb) => on('setup:audio', cb),
    livekitGetStatus: () => invoke('livekit:get-status'),
    onLivekitStatus: (cb) => on('livekit:status', cb),
    livekitCommand: (action) => send('livekit:command', action),
    onLivekitCommand: (cb) => on('livekit:command', cb),
    sharedState: (state) => send('shared:state', state),
    sharedGetState: () => invoke('shared:get-state'),
    onSharedState: (cb) => on('shared:state', cb),
    sharedSetEnabled: (names) => send('shared:set-enabled', names),
    onSharedSetEnabled: (cb) => on('shared:set-enabled', cb),

    // Voice mode bridge (InputWindow ↔ backend ↔ PanelWindow)
    voiceSetActive: (active) => send('voice:set-active', active),
    // Voice agent state (disconnected | idle | listening | thinking | speaking),
    // relayed by the orb so the halo can mirror it via state:updated.
    voiceState: (state) => send('voice:state', state),

    // Presentation (orb | immersive)
    presentationGet: () => invoke('presentation:get'),
    presentationSet: (mode) => invoke('presentation:set', mode),
    onPresentationChanged: (cb) => on('presentation:changed', cb),

    // Restart the whole app (backend + renderers); used while iterating on it.
    appRelaunch: () => send('app:relaunch'),
    voiceGetActive: () => invoke('voice:get-active'),
    onVoiceActiveChanged: (cb) => on('voice:active-changed', cb),

    // Brain (Eurus internal Claude) events — fire-and-forget diagnostic channel
    brainEvent: (payload) => send('brain:event', payload),
    onBrainEvent: (cb) => on('brain:event', cb),

    // Slash command menu
    slashShow: (items, selectedIndex) => send('slash:show', { items, selectedIndex }),
    slashHide: () => send('slash:hide'),
    slashItemClicked: (index) => send('slash:item-clicked', index),
    onSlashRender: (cb) => on('slash:render', cb),
    onSlashSelected: (cb) => on('slash:selected', cb),
    onSlashCommandsUpdated: (cb) => on('slash:commands-updated', cb),

    // Content windows
    contentShow: (data) => invoke('content:show', data),
    contentUpdate: (id, partial) => send('content:update', id, partial),
    contentClose: (id) => send('content:close', id),
    contentResize: (id, width, height) => send('content:resize', id, width, height),
    contentPause: (id) => send('content:pause', id),
    contentResume: (id) => send('content:resume', id),
    contentGetData: (id) => invoke('content:get-data', id),
    contentCommandResult: (reqId, result) => send('content:command-result', reqId, result),
    canvasShow: (name, path) => invoke('canvas:show', name ?? null, path ?? null),
    canvasCommand: (id, cmd) => invoke('canvas:command', id, cmd),
    onCanvasCommand: (cb) => on('content:canvas-command', cb),
    canvasOpenRef: (diagram, ref) => invoke('canvas:open-ref', diagram, ref),
    canvasBrokenRefs: (diagram, refs) => invoke('canvas:broken-refs', diagram, refs),
    listContentWindows: () => invoke('content:list'),
    onContentUpdate: (cb) => on('content:update', cb),
    onContentStateChange: (cb) => on('content:state-change', cb),
    onContentOpened: (cb) => on('content:opened', cb),
    onContentClosed: (cb) => on('content:closed', cb),
    onContentFocused: (cb) => on('content:focused', cb),

    // Settings
    getSettings: () => invoke('settings:get'),
    saveSettings: (settings) => invoke('settings:save', settings),
    openSettingsWindow: () => send('settings:open-window'),
    onSettingsChanged: (cb) => on('settings:changed', cb),
    mcpProbe: (config) => invoke('mcp:probe', config),
    voiceAgents: () => invoke('voice-agents:list'),
    voiceAgentSet: (id, on) => invoke('voice-agents:set', id, on),
    oauthStatus: (id) => invoke('oauth:status', { id }),
    oauthStatusAll: () => invoke('oauth:status', {}),
    oauthConnect: (id, clientSecret) => invoke('oauth:connect', { id, clientSecret }),
    oauthPaste: (id, url) => invoke('oauth:paste', { id, url }),
    oauthDisconnect: (id) => invoke('oauth:disconnect', { id }),
    oauthToken: (id, refresh) => invoke('oauth:token', { id, refresh }),
    onOAuthStatus: (cb) => on('oauth:status', cb),

    // Brain config (voice agent's default ACP + selected MCPs)
    getBrainConfig: () => invoke('settings:get-brain-config'),
    setBrainConfig: (value) => invoke('settings:set-brain-config', value),
    agentViewEnd: () => send('agent-view:end'),
    panelShow: (panelId, mosaic) => send('panel:show', panelId, mosaic === true),
    routineShow: (session) => send('routine:show', session),
    onAgentViewOpen: (cb) => on('agent-view:open', cb),

    // LiveKit
    livekitGetConnectionDetails: (how) => invoke('livekit:get-connection-details', how),

    // Active window tracking
    onActiveWindowUpdated: (cb) => on('active-window:updated', cb),

    // Active panel tracking
    onActivePanelChanged: (cb) => on('active-panel:changed', cb),

    // Native confirm dialog
    showConfirm: (question) => invoke('confirm:show', { question }),

    // ── Git / Code Review ────────────────────────────────────────────
    gitSubscribe: (cwd) => invoke('git:subscribe', cwd),
    gitUnsubscribe: () => invoke('git:unsubscribe'),
    gitGetDiff: (filePath) => invoke('git:get-diff', filePath),
    gitGetFileContents: (filePath) => invoke('git:get-file-contents', filePath),
    gitApplyHunk: (patchText, mode) => invoke('git:apply-hunk', patchText, mode),
    gitRevertFile: (filePath) => invoke('git:revert-file', filePath),
    onGitStatus: (cb) => on('git:status', cb),

    // ── Confirmation window (unified permission queue) ────────────────
    onConfirmationEnqueue: (cb) => on('confirmation:enqueue', cb),
    onConfirmationVoiceUpdate: (cb) => on('confirmation:voice-update', cb),
    confirmationRespond: (payload) => send('confirmation:respond', payload),
    confirmationCard: (payload) => invoke('confirmation:card', payload),
    confirmationCancelCurrent: () => send('confirmation:cancel-current'),
    confirmationQuestions: () => invoke('confirmation:questions'),
    onQuestionsState: (cb) => on('questions:state', cb),
    confirmationSurface: (chat) => send('confirmation:surface', { chat }),
    confirmationPanel: (session, inView) => send('confirmation:panel', { session, inView }),
    tasksOpen: (ref, focus) => send('tasks:open', { ref, focus }),
    onTasksOpen: (cb) => on('tasks:open', cb),
    // Used by useLiveKit when voice agent's brain RPC asks for permission.
    confirmationRequestFromBrain: (payload) => invoke('confirmation:request-from-brain', payload),

    onConfigChanged: (cb) => on('config:changed', cb),
    openFlowsWindow: (flow, run) => send('flows:open-window', flow ?? null, run ?? null),
    flowsState: (value) => send('flows:state', value),
    onFlowsState: (cb) => on('flows:state', cb),
    settingsState: (value) => send('settings:state', value),
    onSettingsState: (cb) => on('settings:state', cb),
    openContextWindow: () => send('context:open-window'),
    onSidebarOpen: (cb) => on('sidebar:open', cb),
    onMenuCommand: (cb) => on('menu:command', cb),
    onFilesSend: (cb) => on('files:send', cb),
    contextEvent: (value) => send('context:event', value),
    onContextEvent: (cb) => on('context:event', cb),
    onFlowsSelect: (cb) => on('flows:select', cb),
    proactiveNotice: (payload) => send('notice:show', payload),
    onNoticeOpened: (cb) => on('notice:opened', cb),
    viewerFocus: (payload) => send('viewer:focus', payload),
    onViewerFocus: (cb) => on('viewer:focus', cb),
    // Window layer (eurus-agent/docs/windows.md)
    windowsGet: () => invoke('windows:get'),
    // Eurus transcript kept across restarts (restore-desktop-state)
    transcriptGet: () => invoke('transcript:get'),
    transcriptSet: (messages) => send('transcript:set', messages),
    onWindowsSnapshot: (cb) => on('windows:snapshot', cb),
    placeGet: () => invoke('place:get'),
    onPlace: (cb) => on('place:changed', cb),
    windowAction: (id, action, args) => invoke('window:action', id, action, args),
    onWindowPinned: (cb) => on('window:pinned', cb),
    agentsList: () => invoke('agents:list'),
    onAgentsChanged: (cb) => on('agents:changed', cb),
    onAgentsBridge: (cb) => on('agents:bridge', cb),
    onAgentsFocus: (cb) => on('agents:focus', cb),
    acpBridge: (session) => send('acp:bridge', session),
    panelFocused: () => send('panel:focused'),
  }

  const channel = new Channel<Incoming>()
  channel.onmessage = ({ channel: name, args = [], u = [] }) => {
    for (const i of u) args[i] = undefined
    for (const callback of [...(listeners.get(name) ?? [])]) callback(...args)
  }
  // Connecting is what the backend sees as "the window loaded". main.tsx calls it once the
  // window's component has mounted; once per page, StrictMode runs effects twice.
  let connected = false
  function connect() {
    if (connected) return
    connected = true
    tauriInvoke('ipc_connect', { onMessage: channel, ...extra }).catch((err) => console.error('[ipc] connect', err))
  }
  return { api, connect }
}

const main = createApi()
window.eurus = main.api
export const connectIpc = main.connect

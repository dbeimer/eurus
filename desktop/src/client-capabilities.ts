// Desktop client capability manifest.
//
// Single source of truth for the tools the desktop client can execute on
// behalf of the voice agent. Each entry maps a namespaced LLM-visible
// tool to one of the LiveKit RPC handlers registered in
// `src/hooks/useLiveKit.ts`. The agent calls `getCapabilities` after a
// participant connects and inserts every entry below into its registry.
//
// Drift between this file and the actual `registerRpcMethod` calls is
// checked by `scripts/check-capabilities-drift.ts`. When adding a new RPC
// handler that the LLM should be able to call, add a matching entry here.

import type {
  ClientCapability,
  ClientContext,
  ClientInfo,
  WindowTypeDecl,
} from './types/capabilities'

// Client contract (eurus-agent/docs/client-contexts.md): who this client is, the contexts it
// declares (`code` and `admin` belong to Eurus) and, per tool below,
// `context`, `activates` and `releases`. Checked by scripts/check-capabilities-drift.ts.
const OS_NAMES: Record<string, string> = { darwin: 'macos', win32: 'windows', linux: 'linux' }

export function desktopClient(platform: string, version: string): ClientInfo {
  return { id: 'eurus-desktop', form: 'desktop', os: OS_NAMES[platform] ?? platform, version }
}

// Window types (eurus-agent/docs/windows.md). `content` is this client's own context: it
// follows the open content windows through the derived key `windows.content`.
export const desktopWindowTypes: WindowTypeDecl[] = [
  { type: 'content', label: 'contenido', context: 'content' },
  { type: 'acp', label: 'panel de agente de código' },
  { type: 'flows', label: 'Flujos' },
  { type: 'context', label: 'contexto en vivo' },
  { type: 'canvas', label: 'diseño', context: 'canvas' },
  { type: 'settings', label: 'Ajustes' },
  { type: 'setup', label: 'configuración inicial' },
]

export const desktopContexts: ClientContext[] = [
  { name: 'content', description: 'Hay ventanas de contenido abiertas', state: 'windows.content' },
  { name: 'canvas', description: 'Hay ventanas de diseño (Excalidraw) abiertas', state: 'windows.canvas' },
]

const windowId = {
  type: 'string',
  description: 'Window id from window.list. Omit for the active window.',
}

// The actions that need only a window's id, as one tool (`client_window`); those with data of
// their own (list, resize, move) keep their tool. `pin`/`unpin` exist only on macOS.
const WINDOW_DO = ['show', 'close', 'focus', 'pin', 'unpin', 'maximize', 'restore'] as const
function windowDo(platform: string): ClientCapability {
  const actions = WINDOW_DO.filter((a) => platform === 'darwin' || (a !== 'pin' && a !== 'unpin'))
  return {
    namespace: 'window',
    name: '',
    shared: true, // offered to the other clients in the room
    description: 'Act on a window. show: open (or bring to front) an app window by its id: flows, context («Contexto en vivo»: the session\'s tools, skills, prompt and log; to see or debug the conversation context), conversations (the history), settings or setup (the first-run guide). The rest act on an open window from window.list: close (as if the user closed it: a code-agent panel only hides, the session keeps working; end it with acp_session end), focus (bring to front), pin/unpin (on every desktop or only this one), maximize/restore.',
    rpc_method: 'windowDo',
    input_schema: {
      type: 'object',
      properties: {
        action: { type: 'string', enum: [...actions] },
        windowId: { type: 'string', description: 'For show, the app window. Otherwise a window id from window.list; omit for the active window.' },
      },
      required: ['action'],
      additionalProperties: false,
    },
  }
}

// The tasks themselves are Eurus's (`task`); this only shows one.
const taskActions: ClientCapability[] = [
  {
    namespace: 'tasks',
    name: 'open',
    description: 'Show a task in the desktop window, at what it waits for. Only when the user accepts going there; offer it with the reason (to answer, to try, to review) and never if they are already on it.',
    rpc_method: 'tasksOpen',
    input_schema: {
      type: 'object',
      properties: {
        ref: { type: 'string', description: '<project>/<id> of the task.' },
        focus: { type: 'string', enum: ['question', 'review', 'try'], description: 'What is pending.' },
      },
      required: ['ref'],
      additionalProperties: false,
    },
  },
]

// General window actions with data of their own, inherited by every window.
const windowActions: ClientCapability[] = [
  {
    namespace: 'window',
    name: 'list',
    shared: true, // offered to the other clients in the room
    description: 'List the open windows: {active, windows: [{id, type, title, actions, pinned, maximized}]}. Call it when you need to know what is open, which window is active or a window id.',
    rpc_method: 'listWindows',
    input_schema: {
      type: 'object',
      properties: { type: { type: 'string', description: 'Only windows of this type (content, canvas, acp, flows, settings).' } },
      additionalProperties: false,
    },
  },
  {
    namespace: 'window',
    name: 'resize',
    description: 'Resize a window to a fraction of the screen work area (0.2 to 1), keeping its centre.',
    rpc_method: 'resizeWindow',
    input_schema: {
      type: 'object',
      properties: {
        windowId,
        width: { type: 'number', minimum: 0.2, maximum: 1, description: 'Fraction of the work area width; omit to keep it.' },
        height: { type: 'number', minimum: 0.2, maximum: 1, description: 'Fraction of the work area height; omit to keep it.' },
      },
      additionalProperties: false,
    },
  },
  {
    namespace: 'window',
    name: 'move',
    description: 'Move a window to an edge, corner or the centre of its screen.',
    rpc_method: 'moveWindow',
    input_schema: {
      type: 'object',
      properties: {
        windowId,
        position: {
          type: 'string',
          enum: ['center', 'left', 'right', 'top', 'bottom', 'top-left', 'top-right', 'bottom-left', 'bottom-right'],
        },
      },
      required: ['position'],
      additionalProperties: false,
    },
  },
]

// The tools this client declares on `platform` (process.platform).
export function desktopTools(platform: string): ClientCapability[] {
  return [...desktopCapabilities, ...canvasCapabilities, windowDo(platform), ...windowActions, ...taskActions]
}


export const CONTENT_TYPES = [
  'text',
  'diff',
  'image',
  'audio',
  'video',
  'markdown',
  'stream',
  'url',
  '3d',
  'gallery',
] as const

export const desktopCapabilities: ClientCapability[] = [
  {
    namespace: 'flows',
    name: 'show',
    description:
      'Open (or bring to front) the Flujos window on the user desktop: the flows as an editable graph and their runs with stage, checklist and controls. Optional `flow` opens that flow, `run` that run. Use when the user asks to see or edit a flow, or how a run is going on screen. Returns {ok, code}.',
    rpc_method: 'showFlows',
    input_schema: {
      type: 'object',
      properties: {
        flow: { type: 'string', description: 'Flow name to open. Omit to just show the window.' },
        run: { type: 'string', description: 'Run id to open in the runs tab.' },
      },
      additionalProperties: false,
    },
  },
  {
    namespace: 'content',
    name: 'show',
    shared: true, // offered to the other clients in the room
    description:
      'Open a content window on the desktop (text, code, markdown, diff, image, audio, video, URL, 3D model or an image gallery). Inline text/markdown is saved to a temp file whose `path` is returned: to change the window, edit that file, never reopen it.',
    rpc_method: 'showContent',
    input_schema: {
      type: 'object',
      properties: {
        type: {
          type: 'string',
          enum: [...CONTENT_TYPES],
          description: 'Kind of content surface to render.',
        },
        title: { type: 'string', description: 'Window title shown to the user.' },
        content: {
          type: 'string',
          description:
            'Inline content (text/markdown/url/base64 audio); text and markdown land in a temp file. Omit to show the file at `path`.',
        },
        path: {
          type: 'string',
          description:
            'Absolute path of the file to show (text, markdown, image, diff, 3D model). With inline `content` it only lends its extension (language).',
        },
        paths: {
          type: 'array',
          items: { type: 'string' },
          description: 'Absolute image paths for `type:"gallery"` windows, shown as a grid.',
        },
        oldText: {
          type: 'string',
          description: 'Original text for `type:"diff"` windows.',
        },
        newText: {
          type: 'string',
          description: 'Updated text for `type:"diff"` windows.',
        },
        mimeType: {
          type: 'string',
          description: 'MIME type for image/audio/video/base64 content when not inferable from `path`.',
        },
      },
      required: ['type', 'title'],
      additionalProperties: false,
    },
    metadata: {
      supportedTypes: [...CONTENT_TYPES],
    },
  },
  {
    namespace: 'content',
    name: 'update',
    shared: true, // offered to the other clients in the room
    description:
      'Retitle a content window. Never for changing what a window shows: edit its file instead (the window follows it).',
    rpc_method: 'updateContent',
    context: 'content',
    target: 'window',
    input_schema: {
      type: 'object',
      properties: {
        windowId: { type: 'string', description: 'Window id (from window.list or content.show). Omit for the active content window.' },
        title: { type: 'string', description: 'New title; omit to keep existing.' },
      },
      additionalProperties: false,
    },
  },
  {
    namespace: 'content',
    name: 'save_as',
    description:
      'Save what a text or markdown window shows to `path` (e.g. a temp window the user wants to keep). Its temp file is removed and the window follows the new file from then on. Returns {path}. Ask before overwriting an existing file.',
    rpc_method: 'saveContentAs',
    context: ['content'],
    target: 'window',
    input_schema: {
      type: 'object',
      properties: {
        windowId: { type: 'string', description: 'Window id (from window.list or content.show). Omit for the active content window.' },
        path: { type: 'string', description: 'Absolute destination path; its folder must exist.' },
      },
      required: ['path'],
      additionalProperties: false,
    },
  },
  {
    namespace: 'content',
    name: 'close_by_source',
    description:
      'Close every content window that was opened from a given source (e.g. a specific ACP session id or the `voice-agent` source).',
    rpc_method: 'closeContentBySource',
    input_schema: {
      type: 'object',
      properties: {
        sourceId: { type: 'string', description: 'Source identifier as set when the window was opened.' },
      },
      required: ['sourceId'],
      additionalProperties: false,
    },
  },
  {
    namespace: 'acp',
    name: 'show',
    description:
      'Show a code agent (ACP) session on this screen: its box in the agents window or its own panel. Sessions belong to Eurus\' core (list them with acp_session list); use this when the user wants to see one here. Returns {success, session}; error session_not_found.',
    rpc_method: 'showAcp',
    input_schema: {
      type: 'object',
      properties: {
        session: { type: 'string', description: 'Session id as returned by acp_session list.' },
      },
      required: ['session'],
      additionalProperties: false,
    },
  },
  {
    namespace: 'acp',
    name: 'close_panel_content',
    description:
      'Close every content window opened by the given ACP session (uses the session id as source). Useful for tearing down windows produced by a single panel.',
    rpc_method: 'closeContentBySource',
    input_schema: {
      type: 'object',
      properties: {
        sourceId: {
          type: 'string',
          description: 'ACP session id whose spawned content windows should be closed.',
        },
      },
      required: ['sourceId'],
      additionalProperties: false,
    },
  },
  {
    namespace: 'presentation',
    name: 'set',
    description:
      'Switch how Eurus is shown on the desktop: "orb" (the floating orb, default) or "immersive" (a thin glowing halo around every screen edge that mirrors your state while the orb is tucked away). Use when the user asks for immersive mode, the halo, or to bring the orb back. Returns {ok, code}.',
    rpc_method: 'setPresentation',
    input_schema: {
      type: 'object',
      properties: {
        mode: { type: 'string', enum: ['orb', 'immersive'], description: 'Presentation to apply.' },
      },
      required: ['mode'],
      additionalProperties: false,
    },
  },
  // Eurus's own MCP servers, kept in the app settings (add-agent-mcp-management). config.yaml
  // servers are read-only: Eurus refuses those actions before calling here.
  {
    namespace: 'mcp',
    name: '',
    context: 'admin',
    description: 'Manage Eurus\'s MCP servers. list: the app ones (active for Eurus or not) and, read-only, the ones from its config.yaml, with origin, session status and tool count (secret values never shown). By `id` of an app server: test (connect and list its tools without calling any; run before enable and name them to the user), enable (only after test and the user confirms; its tools become usable now), disable (keeps it registered but off, for the code agents too; its tools leave now), remove (delete it from the settings, only when the user asks), connect (an OAuth server whose status is needs_auth: opens the browser on the Mac for the user to sign in; never ask for tokens).',
    rpc_method: 'mcpDo',
    input_schema: {
      type: 'object',
      properties: {
        action: { type: 'string', enum: ['list', 'test', 'enable', 'disable', 'remove', 'connect'] },
        id: { type: 'string', description: 'Server id in the app settings; not for list.' },
      },
      required: ['action'],
      additionalProperties: false,
    },
  },
  {
    namespace: 'mcp',
    name: 'add',
    context: 'admin',
    description: 'Register an MCP server in the app settings, NOT active yet. stdio: command + args; http: url. Never pass secrets: the user adds tokens, headers and env values in Settings → MCP.',
    rpc_method: 'mcpAdd',
    input_schema: {
      type: 'object',
      properties: {
        id: { type: 'string', description: 'New id: lowercase letters, digits, - or _, starting with a letter.' },
        type: { type: 'string', enum: ['stdio', 'http'] },
        command: { type: 'string', description: 'stdio: executable to run.' },
        args: { type: 'array', items: { type: 'string' }, description: 'stdio: arguments.' },
        url: { type: 'string', description: 'http: server URL, without credentials.' },
      },
      required: ['id', 'type'],
      additionalProperties: false,
    },
  },
  {
    namespace: 'app',
    name: 'restart',
    context: 'admin',
    description:
      'Restart the desktop client itself (all its windows and code agent panels; the voice connection drops and comes back in a few seconds). Use only when the user explicitly asks to restart or relaunch the app, typically after changing its settings or code. Tell the user you will be back shortly before calling it.',
    rpc_method: 'restartApp',
    input_schema: { type: 'object', properties: {}, additionalProperties: false },
  },
  {
    namespace: 'editor',
    name: 'get_context',
    description:
      'Return the active editor context (focused content window): file path, language, cursor position, selection text, and candidate sessions. Returns null when no editor surface is focused.',
    rpc_method: 'getEditorContext',
    input_schema: {
      type: 'object',
      properties: {},
      additionalProperties: false,
    },
  },
]

// Design windows (add-architecture-canvas): Excalidraw diagrams. Every tool but `show` acts on a
// `canvas` window (`windowId`, else the active one) through src/components/canvas/ops.ts.
const canvasWindow = { windowId: { type: 'string', description: 'Design window id. Omit for the active design window.' } }
const canvasRefs = (what: string) => ({ type: 'array', items: { type: 'string' }, description: `${what}: Eurus ids, Excalidraw ids or visible texts.` })
const canvasTool = (name: string, { rpc_method }: { rpc_method: string }, description: string, properties: Record<string, unknown>, required?: string[]): ClientCapability => ({
  namespace: 'canvas', name, context: 'canvas', target: 'window', description, rpc_method,
  input_schema: { type: 'object', properties: { ...canvasWindow, ...properties }, ...(required ? { required } : {}), additionalProperties: false },
})
const CANVAS_ERRORS = 'Errors: {ok:false, code: not_found | ambiguous (with candidates: ask the user which) | bad_args | not_a_canvas_window}.'

export const canvasCapabilities: ClientCapability[] = [
  {
    namespace: 'canvas',
    name: 'show',
    activates: [{ when: { ok: true }, contexts: ['canvas'] }],
    description:
      'Open (or create) an architecture design (an Excalidraw diagram) in a «Diseño» window. With `name` it lives in the docs/diagramas folder of the repo the code session works in, or in ~/Documents/Eurus/lienzos without a repo; `path` opens a given .excalidraw file. Returns {ok, id, path}.',
    rpc_method: 'canvasShow',
    input_schema: {
      type: 'object',
      properties: {
        name: { type: 'string', description: 'Diagram name, e.g. "pagos".' },
        path: { type: 'string', description: 'Absolute .excalidraw path. Omit to use `name`.' },
      },
      additionalProperties: false,
    },
  },
  canvasTool('get_context', { rpc_method: 'canvasGetContext' },
    'Read the design: {summary (short Mermaid-like syntax, ids, :::kind, %% ref lines), selection, pointer (what the cursor is on), refs (element → file:/dir:/sim:/URL it represents), diff (changes since your last edit), rev}. Read a ref with your file tools when the question is about what the element is.', {}),
  canvasTool('write', { rpc_method: 'canvasWrite' },
    'Add or update elements with the short syntax: `flowchart LR`, nodes `id[Label]:::kind` (shapes [ ], ( ), (( )), { }, [( )]), edges `a -->|label| b` or dashed `a -.-> b`, `%% ref id file:src/x.py#L1-80` (also dir:, sim:<scene>#<object>, canvas:<id>, https:), `-id` deletes. Existing ids are updated in place; new ones are laid out as a block. Kinds are open (servicio, base_de_datos, cola, cliente, externo, nota, grupo, cache, almacenamiento…). One undo step. ' + CANVAS_ERRORS,
    { text: { type: 'string', description: 'Lines in the short syntax.' } }, ['text']),
  canvasTool('edit', { rpc_method: 'canvasEdit' },
    'Change text, kind, ref (what the element represents: file:, dir:, sim:, canvas:, URL; null unlinks) or colors of elements; omit ids for the selection. ' + CANVAS_ERRORS,
    {
      ids: canvasRefs('Elements'),
      text: { type: 'string' }, kind: { type: 'string' }, ref: { type: ['string', 'null'] },
      strokeColor: { type: 'string', description: 'CSS color.' }, backgroundColor: { type: 'string', description: 'CSS color.' },
    }),
  canvasTool('select', { rpc_method: 'canvasSelect' },
    'Select elements in the design. mode: replace (default), add, remove, clear. Returns the selection. ' + CANVAS_ERRORS,
    { ids: canvasRefs('Elements'), mode: { type: 'string', enum: ['replace', 'add', 'remove', 'clear'] } }),
  canvasTool('move', { rpc_method: 'canvasMove' },
    'Move several elements at once (omit ids for the selection): relative `dx`/`dy` in px, absolute `to` for the first keeping the layout, or `align` (left, right, top, bottom, row, column). Bound labels and arrows follow. ' + CANVAS_ERRORS,
    {
      ids: canvasRefs('Elements'), dx: { type: 'number' }, dy: { type: 'number' },
      to: { type: 'object', properties: { x: { type: 'number' }, y: { type: 'number' } }, required: ['x', 'y'], additionalProperties: false },
      align: { type: 'string', enum: ['left', 'right', 'top', 'bottom', 'row', 'column'] },
    }),
  canvasTool('connect', { rpc_method: 'canvasConnect' },
    'Connect every `from` to every `to` with bound arrows (an identical one is not duplicated), optional `label` and `style`. With `reconnect` (an arrow id) and a new `from` or `to`, move that end of the existing arrow. ' + CANVAS_ERRORS,
    {
      from: canvasRefs('Sources'), to: canvasRefs('Targets'), label: { type: 'string' },
      style: { type: 'string', enum: ['solid', 'dashed'] }, reconnect: { type: 'string', description: 'Arrow to re-attach.' },
    }),
  canvasTool('disconnect', { rpc_method: 'canvasDisconnect' },
    'Delete existing arrows by `ids`, by `pairs` [[from, to]] (either direction), or every arrow of `nodes`. Returns the removed ones. ' + CANVAS_ERRORS,
    {
      ids: canvasRefs('Arrows'),
      pairs: { type: 'array', items: { type: 'array', items: { type: 'string' }, minItems: 2, maxItems: 2 } },
      nodes: canvasRefs('Elements whose arrows all go'),
    }),
  canvasTool('remove', { rpc_method: 'canvasRemove' }, 'Delete elements with their labels and arrows (omit ids for the selection). ' + CANVAS_ERRORS, { ids: canvasRefs('Elements') }),
  canvasTool('history', { rpc_method: 'canvasHistory' }, 'Undo or redo the last `steps` changes of the design (the native Excalidraw history, like Cmd+Z / Cmd+Shift+Z).',
    { action: { type: 'string', enum: ['undo', 'redo'] }, steps: { type: 'integer', minimum: 1, maximum: 50 } }, ['action']),
]

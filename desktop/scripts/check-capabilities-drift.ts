// Drift check: client capability manifest vs registered LiveKit RPC handlers.
//
// Compares the `rpc_method` values declared in `src/client-capabilities.ts`
// against the RPC handlers actually registered via `registerRpcMethod(...)`
// in `src/hooks/useLiveKit.ts`. Reports two failure modes:
//
//   1. A declared `rpc_method` that has no matching `registerRpcMethod`
//      handler (the agent would invoke a non-existent method).
//   2. A registered RPC handler that no declared capability references
//      (handler exists but the LLM has no tool to reach it). These may be
//      legitimate internal/relay RPCs, so an explicit allow-list keeps the
//      check signal-only.
//
// Exits non-zero on any drift. Intended for CI / manual audits — runtime
// behavior of the app is unaffected.

import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { gzipSync } from 'node:zlib'

const __filename = fileURLToPath(import.meta.url)
const __dirname = dirname(__filename)
const REPO_ROOT = resolve(__dirname, '..')
const USE_LIVE_KIT = resolve(REPO_ROOT, 'src/hooks/useLiveKit.ts')
const MAIN = resolve(REPO_ROOT, 'src-tauri/src/app/windows.rs') // the window layer's kinds
const CAPABILITIES = resolve(REPO_ROOT, 'src/client-capabilities.ts')

// RPC handlers that exist but are NOT meant to be LLM-visible tools.
// They handle UI relay, brain↔client signaling, telemetry, etc.
const NON_TOOL_HANDLERS = new Set<string>([
  'cardSent', // Eurus's card was answered: the one in its chat stays as left
  'confirmAction',
  'contextEvent', // Eurus → window: pushed context changes (eurus-agent/docs/context-view.md)
  'proactiveNotice', // Eurus → app: desktop notification (docs/notifications.md)
  'requestPermissionFromBrain',
  'withdrawPermissionFromBrain', // answered by voice: its card leaves
  'acpBrainEvent',
  // Handlers of tools retired by add-window-layer (content.close, acp.close_panel); kept so
  // an older Eurus still works. The model uses window.close.
  'closeContent',
  'closePanel',
  'closeWindow', // Eurus closes a session's PDF window itself (acp_rpc); the model uses client_window
  'mcpDisable', // Eurus undoes an activation that did not connect (mcp_manage); the model uses client_mcp
  'oauthToken', // Eurus asks for an OAuth access token (eurus-agent/docs/oauth.md)
  'oauthConnect', // Eurus starts an OAuth sign-in (client_mcp action connect, mcp_manage)
])

// The handshake handler itself is not declared as a tool.
const HANDSHAKE_HANDLER = 'getCapabilities'

// LiveKit rejects RPC payloads over 15 KiB. The handshake sends the manifest
// gzipped, so the gzipped size is what must fit; the raw size is shown too.
const RPC_PAYLOAD_LIMIT = 15 * 1024

function extractRegisteredHandlers(source: string): string[] {
  // Matches: registerRpcMethod("name", ... ) or registerRpcMethod('name', ...)
  const re = /registerRpcMethod\(\s*["']([^"']+)["']/g
  const out: string[] = []
  let m: RegExpExecArray | null
  while ((m = re.exec(source)) !== null) {
    out.push(m[1])
  }
  return out
}

function extractDeclaredRpcMethods(source: string): string[] {
  // Matches: rpc_method: "name" or rpc_method: 'name'
  const re = /rpc_method\s*:\s*["']([^"']+)["']/g
  const out: string[] = []
  let m: RegExpExecArray | null
  while ((m = re.exec(source)) !== null) {
    out.push(m[1])
  }
  return out
}

// Contexts Eurus defines (eurus-agent/eurus/agent/contexts.py, default_contexts); a tool may
// join or trigger them, and anything else must be declared in desktopContexts.
const EURUS_CONTEXTS = new Set(['code', 'permission', 'reading', 'pdf', 'admin'])
// State keys of Eurus's own contexts that this client publishes; desktopContexts adds its own.
// `windows.<type>` keys are derived by Eurus from the `windows` snapshot, which is published.
const EURUS_STATE_KEYS = ['windows', 'viewer']
// Tools replaced by window.list / window.close (add-window-layer) and the client's ACP tools,
// now Eurus' own acp_* over the core (docs/acp.md); they must not come back.
const RETIRED = [
  'content.list_windows', 'content.close', 'acp.close_panel',
  'acp.send', 'acp.cancel', 'acp.list_sessions', 'acp.list_history', 'acp.read_last_turns',
  'acp.load_session', 'acp.create_session', 'acp.get_options', 'acp.set_option',
]

// Client contract checks (eurus-agent/docs/client-contexts.md): every state key has a
// setAttributes that publishes it, and every context a tool names is defined somewhere.
async function contractDrift(liveKitSource: string): Promise<string[]> {
  const { desktopTools, desktopContexts, desktopWindowTypes } = await import(CAPABILITIES)
  const desktopCapabilities = desktopTools('darwin')
  const errors: string[] = []
  const known = new Set([...EURUS_CONTEXTS, ...desktopContexts.map((c: { name: string }) => c.name)])
  const keys = [...EURUS_STATE_KEYS, ...desktopContexts.flatMap((c: { state?: string }) => c.state ?? [])]
    .filter((key) => !key.startsWith('windows.'))
  // Window types: each is a kind of the window layer (app/windows.rs), and its context exists.
  const tracked = readFileSync(MAIN, 'utf8')
  for (const { type, context } of desktopWindowTypes as { type: string; context?: string }[]) {
    if (!tracked.includes(`"${type}"`)) errors.push(`window type "${type}" is never a window-layer kind in app/windows.rs`)
    if (context && !known.has(context)) errors.push(`window type "${type}" names unknown context "${context}"`)
  }
  for (const tool of desktopCapabilities) {
    if (RETIRED.includes(`${tool.namespace}.${tool.name}`)) errors.push(`retired tool ${tool.namespace}.${tool.name} is back in the manifest`)
  }
  for (const key of keys) {
    const re = new RegExp(`setAttributes\\(\\s*\\{[^}]*["']eurus\\.state\\.${key.replace('.', '\\.')}["']`)
    if (!re.test(liveKitSource)) errors.push(`state key "${key}" has no setAttributes in useLiveKit.ts`)
  }
  for (const tool of desktopCapabilities) {
    const named = [
      ...[tool.context ?? []].flat(),
      ...[...(tool.activates ?? []), ...(tool.releases ?? [])].flatMap((r: { contexts: string[] }) => r.contexts),
    ]
    for (const context of named) {
      if (!known.has(context)) errors.push(`${tool.namespace}.${tool.name} names unknown context "${context}"`)
    }
  }
  return errors
}

async function manifestSize(): Promise<{ raw: number; gz: number }> {
  const { desktopTools, desktopClient, desktopContexts, desktopWindowTypes } = await import(CAPABILITIES)
  const json = JSON.stringify({
    platform: 'desktop', version: '0.0.0', client_id: 'voice_user_0000',
    client: desktopClient('darwin', '0.0.0'), contexts: desktopContexts,
    window_types: desktopWindowTypes, tools: desktopTools('darwin'),
  })
  // base64 of the gzip is what travels: 4/3 of the compressed bytes.
  return { raw: Buffer.byteLength(json), gz: Math.ceil((gzipSync(json).length * 4) / 3) }
}

async function main(): Promise<number> {
  const liveKitSource = readFileSync(USE_LIVE_KIT, 'utf8')
  const capabilitiesSource = readFileSync(CAPABILITIES, 'utf8')

  const registered = new Set(extractRegisteredHandlers(liveKitSource))
  const declared = new Set(extractDeclaredRpcMethods(capabilitiesSource))

  const missingHandlers: string[] = []
  for (const rpcMethod of declared) {
    if (!registered.has(rpcMethod)) missingHandlers.push(rpcMethod)
  }

  const unreferencedHandlers: string[] = []
  for (const handler of registered) {
    if (declared.has(handler)) continue
    if (handler === HANDSHAKE_HANDLER) continue
    if (NON_TOOL_HANDLERS.has(handler)) continue
    unreferencedHandlers.push(handler)
  }

  console.log(`Registered RPC handlers : ${registered.size}`)
  console.log(`Declared rpc_methods    : ${declared.size}`)
  console.log(`Non-tool allow-listed   : ${NON_TOOL_HANDLERS.size + 1} (incl. ${HANDSHAKE_HANDLER})`)

  const size = await manifestSize()
  console.log(`Manifest size           : ${size.raw} B raw, ${size.gz} B gzipped (cap ${RPC_PAYLOAD_LIMIT} B)`)

  let exitCode = 0
  const contract = await contractDrift(liveKitSource)
  if (contract.length > 0) {
    exitCode = 1
    console.error('\n[drift] Client contract:')
    for (const e of contract) console.error(`  - ${e}`)
  }
  if (size.gz > RPC_PAYLOAD_LIMIT) {
    exitCode = 1
    console.error('\n[drift] The gzipped capability manifest exceeds the 15 KiB RPC payload cap: the handshake would fail and Eurus would get no client tools.')
  }
  if (missingHandlers.length > 0) {
    exitCode = 1
    console.error('\n[drift] Declared rpc_method without matching registerRpcMethod handler:')
    for (const m of missingHandlers) console.error(`  - ${m}`)
  }
  if (unreferencedHandlers.length > 0) {
    exitCode = 1
    console.error(
      '\n[drift] Registered RPC handler with no declared capability (and not on allow-list):',
    )
    for (const h of unreferencedHandlers) console.error(`  - ${h}`)
    console.error(
      '\n  -> Either declare a capability in src/client-capabilities.ts whose rpc_method is one of the above,',
    )
    console.error('     or add the handler to NON_TOOL_HANDLERS in this script.')
  }

  if (exitCode === 0) {
    console.log('\nOK: client-capabilities.ts and useLiveKit.ts are in sync.')
  }
  return exitCode
}

process.exit(await main())

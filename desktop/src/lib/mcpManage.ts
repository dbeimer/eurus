// Eurus manages its own MCP servers in the app's settings (add-agent-mcp-management D1):
// the registry is `settings.mcpServers`; every server there is Eurus's unless `disabled`.
// Secrets never travel here: `add` has no env/headers, and replies show only their names.
import type { McpServerEntry, McpServerHttp, McpServerStdio } from '../types/api'

const ID = /^[a-z][a-z0-9_-]{0,63}$/
type Reply = Record<string, unknown>
const fail = (code: string, error: string): Reply => ({ ok: false, code, error })
const NEEDS_AUTH = 'Falta iniciar sesión (OAuth): usa la acción connect, o el usuario pulsa «Conectar» en Ajustes → MCP.'

const api = () => {
  if (!window.eurus) throw new Error('window.eurus no disponible')
  return window.eurus
}

export const isHttpServer = (e: McpServerEntry): e is McpServerHttp =>
  ('type' in e && e.type === 'http') || ('url' in e && !('command' in e))

const quoted = (arg: string) => (/^[\w@%+=:,./{}-]+$/.test(arg) ? arg : `'${arg.replace(/'/g, `'\\''`)}'`)

export const targetOf = ({ url, command, args }: Partial<McpServerHttp & McpServerStdio>): string =>
  url ?? [command, ...(Array.isArray(args) ? args : [])].filter(Boolean).map((part) => quoted(String(part))).join(' ')

const asEurusReadsIt = (id: string) => id.toLowerCase().replace(/[^a-z0-9_]/g, '_')
export const sameServerId = (a: string, b: string) => asEurusReadsIt(a) === asEurusReadsIt(b)

/** `{id, ...entry}` without secret values: env and header names only. */
function describe(id: string, e: McpServerEntry): Reply {
  const http = isHttpServer(e)
  return {
    id,
    type: http ? 'http' : 'stdio',
    ...(http ? { url: (e as { url: string }).url } : { command: (e as { command: string }).command, args: (e as { args?: string[] }).args ?? [] }),
    envNames: Object.keys((!http && (e as { env?: Record<string, string> }).env) || {}),
    headerNames: Object.keys((http && (e as { headers?: Record<string, string> }).headers) || {}),
    ...(http && (e as McpServerHttp).auth === 'oauth' ? { auth: 'oauth' } : {}),
    activeForEurus: !e.disabled,
    codeAgents: !!e.codeAgents,
  }
}

async function load() {
  const eurus = api()
  const settings = await eurus.getSettings()
  return { eurus, settings, servers: { ...(settings.mcpServers ?? {}) } as Record<string, McpServerEntry> }
}

function urlWithCredentials(url: string): boolean {
  try {
    const u = new URL(url)
    return !!(u.username || u.password)
  } catch {
    return false
  }
}

export async function mcpList(): Promise<Reply> {
  const { servers } = await load()
  return { ok: true, servers: Object.entries(servers).map(([id, e]) => describe(id, e)) }
}

async function addServer(id: string, entry: McpServerEntry): Promise<Reply> {
  const { eurus, settings, servers } = await load()
  if (servers[id]) return fail('duplicate', 'id: ya existe en los MCPs de la aplicación')
  await eurus.saveSettings({ ...settings, mcpServers: { ...servers, [id]: { ...entry, disabled: true } } })
  return { ok: true, id, activeForEurus: false }
}

/** An HTTP server that asks to sign in and sends no `Authorization` of its own uses OAuth:
 *  the entry with `auth: 'oauth'`, or the same entry when there is nothing to deduce. */
export function withDeducedAuth(entry: McpServerEntry, needsAuth?: boolean): McpServerEntry {
  if (!needsAuth || !isHttpServer(entry) || entry.auth === 'oauth') return entry
  const sendsToken = Object.keys(entry.headers ?? {}).some((name) => name.toLowerCase() === 'authorization')
  return sendsToken ? entry : { ...entry, auth: 'oauth' }
}

/** Saves what a probe of a stored server just told: it uses OAuth. */
async function deduceAuth(id: string) {
  const { eurus, settings, servers } = await load()
  const next = servers[id] && withDeducedAuth(servers[id], true)
  if (next && next !== servers[id]) await eurus.saveSettings({ ...settings, mcpServers: { ...servers, [id]: next } })
}

export async function installServer(id: string, entry: McpServerEntry): Promise<Reply> {
  const asksToSignIn = isHttpServer(entry) && withDeducedAuth(entry, true) !== entry && (await api().mcpProbe({ ...entry, id })).needsAuth
  return addServer(id, withDeducedAuth(entry, asksToSignIn))
}

export async function mcpAdd(a: { id?: string; type?: string; command?: string; args?: unknown; url?: string; agentIds?: string[] }): Promise<Reply> {
  const id = String(a.id ?? '')
  if (!ID.test(id)) return fail('invalid', 'id: usa minúsculas, números, guiones o guiones bajos, empezando por letra')
  if ((a.agentIds ?? []).some((x) => sameServerId(x, id))) return fail('duplicate', 'id: ya existe en la configuración del agente')
  let entry: McpServerEntry
  if (a.type === 'http') {
    const url = String(a.url ?? '')
    if (!/^https?:\/\//.test(url)) return fail('invalid', 'url: se requiere una URL http o https')
    if (urlWithCredentials(url)) return fail('secret', 'url: no incluyas credenciales; añádelas en Ajustes → MCP')
    entry = { type: 'http', url }
  } else if (a.type === 'stdio' || a.type == null) {
    const command = String(a.command ?? '').trim()
    if (!command) return fail('invalid', 'command: se requiere un comando')
    const args = Array.isArray(a.args) ? a.args.map(String) : []
    entry = { command, args }
  } else {
    return fail('invalid', 'type: usa stdio o http')
  }
  return installServer(id, entry) // an http server that asks to sign in is saved with OAuth
}

async function setActive(id: string, on: boolean) {
  const { eurus, settings, servers } = await load() // read right before writing (D risks: last write wins)
  if (servers[id]) await eurus.saveSettings({ ...settings, mcpServers: { ...servers, [id]: { ...servers[id], disabled: !on } } })
}

export async function mcpTest(a: { id?: string }): Promise<Reply> {
  const id = String(a.id ?? '')
  const { eurus, servers } = await load()
  if (!servers[id]) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  const r = await eurus.mcpProbe({ ...servers[id], id })
  if (r.needsAuth) await deduceAuth(id) // so `connect` finds an OAuth server
  if (r.needsAuth) return fail('needs_auth', NEEDS_AUTH)
  if (r.error) return fail('unavailable', r.error)
  return { ok: true, id, tools: (r.tools ?? []).map((t) => ({ name: t.name, description: t.description })) }
}

export async function mcpEnable(a: { id?: string }): Promise<Reply> {
  const id = String(a.id ?? '')
  const { eurus, servers } = await load()
  if (!servers[id]) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  const entry = { ...servers[id], disabled: false }
  const r = await eurus.mcpProbe({ ...entry, id })
  if (r.needsAuth) await deduceAuth(id)
  if (r.needsAuth) return fail('needs_auth', NEEDS_AUTH)
  if (r.error) return fail('unavailable', r.error)
  await setActive(id, true)
  // Same shape bridge.rs puts in the room metadata: Eurus applies it with servers_from_client.
  return { ok: true, id, tools: (r.tools ?? []).map((t) => t.name), apply: { add: { id, ...entry } } }
}

/** `connect`: starts the OAuth sign-in of an app server; the browser opens on this Mac. When it
 *  ends the app tells Eurus (`oauthChanged`) and, if it is active for Eurus, its tools come. */
export async function mcpConnect(a: { id?: string }): Promise<Reply> {
  const id = String(a.id ?? '')
  const { eurus, servers } = await load()
  const entry = servers[id] as McpServerHttp | undefined
  if (!entry) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  if (entry.auth !== 'oauth') return fail('invalid', 'Este servidor no usa OAuth: el usuario lo cambia en Ajustes → MCP (Autenticación).')
  const st = await eurus.oauthConnect(id)
  return { ok: true, id, status: st.status, note: 'Se abrió el navegador del Mac: el usuario inicia sesión allí.' }
}

export async function mcpDisable(a: { id?: string }): Promise<Reply> {
  const id = String(a.id ?? '')
  const { servers } = await load()
  if (!servers[id]) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  await setActive(id, false)
  return { ok: true, id, activeForEurus: false, apply: { remove: id } }
}

export async function mcpRemove(a: { id?: string }): Promise<Reply> {
  const id = String(a.id ?? '')
  const { eurus, settings, servers } = await load()
  if (!servers[id]) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  const { [id]: _, ...rest } = servers
  await eurus.saveSettings({ ...settings, mcpServers: rest })
  return { ok: true, id, apply: { remove: id } }
}

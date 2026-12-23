// Eurus manages its own MCP servers in the app's settings (add-agent-mcp-management D1):
// the registry is `settings.mcpServers`, "active for Eurus" is `brainConfig.mcpServerIds`.
// Secrets never travel here: `add` has no env/headers, and replies show only their names.
import type { McpServerEntry, McpServerHttp } from '../types/api'

const ID = /^[a-z][a-z0-9_-]{0,63}$/
type Reply = Record<string, unknown>
const fail = (code: string, error: string): Reply => ({ ok: false, code, error })
const NEEDS_AUTH = 'Falta iniciar sesión (OAuth): usa la acción connect, o el usuario pulsa «Conectar» en Ajustes → MCP.'

const api = () => {
  if (!window.eurus) throw new Error('window.eurus no disponible')
  return window.eurus
}

/** `{id, ...entry}` without secret values: env and header names only. */
function describe(id: string, e: McpServerEntry, active: boolean): Reply {
  const http = 'type' in e && e.type === 'http'
  return {
    id,
    type: http ? 'http' : 'stdio',
    ...(http ? { url: (e as { url: string }).url } : { command: (e as { command: string }).command, args: (e as { args?: string[] }).args ?? [] }),
    envNames: Object.keys((!http && (e as { env?: Record<string, string> }).env) || {}),
    headerNames: Object.keys((http && (e as { headers?: Record<string, string> }).headers) || {}),
    ...(http && (e as McpServerHttp).auth === 'oauth' ? { auth: 'oauth' } : {}),
    activeForEurus: active,
    disabled: !!e.disabled,
  }
}

async function load() {
  const eurus = api()
  const [settings, brain] = await Promise.all([eurus.getSettings(), eurus.getBrainConfig()])
  return { eurus, settings, brain, servers: { ...(settings.mcpServers ?? {}) } as Record<string, McpServerEntry> }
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
  const { servers, brain } = await load()
  const active = new Set(brain.mcpServerIds ?? [])
  return { ok: true, servers: Object.entries(servers).map(([id, e]) => describe(id, e, active.has(id))) }
}

export async function mcpAdd(a: { id?: string; type?: string; command?: string; args?: unknown; url?: string; agentIds?: string[] }): Promise<Reply> {
  const id = String(a.id ?? '')
  if (!ID.test(id)) return fail('invalid', 'id: usa minúsculas, números, guiones o guiones bajos, empezando por letra')
  const { eurus, settings, servers } = await load()
  if (servers[id]) return fail('duplicate', 'id: ya existe en los MCPs de la aplicación')
  const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9_]/g, '_')
  if ((a.agentIds ?? []).some((x) => norm(x) === norm(id))) return fail('duplicate', 'id: ya existe en la configuración del agente')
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
  await eurus.saveSettings({ ...settings, mcpServers: { ...servers, [id]: entry } })
  return { ok: true, id, activeForEurus: false }
}

async function setActive(id: string, on: boolean) {
  const eurus = api()
  const brain = await eurus.getBrainConfig() // read right before writing (D risks: last write wins)
  const ids = (brain.mcpServerIds ?? []).filter((x) => x !== id)
  await eurus.setBrainConfig({ ...brain, mcpServerIds: on ? [...ids, id] : ids })
}

export async function mcpTest(a: { id?: string }): Promise<Reply> {
  const id = String(a.id ?? '')
  const { eurus, servers } = await load()
  if (!servers[id]) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  const r = await eurus.mcpProbe({ ...servers[id], id })
  if (r.needsAuth) return fail('needs_auth', NEEDS_AUTH)
  if (r.error) return fail('unavailable', r.error)
  return { ok: true, id, tools: (r.tools ?? []).map((t) => ({ name: t.name, description: t.description })) }
}

export async function mcpEnable(a: { id?: string }): Promise<Reply> {
  const id = String(a.id ?? '')
  const { eurus, servers } = await load()
  const entry = servers[id]
  if (!entry) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  const r = await eurus.mcpProbe({ ...entry, id })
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
  const { eurus, servers } = await load()
  if (!servers[id]) return fail('not_found', 'id: no existe en los MCPs de la aplicación')
  await setActive(id, false)
  const settings = await eurus.getSettings() // after setActive, so its brainConfig is kept
  const rest = { ...(settings.mcpServers ?? {}) }
  delete rest[id]
  await eurus.saveSettings({ ...settings, mcpServers: rest })
  return { ok: true, id, apply: { remove: id } }
}

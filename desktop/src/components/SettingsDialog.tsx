import { useState, useEffect, useCallback, useRef } from 'react'
import { X, Plus, Trash2, Pencil, FolderOpen } from 'lucide-react'
import { profileColor } from '../lib/agentColor'
import { freeId } from '../lib/freeId'
import { isHttpServer, targetOf, withDeducedAuth } from '../lib/mcpManage'
import { tabsFor } from '../lib/settingsSearch'
import HeaderSearch from './HeaderSearch'
import { rowLine, RowText } from './SettingsRow'
import AgentConfigEditor, { fetchConfig, NO_STATE, type EditorState } from './AgentConfigEditor'
import AgentSwitches from './AgentSwitches'
import McpStore from './McpStore'
import MemoryTab from './MemoryTab'
import SharedToolsSection from './SharedToolsSection'
import UpdatesTab from './UpdatesTab'
import VoiceAgentsSection from './VoiceAgentsSection'
import { EuHeader, EuSplit } from './EuWindow'
import Field from './Field'
import { Action, hintStyle, Section, Tab, Toggle } from './SettingsSection'
import RoutinesTab from './RoutinesTab'
import SoundsTab from './SoundsTab'
import Shortcuts from './Shortcuts'
import type { AgentProfile, AppearanceConfig, AppSettings, LauncherStatus, LiveKitConfig, LiveKitState, McpServerEntry, McpServerHttp, OAuthStatus, VoiceAgent } from '../types/api'

interface SettingsDialogProps {
  onClose: () => void
  onSaved: () => void
  inline?: boolean
  profilesOnly?: boolean
  onProfileActivated?: () => void
}

function newProfile(): AgentProfile {
  return { id: crypto.randomUUID(), name: '', command: '', args: [], env: {} }
}

function EnvEditor({
  env,
  onChange,
}: {
  env: Record<string, string>
  onChange: (env: Record<string, string>) => void
}) {
  const entries = Object.entries(env)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)', textTransform: 'uppercase', letterSpacing: '0.05em', fontWeight: 600 }}>
          Variables de entorno
        </label>
        <button
          type="button"
          onClick={() => onChange({ ...env, '': '' })}
          style={{ display: 'flex', alignItems: 'center', gap: '3px', fontSize: '10px', color: 'var(--color-fg-tertiary)', background: 'transparent', border: '0.5px solid rgb(var(--ink) / 0.14)', padding: '2px 8px', borderRadius: '4px', cursor: 'pointer' }}
        >
          <Plus size={9} strokeWidth={1.5} /> Agregar
        </button>
      </div>
      {entries.length === 0 && (
        <span style={{ fontSize: '10px', color: 'var(--color-fg-muted)', fontStyle: 'italic' }}>
          Sin variables de entorno
        </span>
      )}
      {entries.map(([key, value], i) => (
        <div key={i} style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <input
            value={key}
            onChange={(e) => {
              const next = { ...env }
              const val = next[key]
              delete next[key]
              next[e.target.value] = val
              onChange(next)
            }}
            placeholder="KEY"
            style={{ flex: 1, background: 'rgb(var(--ink) / 0.04)', border: '0.5px solid rgb(var(--ink) / 0.14)', borderRadius: '4px', padding: '4px 8px', fontSize: '11px', color: 'var(--color-fg-2)', fontFamily: 'monospace', outline: 'none' }}
          />
          <span style={{ color: 'var(--color-fg-muted)', fontSize: '10px' }}>=</span>
          <input
            value={value}
            onChange={(e) => onChange({ ...env, [key]: e.target.value })}
            placeholder="value"
            style={{ flex: 1, background: 'rgb(var(--ink) / 0.04)', border: '0.5px solid rgb(var(--ink) / 0.14)', borderRadius: '4px', padding: '4px 8px', fontSize: '11px', color: 'var(--color-fg-2)', fontFamily: 'monospace', outline: 'none' }}
          />
          <button
            type="button"
            onClick={() => {
              const next = { ...env }
              delete next[key]
              onChange(next)
            }}
            style={{ color: 'var(--color-fg-muted)', background: 'transparent', border: 'none', cursor: 'pointer', padding: '0 4px', display: 'flex' }}
          >
            <X size={11} strokeWidth={1.5} />
          </button>
        </div>
      ))}
    </div>
  )
}

function LiveKitEditor({
  config,
  onChange,
}: {
  config: LiveKitConfig
  onChange: (c: LiveKitConfig) => void
}) {
  // The orb owns the room; this tab shows its state and drives it.
  const [lk, setLk] = useState<LiveKitState>({ status: 'disconnected', error: null })
  useEffect(() => {
    window.eurus?.livekitGetStatus().then((s) => { if (s) setLk(s) })
    return window.eurus?.onLivekitStatus(setLk)
  }, [])
  // Server and voice agent as launcher.rs sees them (health every 2 s) and the last startup's steps.
  const [launch, setLaunch] = useState<LauncherStatus | null>(null)
  useEffect(() => {
    window.eurus?.launcherStatus().then(setLaunch)
    return window.eurus?.onLauncherLog(setLaunch)
  }, [])
  const room = (action: 'connect' | 'disconnect' | 'reconnect') => window.eurus?.livekitCommand(action)
  const launcher = (target: 'server' | 'agent', action: 'start' | 'restart' | 'stop') => window.eurus?.launcherCommand(target, action)
  const h = launch?.health
  const busy = !!launch?.running

  const field = (label: string, key: 'serverUrl' | 'apiKey' | 'apiSecret', placeholder: string, secret = false) => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
      <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)' }}>{label}</label>
      <input
        type={secret ? 'password' : 'text'}
        value={config[key]}
        onChange={(e) => onChange({ ...config, [key]: e.target.value })}
        placeholder={placeholder}
        style={{
          background: 'rgb(var(--ink) / 0.04)',
          border: '0.5px solid rgb(var(--ink) / 0.14)',
          borderRadius: '6px',
          padding: '8px 12px',
          fontSize: '12px',
          color: 'var(--color-fg-2)',
          outline: 'none',
          width: '100%',
          boxSizing: 'border-box',
          fontFamily: secret ? 'monospace' : 'inherit',
        }}
      />
    </div>
  )
  const btn = (label: string, onClick: () => void, title?: string) => (
    <Action key={label} disabled={busy} onClick={onClick} title={title}>{label}</Action>
  )
  const health = (up: boolean) => (busy ? 'connecting' : up ? 'connected' : 'error')

  const server = h?.server
  const serverState = !server ? '' : busy ? 'Arrancando…'
    : `${server.up ? 'Activo' : 'Detenido'} · ${!server.local ? 'remoto' : server.up && !server.ours ? 'iniciado fuera de la app' : 'local'}`
  const agent = h?.agent
  const agentState = !agent ? '' : !agent.name ? 'Ninguno elegido' : busy ? `${agent.name}: arrancando…`
    : `${agent.name}: ${agent.up ? 'activo' : 'detenido'}${agent.up && !agent.ours ? ' · iniciado fuera de la app' : ''}`
  const roomState = { connected: 'Conectada', connecting: 'Conectando…', disconnected: 'Desconectada', error: 'Sin conexión' }[lk.status]

  return (
    <Tab footer={
      <>
        {!!launch?.lines.length && (
          // Native disclosure: open by itself when the last startup failed.
          <details open={launch.failed} style={{ fontSize: '10px', color: 'var(--color-fg-muted)' }}>
            <summary style={{ cursor: 'pointer', color: launch.failed ? 'var(--color-danger)' : undefined }}>
              Último arranque{launch.failed ? ': con errores' : ''}
            </summary>
            <pre style={{
              margin: '6px 0 0', padding: '6px 8px', borderRadius: '6px', background: 'rgb(var(--ink) / 0.03)',
              lineHeight: 1.45, whiteSpace: 'pre-wrap', color: launch.failed ? 'var(--color-danger)' : undefined,
            }}>{launch.lines.join('\n')}</pre>
          </details>
        )}
        <button className="eu-text-btn" style={{ marginRight: 'auto', fontSize: 11 }} onClick={() => window.eurus?.showAppWindow('setup')}>Asistente de configuración</button>
      </>
    }>
      <Section key="server" title="Servidor LiveKit" dot={server ? health(server.up) : null} state={serverState} actions={server && [
        !server.up && server.local && btn('Iniciar', () => launcher('server', 'start')),
        server.up && server.ours && btn('Reiniciar', () => launcher('server', 'restart')),
        server.up && server.ours && btn('Detener', () => launcher('server', 'stop')),
      ]}>
        <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '11px', color: 'var(--color-fg-2)' }}>
          <input
            type="checkbox"
            checked={!!config.localServer}
            // The dev server's fixed keys; other machines use this one's address instead of localhost.
            onChange={(e) => onChange(e.target.checked
              ? { ...config, localServer: true, serverUrl: 'ws://localhost:7880', apiKey: 'devkey', apiSecret: 'secret' }
              : { ...config, localServer: false })}
          />
          Arrancar un servidor local (livekit-server --dev, una sola máquina o red local)
        </label>
        {field('Server URL', 'serverUrl', 'wss://tu-servidor.livekit.cloud')}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
          {field('API Key', 'apiKey', 'APIxxxxxxxx')}
          {field('API Secret', 'apiSecret', 'xxxxxxxxxxxxxxxx', true)}
        </div>
      </Section>
      <Section key="agent" title="Agente de voz" dot={agent?.name ? health(agent.up) : null} state={agentState} actions={agent?.name && [
        !agent.up && btn('Iniciar', () => launcher('agent', 'start')),
        agent.up && agent.ours && btn('Reiniciar', () => launcher('agent', 'restart')),
        agent.up && agent.ours && btn('Detener', () => launcher('agent', 'stop')),
      ]}>
        <VoiceAgentsEditor config={config} onChange={onChange} />
      </Section>
      <Section key="room" title="Conexión de la app" dot={lk.status} state={roomState} actions={lk.status === 'connected' ? [
        btn('Desconectar', () => room('disconnect')),
        btn('Reconectar', () => room('reconnect'), 'Sala nueva con la configuración guardada; la conversación sigue'),
      ] : lk.status !== 'connecting' && btn('Conectar', () => room('connect'))}>
        <span style={hintStyle}>
          {lk.error && lk.status !== 'connected' ? lk.error : 'La app entra a la sala y el agente de voz la atiende.'}
        </span>
      </Section>
      <SharedToolsSection />
    </Tab>
  )
}

// `uv run <first [project.scripts] entry> dev` when the folder has uv.lock (LiveKit's worker
// subcommand; `python agent.py dev` is LiveKit's template layout); '' otherwise, for the user to fill.
async function proposeCommand(cwd: string): Promise<string> {
  const read = (f: string) => window.eurus?.acpReadFile(`${cwd}/${f}`).catch(() => null) ?? Promise.resolve(null)
  if (!(await read('uv.lock'))) return ''
  const pyproject = (await read('pyproject.toml')) ?? ''
  const script = /\[project\.scripts\]\s*\n\s*["']?([\w.-]+)["']?\s*=/.exec(pyproject)?.[1]
  return script ? `uv run ${script} dev` : 'uv run python agent.py dev'
}

// Voice agents the app can launch (src-tauri/src/voice_agent.rs): the chosen one starts with the
// app and joins the room by its name. Applied on Guardar.
function VoiceAgentsEditor({ config, onChange }: { config: LiveKitConfig; onChange: (c: LiveKitConfig) => void }) {
  const agents = config.voiceAgents ?? []
  const set = (i: number, patch: Partial<VoiceAgent>) => {
    const next = agents.map((a, j) => (j === i ? { ...a, ...patch } : a))
    // Renaming the chosen agent keeps it chosen.
    const renamed = patch.name !== undefined && agents[i].name === config.agentName
    onChange({ ...config, voiceAgents: next, agentName: renamed ? patch.name! : config.agentName })
  }
  const remove = (i: number) => onChange({
    ...config,
    voiceAgents: agents.filter((_, j) => j !== i),
    agentName: agents[i].name === config.agentName ? '' : config.agentName,
  })
  const browse = async (i: number) => {
    const picked = await window.eurus?.acpSelectDirectory()
    if (picked) set(i, { cwd: picked })
  }
  // An agent is its project folder: named after it, started with uv when the project uses it.
  const addFromFolder = async () => {
    const cwd = await window.eurus?.acpSelectDirectory()
    if (!cwd) return
    const name = cwd.split('/').filter(Boolean).pop() ?? 'agente'
    const command = await proposeCommand(cwd)
    onChange({ ...config, voiceAgents: [...agents, { name, cwd, command }], agentName: config.agentName || name })
  }
  const input: React.CSSProperties = {
    background: 'rgb(var(--ink) / 0.04)', border: '0.5px solid rgb(var(--ink) / 0.14)', borderRadius: '6px',
    padding: '6px 10px', fontSize: '11px', color: 'var(--color-fg-2)', outline: 'none', minWidth: 0,
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
      <span style={{ fontSize: '10px', color: 'var(--color-fg-muted)' }}>El elegido se inicia con la app.</span>
      {agents.map((a, i) => (
        <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: '4px', padding: '6px', borderRadius: '6px', border: '0.5px solid rgb(var(--ink) / 0.08)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            <input
              type="radio"
              name="voice-agent"
              aria-label={`Usar ${a.name || 'este agente'}`}
              checked={!!a.name && a.name === config.agentName}
              onChange={() => onChange({ ...config, agentName: a.name })}
            />
            <input value={a.name} onChange={(e) => set(i, { name: e.target.value })} placeholder="nombre (p. ej. eurus)" style={{ ...input, flex: 1 }} />
            <button type="button" onClick={() => remove(i)} title="Quitar" style={{ color: 'var(--color-fg-muted)', background: 'transparent', border: 'none', cursor: 'pointer', display: 'flex' }}>
              <Trash2 size={12} strokeWidth={1.5} />
            </button>
          </div>
          <div style={{ display: 'flex', gap: '6px' }}>
            <input value={a.cwd} onChange={(e) => set(i, { cwd: e.target.value })} placeholder="carpeta (~/projects/eurus-agent)" style={{ ...input, flex: 1, fontFamily: 'monospace' }} />
            <button type="button" onClick={() => browse(i)} title="Examinar" style={{ ...input, cursor: 'pointer', display: 'flex', alignItems: 'center' }}>
              <FolderOpen size={12} strokeWidth={1.5} />
            </button>
          </div>
          <input value={a.command} onChange={(e) => set(i, { command: e.target.value })} placeholder="comando (uv run eurus dev)" style={{ ...input, fontFamily: 'monospace' }} />
        </div>
      ))}
      <button
        type="button"
        className="eu-text-btn"
        style={{ alignSelf: 'flex-start', fontSize: '11px', display: 'flex', alignItems: 'center', gap: '4px' }}
        onClick={addFromFolder}
      >
        <Plus size={11} strokeWidth={1.5} /> Añadir agente (elegir carpeta)
      </button>
    </div>
  )
}

const CONFIG_PLACEHOLDER_STDIO = `{
  "command": "npx",
  "args": ["-y", "some-mcp-server"],
  "env": { "KEY": "value" }
}`

const CONFIG_PLACEHOLDER_HTTP = `{
  "type": "http",
  "url": "http://localhost:9856"
}`

const OAUTH_LABEL: Record<OAuthStatus['status'], string> = {
  connected: 'Conectado',
  pending: 'Esperando al navegador',
  needs_auth: 'Necesita conexión',
  disconnected: 'Sin conectar',
}
const OAUTH_DOT: Record<OAuthStatus['status'], string> = { connected: 'connected', pending: 'connecting', needs_auth: 'error', disconnected: 'disconnected' }

/** Sign in for one OAuth server: status, Conectar / Reconectar / Desconectar and, while the
 *  browser is out, its URL to copy and a field for the redirect URL. Tokens stay in the app. */
function OAuthPanel({ id, status, clientId, onClientId, persist }: {
  id: string
  status: OAuthStatus | undefined
  clientId: string
  onClientId: (v: string) => void
  /** Saves the settings first: the app signs in with what is saved. */
  persist: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [pasted, setPasted] = useState('')
  const [copied, setCopied] = useState(false)
  const [typedSecret, setTypedSecret] = useState<string>()
  const state = status?.status ?? 'disconnected'
  const shownError = error ?? status?.error ?? null

  const connect = async () => {
    setBusy(true)
    setError(null)
    try {
      await persist()
      await window.eurus?.oauthConnect(id, typedSecret)
      setTypedSecret(undefined)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const paste = async () => {
    const r = await window.eurus?.oauthPaste(id, pasted)
    if (r?.ok) setPasted('')
    else setError('Esa URL no corresponde a un inicio de sesión en curso.')
  }
  const copy = () => {
    if (!status?.url) return
    navigator.clipboard.writeText(status.url).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1400) })
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 24 }}>
        <span className="eu-dot" data-state={OAUTH_DOT[state]} />
        <span style={{ flex: 1, fontSize: 12, color: 'var(--color-fg-2)' }} aria-live="polite">{OAUTH_LABEL[state]}</span>
        {state === 'connected' && (
          <button type="button" className="eu-text-btn" style={{ fontSize: 11 }} onClick={() => window.eurus?.oauthDisconnect(id)}>Desconectar</button>
        )}
        {state === 'pending' ? (
          <button type="button" className="eu-text-btn" style={{ fontSize: 11 }} onClick={() => window.eurus?.oauthDisconnect(id)}>Cancelar</button>
        ) : (
          <button type="button" className="eu-outline-btn" disabled={busy} onClick={connect}>
            {busy ? 'Abriendo…' : state === 'disconnected' ? 'Conectar' : 'Reconectar'}
          </button>
        )}
      </div>

      {state === 'pending' && status?.url && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <span style={hintStyle}>Termina de iniciar sesión en el navegador. Si no se abrió, copia el enlace; si al volver no llega aquí, pega la dirección a la que te llevó.</span>
          <div style={{ display: 'flex', gap: 6 }}>
            <input className="eu-field" readOnly value={status.url} aria-label="Enlace de inicio de sesión" style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11, color: 'var(--color-fg-muted)' }} onFocus={(e) => e.currentTarget.select()} />
            <button type="button" className="eu-outline-btn" style={{ height: 'auto' }} onClick={copy}>{copied ? 'Copiado' : 'Copiar'}</button>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <input className="eu-field" value={pasted} onChange={(e) => setPasted(e.target.value)} placeholder="http://127.0.0.1:…/callback?code=…" aria-label="Dirección de vuelta" style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11 }} />
            <button type="button" className="eu-outline-btn" style={{ height: 'auto' }} disabled={!pasted.trim()} onClick={paste}>Usar</button>
          </div>
        </div>
      )}

      {shownError && state !== 'pending' && <span role="alert" style={{ ...hintStyle, color: 'var(--color-danger)' }}>{shownError}</span>}

      <details>
        <summary style={{ ...hintStyle, cursor: 'pointer', width: 'fit-content' }}>Cliente registrado a mano</summary>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 8 }}>
          <Field label="client_id">
            <input className="eu-field" value={clientId} onChange={(e) => onClientId(e.target.value)} placeholder="Solo si el servidor no permite el registro automático" spellCheck={false} />
          </Field>
          <Field label="client_secret">
            <input className="eu-field" type="password" autoComplete="off" value={typedSecret ?? ''} onChange={(e) => setTypedSecret(e.target.value)} disabled={!clientId.trim()}
              placeholder={status?.hasSecret && typedSecret === undefined ? 'Guardado en el Llavero' : 'Solo si el servidor lo pide (Google)'} spellCheck={false} />
          </Field>
        </div>
      </details>
    </div>
  )
}

function McpServerItem({
  name,
  config,
  onUpdate,
  onRemove,
  onRename,
  oauth,
  persist,
  startOpen,
}: {
  name: string
  config: McpServerEntry
  onUpdate: (c: McpServerEntry) => void
  onRemove: () => void
  onRename: (newName: string) => void
  oauth: OAuthStatus | undefined
  persist: () => Promise<void>
  /** A server just added opens with its form. */
  startOpen?: boolean
}) {
  const [expanded, setExpanded] = useState(!!startOpen)
  const toText = (c: McpServerEntry) => {
    const { disabled: _, codeAgents: _c, ...rest } = c
    return JSON.stringify(rest, null, 2)
  }
  const [configText, setConfigText] = useState(() => toText(config))
  const [parseError, setParseError] = useState<string | null>(null)
  const [probing, setProbing] = useState(false)
  const [tools, setTools] = useState<{ name: string; description: string }[] | null>(null)
  const [probeError, setProbeError] = useState<string | null>(null)
  const enabled = !config.disabled
  const forAgents = !!config.codeAgents
  const isHttp = isHttpServer(config)
  const http = config as McpServerHttp
  const usesOAuth = isHttp && http.auth === 'oauth'

  // A change made outside the JSON (auth, client_id) rewrites the text too.
  const setConfig = (next: McpServerEntry) => {
    onUpdate(next)
    setConfigText(toText(next))
    setParseError(null)
  }

  const handleConfigChange = (text: string) => {
    setConfigText(text)
    try {
      const parsed = JSON.parse(text)
      setParseError(null)
      // A bare { url } is an http server: save the type so every reader agrees.
      if (parsed.url && !parsed.command && !parsed.type) parsed.type = 'http'
      onUpdate({ ...parsed, disabled: config.disabled, codeAgents: config.codeAgents })
    } catch (e) {
      setParseError((e as Error).message)
    }
  }

  const setAuth = (on: boolean) => {
    const { auth: _a, oauth: _o, ...rest } = http
    setConfig(on ? { ...rest, auth: 'oauth' } : rest)
  }
  const setClientId = (v: string) => {
    const { oauth: _o, ...rest } = http
    setConfig(v.trim() ? { ...rest, oauth: { ...http.oauth, clientId: v } } : rest)
  }

  const probe = async () => {
    setProbing(true)
    setProbeError(null)
    setTools(null)
    try {
      const { disabled: _, ...clean } = config as McpServerEntry & { disabled?: boolean }
      const result = await window.eurus?.mcpProbe({ ...clean, id: name, timeoutSecs: isHttp ? 10 : 60 })
      // A server that asks to sign in and has no token of its own uses OAuth: set it, don't ask.
      const deduced = result?.needsAuth ? withDeducedAuth(config, true) : config
      if (deduced !== config) setConfig(deduced)
      if (result?.needsAuth) setProbeError(usesOAuth ? 'Necesita conexión: pulsa Conectar.' : deduced !== config ? 'Este servidor usa OAuth: pulsa Conectar.' : 'El servidor pide iniciar sesión: elige OAuth en Autenticación.')
      else if (result?.error) setProbeError(result.error)
      else setTools(result?.tools || [])
    } catch (e) {
      setProbeError((e as Error).message)
    } finally {
      setProbing(false)
    }
  }

  // The row's one status word: sign-in state first, then the last probe.
  const oauthState = usesOAuth ? oauth?.status ?? 'disconnected' : null
  const status = probing ? 'probando…'
    : oauthState && oauthState !== 'connected' ? OAUTH_LABEL[oauthState]
    : probeError ? 'no responde'
    : tools ? `${tools.length} tools` : null

  return (
    <div style={{ ...rowLine, opacity: enabled ? 1 : 0.55, transition: 'opacity 0.2s' }}>
      <div
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '9px 2px', cursor: 'pointer' }}
        onClick={() => setExpanded(!expanded)}
        onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); setExpanded(!expanded) } }}
      >
        <Toggle on={enabled} onChange={() => { onUpdate({ ...config, disabled: enabled }); if (!enabled) probe() }} label={enabled ? 'Desactivar' : 'Activar'} />
        <RowText title={name || 'sin nombre'} target={targetOf(config) || 'sin configurar'}
          note={<span style={{ fontSize: 10, color: 'var(--color-fg-muted)', flexShrink: 0 }}>{isHttp ? (usesOAuth ? 'http · OAuth' : 'http') : 'stdio'}</span>} />
        {status && (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 10.5, flexShrink: 0, color: probeError && !oauthState ? 'var(--color-danger)' : 'var(--color-fg-muted)' }}
            title={probeError ?? tools?.map((t) => t.name).join(', ')}>
            {oauthState && oauthState !== 'connected' && <span className="eu-dot" data-state={OAUTH_DOT[oauthState]} style={{ width: 6, height: 6 }} />}
            {status}
          </span>
        )}
        <button
          type="button"
          disabled={!enabled}
          aria-pressed={forAgents}
          title={forAgents ? 'Los agentes de código lo reciben al abrir sesión; clic para quitárselo' : 'Dárselo también a los agentes de código'}
          onClick={(e) => { e.stopPropagation(); onUpdate({ ...config, codeAgents: !forAgents }) }}
          className="eu-tab"
          data-active={forAgents}
          style={{ height: 22, fontSize: 10.5, padding: '0 9px', borderRadius: 999, border: '0.5px solid rgb(var(--ink) / 0.14)', flexShrink: 0 }}>
          {forAgents && <span className="eu-dot" data-state="connected" style={{ width: 6, height: 6 }} />}Agentes de código
        </button>
        <button
          type="button"
          aria-label={`Quitar ${name}`}
          title="Quitar"
          className="eu-text-btn"
          onClick={(e) => { e.stopPropagation(); onRemove() }}
          style={{ display: 'flex', padding: 4 }}
        >
          <Trash2 size={12} strokeWidth={1.5} />
        </button>
      </div>

      {expanded && (
        <div style={{ padding: '2px 2px 14px 38px', display: 'flex', flexDirection: 'column', gap: 14 }}>
          <label className="eu-field-label">
            Nombre
            <input className="eu-field" value={name} onChange={(e) => onRename(e.target.value)} placeholder="ej. linear, notion" spellCheck={false} />
          </label>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ flex: 1, fontSize: 11, color: 'var(--color-fg-secondary)' }}>Tipo</span>
            <div className="eu-tabs" role="radiogroup" aria-label="Tipo de servidor">
              {([[false, 'Comando'], [true, 'URL']] as const).map(([url, label]) => (
                <button key={label} type="button" role="radio" aria-checked={isHttp === url} className="eu-tab" data-active={isHttp === url}
                  onClick={() => { if (isHttp !== url) setConfig(url ? { type: 'http', url: '', disabled: config.disabled, codeAgents: config.codeAgents } : { command: '', args: [], disabled: config.disabled, codeAgents: config.codeAgents }) }}>
                  {label}
                </button>
              ))}
            </div>
          </div>

          {isHttp ? (
            <label className="eu-field-label">
              URL
              <input className="eu-field" value={http.url ?? ''} onChange={(e) => setConfig({ ...http, type: 'http', url: e.target.value.trim() })}
                placeholder="https://mcp.linear.app/mcp" spellCheck={false} style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11.5 }} />
            </label>
          ) : (
            <span style={hintStyle}>Un programa local que se lanza con su comando; edítalo en la configuración de abajo. Para un servidor en internet (y OAuth) elige URL.</span>
          )}

          {isHttp && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ flex: 1, fontSize: 11, color: 'var(--color-fg-secondary)' }}>Autenticación</span>
                <div className="eu-tabs" role="radiogroup" aria-label="Autenticación">
                  {([[false, 'Ninguna'], [true, 'OAuth']] as const).map(([on, label]) => (
                    <button key={label} type="button" role="radio" aria-checked={usesOAuth === on} className="eu-tab" data-active={usesOAuth === on} onClick={() => setAuth(on)}>{label}</button>
                  ))}
                </div>
              </div>
              {usesOAuth ? (
                <OAuthPanel id={name} status={oauth} clientId={http.oauth?.clientId ?? ''} onClientId={setClientId} persist={persist} />
              ) : (
                <span style={hintStyle}>Para servidores que piden iniciar sesión (Linear, Notion, GitHub…) elige OAuth: la app abre el navegador y guarda el acceso en el Llavero.</span>
              )}
            </div>
          )}

          <label className="eu-field-label">
            Configuración (JSON)
            <textarea
              className="eu-field"
              value={configText}
              onChange={(e) => handleConfigChange(e.target.value)}
              placeholder={isHttp ? CONFIG_PLACEHOLDER_HTTP : CONFIG_PLACEHOLDER_STDIO}
              spellCheck={false}
              aria-invalid={!!parseError}
              style={{ fontFamily: 'ui-monospace, monospace', fontSize: 11, minHeight: 80, tabSize: 2 }}
            />
            {parseError && <span role="alert" style={{ ...hintStyle, color: 'var(--color-danger)' }}>{parseError}</span>}
          </label>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <button type="button" className="eu-outline-btn" onClick={probe} disabled={probing || !!parseError}>
                {probing ? 'Conectando…' : 'Ver tools'}
              </button>
              {probeError && <span role="alert" style={{ ...hintStyle, color: 'var(--color-danger)' }}>{probeError}</span>}
            </div>
            {tools && (tools.length === 0 ? <span style={hintStyle}>El servidor no publica herramientas.</span> : (
              <ul style={{ listStyle: 'none', margin: 0, padding: 0, display: 'flex', flexDirection: 'column' }}>
                {tools.map((t) => (
                  <li key={t.name} style={{ display: 'flex', gap: 8, padding: '4px 0', fontSize: 11, ...rowLine }}>
                    <span style={{ color: 'var(--color-fg-2)', fontFamily: 'ui-monospace, monospace', flexShrink: 0 }}>{t.name}</span>
                    {t.description && <span style={{ color: 'var(--color-fg-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={t.description}>{t.description}</span>}
                  </li>
                ))}
              </ul>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

interface McpInternalItem {
  stableId: string
  name: string
  config: McpServerEntry
}

function recordToItems(servers: Record<string, McpServerEntry>): McpInternalItem[] {
  return Object.entries(servers).map(([name, config]) => ({
    stableId: crypto.randomUUID(),
    name,
    config,
  }))
}

function itemsToRecord(items: McpInternalItem[]): Record<string, McpServerEntry> {
  const result: Record<string, McpServerEntry> = {}
  for (const item of items) result[item.name] = item.config
  return result
}

function McpServersEditor({
  servers,
  eurusTools,
  onEurusTools,
  onChange,
  onSave,
  openId,
}: {
  servers: Record<string, McpServerEntry>
  eurusTools: boolean
  onEurusTools: (on: boolean) => void
  onChange: (s: Record<string, McpServerEntry>) => void
  /** Signing in with OAuth needs the server saved. */
  onSave: () => Promise<unknown>
  openId?: string
}) {
  const [items, setItems] = useState<McpInternalItem[]>(() => recordToItems(servers))
  // Sign-in state of the OAuth servers (src-tauri/src/oauth.rs), kept fresh by `oauth:status`.
  const [oauth, setOauth] = useState<Record<string, OAuthStatus>>({})
  useEffect(() => {
    window.eurus?.oauthStatusAll().then((all) => setOauth(Object.fromEntries(all.map((x) => [x.id, x]))))
    return window.eurus?.onOAuthStatus((x) => setOauth((m) => ({ ...m, [x.id]: x })))
  }, [])

  // Sync from external changes (e.g. after save/reload), but preserve stable IDs where names match
  useEffect(() => {
    setItems((prev) => {
      const prevByName = new Map(prev.map((it) => [it.name, it]))
      return Object.entries(servers).map(([name, config]) => {
        const existing = prevByName.get(name)
        return existing ? { ...existing, config } : { stableId: crypto.randomUUID(), name, config }
      })
    })
  }, [servers])

  const emitChange = (next: McpInternalItem[]) => {
    setItems(next)
    onChange(itemsToRecord(next))
  }

  const [added, setAdded] = useState<string | null>(null)
  const add = () => {
    const name = freeId('new-server', (id) => items.some((it) => it.name === id))
    const stableId = crypto.randomUUID()
    setAdded(stableId)
    emitChange([...items, { stableId, name, config: { command: '', args: [] } }])
  }

  const remove = (stableId: string) => {
    emitChange(items.filter((it) => it.stableId !== stableId))
  }

  const update = (stableId: string, config: McpServerEntry) => {
    emitChange(items.map((it) => (it.stableId === stableId ? { ...it, config } : it)))
  }

  const rename = (stableId: string, newName: string) => {
    const item = items.find((it) => it.stableId === stableId)
    if (!item || !newName || newName === item.name) return
    emitChange(items.map((it) => (it.stableId === stableId ? { ...it, name: newName } : it)))
  }

  const active = items.filter((it) => !it.config.disabled).map((it) => it.name)
  return (
    <Tab>
      <Section key="servers" title="Servidores MCP" state={items.length ? `${active.length} de ${items.length} activos` : null}
        actions={<Action onClick={add}><Plus size={11} strokeWidth={1.5} /> Agregar</Action>}>
        <span style={hintStyle}>Los activos son para Eurus. Marca «Agentes de código» para dárselo también a ellos: lo reciben al abrir sesión.</span>
        {items.length === 0 && <span style={{ ...hintStyle, padding: '10px 0' }}>Aún no hay servidores. Agrega uno con su comando (stdio) o su URL (http).</span>}
        <div>
        {items.map((item) => (
          <McpServerItem
            key={item.stableId}
            startOpen={item.stableId === added || item.name === openId}
            name={item.name}
            config={item.config}
            onUpdate={(c) => update(item.stableId, c)}
            onRemove={() => remove(item.stableId)}
            onRename={(newName) => rename(item.stableId, newName)}
            oauth={oauth[item.name]}
            persist={async () => { await onSave() }}
          />
        ))}
        </div>
      </Section>
      <Section key="tools" title="Herramientas de Eurus para los agentes"
        actions={<Toggle on={eurusTools} onChange={onEurusTools} label="Dar las herramientas de Eurus a los agentes de código" />}>
        <span style={hintStyle}>Los agentes de código pueden mostrar imágenes, texto, diffs o vídeo en ventanas, pedirte confirmación, leer el portapapeles y hablar con otras sesiones. El cambio vale al abrir sesión.</span>
      </Section>
      <VoiceAgentsSection key="voice" />
      <EurusMcpSection key="eurus" fromApp={active} />
    </Tab>
  )
}

type EurusServer = { id: string; enabled: boolean; summary: string }

// Eurus's MCPs: its own from config.yaml (read only: the room may not choose what Eurus's
// machine runs) plus the app's active servers, sent in the room metadata.
function EurusMcpSection({ fromApp }: { fromApp: string[] }) {
  const [own, setOwn] = useState<EurusServer[] | null | 'loading'>('loading')
  useEffect(() => {
    fetchConfig().then((config) => {
      if (!config || typeof config === 'string') { setOwn(null); return }
      const byId = new Map<string, Record<string, unknown>>()
      for (const [path, v] of Object.entries(config.values)) {
        const m = path.match(/^mcp\.servers\.([^.]+)\.(.+)$/)
        if (m) byId.set(m[1], { ...byId.get(m[1]), [m[2]]: v })
      }
      setOwn([...byId].map(([id, f]) => ({
        id,
        enabled: f.enabled !== false,
        summary: targetOf(f),
      })))
    })
  }, [])

  const ownList = Array.isArray(own) ? own : []
  const ownOn = ownList.filter((s) => s.enabled).length
  const rowStyle: React.CSSProperties = { display: 'flex', alignItems: 'center', gap: 10, padding: '8px 2px', ...rowLine }
  const ownRow = (s: EurusServer) => (
    <div key={`own-${s.id}`} style={{ ...rowStyle, opacity: s.enabled ? 1 : 0.5 }}>
      <RowText title={s.id} target={s.summary} />
      <span style={{ fontSize: 10, color: 'var(--color-fg-muted)' }}>config.yaml</span>
      <span className="eu-dot" data-state={s.enabled ? 'connected' : 'disconnected'} title={s.enabled ? 'Activo' : 'Desactivado'} />
    </div>
  )
  return (
    <Section title="MCPs de Eurus" state={`${ownOn + fromApp.length} activos`}>
      <span style={hintStyle}>
        Los suyos, de su config.yaml (se cambian allí).
        {fromApp.length ? ` Además, de la app: ${fromApp.join(', ')} (se aplican al reconectar).` : ' Además, los que actives arriba.'}
      </span>
      {own === null && <span style={hintStyle}>Eurus no responde: no se ven los de su config.yaml.</span>}
      {ownList.filter((s) => s.enabled).map(ownRow)}
      {ownList.length > ownOn && (
        <details>
          <summary style={{ ...hintStyle, cursor: 'pointer' }}>{ownList.length - ownOn} desactivados en config.yaml</summary>
          <div style={{ marginTop: 6 }}>{ownList.filter((s) => !s.enabled).map(ownRow)}</div>
        </details>
      )}
    </Section>
  )
}

/** What Eurus gets of the app's servers: the active ones, whoever else has them. */
const eurusMcps = (servers: AppSettings['mcpServers']) =>
  JSON.stringify(Object.entries(servers ?? {}).filter(([, e]) => !e.disabled).map(([id, { disabled: _, codeAgents: _c, ...e }]) => [id, e]))

const VIBRANCY_OPTIONS: { value: AppearanceConfig['vibrancy']; label: string; hint: string }[] = [
  { value: 'under-window', label: 'Under-window', hint: 'Blur suave (default)' },
  { value: 'hud', label: 'HUD', hint: 'Saturado' },
  { value: 'fullscreen-ui', label: 'Fullscreen UI', hint: 'Sutil' },
  { value: 'sidebar', label: 'Sidebar', hint: 'Translúcido medio' },
  { value: 'popover', label: 'Popover', hint: 'Claro' },
  { value: 'menu', label: 'Menu', hint: 'Tipo barra de menú' },
  { value: 'header', label: 'Header', hint: 'Tipo cabecera' },
  { value: 'sheet', label: 'Sheet', hint: 'Tipo modal' },
  { value: 'window', label: 'Window', hint: 'Genérico' },
  { value: 'tooltip', label: 'Tooltip', hint: 'Muy translúcido' },
  { value: 'content', label: 'Content', hint: 'Para contenido' },
  { value: 'under-page', label: 'Under-page', hint: 'Tipo página' },
  { value: 'none', label: 'Ninguno', hint: 'Sin vibrancy nativa' },
]

function AppearanceEditor({
  value,
  onChange,
}: {
  value: AppearanceConfig
  onChange: (next: AppearanceConfig) => void
}) {
  const intensity = Math.max(0, Math.min(1, value.backgroundIntensity ?? 0.35))
  const noise = Math.max(0, Math.min(1, value.noiseIntensity ?? 0.25))
  const vibrancy = value.vibrancy ?? 'under-window'

  const inputStyle: React.CSSProperties = {
    background: 'rgb(var(--ink) / 0.04)',
    border: '0.5px solid rgb(var(--ink) / 0.14)',
    borderRadius: '8px',
    padding: '8px 12px',
    fontSize: '12px',
    color: 'var(--color-fg-2)',
    outline: 'none',
    width: '100%',
    boxSizing: 'border-box',
  }

  // A slider with its label and value on one line, then its hint.
  const slider = (label: string, v: number, set: (n: number) => void, hint: string, ends?: [string, string]) => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <label style={{ fontSize: '11px', color: 'var(--color-fg-2)', fontWeight: 500 }}>{label}</label>
        <span style={{ fontSize: '11px', color: 'var(--color-fg-muted)', fontFamily: 'ui-monospace, monospace', fontVariantNumeric: 'tabular-nums' }}>
          {Math.round(v * 100)}%
        </span>
      </div>
      <input type="range" min={0} max={1} step={0.05} value={v} onChange={(e) => set(parseFloat(e.target.value))}
        style={{ width: '100%', accentColor: 'rgb(var(--ink))', cursor: 'pointer' }} />
      {ends && (
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '9px', color: 'var(--color-fg-muted)' }}>
          <span>{ends[0]}</span>
          <span>{ends[1]}</span>
        </div>
      )}
      <span style={hintStyle}>{hint}</span>
    </div>
  )

  return (
    <Tab>
      <Section key="material" title="Material" state="Se aplica al instante">
        <select
          value={vibrancy}
          onChange={(e) => onChange({ ...value, vibrancy: e.target.value as AppearanceConfig['vibrancy'] })}
          style={{ ...inputStyle, appearance: 'none', cursor: 'pointer' }}
        >
          {VIBRANCY_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label} · {opt.hint}
            </option>
          ))}
        </select>
        <span style={hintStyle}>Blur nativo de macOS (vibrancy) por debajo del overlay. Cambia el tono base.</span>
      </Section>
      <Section key="background" title="Fondo">
        {slider('Intensidad', intensity, (n) => onChange({ ...value, backgroundIntensity: n }),
          'Opacidad de la capa de color (negra o blanca según el tema) encima del material.', ['Translúcido', 'Sólido'])}
        {slider('Grano', noise, (n) => onChange({ ...value, noiseIntensity: n }),
          'Ruido sutil sobre el blur, estilo cristal esmerilado. 0% lo desactiva.')}
      </Section>
    </Tab>
  )
}

const SECTIONS = [['eurus', 'Eurus'], ['memory', 'Memoria'], ['agents', 'Agentes de código'], ['mcp', 'MCP'], ['store', 'Tienda MCP'], ['routines', 'Rutinas'], ['voice', 'Conexión'], ['sounds', 'Sonidos'], ['appearance', 'Apariencia'], ['updates', 'Actualizaciones']] as const

export default function SettingsDialog({ onClose, onSaved, inline, profilesOnly, onProfileActivated }: SettingsDialogProps) {
  const [settings, _setSettings] = useState<AppSettings | null>(null)
  const settingsRef = useRef<AppSettings | null>(null)
  const setSettings = useCallback((s: AppSettings | null) => {
    settingsRef.current = s
    _setSettings(s)
  }, [])
  const [editingId, setEditingId] = useState<string | null>(null)
  const [openServer, setOpenServer] = useState<string>()
  const [storeQuery, setStoreQuery] = useState('')
  const [query, setQuery] = useState('') // the search of every tab but the store's
  const [saving, setSaving] = useState(false)
  type TabKey = (typeof SECTIONS)[number][0]
  const [activeTab, setActiveTab] = useState<TabKey>('eurus')
  // «Actualizar» next to Ajustes in the main window asks for a tab (hooks/useUpdate.ts → openSettings).
  useEffect(() => {
    const take = () => {
      const tab = localStorage.getItem('eurus.settingsTab') as TabKey | null
      if (!tab) return
      localStorage.removeItem('eurus.settingsTab')
      if (SECTIONS.some(([key]) => key === tab)) setActiveTab(tab)
    }
    take()
    window.addEventListener('storage', take)
    return () => window.removeEventListener('storage', take)
  }, [])
  // What is on disk, to mark tabs with unsaved changes.
  const [saved, setSaved] = useState<{ settings: AppSettings | null }>({ settings: null })
  // Saved but only read when Eurus opens a session: the MCPs it gets.
  const [reconnect, setReconnect] = useState<string[]>([])
  // The Eurus tab keeps its own draft: how it is, and how to save it.
  const [eurus, setEurus] = useState<EditorState>(NO_STATE)
  const saveEurus = useRef<(() => Promise<string | null>) | null>(null)
  const [restartSignal, setRestartSignal] = useState(0)
  const needs = (what: string) => setReconnect((r) => (r.includes(what) ? r : [...r, what]))

  useEffect(() => {
    window.eurus?.getSettings().then((s) => { setSettings(s); setSaved((v) => ({ ...v, settings: s })) })
  }, [])

  // Eurus manages its MCPs from a conversation (lib/mcpManage.ts): take its changes to the
  // registry; with unsaved edits of its own here, only the servers added meanwhile.
  const savedRef = useRef(saved)
  savedRef.current = saved
  useEffect(() => {
    const eq = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
    const sync = async () => {
      const s = await window.eurus?.getSettings()
      if (!s) return
      const v = savedRef.current
      const cur = settingsRef.current
      const known = v.settings?.mcpServers ?? {}
      const added = Object.fromEntries(Object.entries(s.mcpServers ?? {}).filter(([id]) => !(id in known)))
      if (cur) setSettings({ ...cur, mcpServers: eq(cur.mcpServers, v.settings?.mcpServers) ? s.mcpServers : { ...cur.mcpServers, ...added } })
      setSaved((w) => ({ ...w, settings: w.settings ? { ...w.settings, mcpServers: s.mcpServers } : s }))
    }
    const offs = [window.eurus?.onSettingsChanged(sync), window.eurus?.onConfigChanged(sync)]
    return () => offs.forEach((off) => off?.())
  }, [])

  const [savedOk, setSavedOk] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const saveAllRef = useRef<() => void>(() => {})
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 's') { e.preventDefault(); saveAllRef.current() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  /** Writes only `patch`: what is being edited elsewhere in the window waits for its Guardar. */
  const save = useCallback(
    async (patch: Partial<AppSettings>): Promise<boolean> => {
      setSaving(true)
      try {
        await window.eurus?.saveSettings(patch)
        const v = savedRef.current.settings
        if ('mcpServers' in patch && eurusMcps(v?.mcpServers) !== eurusMcps(patch.mcpServers)) needs('MCPs')
        if ('livekit' in patch) needs('Conexión')
        setSaved((s) => ({ settings: s.settings && { ...s.settings, ...patch } }))
        onSaved()
        return true
      } catch (err) {
        console.error('Error guardando settings:', err)
        return false
      } finally {
        setSaving(false)
      }
    },
    [onSaved],
  )

  if (!settings) return null

  const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
  const was = saved.settings
  const dirty: Record<string, boolean> = {
    agents: !!was && (!same(settings.profiles, was.profiles) || !same(settings.activeProfileId, was.activeProfileId)),
    voice: !!was && !same(settings.livekit, was.livekit),
    mcp: !!was && (!same(settings.mcpServers, was.mcpServers) || (settings.eurusTools !== false) !== (was.eurusTools !== false)),
    eurus: eurus.changes > 0,
  }
  const pendingAll = [...reconnect, ...eurus.pending]
  const applyNow = () => {
    setReconnect([])
    setRestartSignal((n) => n + 1) // the Eurus tab reconnects and waits for Eurus to answer
  }
  // One change or many, of any tab: Guardar takes them all.
  const unsaved = SECTIONS.filter(([key]) => dirty[key]).map(([, label]) => label)
  const badProfile = dirty.agents && settings.profiles.some((p) => !p.name.trim() || !p.command.trim())
  const busy = saving || eurus.saving
  const saveAll = async (restart = false) => {
    if (busy || !unsaved.length || badProfile) return
    setSaveError(null)
    const patch: Partial<AppSettings> = {
      ...(dirty.agents && { profiles: settings.profiles, activeProfileId: settings.activeProfileId }),
      ...(dirty.voice && { livekit: settings.livekit }),
      ...(dirty.mcp && { mcpServers: settings.mcpServers, eurusTools: settings.eurusTools !== false }),
    }
    if (Object.keys(patch).length && !(await save(patch))) return setSaveError('No se pudieron guardar los ajustes de la app.')
    const failed = dirty.eurus ? await saveEurus.current?.() : null
    if (failed) return setSaveError(failed)
    if (restart) applyNow()
    else { setSavedOk(true); setTimeout(() => setSavedOk(false), 2000) }
  }
  saveAllRef.current = saveAll

  const showServer = (id: string) => {
    setOpenServer(id)
    setActiveTab('mcp')
  }

  const editingProfile = editingId ? (settings.profiles.find((p) => p.id === editingId) ?? null) : null

  const updateProfile = (updated: AgentProfile) => {
    setSettings({ ...settings, profiles: settings.profiles.map((p) => (p.id === updated.id ? updated : p)) })
  }

  const addProfile = () => {
    const p = newProfile()
    setSettings({ ...settings, profiles: [...settings.profiles, p] })
    setEditingId(p.id)
  }

  const deleteProfile = (id: string) => {
    if (settings.profiles.length <= 1) return
    const next = {
      ...settings,
      profiles: settings.profiles.filter((p) => p.id !== id),
      activeProfileId: settings.activeProfileId === id ? settings.profiles[0].id : settings.activeProfileId,
    }
    if (editingId === id) setEditingId(null)
    setSettings(next)
    save({ profiles: next.profiles, activeProfileId: next.activeProfileId })
  }

  const setActive = async (id: string) => {
    setSettings({ ...settings, activeProfileId: id })
    await save({ profiles: settings.profiles, activeProfileId: id })
    onProfileActivated?.()
  }

  const inputStyle: React.CSSProperties = {
    background: 'rgb(var(--ink) / 0.04)',
    border: '0.5px solid rgb(var(--ink) / 0.14)',
    borderRadius: '8px',
    padding: '8px 12px',
    fontSize: '12px',
    color: 'var(--color-fg-2)',
    outline: 'none',
    width: '100%',
    boxSizing: 'border-box',
  }

  const shownTabs = tabsFor(query, SECTIONS, eurus.found ? ['eurus'] : [])
  const navItems = (
    <>
          {SECTIONS.filter(([key]) => shownTabs.includes(key)).map(([key, label]) => (
            <button
              key={key}
              onClick={() => setActiveTab(key)}
              className="eu-tab"
              data-active={activeTab === key}
              style={{ justifyContent: 'flex-start', fontWeight: 500 }}
              title={dirty[key] ? 'Cambios sin guardar' : undefined}
            >
              <span style={{ flex: 1, textAlign: 'left' }}>{label}</span>
              {dirty[key] && <span style={{ width: 5, height: 5, borderRadius: '50%', background: 'rgb(var(--ink))' }} />}
            </button>
          ))}
          {!shownTabs.length && <span style={hintStyle}>Nada coincide.</span>}
    </>
  )
  const body = (
    <div style={{ flex: 1, overflowY: 'auto', padding: inline ? '12px 16px' : '20px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
        {/* ── Tab: Agentes ── */}
        {(profilesOnly || activeTab === 'agents') && (
          <Tab>
            <Section key="profiles" title="Perfiles ACP"
              state={`${settings.profiles.length} · activo: ${settings.profiles.find((p) => p.id === settings.activeProfileId)?.name || '—'}`}
              actions={<Action onClick={addProfile}><Plus size={11} strokeWidth={1.5} /> Nuevo perfil</Action>}>
              <span style={hintStyle}>El activo es el que abre las sesiones nuevas. Clic en uno para activarlo.</span>
              {settings.profiles.map((profile) => {
                const isActive = profile.id === settings.activeProfileId
                const isEditing = editingId === profile.id
                return (
                  <div key={profile.id} style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                    <div
                      onClick={() => { if (!isActive) setActive(profile.id) }}
                      style={{
                        display: 'flex', alignItems: 'center', gap: '12px', padding: '8px 12px', borderRadius: '8px',
                        border: `0.5px solid ${isActive ? 'rgb(var(--ink) / 0.3)' : 'rgb(var(--ink) / 0.1)'}`,
                        background: isActive ? 'var(--color-surface-active)' : 'rgb(var(--ink) / 0.04)',
                        cursor: isActive ? 'default' : 'pointer', transition: 'border-color 0.15s, background 0.15s',
                      }}
                    >
                      {/* Its color (the dot panels show); the active one also gets a ring. */}
                      <div style={{ width: '8px', height: '8px', borderRadius: '50%', flexShrink: 0, background: profileColor(profile) ?? (isActive ? 'rgb(var(--ink))' : 'var(--color-fg-dim)'), boxShadow: isActive && profileColor(profile) ? '0 0 0 2px rgb(var(--ink) / 0.5)' : undefined }} />
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ fontSize: '12px', color: 'var(--color-fg-2)', fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {profile.name || 'Sin nombre'}
                        </div>
                        <div style={{ fontSize: '10px', color: 'var(--color-fg-placeholder)', fontFamily: 'monospace', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {profile.command} {profile.args.join(' ')}
                        </div>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexShrink: 0 }}>
                        <button
                          onClick={(e) => { e.stopPropagation(); setEditingId(isEditing ? null : profile.id) }}
                          title={isEditing ? 'Cerrar edición' : 'Editar'}
                          style={{ color: isEditing ? 'rgb(var(--ink))' : 'var(--color-fg-muted)', background: 'transparent', border: 'none', cursor: 'pointer', padding: '0 4px', display: 'flex', transition: 'color 0.15s' }}
                        >
                          <Pencil size={11} strokeWidth={1.5} />
                        </button>
                        {settings.profiles.length > 1 && (
                          <button
                            onClick={(e) => { e.stopPropagation(); deleteProfile(profile.id) }}
                            title="Eliminar"
                            style={{ color: 'var(--color-fg-muted)', background: 'transparent', border: 'none', cursor: 'pointer', padding: '0 4px', display: 'flex' }}
                          >
                            <Trash2 size={11} strokeWidth={1.5} />
                          </button>
                        )}
                      </div>
                    </div>
                    {/* The editor opens right under its profile. */}
                    {isEditing && editingProfile && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '10px', padding: '4px 0 8px 20px' }}>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                            <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)' }}>Nombre</label>
                            <input value={editingProfile.name} onChange={(e) => updateProfile({ ...editingProfile, name: e.target.value })} placeholder="ej. opencode, claude-code" style={inputStyle} />
                          </div>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                            <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)' }}>Comando</label>
                            <input value={editingProfile.command} onChange={(e) => updateProfile({ ...editingProfile, command: e.target.value })} placeholder="ej. opencode, /usr/local/bin/my-agent" style={{ ...inputStyle, fontFamily: 'monospace' }} />
                          </div>
                        </div>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                          <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)' }}>Argumentos (separados por espacio)</label>
                          <input value={editingProfile.args.join(' ')} onChange={(e) => updateProfile({ ...editingProfile, args: e.target.value.split(/\s+/).filter(Boolean) })} placeholder="ej. acp --verbose" style={{ ...inputStyle, fontFamily: 'monospace' }} />
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                          <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)' }}>Color</label>
                          <input
                            type="color"
                            value={profileColor(editingProfile) ?? '#ffffff'}
                            onChange={(e) => updateProfile({ ...editingProfile, color: e.target.value })}
                            title="El punto que identifica a este agente en sus paneles"
                            style={{ width: 28, height: 20, padding: 0, border: 'none', background: 'transparent', cursor: 'pointer' }}
                          />
                          {editingProfile.color && (
                            <Action onClick={() => { const { color: _, ...rest } = editingProfile; updateProfile(rest) }}>Por defecto</Action>
                          )}
                          <span style={hintStyle}>Con color, el encabezado de sus paneles no repite su nombre.</span>
                        </div>
                        <EnvEditor env={editingProfile.env} onChange={(env) => updateProfile({ ...editingProfile, env })} />
                      </div>
                    )}
                  </div>
                )
              })}
            </Section>
          </Tab>
        )}

        {/* ── Tab: LiveKit ── */}
        {activeTab === 'voice' && !profilesOnly && (
          <LiveKitEditor
            config={settings.livekit ?? { serverUrl: '', apiKey: '', apiSecret: '', agentName: '', voiceAgents: [] }}
            onChange={(livekit) => setSettings({ ...settings, livekit })}
          />
        )}

        {/* ── Tab: MCP ── */}
        {activeTab === 'mcp' && !profilesOnly && (
          <McpServersEditor
            servers={settings.mcpServers ?? {}}
            eurusTools={settings.eurusTools !== false}
            onEurusTools={(eurusTools) => setSettings({ ...settings, eurusTools })}
            onChange={(mcpServers) => setSettings({ ...settings, mcpServers })}
            onSave={() => save({ mcpServers: settingsRef.current?.mcpServers })}
            openId={openServer}
          />
        )}

        {activeTab === 'store' && !profilesOnly && (
          <McpStore query={storeQuery} servers={settings.mcpServers ?? {}} onOpen={showServer} />
        )}

        {/* ── Tab: Eurus: stays mounted, so its draft survives switching tabs ── */}
        {!profilesOnly && (
          <div style={{ display: activeTab === 'eurus' ? 'contents' : 'none' }}>
            {/* A search shows only the settings that match (the editor's list). */}
            <div style={{ display: query.trim() ? 'none' : 'contents' }}>
              <Shortcuts bar={settings.barShortcut ?? ''} voice={settings.voiceShortcut ?? ''} onChange={(key, accel) => setSettings({ ...settings, [key]: accel })} />
              {/* What Eurus also changes by voice, then the whole config (applied on the next session). */}
              <AgentSwitches inputStyle={inputStyle} />
            </div>
            <AgentConfigEditor
              inputStyle={inputStyle}
              onState={setEurus}
              saveRef={saveEurus}
              restartSignal={restartSignal}
              query={query}
            />
          </div>
        )}

        {activeTab === 'memory' && !profilesOnly && <MemoryTab inputStyle={inputStyle} onProjectsMoved={() => needs('Proyectos')} />}
        {activeTab === 'routines' && !profilesOnly && <RoutinesTab />}

        {activeTab === 'sounds' && !profilesOnly && <SoundsTab inputStyle={inputStyle} />}

        {activeTab === 'updates' && !profilesOnly && <UpdatesTab />}

        {/* ── Tab: Apariencia ── */}
        {activeTab === 'appearance' && !profilesOnly && (
          <AppearanceEditor
            value={settings.appearance ?? { backgroundIntensity: 0.35, noiseIntensity: 0.25, vibrancy: 'under-window' }}
            onChange={(appearance) => {
              setSettings({ ...settings, appearance })
              // Live save: appearance settings should apply immediately
              // without a "Save" click — the slider feels broken otherwise.
              save({ appearance })
            }}
          />
        )}
        </div>
  )

  // Always in view under the pane, whatever the scroll: what is unsaved in any tab, or saved and
  // waiting for a new session of Eurus.
  const error = unsaved.length ? (badProfile ? 'A un perfil le falta el nombre o el comando.' : saveError) : null
  const barText = error ?? (saving ? 'Guardando…' : eurus.result ?? (eurus.saving ? 'Guardando…'
    : unsaved.length ? `Sin guardar: ${unsaved.join(', ')}`
    : pendingAll.length ? `Guardado. Falta reiniciar Eurus para aplicar: ${pendingAll.join(' · ')}`
    : savedOk ? 'Guardado' : null))
  const restartTitle = 'Reconecta la sala: Eurus vuelve con la conversación actual'
  const saveBar = !profilesOnly && barText && (
    <div className="eu-save-bar">
      <span role={error ? 'alert' : 'status'} data-error={!!error || undefined} title={barText}>{barText}</span>
      {unsaved.length > 0 ? (
        <>
          <button className="eu-outline-btn" disabled={busy || badProfile} onClick={() => saveAll(true)} title={restartTitle}>Guardar y reiniciar</button>
          <button className="eu-primary" disabled={busy || badProfile} onClick={() => saveAll()} title="Guarda todos los cambios (⌘S)">Guardar</button>
        </>
      ) : pendingAll.length > 0 && !busy && (
        <button className="eu-primary" onClick={applyNow} title={restartTitle}>Reiniciar Eurus</button>
      )}
    </div>
  )

  const content = (
    <>
      {/* Header */}
      {!inline && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '14px 20px', borderBottom: '1px solid transparent', borderImage: 'var(--eu-line)', flexShrink: 0 }}>
          <span style={{ fontSize: '12px', fontWeight: 700, color: 'var(--color-fg-2)' }}>Configuracion del agente</span>
          <button onClick={onClose} style={{ background: 'transparent', border: 'none', color: 'var(--color-fg-muted)', cursor: 'pointer', display: 'flex' }}>
            <X size={14} strokeWidth={1.5} />
          </button>
        </div>
      )}

      <div style={{ display: 'flex', flex: 1, overflow: 'hidden' }}>
      {/* Sidebar tabs */}
      {!profilesOnly && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '2px', padding: '12px 8px', borderRight: '1px solid transparent', borderImage: 'var(--eu-line-y)', flexShrink: 0 }}>
          {navItems}
        </div>
      )}

      {body}
      </div>
    </>
  )

  if (inline) {
    // The settings window: sections in the sidebar, the open one as the pane's title.
    return (
      <EuSplit
        sideLabel="Secciones de ajustes"
        width={148}
        side={navItems}
        header={<EuHeader lights={false} title={SECTIONS.find(([key]) => key === activeTab)?.[1] ?? 'Ajustes'} subtitle="Ajustes">
          {activeTab === 'store'
            ? <HeaderSearch label="Buscar servidores MCP" value={storeQuery} onChange={setStoreQuery} />
            : <HeaderSearch label="Buscar en Ajustes" value={query} onChange={setQuery} />}
        </EuHeader>}
      >
        {body}
        {saveBar}
      </EuSplit>
    )
  }

  return (
    <div
      style={{ position: 'fixed', inset: 0, background: 'var(--color-overlay)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 100 }}
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        style={{
          border: '1px solid var(--color-edge)',
          borderRadius: '12px',
          background: 'var(--eu-glass), var(--color-surface)',
          boxShadow: 'var(--eu-shadow-lift)',
          width: '100%',
          maxWidth: '480px',
          maxHeight: '80vh',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
      >
        {content}
      </div>
    </div>
  )
}

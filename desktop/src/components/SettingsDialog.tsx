import { useState, useEffect, useCallback, useRef } from 'react'
import { getVersion } from '@tauri-apps/api/app'
import { X, Plus, Trash2, Pencil, FolderOpen } from 'lucide-react'
import { profileColor } from '../lib/agentColor'
import AgentConfigEditor, { fetchConfig } from './AgentConfigEditor'
import AgentSwitches from './AgentSwitches'
import SharedToolsSection from './SharedToolsSection'
import SessionsViewSetting from './SessionsViewSetting'
import { EuHeader, EuSplit } from './EuWindow'
import { Action, hintStyle, SaveButton, Section, Tab, Toggle } from './SettingsSection'
import type { AgentProfile, AppearanceConfig, AppSettings, BrainConfig, LauncherStatus, LiveKitConfig, LiveKitState, McpServerEntry, VoiceAgent } from '../types/api'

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
          style={{ display: 'flex', alignItems: 'center', gap: '3px', fontSize: '10px', color: 'var(--color-fg-tertiary)', background: 'transparent', border: '0.5px solid rgba(255,255,255,0.14)', padding: '2px 8px', borderRadius: '4px', cursor: 'pointer' }}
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
            style={{ flex: 1, background: 'rgba(255,255,255,0.04)', border: '0.5px solid rgba(255,255,255,0.14)', borderRadius: '4px', padding: '4px 8px', fontSize: '11px', color: 'var(--color-fg-2)', fontFamily: 'monospace', outline: 'none' }}
          />
          <span style={{ color: 'var(--color-fg-muted)', fontSize: '10px' }}>=</span>
          <input
            value={value}
            onChange={(e) => onChange({ ...env, [key]: e.target.value })}
            placeholder="value"
            style={{ flex: 1, background: 'rgba(255,255,255,0.04)', border: '0.5px solid rgba(255,255,255,0.14)', borderRadius: '4px', padding: '4px 8px', fontSize: '11px', color: 'var(--color-fg-2)', fontFamily: 'monospace', outline: 'none' }}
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
  onSave,
  saving,
  savedOk,
}: {
  config: LiveKitConfig
  onChange: (c: LiveKitConfig) => void
  onSave: () => void
  saving: boolean
  savedOk: boolean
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
          background: 'rgba(255,255,255,0.04)',
          border: '0.5px solid rgba(255,255,255,0.14)',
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
              margin: '6px 0 0', padding: '6px 8px', borderRadius: '6px', background: 'rgba(255,255,255,0.03)',
              lineHeight: 1.45, whiteSpace: 'pre-wrap', color: launch.failed ? 'var(--color-danger)' : undefined,
            }}>{launch.lines.join('\n')}</pre>
          </details>
        )}
        <button className="eu-text-btn" style={{ marginRight: 'auto', fontSize: 11 }} onClick={() => window.eurus?.showAppWindow('setup')}>Asistente de configuración</button>
        <SaveButton onClick={onSave} saving={saving} savedOk={savedOk} />
        {savedOk && lk.status === 'connected' && (
          <span style={{ ...hintStyle, alignSelf: 'flex-end' }}>Reconecta para usar la nueva configuración.</span>
        )}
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
      <UpdateSection />
      <SharedToolsSection />
    </Tab>
  )
}

// The app's version and «Buscar actualizaciones» (src-tauri/src/app/update.rs): a newer release
// shows its notice in the confirmation window.
function UpdateSection() {
  const [version, setVersion] = useState('')
  const [state, setState] = useState<'idle' | 'checking' | 'latest' | 'found' | 'error'>('idle')
  const [error, setError] = useState('')
  useEffect(() => { getVersion().then(setVersion, () => {}) }, [])
  const check = () => {
    setState('checking')
    window.eurus?.checkUpdate().then(
      (v) => setState(v ? 'found' : 'latest'),
      (e) => { setError(e.message); setState('error') },
    )
  }
  const label = { idle: version && `Versión ${version}`, checking: 'Buscando…', latest: `Versión ${version} · al día`, found: 'Hay una versión nueva', error: 'No se pudo buscar' }[state]
  return (
    <Section key="update" title="Actualizaciones" dot={state === 'latest' ? 'connected' : state === 'error' ? 'error' : null} state={label}
      actions={<Action disabled={state === 'checking'} onClick={check}>Buscar actualizaciones</Action>}>
      <span style={hintStyle}>{state === 'error' ? error : 'Eurus busca versiones nuevas al abrirse y te pregunta antes de instalarlas.'}</span>
    </Section>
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
    background: 'rgba(255,255,255,0.04)', border: '0.5px solid rgba(255,255,255,0.14)', borderRadius: '6px',
    padding: '6px 10px', fontSize: '11px', color: 'var(--color-fg-2)', outline: 'none', minWidth: 0,
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
      <span style={{ fontSize: '10px', color: 'var(--color-fg-muted)' }}>El elegido se inicia con la app.</span>
      {agents.map((a, i) => (
        <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: '4px', padding: '6px', borderRadius: '6px', border: '0.5px solid rgba(255,255,255,0.08)' }}>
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

function McpServerItem({
  name,
  config,
  onUpdate,
  onRemove,
  onRename,
  forEurus,
  onEurus,
  inputStyle,
}: {
  name: string
  config: McpServerEntry
  onUpdate: (c: McpServerEntry) => void
  onRemove: () => void
  onRename: (newName: string) => void
  /** Also sent to Eurus with each room. */
  forEurus: boolean
  onEurus: (on: boolean) => void
  inputStyle: React.CSSProperties
}) {
  const [expanded, setExpanded] = useState(false)
  const [configText, setConfigText] = useState(() => {
    const { disabled: _, ...rest } = config as McpServerEntry & { disabled?: boolean }
    return JSON.stringify(rest, null, 2)
  })
  const [parseError, setParseError] = useState<string | null>(null)
  const [probing, setProbing] = useState(false)
  const [tools, setTools] = useState<{ name: string; description: string }[] | null>(null)
  const [probeError, setProbeError] = useState<string | null>(null)
  const enabled = !config.disabled

  const handleConfigChange = (text: string) => {
    setConfigText(text)
    try {
      const parsed = JSON.parse(text)
      setParseError(null)
      // A bare { url } is an http server: save the type so every reader agrees.
      if (parsed.url && !parsed.command && !parsed.type) parsed.type = 'http'
      onUpdate({ ...parsed, disabled: config.disabled })
    } catch (e) {
      setParseError((e as Error).message)
    }
  }

  const handleToggle = () => {
    onUpdate({ ...config, disabled: enabled })
  }

  const probe = async () => {
    setProbing(true)
    setProbeError(null)
    setTools(null)
    try {
      const { disabled: _, ...clean } = config as McpServerEntry & { disabled?: boolean }
      const result = await window.eurus?.mcpProbe(clean)
      if (result?.error) {
        setProbeError(result.error)
      } else {
        setTools(result?.tools || [])
      }
    } catch (e) {
      setProbeError((e as Error).message)
    } finally {
      setProbing(false)
    }
  }

  const isHttp = ('type' in config && config.type === 'http') || ('url' in config && !('command' in config))

  return (
    <div style={{ borderRadius: '6px', border: '0.5px solid rgba(255,255,255,0.14)', background: 'rgba(255,255,255,0.04)', overflow: 'hidden' }}>
      <div
        style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '8px 10px', cursor: 'pointer' }}
        onClick={() => setExpanded(!expanded)}
      >
        <Toggle on={enabled} onChange={handleToggle} label={enabled ? 'Desactivar' : 'Activar'} />
        <span style={{ flex: 1, fontSize: '12px', color: 'var(--color-fg-2)', fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {name || 'sin nombre'}
        </span>
        <span style={{ fontSize: '9px', color: 'var(--color-fg-muted)', textTransform: 'uppercase', letterSpacing: '0.05em', background: 'rgba(255,255,255,0.072)', padding: '2px 6px', borderRadius: '3px' }}>
          {isHttp ? 'http' : 'stdio'}
        </span>
        <button
          type="button"
          disabled={!enabled}
          aria-pressed={forEurus}
          title={forEurus ? 'Eurus lo recibe con cada sala; clic para quitárselo' : 'Dárselo también a Eurus'}
          onClick={(e) => { e.stopPropagation(); onEurus(!forEurus); if (!forEurus) probe() }}
          style={{
            display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: '10px', padding: '2px 8px', borderRadius: '10px',
            border: `0.5px solid ${forEurus ? 'rgba(255,255,255,0.5)' : 'rgba(255,255,255,0.14)'}`,
            background: forEurus ? 'rgba(255,255,255,0.12)' : 'transparent',
            color: forEurus ? 'var(--color-fg-2)' : 'var(--color-fg-muted)', opacity: enabled ? 1 : 0.4,
          }}>
          {forEurus && <span className="eu-dot" data-state="connected" />}Eurus
        </button>
        {(probing || tools || probeError) && (
          <span style={{ fontSize: '10px', color: probeError ? 'var(--color-danger)' : 'var(--color-fg-muted)' }} title={probeError ?? tools?.map((t) => t.name).join(', ')}>
            {probing ? 'probando…' : probeError ? 'no responde' : `${tools!.length} tools`}
          </span>
        )}
        <button
          onClick={(e) => { e.stopPropagation(); onRemove() }}
          style={{ color: 'var(--color-fg-muted)', background: 'transparent', border: 'none', cursor: 'pointer', padding: '0 4px', display: 'flex' }}
        >
          <Trash2 size={11} strokeWidth={1.5} />
        </button>
      </div>

      {expanded && (
        <div style={{ padding: '0 10px 10px', display: 'flex', flexDirection: 'column', gap: '8px', borderTop: '0.5px solid rgba(255,255,255,0.1)' }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', marginTop: '8px' }}>
            <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)' }}>Nombre</label>
            <input
              value={name}
              onChange={(e) => onRename(e.target.value)}
              placeholder="ej. neovim, my-server"
              style={inputStyle}
            />
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
            <label style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)' }}>Configuracion (JSON)</label>
            <textarea
              value={configText}
              onChange={(e) => handleConfigChange(e.target.value)}
              placeholder={isHttp ? CONFIG_PLACEHOLDER_HTTP : CONFIG_PLACEHOLDER_STDIO}
              spellCheck={false}
              style={{
                ...inputStyle,
                fontFamily: 'monospace', fontSize: '11px', resize: 'vertical', minHeight: '80px',
                lineHeight: '1.5', tabSize: 2,
                borderColor: parseError ? 'var(--color-danger)' : undefined,
              }}
            />
            {parseError && <span style={{ fontSize: '10px', color: 'var(--color-danger)' }}>{parseError}</span>}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <button
              onClick={probe}
              disabled={probing || !!parseError}
              style={{
                padding: '4px 12px', fontSize: '11px', fontWeight: 600, borderRadius: '6px', border: '0.5px solid rgba(255,255,255,0.14)', cursor: probing || parseError ? 'not-allowed' : 'pointer',
                background: 'transparent', color: '#fff', opacity: probing || parseError ? 0.4 : 1,
              }}
            >
              {probing ? 'Conectando...' : 'Ver tools'}
            </button>
            {probeError && <span style={{ fontSize: '10px', color: 'var(--color-danger)' }}>{probeError}</span>}
          </div>

          {tools && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
              <span style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)', fontWeight: 600 }}>{tools.length} tool{tools.length !== 1 ? 's' : ''}</span>
              {tools.map((t) => (
                <div key={t.name} style={{ display: 'flex', gap: '6px', padding: '4px 8px', borderRadius: '4px', background: 'rgba(255,255,255,0.072)', fontSize: '11px' }}>
                  <span style={{ color: 'var(--color-fg-2)', fontFamily: 'monospace', fontWeight: 600, flexShrink: 0 }}>{t.name}</span>
                  {t.description && <span style={{ color: 'var(--color-fg-muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{t.description}</span>}
                </div>
              ))}
            </div>
          )}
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
  eurusIds,
  onEurusIds,
  onChange,
  onSave,
  saving,
  savedOk,
  inputStyle,
}: {
  servers: Record<string, McpServerEntry>
  /** App servers that travel to Eurus with each room (`brainConfig.mcpServerIds`). */
  eurusIds: string[]
  onEurusIds: (ids: string[]) => void
  onChange: (s: Record<string, McpServerEntry>) => void
  onSave: () => void
  saving: boolean
  savedOk: boolean
  inputStyle: React.CSSProperties
}) {
  const [items, setItems] = useState<McpInternalItem[]>(() => recordToItems(servers))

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

  const add = (forEurus = false) => {
    let key = 'new-server'
    let i = 1
    const names = new Set(items.map((it) => it.name))
    while (names.has(key)) { key = `new-server-${i++}` }
    emitChange([...items, { stableId: crypto.randomUUID(), name: key, config: { command: '', args: [] } }])
    if (forEurus) onEurusIds([...eurusIds, key])
  }

  const remove = (stableId: string) => {
    const name = items.find((it) => it.stableId === stableId)?.name
    emitChange(items.filter((it) => it.stableId !== stableId))
    if (name && eurusIds.includes(name)) onEurusIds(eurusIds.filter((id) => id !== name))
  }

  const update = (stableId: string, config: McpServerEntry) => {
    emitChange(items.map((it) => (it.stableId === stableId ? { ...it, config } : it)))
  }

  const rename = (stableId: string, newName: string) => {
    const item = items.find((it) => it.stableId === stableId)
    if (!item || !newName || newName === item.name) return
    emitChange(items.map((it) => (it.stableId === stableId ? { ...it, name: newName } : it)))
    // The selection is by name: it follows the rename.
    if (eurusIds.includes(item.name)) onEurusIds(eurusIds.map((id) => (id === item.name ? newName : id)))
  }

  const active = items.filter((it) => !it.config.disabled).length
  return (
    <Tab footer={<SaveButton onClick={onSave} saving={saving} savedOk={savedOk} />}>
      <Section key="servers" title="Servidores MCP" state={items.length ? `${active} de ${items.length} activos` : null}
        actions={<Action onClick={() => add()}><Plus size={11} strokeWidth={1.5} /> Agregar</Action>}>
        <span style={hintStyle}>Los agentes de código los reciben al abrir sesión; el MCP de Eurus (UI) va siempre. Marca «Eurus» para dárselo también a Eurus.</span>
        {items.map((item) => (
          <McpServerItem
            key={item.stableId}
            name={item.name}
            config={item.config}
            onUpdate={(c) => update(item.stableId, c)}
            onRemove={() => remove(item.stableId)}
            onRename={(newName) => rename(item.stableId, newName)}
            forEurus={eurusIds.includes(item.name)}
            onEurus={(on) => onEurusIds(on ? [...eurusIds, item.name] : eurusIds.filter((id) => id !== item.name))}
            inputStyle={inputStyle}
          />
        ))}
      </Section>
      <EurusMcpSection key="eurus" fromApp={items.filter((it) => eurusIds.includes(it.name)).map((it) => it.name)} onAdd={() => add(true)} />
    </Tab>
  )
}

type EurusServer = { id: string; enabled: boolean; summary: string }

// Eurus's MCPs: its own from config.yaml (read only: the room may not choose what Eurus's
// machine runs) plus the app's servers chosen here, sent in the room metadata.
function EurusMcpSection({ fromApp, onAdd }: { fromApp: string[]; onAdd: () => void }) {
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
        summary: String(f.url ?? [f.command, ...(Array.isArray(f.args) ? f.args : [])].filter(Boolean).join(' ')),
      })))
    })
  }, [])

  const ownList = Array.isArray(own) ? own : []
  const ownOn = ownList.filter((s) => s.enabled).length
  const rowStyle: React.CSSProperties = { display: 'flex', alignItems: 'center', gap: 8, padding: '6px 10px', border: '0.5px solid rgba(255,255,255,0.1)', borderRadius: 6 }
  const text = (id: string, summary: string) => (
    <div style={{ flex: 1, minWidth: 0 }}>
      <div style={{ fontSize: 11, color: 'var(--color-fg-2)', fontWeight: 600 }}>{id}</div>
      <div style={{ fontSize: 10, color: 'var(--color-fg-placeholder)', fontFamily: 'monospace', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{summary}</div>
    </div>
  )
  const ownRow = (s: EurusServer) => (
    <div key={`own-${s.id}`} style={{ ...rowStyle, opacity: s.enabled ? 1 : 0.5 }}>
      {text(s.id, s.summary)}
      <span style={{ fontSize: 9, padding: '1px 6px', borderRadius: 4, border: '0.5px solid rgba(255,255,255,0.14)', color: 'var(--color-fg-muted)' }}>config.yaml</span>
      <span className="eu-dot" data-state={s.enabled ? 'connected' : 'disconnected'} title={s.enabled ? 'Activo' : 'Desactivado'} />
    </div>
  )
  return (
    <Section title="MCPs de Eurus" state={`${ownOn + fromApp.length} activos`}
      actions={<Action onClick={onAdd} title="Nuevo servidor en la lista de arriba, ya marcado para Eurus"><Plus size={11} strokeWidth={1.5} /> Agregar</Action>}>
      <span style={hintStyle}>
        Los suyos, de su config.yaml (se cambian allí).
        {fromApp.length ? ` Además, de la app: ${fromApp.join(', ')} (se aplican al reconectar).` : ' Para darle uno de la app, márcalo «Eurus» arriba.'}
      </span>
      {own === null && <span style={hintStyle}>Eurus no responde: no se ven los de su config.yaml.</span>}
      {ownList.filter((s) => s.enabled).map(ownRow)}
      {ownList.length > ownOn && (
        <details>
          <summary style={{ ...hintStyle, cursor: 'pointer' }}>{ownList.length - ownOn} desactivados en config.yaml</summary>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 6 }}>{ownList.filter((s) => !s.enabled).map(ownRow)}</div>
        </details>
      )}
    </Section>
  )
}

const EMPTY_BRAIN: BrainConfig = { acpProfileId: null, modelId: null, cwd: null, mcpServerIds: [] }

const VIBRANCY_OPTIONS: { value: AppearanceConfig['vibrancy']; label: string; hint: string }[] = [
  { value: 'under-window', label: 'Under-window', hint: 'Blur suave (default)' },
  { value: 'hud', label: 'HUD', hint: 'Oscuro y saturado' },
  { value: 'fullscreen-ui', label: 'Fullscreen UI', hint: 'Sutil oscuro' },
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
    background: 'rgba(255,255,255,0.04)',
    border: '0.5px solid rgba(255,255,255,0.14)',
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
        style={{ width: '100%', accentColor: '#fff', cursor: 'pointer' }} />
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
          'Opacidad del overlay oscuro encima del material.', ['Translúcido', 'Sólido'])}
        {slider('Grano', noise, (n) => onChange({ ...value, noiseIntensity: n }),
          'Ruido sutil sobre el blur, estilo cristal esmerilado. 0% lo desactiva.')}
      </Section>
    </Tab>
  )
}

const SECTIONS = [['eurus', 'Eurus'], ['agents', 'Agentes de código'], ['mcp', 'MCP'], ['voice', 'Conexión'], ['appearance', 'Apariencia']] as const

export default function SettingsDialog({ onClose, onSaved, inline, profilesOnly, onProfileActivated }: SettingsDialogProps) {
  const [settings, _setSettings] = useState<AppSettings | null>(null)
  const settingsRef = useRef<AppSettings | null>(null)
  const setSettings = useCallback((s: AppSettings | null) => {
    settingsRef.current = s
    _setSettings(s)
  }, [])
  const [editingId, setEditingId] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [activeTab, setActiveTab] = useState<'agents' | 'voice' | 'mcp' | 'eurus' | 'appearance'>('eurus')
  const [brainConfig, setBrainConfig] = useState<BrainConfig>(EMPTY_BRAIN)
  const brainConfigRef = useRef(brainConfig)
  brainConfigRef.current = brainConfig
  // What is on disk, to mark tabs with unsaved changes.
  const [saved, setSaved] = useState<{ settings: AppSettings | null; brain: BrainConfig }>({ settings: null, brain: EMPTY_BRAIN })
  // Saved but only read when Eurus opens a session: the brain and the MCPs it gets.
  const [reconnect, setReconnect] = useState<string[]>([])
  const [eurusPending, setEurusPending] = useState<string[]>([])
  const [eurusDirty, setEurusDirty] = useState(false)
  const [restartSignal, setRestartSignal] = useState(0)
  const needs = (what: string) => setReconnect((r) => (r.includes(what) ? r : [...r, what]))

  useEffect(() => {
    window.eurus?.getSettings().then((s) => { setSettings(s); setSaved((v) => ({ ...v, settings: s })) })
    window.eurus?.getBrainConfig?.()
      .then((value) => { const b = { ...EMPTY_BRAIN, ...(value || {}) }; setBrainConfig(b); setSaved((v) => ({ ...v, brain: b })) })
      .catch(() => {})
  }, [])

  // Eurus manages its MCPs from a conversation (lib/mcpManage.ts): take its changes to the
  // registry and the Eurus selection, unless this window has unsaved edits of its own there.
  const savedRef = useRef(saved)
  savedRef.current = saved
  useEffect(() => {
    const eq = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
    const sync = async () => {
      const [s, b] = await Promise.all([window.eurus?.getSettings(), window.eurus?.getBrainConfig?.()])
      if (!s) return
      const v = savedRef.current
      const ids = b?.mcpServerIds ?? []
      const cur = settingsRef.current
      if (cur && eq(cur.mcpServers, v.settings?.mcpServers)) setSettings({ ...cur, mcpServers: s.mcpServers })
      setBrainConfig((cur) => (eq(cur.mcpServerIds, v.brain.mcpServerIds) ? { ...cur, mcpServerIds: ids } : cur))
      setSaved((w) => ({
        settings: w.settings ? { ...w.settings, mcpServers: s.mcpServers } : s,
        brain: { ...w.brain, mcpServerIds: ids },
      }))
    }
    const offs = [window.eurus?.onSettingsChanged(sync), window.eurus?.onConfigChanged(sync)]
    return () => offs.forEach((off) => off?.())
  }, [])

  const [savedOk, setSavedOk] = useState(false)

  const save = useCallback(
    async (next: AppSettings) => {
      setSaving(true)
      setSavedOk(false)
      try {
        // brainConfig has its own channel; the snapshot's copy is stale and would overwrite it.
        const { brainConfig: _, ...rest } = next
        await window.eurus?.saveSettings(rest as AppSettings)
        setSettings(next)
        setSaved((v) => {
          const selected = brainConfigRef.current.mcpServerIds ?? []
          if (selected.some((id) => JSON.stringify(v.settings?.mcpServers?.[id]) !== JSON.stringify(next.mcpServers?.[id]))) needs('MCPs')
          return { ...v, settings: next }
        })
        setSavedOk(true)
        setTimeout(() => setSavedOk(false), 2000)
        onSaved()
      } catch (err) {
        console.error('Error guardando settings:', err)
      } finally {
        setSaving(false)
      }
    },
    [onSaved],
  )

  const saveBrain = async () => {
    const b = brainConfigRef.current
    await window.eurus?.setBrainConfig?.(b)
    setSaved((v) => {
      const { mcpServerIds: a, ...restA } = v.brain
      const { mcpServerIds: c, ...restC } = b
      if (JSON.stringify(a ?? []) !== JSON.stringify(c ?? [])) needs('MCPs')
      if (JSON.stringify(restA) !== JSON.stringify(restC)) needs('cerebro')
      return { ...v, brain: b }
    })
  }

  if (!settings) return null

  const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
  const was = saved.settings
  const { mcpServerIds: brainMcps, ...brainRest } = brainConfig
  const { mcpServerIds: savedMcps, ...savedRest } = saved.brain
  const dirty: Record<string, boolean> = {
    agents: !!was && (!same(settings.profiles, was.profiles) || !same(settings.activeProfileId, was.activeProfileId)),
    voice: !!was && !same(settings.livekit, was.livekit),
    mcp: (!!was && !same(settings.mcpServers, was.mcpServers)) || !same(brainMcps, savedMcps),
    eurus: eurusDirty || !same(brainRest, savedRest),
  }
  const pendingAll = [...reconnect, ...eurusPending]
  const applyNow = () => {
    setReconnect([])
    setRestartSignal((n) => n + 1) // the Eurus tab reconnects and waits for Eurus to answer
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
    save(next)
  }

  const setActive = async (id: string) => {
    await save({ ...settings, activeProfileId: id })
    onProfileActivated?.()
  }

  const inputStyle: React.CSSProperties = {
    background: 'rgba(255,255,255,0.04)',
    border: '0.5px solid rgba(255,255,255,0.14)',
    borderRadius: '8px',
    padding: '8px 12px',
    fontSize: '12px',
    color: 'var(--color-fg-2)',
    outline: 'none',
    width: '100%',
    boxSizing: 'border-box',
  }

  const navItems = (
    <>
          {SECTIONS.map(([key, label]) => (
            <button
              key={key}
              onClick={() => setActiveTab(key)}
              className="eu-tab"
              data-active={activeTab === key}
              style={{ justifyContent: 'flex-start', fontWeight: 500 }}
              title={dirty[key] ? 'Cambios sin guardar' : undefined}
            >
              <span style={{ flex: 1, textAlign: 'left' }}>{label}</span>
              {dirty[key] && <span style={{ width: 5, height: 5, borderRadius: '50%', background: '#fff' }} />}
            </button>
          ))}
    </>
  )
  const body = (
    <div style={{ flex: 1, overflowY: 'auto', padding: inline ? '12px 16px' : '20px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
        {/* One place for everything saved that Eurus reads only when it opens a session. */}
        {!profilesOnly && pendingAll.length > 0 && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 12px', borderRadius: 8, border: '0.5px solid rgba(255,255,255,0.2)', background: 'rgba(255,255,255,0.06)' }}>
            <span className="eu-dot" data-state="connecting" />
            <span style={{ flex: 1, fontSize: 11, color: 'var(--color-fg-2)' }}>
              Guardado, falta una nueva sesión de Eurus: {pendingAll.join(' · ')}
            </span>
            <Action onClick={applyNow} title="Reconecta la sala: Eurus vuelve con la conversación actual">Aplicar ahora</Action>
          </div>
        )}
        {/* ── Tab: Agentes ── */}
        {(profilesOnly || activeTab === 'agents') && (
          <Tab>
            {!profilesOnly && <SessionsViewSetting key="sessions" />}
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
                        border: `0.5px solid ${isActive ? 'rgba(255,255,255,0.3)' : 'rgba(255,255,255,0.1)'}`,
                        background: isActive ? 'rgba(255,255,255,0.1)' : 'rgba(255,255,255,0.04)',
                        cursor: isActive ? 'default' : 'pointer', transition: 'border-color 0.15s, background 0.15s',
                      }}
                    >
                      {/* Its color (the dot panels show); the active one also gets a ring. */}
                      <div style={{ width: '8px', height: '8px', borderRadius: '50%', flexShrink: 0, background: profileColor(profile) ?? (isActive ? '#fff' : 'var(--color-fg-dim)'), boxShadow: isActive && profileColor(profile) ? '0 0 0 2px rgba(255,255,255,0.5)' : undefined }} />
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
                          style={{ color: isEditing ? '#fff' : 'var(--color-fg-muted)', background: 'transparent', border: 'none', cursor: 'pointer', padding: '0 4px', display: 'flex', transition: 'color 0.15s' }}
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
                        <SaveButton onClick={() => save(settings)} saving={saving}
                          disabled={!editingProfile.name.trim() || !editingProfile.command.trim()} />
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
            onSave={() => { if (settingsRef.current) save(settingsRef.current) }}
            saving={saving}
            savedOk={savedOk}
          />
        )}

        {/* ── Tab: MCP ── */}
        {activeTab === 'mcp' && !profilesOnly && (
          <McpServersEditor
            servers={settings.mcpServers ?? {}}
            eurusIds={brainConfig.mcpServerIds ?? []}
            onEurusIds={(mcpServerIds) => setBrainConfig((b) => ({ ...b, mcpServerIds }))}
            onChange={(mcpServers) => setSettings({ ...settings, mcpServers })}
            onSave={async () => {
              if (settingsRef.current) await save(settingsRef.current)
              await saveBrain()
            }}
            saving={saving}
            savedOk={savedOk}
            inputStyle={inputStyle}
          />
        )}

        {/* ── Tab: Eurus: stays mounted, so its draft survives switching tabs ── */}
        {!profilesOnly && (
          <div style={{ display: activeTab === 'eurus' ? 'contents' : 'none' }}>
            {/* What Eurus also changes by voice, then the whole config (applied on the next session). */}
            <AgentSwitches inputStyle={inputStyle} />
            <AgentConfigEditor
              inputStyle={inputStyle}
              onDirty={setEurusDirty}
              onPending={setEurusPending}
              restartSignal={restartSignal}
            />
          </div>
        )}

        {/* ── Tab: Apariencia ── */}
        {activeTab === 'appearance' && !profilesOnly && (
          <AppearanceEditor
            value={settings.appearance ?? { backgroundIntensity: 0.35, noiseIntensity: 0.25, vibrancy: 'under-window' }}
            onChange={(appearance) => {
              const next = { ...settings, appearance }
              setSettings(next)
              // Live save: appearance settings should apply immediately
              // without a "Save" click — the slider feels broken otherwise.
              save(next)
            }}
          />
        )}
        </div>
  )

  const content = (
    <>
      {/* Header */}
      {!inline && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '14px 20px', borderBottom: '1px solid var(--color-edge-faint)', flexShrink: 0 }}>
          <span style={{ fontSize: '12px', fontWeight: 700, color: 'var(--color-fg-2)' }}>Configuracion del agente</span>
          <button onClick={onClose} style={{ background: 'transparent', border: 'none', color: 'var(--color-fg-muted)', cursor: 'pointer', display: 'flex' }}>
            <X size={14} strokeWidth={1.5} />
          </button>
        </div>
      )}

      <div style={{ display: 'flex', flex: 1, overflow: 'hidden' }}>
      {/* Sidebar tabs */}
      {!profilesOnly && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '2px', padding: '12px 8px', borderRight: '0.5px solid rgba(255,255,255,0.1)', flexShrink: 0 }}>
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
        header={<EuHeader lights={false} title={SECTIONS.find(([key]) => key === activeTab)?.[1] ?? 'Ajustes'} subtitle="Ajustes" />}
      >
        {body}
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
          boxShadow: '0 2px 4px rgba(0,0,0,0.4), 0 12px 32px rgba(0,0,0,0.5), 0 32px 64px rgba(0,0,0,0.3)',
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

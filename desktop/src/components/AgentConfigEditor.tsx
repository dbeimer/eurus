import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import { Action, hintStyle, Section, Tab, Toggle } from './SettingsSection'
import type { AcpOptionState } from '../types/api'

// Pestaña "Eurus" de Ajustes: formulario generado del esquema que publica Eurus
// (eurus-agent/docs/agent-config.md). Eurus valida; aquí solo se pinta y se envía lo cambiado.

type Field = {
  path: string
  type: 'text' | 'number' | 'integer' | 'boolean' | 'choice' | 'list'
  section: string
  description: string
  apply: 'live' | 'session'
  readonly: boolean
  choices?: (string | number)[]
  min?: number
  max?: number
  /** Only used when every path holds its value: the engine it configures, the mode it needs. */
  when?: Record<string, string | number | boolean>
}
type Value = string | number | boolean | string[] | null
export type Config = {
  schema: Field[]
  values: Record<string, Value>
  origin: Record<string, 'file' | 'client' | 'default'>
  credentials: { name: string; set: boolean; required: boolean }[]
  pendingRestart: string[]
}
type Page = Config & { next: number | null }
type SetReply =
  | { ok: true; applied: string[]; pendingRestart: string[] }
  | { ok: false; error: string; setting: string; message?: string }

// The voice brain's session in the ACP host (`eurus-agent/eurus/adapters/livekit/acp_llm.py`).
const ACP_LLM = 'eurus-llm'
type Choice = { id: string; name: string }

const sameValue = (a: Value | undefined, b: Value | undefined) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)

// null: no agent in the room. string: why the call failed (shown to the user).
export async function fetchConfig(): Promise<Config | null | string> {
  const rpc = window.eurus?.agentRpc
  if (!rpc) return 'la ventana no expone agentRpc (reinicia la app)'
  const config: Config = { schema: [], values: {}, origin: {}, credentials: [], pendingRestart: [] }
  let offset: number | null = 0
  while (offset !== null) {
    const page = (await rpc('getAgentConfig', { offset })) as (Page & { rpcError?: string; message?: string }) | null
    if (!page) return null
    if (page.rpcError) return page.rpcError
    if (!Array.isArray(page.schema)) return page.message ?? 'respuesta inesperada de Eurus'
    config.schema.push(...page.schema.filter((f: Field) => !ELSEWHERE.has(f.path)))
    Object.assign(config.values, page.values)
    Object.assign(config.origin, page.origin)
    config.credentials = page.credentials
    config.pendingRestart = page.pendingRestart
    offset = page.next ?? null
  }
  return config
}

const tagStyle: React.CSSProperties = { fontSize: '9px', padding: '1px 6px', borderRadius: '4px', border: '0.5px solid rgb(var(--ink) / 0.14)', color: 'var(--color-fg-muted)', whiteSpace: 'nowrap' }

// Set elsewhere, with its own control: which tools tool search publishes always is chosen per
// tool in «Contexto en vivo» → Tools («directa» / «búsqueda»), not typed as a list.
const ELSEWHERE = new Set(['tool_search.core'])

// Sections used often; the rest of the agent's settings fold under «Avanzado».
const COMMON = ['Turnos', 'Activación', 'Búsqueda de tools']

export default function AgentConfigEditor({ inputStyle, brain, onDirty, onPending, restartSignal = 0 }: {
  inputStyle: React.CSSProperties
  /** The brain's section (app-side settings), saved with the same Guardar. */
  brain?: { node: React.ReactNode; dirty: boolean; save: () => Promise<void> }
  onDirty?: (dirty: boolean) => void
  /** Saved settings in use that wait for a new session, by name. */
  onPending?: (names: string[]) => void
  /** Bumped by Settings' «Aplicar ahora»: reconnect and wait for Eurus. */
  restartSignal?: number
}) {
  const [config, setConfig] = useState<Config | null | 'loading'>('loading')
  const [failure, setFailure] = useState<string | null>(null)
  const [draft, setDraft] = useState<Record<string, Value>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [result, setResult] = useState<string | null>(null)
  // Engine shown per selector; showing one doesn't choose it.
  const [viewing, setViewing] = useState<Record<string, Value>>({})
  // With `llm_provider: acp`: the ACP profiles and the live options of the brain's session.
  const [acp, setAcp] = useState<{ profiles: string[]; options: AcpOptionState | null }>({ profiles: [], options: null })

  const loadAcp = useCallback(async () => {
    const [settings, live] = await Promise.all([
      window.eurus?.getSettings().catch(() => null),
      window.eurus?.acpGetSessionOptions(ACP_LLM).catch(() => null),
    ])
    setAcp({ profiles: settings?.profiles.map((p) => p.name) ?? [], options: live?.options ?? null })
  }, [])

  const load = useCallback(async () => {
    loadAcp()
    const fetched = await fetchConfig()
    setFailure(typeof fetched === 'string' ? fetched : null)
    setConfig(typeof fetched === 'string' ? null : fetched)
    setDraft({})
    setErrors({})
  }, [loadAcp])
  useEffect(() => { load() }, [load])

  // Eurus joins the fresh room a few seconds after the restart: ask until it answers.
  const restartAgent = async () => {
    setSaving(true)
    setResult('Reiniciando Eurus…')
    window.eurus?.livekitCommand('reconnect')
    try {
      for (let i = 0; i < 20; i++) {
        await new Promise((r) => setTimeout(r, 1000))
        const fetched = await fetchConfig()
        if (fetched && typeof fetched === 'object' && !fetched.pendingRestart.length) {
          setConfig(fetched)
          setResult('Eurus reiniciado')
          return
        }
      }
      setResult('Eurus no volvió a responder')
    } finally {
      setSaving(false)
    }
  }
  useEffect(() => {
    if (restartSignal) restartAgent()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [restartSignal])

  // Reported upwards (dirty dot, pending banner) after each render; computed below.
  const out = useRef({ dirty: false, pending: [] as string[] })
  const told = useRef({ dirty: false, pending: '' })
  useEffect(() => {
    const { dirty, pending } = out.current
    if (told.current.dirty !== dirty) { told.current.dirty = dirty; onDirty?.(dirty) }
    const key = pending.join('|')
    if (told.current.pending !== key) { told.current.pending = key; onPending?.(pending) }
  })

  const sections = useMemo(() => {
    if (!config || config === 'loading') return []
    const order: string[] = []
    const by: Record<string, Field[]> = {}
    for (const f of config.schema) {
      // Keys neither in config.yaml nor with a default have nothing to show, except an
      // engine's (`when`): every engine stays configurable, chosen or not.
      if (!(f.path in config.values) && (!f.when || f.readonly)) continue
      if (f.path.startsWith('mcp.')) continue // shown in the MCP tab, as «MCPs de Eurus»
      // Read-only paths (model files, caches, a voice's file, which follows the voice) are
      // config.yaml's business: a locked box adds nothing here.
      if (f.readonly) continue
      if (!by[f.section]) { by[f.section] = []; order.push(f.section) }
      by[f.section].push(f)
    }
    return order.map((name) => [name, by[name]] as const)
  }, [config])

  // Without Eurus, the brain (app-side) still saves.
  const brainFooter = brain && (
    <button className="eu-primary" style={{ height: 28, fontSize: '12px', alignSelf: 'flex-end' }} disabled={saving || !brain.dirty}
      onClick={async () => { setSaving(true); try { await brain.save() } finally { setSaving(false) } }}>
      {saving ? 'Guardando...' : 'Guardar'}
    </button>
  )

  if (config === 'loading' || !config) out.current = { dirty: false, pending: [] }
  if (config === 'loading') {
    return <Tab footer={brainFooter}><Section title="Eurus" dot="connecting" state="Consultando…" />{brain?.node}</Tab>
  }
  if (!config) {
    return (
      <Tab footer={brainFooter}>
        <Section title="Eurus" dot="error" state={failure ? 'No respondió' : 'No conectado'} actions={<Action onClick={load}>Reintentar</Action>}>
          <span style={hintStyle}>{failure ?? 'Abre la voz para que Eurus entre en la sala; si ya está, puede que esta versión no admita configuración remota.'}</span>
        </Section>
        {brain?.node}
      </Tab>
    )
  }

  const value = (path: string): Value => (path in draft ? draft[path] : (config.values[path] ?? null))
  const changes = Object.fromEntries(Object.entries(draft).filter(([p, v]) => !sameValue(v, config.values[p])))
  const configDirty = Object.keys(changes).length > 0
  const dirty = configDirty || !!brain?.dirty

  const saveAll = async () => {
    if (brain?.dirty) await brain.save()
    if (configDirty) await send(changes)
  }
  const send = async (payload: Record<string, Value>) => {
    setSaving(true)
    setResult(null)
    try {
      const reply = (await window.eurus?.agentRpc('setAgentConfig', { changes: payload })) as SetReply | null
      if (!reply) { setConfig(null); return }
      if (!reply.ok) {
        setErrors({ [reply.setting]: reply.message ?? reply.error })
        return
      }
      // What waits for a restart is shown from `pendingRestart`; only live changes are news here.
      setResult(reply.pendingRestart.length ? null : `Aplicado: ${reply.applied.length}`)
      await load()
    } finally {
      setSaving(false)
    }
  }

  const isAcp = value('pipeline.llm_provider') === 'acp'
  // The models are the open session's: shown while its profile is the saved one.
  const acpChoices = (f: Field): Choice[] | null => {
    if (!isAcp) return null
    if (f.path === 'pipeline.acp.profile' && acp.profiles.length) return acp.profiles.map((n) => ({ id: n, name: n }))
    const models = acp.options?.models?.availableModels ?? []
    if (f.path === 'pipeline.llm_model' && models.length && !('pipeline.acp.profile' in changes)) {
      return [{ id: '', name: 'El del perfil' }, ...models.map((m) => ({ id: m.modelId, name: m.name }))]
    }
    return null
  }

  const control = (f: Field, extra?: React.CSSProperties) => {
    const v = value(f.path)
    const disabled = f.readonly || saving
    const set = (next: Value) => setDraft({ ...draft, [f.path]: next })
    const style = { ...inputStyle, opacity: disabled ? 0.5 : 1, ...extra }
    const live = acpChoices(f)
    if (live) {
      const current = String(v ?? '')
      return (
        <select value={current} disabled={disabled} style={{ ...style, appearance: 'none', cursor: 'pointer' }}
          onChange={(e) => set(e.target.value || null)}>
          {!live.some((c) => c.id === current) && <option value={current}>{current || '—'}</option>}
          {live.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      )
    }
    if (f.type === 'boolean') {
      return <Toggle on={v === true} onChange={set} disabled={disabled} label={f.path} />
    }
    if (f.type === 'choice') {
      return (
        <select value={String(v ?? '')} disabled={disabled} style={{ ...style, appearance: 'none', cursor: 'pointer' }}
          onChange={(e) => set(f.choices?.find((c) => String(c) === e.target.value) ?? e.target.value)}>
          {v === null && <option value="">—</option>}
          {f.choices?.map((c) => <option key={String(c)} value={String(c)}>{String(c)}</option>)}
        </select>
      )
    }
    if (f.type === 'number' || f.type === 'integer') {
      return (
        <input type="number" value={v === null ? '' : String(v)} disabled={disabled} min={f.min} max={f.max} step={f.type === 'integer' ? 1 : 'any'} style={style}
          onChange={(e) => {
            const n = f.type === 'integer' ? parseInt(e.target.value, 10) : parseFloat(e.target.value)
            set(Number.isFinite(n) ? n : e.target.value)
          }} />
      )
    }
    if (f.type === 'list') {
      return <input value={Array.isArray(v) ? v.join(', ') : ''} disabled={disabled} placeholder="separados por comas" style={style}
        onChange={(e) => set(e.target.value.split(',').map((s) => s.trim()).filter(Boolean))} />
    }
    return <input value={v === null ? '' : String(v)} disabled={disabled} style={style} onChange={(e) => set(e.target.value)} />
  }

  // Mode, effort and agent of the brain's session: applied at once, like an ACP panel's menu.
  const setLive = async (configId: string, next: string) => {
    const r = await window.eurus?.acpSetSessionOption(ACP_LLM, configId, next).catch((e) => ({ error: String(e), options: null }))
    if (r?.error) setResult(r.error)
    else if (r?.options) setAcp((a) => ({ ...a, options: { ...a.options, ...r.options } as AcpOptionState }))
  }
  const liveOptions = ([['mode', 'Modo'], ['effort', 'Esfuerzo'], ['agent', 'Agente']] as const).flatMap(([id, name]) => {
    const o = acp.options?.[id]
    if (!o || !o.available.length) return []
    return [(
      <div key={`acp-${id}`} style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <label style={{ fontSize: '11px', color: 'var(--color-fg-2)', flex: 1 }} title={`${ACP_LLM} · ${id}`}>{name} (sesión activa)</label>
          <span style={tagStyle}>al instante</span>
        </div>
        <select value={o.current ?? ''} disabled={saving} style={{ ...inputStyle, appearance: 'none', cursor: 'pointer' }}
          onChange={(e) => setLive(id, e.target.value)}>
          {o.current === null && <option value="">—</option>}
          {o.available.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
      </div>
    )]
  })
  const acpRows = isAcp && config.values['pipeline.llm_provider'] === 'acp' && (
    liveOptions.length ? <>{liveOptions}</> : (
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span style={{ ...hintStyle, flex: 1 }}>La sesión del agente aún no está abierta: Eurus la abre al arrancar.</span>
        <Action onClick={loadAcp}>Actualizar</Action>
      </div>
    )
  )

  const credsSet = config.credentials.filter((c) => c.set).length
  const credsMissing = config.credentials.some((c) => c.required && !c.set)
  // A field is in use when its engine/mode is the chosen one (counting unsaved choices).
  const unmet = (f: Field) => Object.entries(f.when ?? {}).filter(([p, v]) => value(p) !== v)
  const inUse = (f: Field) => unmet(f).length === 0
  // Settings others depend on (mode, engine, on/off) lead their section. Providers are
  // strips too, so every stage reads the same.
  const selectors = new Set(config.schema.flatMap((f) => Object.keys(f.when ?? {})))
  const isStrip = (f: Field) => f.type === 'choice' && (selectors.has(f.path) || f.path.endsWith('_provider'))
  const shown = (p: string) => viewing[p] ?? value(p)
  // A setting of an unused engine doesn't need a restart.
  const pendingInUse = config.pendingRestart.filter((p) => { const f = config.schema.find((x) => x.path === p); return !f || inUse(f) })
  const label = (p: string) => config.schema.find((f) => f.path === p)?.description.replace(/\.$/, '') ?? p
  out.current = { dirty: configDirty, pending: pendingInUse.map(label) }

  const reset = (f: Field) => config.origin[f.path] === 'client' && !f.readonly && (
    <button className="eu-ghost" style={{ width: 22, height: 22 }} title="Restablecer al valor de config.yaml" disabled={saving} onClick={() => send({ [f.path]: null })}>
      <RotateCcw size={11} strokeWidth={1.5} />
    </button>
  )
  // Only what is worth a look: waiting for a restart, applied at once among restart ones,
  // changed from here (with its reset). Where the value comes from is in the tooltip.
  const tags = (f: Field, mixed = false) => <>
    {pendingInUse.includes(f.path) && <span style={{ ...tagStyle, color: 'rgb(var(--ink))' }}>reinicio pendiente</span>}
    {mixed && f.apply === 'live' && <span style={tagStyle}>al instante</span>}
    {config.origin[f.path] === 'client' && !f.readonly && <span style={tagStyle} title="Cambiado desde aquí; config.yaml tiene otro valor">cambiado</span>}
    {reset(f)}
  </>
  const originText = (f: Field) => `${f.path} · ${({ client: 'cambiado aquí', file: 'config.yaml', default: 'por defecto' } as const)[config.origin[f.path] ?? 'default']}`
  const row = (f: Field, mixed = false) => (
    // The description names the setting; the key is in the tooltip. Booleans: the switch on its line.
    <div key={f.path} style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
        <label style={{ fontSize: '11px', color: 'var(--color-fg-2)', flex: 1, minWidth: 0 }} title={originText(f)}>
          {f.description.replace(/\.$/, '')}
        </label>
        {tags(f, mixed)}
        {f.type === 'boolean' && control(f)}
      </div>
      {f.type !== 'boolean' && control(f)}
      {errors[f.path] && <span style={{ fontSize: '10px', color: 'var(--color-danger)' }}>{errors[f.path]}</span>}
    </div>
  )
  // Every option side by side, scrolling sideways; the chosen one is marked and the one shown
  // is highlighted. Showing another lets you configure it; «Usar» chooses it.
  const strip = (f: Field) => {
    const chosen = value(f.path)
    const view = shown(f.path)
    const set = (next: Value) => setDraft({ ...draft, [f.path]: next })
    return (
      <div key={f.path} style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <span style={{ ...hintStyle, flex: 1 }} title={originText(f)}>{f.description}</span>
          {tags(f)}
        </div>
        <div style={{ display: 'flex', gap: '6px', overflowX: 'auto', paddingBottom: 2, scrollbarWidth: 'thin' }}>
          {f.choices?.map((c) => {
            const active = c === chosen
            return (
              <button key={String(c)} type="button" disabled={saving} onClick={() => setViewing({ ...viewing, [f.path]: c })}
                style={{
                  flexShrink: 0, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 2, padding: '6px 10px', borderRadius: 8,
                  border: `0.5px solid ${c === view ? 'rgb(var(--ink) / 0.45)' : 'rgb(var(--ink) / 0.1)'}`,
                  background: c === view ? 'rgb(var(--ink) / 0.08)' : 'transparent', color: 'var(--color-fg-2)', fontSize: 11,
                }}>
                <span style={{ fontFamily: 'monospace' }}>{String(c)}</span>
                <span style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 9, color: active ? 'var(--color-fg-2)' : 'var(--color-fg-muted)' }}>
                  {active && <span className="eu-dot" data-state="connected" />}
                  {active ? (c === config.values[f.path] ? 'activo' : 'activo · sin guardar') : '\u00a0'}
                </span>
              </button>
            )
          })}
        </div>
        {view !== chosen && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ ...hintStyle, flex: 1 }}>Viendo {String(view)}; el activo es {String(chosen)}.</span>
            <Action onClick={() => set(view)} disabled={f.readonly || saving}>Usar {String(view)}</Action>
          </div>
        )}
        {errors[f.path] && <span style={{ fontSize: '10px', color: 'var(--color-danger)' }}>{errors[f.path]}</span>}
      </div>
    )
  }
  const body = (fields: Field[]) => {
    const local = new Set(fields.map((f) => f.path))
    // Conditions on this section's own selectors pick what is shown (the engine you look at).
    const visible = (f: Field) => Object.entries(f.when ?? {}).every(([p, v]) => !local.has(p) || shown(p) === v)
    const heads = fields.filter((f) => selectors.has(f.path) && f.type === 'boolean')
    const mixed = new Set(fields.map((f) => f.apply)).size > 1
    return {
      heads,
      rows: fields.filter((f) => !heads.includes(f) && visible(f)).map((f) => (isStrip(f) ? strip(f) : row(f, mixed))),
      waiting: fields.some((f) => pendingInUse.includes(f.path)),
      when: mixed ? null : fields[0].apply === 'live' ? 'Al instante' : 'Al reiniciar',
    }
  }
  const section = (name: string, fields: Field[]) => {
    const { heads, rows, waiting, when } = body(fields)
    return (
      <Section key={name} title={name} dot={waiting ? 'connecting' : null} state={waiting ? 'Reinicio pendiente' : when}
        actions={heads.map((f) => <span key={f.path} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>{reset(f)}{control(f)}</span>)}>
        {heads.map((f) => <span key={f.path} style={hintStyle}>{f.description}</span>)}
        {rows}
      </Section>
    )
  }

  // The voice path, from the mic to Eurus's voice: the stages are the sections whose settings
  // depend on the voice mode; the flow shows the ones the current mode runs, each one's panel
  // below it, in order, and a stage in the flow jumps to its panel.
  const mode = value('voice.mode')
  const modeField = config.schema.find((f) => f.path === 'voice.mode')
  const stageSections = sections.filter(([, fields]) => fields.some((f) => f.when && 'voice.mode' in f.when))
  const stages = stageSections.filter(([, fields]) => fields.every((f) => !f.when?.['voice.mode'] || f.when['voice.mode'] === mode))
  const short = (name: string) => name.match(/\((.+)\)/)?.[1] ?? name
  const node = (text: string) => <span style={{ ...hintStyle, flexShrink: 0 }}>{text}</span>
  const pipeline = (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, overflowX: 'auto', paddingBottom: 2 }}>
      {node('Micrófono')}
      {stages.map(([name, fields]) => {
        const provider = fields.find(isStrip)
        const model = fields.find((f) => f.path.endsWith('_model') && f.type === 'text')
        const main = (model && value(model.path)) || (provider && value(provider.path)) || '—'
        const waiting = fields.some((f) => pendingInUse.includes(f.path))
        return (
          <span key={name} style={{ display: 'contents' }}>
            {node('→')}
            <button type="button" onClick={() => document.getElementById(`stage-${name}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })} title={name}
              style={{
                flexShrink: 0, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 1, padding: '5px 10px', borderRadius: 8,
                border: '0.5px solid rgb(var(--ink) / 0.14)', background: 'transparent', color: 'var(--color-fg-2)',
              }}>
              <span style={{ fontSize: 9, color: 'var(--color-fg-muted)', display: 'flex', alignItems: 'center', gap: 4 }}>
                {short(name)}{model && provider ? ` · ${value(provider.path)}` : ''}
                {waiting && <span className="eu-dot" data-state="connecting" title="Reinicio pendiente" />}
              </span>
              <span style={{ fontSize: 11, fontFamily: 'monospace', maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{String(main)}</span>
            </button>
          </span>
        )
      })}
      {node('→')}
      {node('Altavoz')}
    </div>
  )
  const stagePanels = stages.map(([name, fields], i) => {
    const { rows, waiting } = body(fields)
    return (
      <div key={name} id={`stage-${name}`} style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: 12, borderRadius: 10, border: '0.5px solid rgb(var(--ink) / 0.08)', background: 'rgb(var(--ink) / 0.02)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontSize: 10, color: 'var(--color-fg-muted)', fontFamily: 'monospace' }}>{i + 1}</span>
          <span style={{ fontSize: 11, color: 'var(--color-fg-2)', fontWeight: 600, flex: 1 }}>{name}</span>
          {waiting && <><span className="eu-dot" data-state="connecting" /><span style={hintStyle}>Reinicio pendiente</span></>}
        </div>
        {rows}
        {fields.some((f) => f.path === 'pipeline.llm_provider') && acpRows}
      </div>
    )
  })
  const modeSwitch = modeField?.choices && (
    <div style={{ display: 'flex', gap: '2px' }} title={modeField.description}>
      {modeField.choices.map((c) => (
        <button key={String(c)} className="eu-tab" style={{ height: 24, fontSize: 11 }} data-active={mode === c} disabled={saving}
          onClick={() => setDraft({ ...draft, 'voice.mode': c })}>{String(c)}</button>
      ))}
    </div>
  )
  const rest = sections.filter(([name, fields]) => !stageSections.some(([s]) => s === name) && !fields.every((f) => f.path === 'voice.mode'))

  return (
    <Tab footer={<>
      {errors[''] && <span style={{ fontSize: '10px', color: '#ef4444' }}>{errors['']}</span>}
      {result && <span style={{ ...hintStyle, alignSelf: 'flex-end' }}>{result}</span>}
      <button className="eu-primary" style={{ height: 28, fontSize: '12px', alignSelf: 'flex-end' }} disabled={saving || !dirty} onClick={saveAll}>
        {saving ? 'Guardando...' : 'Guardar'}
      </button>
    </>}>
      <Section key="eurus" title="Eurus" dot={pendingInUse.length ? 'connecting' : 'connected'} state={pendingInUse.length ? 'Reinicio pendiente' : 'Conectado'}
        actions={modeSwitch}>
        {pipeline}
        <span style={hintStyle}>Motores y voz se aplican al reiniciar Eurus. En cada etapa, el motor activo lleva el punto; toca otro para configurarlo.</span>
        {stagePanels}
      </Section>
      {brain?.node}
      {rest.filter(([name]) => COMMON.includes(name)).map(([name, fields]) => section(name, fields))}
      <details key="advanced">
        <summary style={{ fontSize: '10px', color: 'var(--color-fg-tertiary)', textTransform: 'uppercase', letterSpacing: '0.05em', fontWeight: 600, cursor: 'pointer' }}>
          Avanzado · {rest.filter(([name]) => !COMMON.includes(name)).map(([name]) => name).join(', ')}
        </summary>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginTop: 16 }}>
          {rest.filter(([name]) => !COMMON.includes(name)).map(([name, fields]) => section(name, fields))}
        </div>
      </details>
      <Section key="credentials" title="Credenciales (.env)" dot={credsMissing ? 'error' : 'connected'}
        state={`${credsSet} de ${config.credentials.length} configuradas`}>
        {config.credentials.map((c) => (
          <div key={c.name} style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '11px' }}>
            <span className="eu-dot" data-state={c.set ? 'idle' : c.required ? 'error' : 'disconnected'} />
            <span style={{ fontFamily: 'monospace', color: 'var(--color-fg-2)', flex: 1 }}>{c.name}</span>
            <span style={hintStyle}>{c.set ? 'configurada' : c.required ? 'falta' : 'no necesaria'}</span>
          </div>
        ))}
        <span style={hintStyle}>Se editan a mano en el .env de Eurus; aquí solo se ve su estado.</span>
      </Section>
    </Tab>
  )
}

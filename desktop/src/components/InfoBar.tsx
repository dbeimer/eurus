import React, { useEffect, useMemo, useState } from 'react'
import { ArrowUpRight } from 'lucide-react'
import { useVoiceAssistant } from '@livekit/components-react'
import type { useAcp } from '../hooks/useAcp'
import type { PanelInfo, EffortState } from '../types/api'
import { STATE_LABEL } from '../hooks/useAgents'
import { contextFill } from '../lib/contextFill'
import { fetchConfig } from './AgentConfigEditor'
import { Toggle } from './SettingsSection'

// The main window's right bar: what whoever is in view has loaded and is doing. Eurus: context,
// model, running tasks (flows, agents), tools and skills with their switch, MCPs. A code agent's
// session: context and cost, model and options, plan, tools used, MCPs with their switch, commands.

const n = (v: number) => v.toLocaleString('es')

function Meter({ fraction, detail }: { fraction: number; detail?: string }) {
  return (
    <section>
      <h4>Contexto<span>{Math.round(fraction * 100)} %</span></h4>
      <div className="eu-meter"><i style={{ width: `${Math.min(100, fraction * 100)}%` }} /></div>
      {detail && <p>{detail}</p>}
    </section>
  )
}

const Row = ({ label, children, title }: { label: string; children: React.ReactNode; title?: string }) => (
  <div className="eu-info-row" title={title}><span>{label}</span><b>{children}</b></div>
)

/** A list that folds: its name and count in the summary. */
const Fold = ({ title, count, children, open }: { title: string; count: React.ReactNode; children: React.ReactNode; open?: boolean }) => (
  <details className="eu-info-fold" open={open}>
    <summary>{title}<span>{count}</span></summary>
    {children}
  </details>
)

const Switch = ({ name, on, note, disabled, onChange }: { name: string; on: boolean; note?: string; disabled?: boolean; onChange: (on: boolean) => void }) => (
  <div className="eu-info-switch" data-on={on} title={note ? `${name} · ${note}` : name}>
    <Toggle on={on} disabled={disabled} label={`${on ? 'Apagar' : 'Encender'} ${name}`} onChange={onChange} />
    <span>{name}</span>
  </div>
)

// ── Eurus ───────────────────────────────────────────────────────────────────

type Tool = { name: string; on: boolean; off: boolean; contexts: string[] }
type Skill = { name: string; description: string; loaded: boolean; off: boolean }
type Run = { run: string; flow: string; stage: string; status: string; met: number; total: number }

export function EurusInfo({ agents, onAgent }: { agents: PanelInfo[]; onAgent: (session: string) => void }) {
  const { agentAttributes } = useVoiceAssistant()
  const used = contextFill(agentAttributes?.['eurus.context.used'])
  const size = Number(agentAttributes?.['eurus.context.size']) || 0
  const running = agentAttributes?.['eurus.tool']
  const [tools, setTools] = useState<Tool[] | null>(null)
  const [skills, setSkills] = useState<Skill[] | null>(null)
  const [runs, setRuns] = useState<Run[]>([])
  const [config, setConfig] = useState<{ model: string; mcp: { id: string; on: boolean }[] } | null>(null)

  // Eurus pushes each context change (`contextEvent`, also to this window) and replays it on ask.
  useEffect(() => {
    const off = window.eurus?.onContextEvent((raw) => {
      let m: { event: string; payload: any }
      try { m = JSON.parse(raw) } catch { return }
      if (m.event === 'TOOL_CONTEXT' && m.payload?.tools) setTools(m.payload.tools)
      if (m.event === 'SKILLS' && m.payload?.skills) setSkills(m.payload.skills)
    })
    const offRuns = window.eurus?.onFlowsState((raw) => {
      try { setRuns(raw ? JSON.parse(raw).runs ?? [] : []) } catch { /* not JSON: keep the last */ }
    })
    return () => { off?.(); offRuns?.() }
  }, [])
  useEffect(() => {
    if (tools) return
    const ask = () => window.eurus?.agentRpc('contextSnapshot', {}).catch(() => null)
    ask()
    const timer = setInterval(ask, 3000) // Eurus may not be in the call yet
    return () => clearInterval(timer)
  }, [tools])
  // Model and MCPs from Eurus's config (read once; they change only with a new session).
  useEffect(() => {
    let alive = true
    Promise.all([fetchConfig(), window.eurus?.getBrainConfig?.().catch(() => null)]).then(([c, brain]) => {
      if (!alive || !c || typeof c === 'string') return
      const v = c.values
      // Eurus's own servers (`mcp.servers.<id>.enabled`), then the app's ones it was given.
      const own = Object.entries(v).flatMap(([path, value]) => {
        const id = path.match(/^mcp\.servers\.([^.]+)\.enabled$/)?.[1]
        return id ? [{ id, on: value === true }] : []
      })
      const fromApp = (brain?.mcpServerIds ?? []).map((id: string) => ({ id, on: true }))
      setConfig({ model: [v['pipeline.llm_provider'], v['pipeline.llm_model']].filter(Boolean).join(' · '), mcp: [...own, ...fromApp] })
    })
    return () => { alive = false }
  }, [tools !== null]) // eslint-disable-line react-hooks/exhaustive-deps

  const switchTool = (name: string, enabled: boolean) => {
    setTools((t) => t && t.map((x) => (x.name === name ? { ...x, off: !enabled, on: enabled && x.on } : x)))
    window.eurus?.agentRpc('toolSet', { name, enabled }).catch(() => null)
  }
  const switchSkill = (name: string, enabled: boolean) => {
    setSkills((all) => all && all.map((x) => (x.name === name ? { ...x, off: !enabled, loaded: enabled && x.loaded } : x)))
    window.eurus?.agentRpc('skillSet', { name, enabled }).catch(() => null)
  }
  // Published first, then the ones waiting for a context, then the ones switched off.
  const rank = (t: Tool) => (t.on ? 0 : t.off ? 2 : 1)
  const sortedTools = [...(tools ?? [])].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name))
  const busy = agents.filter((a) => a.state !== 'idle')

  return (
    <aside className="eu-info" aria-label="Detalles de Eurus">
      <Meter fraction={used} detail={size ? `${n(Math.round(used * size))} de ${n(size)} tokens` : undefined} />
      <section>
        {config?.model && <Row label="Modelo">{config.model}</Row>}
        {running && <Row label="Ahora">{running.split(',').join(', ')}</Row>}
      </section>
      <section>
        <h4>Tareas<span>{runs.length + busy.length || ''}</span></h4>
        {runs.length + busy.length === 0 && <p>Nada en curso.</p>}
        {runs.map((r) => (
          <button key={r.run} className="eu-info-task" onClick={() => window.eurus?.openFlowsWindow(undefined, r.run)}
            title={`${r.run} · ${r.status}`}>
            <i data-state={r.status === 'running' ? 'working' : 'idle'} />
            <span>{r.flow}</span><em>{r.stage} · {r.met}/{r.total}</em>
          </button>
        ))}
        {busy.map((a) => (
          <button key={a.session} className="eu-info-task" onClick={() => onAgent(a.session)}>
            <i data-state={a.state} />
            <span>{a.title || a.profileName || 'Sesión'}</span><em>{a.plan ? `plan ${a.plan.done}/${a.plan.total}` : STATE_LABEL[a.state]}</em>
          </button>
        ))}
      </section>
      <Fold title="Tools" count={tools ? `${tools.filter((t) => t.on).length}/${tools.length}` : '…'}>
        {!tools && <p>Aparecen al conectar con Eurus.</p>}
        {sortedTools.map((t) => (
          <Switch key={t.name} name={t.name} on={!t.off} onChange={(on) => switchTool(t.name, on)}
            note={t.off ? 'apagada' : t.on ? 'publicada' : t.contexts.length ? `espera ${t.contexts.join(', ')}` : 'fuera del contexto activo'} />
        ))}
      </Fold>
      <Fold title="Skills" count={skills ? `${skills.filter((s) => !s.off).length}/${skills.length}` : '…'}>
        {skills?.map((s) => (
          <Switch key={s.name} name={s.name} on={!s.off} onChange={(on) => switchSkill(s.name, on)}
            note={s.loaded ? `cargada · ${s.description}` : s.description} />
        ))}
      </Fold>
      <Fold title="MCP" count={config ? config.mcp.filter((m) => m.on).length : '…'}>
        {config?.mcp.map((m) => (
          <div key={m.id} className="eu-info-switch" data-on={m.on}><i className="eu-dot" data-state={m.on ? 'connected' : 'disconnected'} /><span>{m.id}</span></div>
        ))}
        <button className="eu-info-link" onClick={() => window.eurus?.openSettingsWindow()}>Se cambian en Ajustes → MCP</button>
      </Fold>
      <button className="eu-info-link" onClick={() => window.eurus?.openContextWindow()}>
        Prompt y registro <ArrowUpRight size={12} strokeWidth={1.5} />
      </button>
    </aside>
  )
}

// ── A code agent's session ──────────────────────────────────────────────────

type Acp = ReturnType<typeof useAcp>

function Choice({ label, state, onPick }: { label: string; state: EffortState | null | undefined; onPick: (id: string) => void }) {
  if (!state?.available.length) return null
  return (
    <label className="eu-info-row">
      <span>{label}</span>
      <select className="eu-info-select" value={state.current ?? ''} onChange={(e) => onPick(e.target.value)}>
        {state.available.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
      </select>
    </label>
  )
}

export function AgentInfo({ acp, agent, busy, onCommand }: { acp: Acp; agent: PanelInfo; busy: boolean; onCommand: (name: string) => void }) {
  const [mcp, setMcp] = useState<{ name: string; on: boolean }[] | null>(null)
  const [mcpError, setMcpError] = useState<string | null>(null)
  const [switching, setSwitching] = useState(false)
  useEffect(() => {
    window.eurus?.acpGetSessionMcp(agent.session).then((r) => setMcp(r.servers)).catch(() => setMcp([]))
  }, [agent.session])
  const switchMcp = (name: string, on: boolean) => {
    setSwitching(true)
    setMcpError(null)
    window.eurus?.acpSetSessionMcp(agent.session, name, on)
      .then((r) => setMcp(r.servers))
      .catch((e) => setMcpError(String(e?.message ?? e)))
      .finally(() => setSwitching(false))
  }
  // Tools this session used, by name, most used first.
  const used = useMemo(() => {
    const count = new Map<string, number>()
    for (const m of acp.messages) for (const p of m.parts) {
      if (p.type !== 'tool_call') continue
      const name = p.meta?.toolName || p.kind || p.title || 'tool'
      count.set(name, (count.get(name) ?? 0) + 1)
    }
    return [...count].sort((a, b) => b[1] - a[1])
  }, [acp.messages])
  const usage = acp.usage
  const models = acp.availableModels.length
    ? { available: acp.availableModels.map((m) => ({ id: m.modelId, name: m.name })), current: acp.currentModelId }
    : null
  const plan = acp.plan ?? []
  const icon = { completed: '✓', in_progress: '●', pending: '○' } as const

  return (
    <aside className="eu-info" aria-label="Detalles de la sesión">
      {usage && usage.size > 0 && (
        <Meter fraction={usage.used / usage.size}
          detail={`${n(usage.used)} de ${n(usage.size)} tokens${usage.cost ? ` · ${usage.cost.amount.toFixed(2)} ${usage.cost.currency}` : ''}`} />
      )}
      <section>
        <h4>Sesión<span>{STATE_LABEL[agent.state]}</span></h4>
        <Choice label="Modelo" state={models} onPick={(id) => acp.setModel(id)} />
        <Choice label="Modo" state={acp.mode} onPick={(id) => acp.setMode(id)} />
        <Choice label="Esfuerzo" state={acp.effort} onPick={(id) => acp.setEffort(id)} />
        <Choice label="Agente" state={acp.agentOption} onPick={(id) => acp.setAgentOption(id)} />
        {agent.profileName && <Row label="Perfil">{agent.profileName}</Row>}
        {acp.cwd && <Row label="Carpeta" title={acp.cwd}>{acp.cwd.split('/').pop()}</Row>}
        {agent.branch && <Row label="Rama" title={agent.repo ?? undefined}>{agent.branch}</Row>}
      </section>
      {plan.length > 0 && (
        <section>
          <h4>Tareas<span>{plan.filter((e) => e.status === 'completed').length}/{plan.length}</span></h4>
          <ol className="eu-info-plan">
            {plan.map((e, i) => <li key={i} data-status={e.status}><i>{icon[e.status] ?? '○'}</i>{e.content}</li>)}
          </ol>
        </section>
      )}
      <Fold title="Tools usadas" count={used.reduce((s, [, c]) => s + c, 0)}>
        {used.length === 0 && <p>Ninguna todavía.</p>}
        {used.map(([name, c]) => <Row key={name} label={name}>{c}</Row>)}
      </Fold>
      <Fold title="MCP" count={mcp ? `${mcp.filter((m) => m.on).length}/${mcp.length}` : '…'}>
        {mcp?.length === 0 && <p>Esta sesión no recibe servidores MCP.</p>}
        {mcp?.map((m) => (
          <Switch key={m.name} name={m.name} on={m.on} disabled={busy || switching} onChange={(on) => switchMcp(m.name, on)}
            note={busy ? 'espera a que termine el turno' : 'cambiarlo recarga la sesión con su historial'} />
        ))}
        {mcpError && <p className="eu-info-error">{mcpError === 'busy' ? 'La sesión está trabajando: prueba al terminar.' : mcpError}</p>}
      </Fold>
      <Fold title="Comandos y skills" count={acp.availableCommands.length}>
        {acp.availableCommands.map((c) => (
          <button key={c.name} className="eu-info-task" onClick={() => onCommand(c.name)} title={c.description}>
            <span>/{c.name}</span><em>{c.description}</em>
          </button>
        ))}
      </Fold>
    </aside>
  )
}

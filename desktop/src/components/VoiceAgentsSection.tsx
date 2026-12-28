import { useEffect, useState } from 'react'
import type { VoiceAgents } from '../types/api'
import { hintStyle, Section } from './SettingsSection'

const STATE = { absent: 'Sin instalar', installed: 'Instalado', outdated: 'Por actualizar' } as const
const DOT = { absent: 'disconnected', installed: 'connected', outdated: 'connecting' } as const

// Ajustes → MCP: Eurus' ears and voice for the agents that run outside Eurus, each in its own
// configuration (src-tauri/src/voice_agents.rs). It acts at once: Guardar has no part in it.
export default function VoiceAgentsSection() {
  const [data, setData] = useState<VoiceAgents | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)

  const run = (id: string, call: Promise<VoiceAgents>) => {
    setBusy(id)
    setError('')
    call.then(setData, (e) => setError(String(e?.message ?? e))).finally(() => setBusy(''))
  }
  useEffect(() => { run('list', window.eurus!.voiceAgents()) }, [])

  const copy = async () => {
    await navigator.clipboard.writeText(data!.command)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <Section title="Voz de Eurus en otros agentes" state={busy === 'list' ? 'Buscando…' : null}>
      <span style={hintStyle}>
        Conversa por voz con un agente que abres en tu terminal: usa el micrófono y la voz de Eurus, con la app abierta y en llamada.
        La primera vez, cada sesión te pide permiso. Los cambios valen al abrir una sesión nueva del agente.
      </span>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--eu-gap)' }}>
        {data?.agents.map((a) => (
          <div key={a.id} style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 28 }}>
            <div style={{ flex: 1, minWidth: 0, fontSize: 12, color: 'var(--color-fg)' }}>{a.name}</div>
            {a.available && <span className="eu-dot" data-state={DOT[a.state]} />}
            <span style={{ fontSize: 11, color: 'var(--color-fg-muted)' }}>
              {busy === a.id ? 'Aplicando…' : a.available ? STATE[a.state] : 'No está en este equipo'}
            </span>
            {a.available && (
              <button className="eu-outline-btn" disabled={!!busy} onClick={() => run(a.id, window.eurus!.voiceAgentSet(a.id, true))}>
                {{ absent: 'Instalar', installed: 'Reinstalar', outdated: 'Actualizar' }[a.state]}
              </button>
            )}
            {a.available && a.state !== 'absent' && (
              <button className="eu-outline-btn" disabled={!!busy} onClick={() => run(a.id, window.eurus!.voiceAgentSet(a.id, false))}>Quitar</button>
            )}
          </div>
        ))}
        {data && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minHeight: 28 }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ fontSize: 12, color: 'var(--color-fg)' }}>Otro agente</div>
              <div style={hintStyle}>Pega esta configuración en sus servidores MCP</div>
            </div>
            <button className="eu-outline-btn" onClick={copy}>{copied ? 'Copiado' : 'Copiar'}</button>
          </div>
        )}
      </div>
      {error && <span role="alert" style={{ ...hintStyle, color: 'var(--color-danger, #e5484d)' }}>{error}</span>}
    </Section>
  )
}

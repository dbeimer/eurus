import { useEffect, useState } from 'react'
import { desktopTools } from '../client-capabilities'
import type { SharedToolsState } from '../types/capabilities'
import { hintStyle, Section, Toggle } from './SettingsSection'

// «Herramientas compartidas» (add-shared-client-tools): what the other clients in the room offer,
// one switch each (this client's `eurus.shared_enabled`), and what this app offers. The orb owns
// the room: it reports the state (`shared:state`) and applies a new list (`shared:set-enabled`).
export default function SharedToolsSection() {
  const [state, setState] = useState<SharedToolsState>({ tools: null, enabled: [] })
  useEffect(() => {
    window.eurus?.sharedGetState().then((s) => { if (s) setState(s) })
    return window.eurus?.onSharedState(setState)
  }, [])

  const toggle = (name: string, on: boolean) => {
    const enabled = on ? [...new Set([...state.enabled, name])] : state.enabled.filter((n) => n !== name)
    setState({ ...state, enabled })
    window.eurus?.sharedSetEnabled(enabled)
  }
  const owners = [...new Set((state.tools ?? []).map((t) => t.owner))]
  const own = desktopTools(window.eurus?.platform ?? '').filter((t) => t.shared)
  const active = (state.tools ?? []).filter((t) => state.enabled.includes(t.name)).length

  return (
    <Section title="Herramientas compartidas" state={state.tools?.length ? `${active} de ${state.tools.length} activas` : null}>
      {!state.tools?.length && (
        <span style={hintStyle}>No hay herramientas compartidas disponibles: no hay otro cliente en la sala, o Eurus no las publica.</span>
      )}
      {owners.map((owner) => (
        <div key={owner} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <span style={{ fontSize: 11, color: 'var(--color-fg-tertiary)' }}>{owner}</span>
          {state.tools!.filter((t) => t.owner === owner).map((t) => (
            <label key={t.name} style={{ display: 'flex', alignItems: 'center', gap: 8, justifyContent: 'space-between', padding: '2px 0' }}>
              <span style={{ fontSize: 11 }} title={t.description}>{t.namespace}.{t.tool}</span>
              <Toggle on={state.enabled.includes(t.name)} label={`Usar ${t.namespace}.${t.tool} de ${owner}`} onChange={(on) => toggle(t.name, on)} />
            </label>
          ))}
        </div>
      ))}
      <span style={hintStyle}>Esta app ofrece: {own.map((t) => `${t.namespace}.${t.name}`).join(', ') || 'nada'}.</span>
    </Section>
  )
}

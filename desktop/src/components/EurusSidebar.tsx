import React, { useEffect, useState } from 'react'
import { Plus, Settings, SquarePen, Workflow } from 'lucide-react'
import { getVersion } from '@tauri-apps/api/app'
import { openUpdates, useUpdate } from '../hooks/useUpdate'
import type { PanelInfo } from '../types/api'
import { dayOf, hour, nameOf, type Item } from '../hooks/useConversations'
import { STATE_LABEL } from '../hooks/useAgents'

// The main window's sidebar: a new conversation and the flows, Eurus' whole history (a click
// goes back to that conversation, as it was) and the code agents' sessions (a click shows one in
// the conversation's place; `+` opens a new one).
const EurusSidebar: React.FC<{
  agents: PanelInfo[]; open: string | null; conversations: Item[] | null; opening: string | null
  onOpen: (session: string | null) => void; onConversation: (id: string) => void; onNew: () => void; onNewAgent: () => void
}> = ({ agents, open: opened, conversations, opening, onOpen, onConversation, onNew, onNewAgent }) => {
  const [update] = useUpdate()
  const [version, setVersion] = useState('')
  useEffect(() => { getVersion().then(setVersion, () => {}) }, [])
  let day = ''
  return (
    <>
      <button className="eu-side-row" onClick={onNew}><SquarePen size={15} strokeWidth={1.5} /><span>Nueva conversación</span></button>
      <button className="eu-side-row" onClick={() => window.eurus?.openFlowsWindow()}><Workflow size={15} strokeWidth={1.5} /><span>Flujos</span></button>
      <div className="eu-side-lists">
        <h4>
          Agentes
          <button className="eu-ghost" onClick={onNewAgent} title="Nueva sesión de agente"><Plus size={14} strokeWidth={1.5} /></button>
        </h4>
        {agents.length === 0 && <p>Ninguna sesión abierta.</p>}
        {agents.map((a) => (
          <button key={a.session} className="eu-side-row" aria-current={a.session === opened} onClick={() => onOpen(a.session)}
            title={[a.title || a.profileName, a.cwd, STATE_LABEL[a.state], a.plan && `plan ${a.plan.done}/${a.plan.total}`].filter(Boolean).join('\n')}>
            <span>{a.title || a.profileName || 'Sesión'}</span>
            <i className="eu-side-state" data-state={a.state} role="img" aria-label={STATE_LABEL[a.state]} />
          </button>
        ))}

        <h4>Historial</h4>
        {!conversations?.length && <p>{conversations ? 'Aún no hay conversaciones.' : 'Aparece al conectar con Eurus.'}</p>}
        {conversations?.map((c) => {
          const d = dayOf(c.at)
          const heading = d !== day ? (day = d) : null
          return (
            <React.Fragment key={c.id}>
              {heading && <h5>{heading}</h5>}
              <button className="eu-side-row" aria-current={(c.current && !opened) || undefined} aria-busy={opening === c.id || undefined}
                disabled={!!opening} title={`${nameOf(c)}\n${dayOf(c.at)}, ${hour(c.at)}`}
                onClick={() => (c.current ? onOpen(null) : onConversation(c.id))}>
                <span>{nameOf(c)}</span>
              </button>
            </React.Fragment>
          )
        })}
      </div>
      <div className="eu-side-foot" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <button className="eu-side-row" style={{ flex: 1 }} onClick={() => window.eurus?.openSettingsWindow()}><Settings size={15} strokeWidth={1.5} /><span>Ajustes</span></button>
        {update
          ? <button className="eu-outline-btn" title={`Eurus ${update.version} disponible`} onClick={openUpdates}>Actualizar</button>
          : version && <button className="eu-text-btn" style={{ fontSize: 11, color: 'var(--color-fg-tertiary)' }} title="Actualizaciones" onClick={openUpdates}>v{version}</button>}
      </div>
    </>
  )
}

export default EurusSidebar

import React, { useEffect, useState } from 'react'
import { Plus, Settings, SquarePen, Trash2, Workflow } from 'lucide-react'
import { getVersion } from '@tauri-apps/api/app'
import { openUpdates, useUpdate } from '../hooks/useUpdate'
import type { PanelInfo } from '../types/api'
import { dayOf, deleteConversation, hour, nameOf, type Item } from '../hooks/useConversations'
import { STATE_LABEL } from '../hooks/useAgents'
import { CompleteButton } from './TasksBar'

// The main window's sidebar: a new conversation and the flows, Eurus' whole history (a click
// goes back to that conversation, as it was) and the code agents' sessions (a click shows one in
// the conversation's place; `+` opens a new one).
const EurusSidebar: React.FC<{
  agents: PanelInfo[]; open: string | null; conversations: Item[] | null; opening: string | null
  onOpen: (session: string | null) => void; onConversation: (id: string) => void; onNew: () => void; onNewAgent: () => void
  /** A conversation was deleted: read the list again. */
  onDeleted: () => void
  /** The call with Eurus, while something else is in view. */
  call?: React.ReactNode
}> = ({ agents, open: opened, conversations, opening, onOpen, onConversation, onNew, onNewAgent, onDeleted, call }) => {
  const [update] = useUpdate()
  // Deleting takes two clicks on the bin: the first arms it (red), the second deletes.
  const [armed, setArmed] = useState<string | null>(null)
  const bin = (id: string, what: string, remove: () => void) => (
    <button className="eu-side-del" data-armed={armed === id || undefined} title={armed === id ? `Pulsa otra vez para borrar ${what}` : `Borrar ${what}`}
      onClick={(e) => { e.stopPropagation(); if (armed === id) { setArmed(null); remove() } else setArmed(id) }}
      onBlur={() => setArmed((a) => (a === id ? null : a))}>
      <Trash2 size={13} strokeWidth={1.5} />
    </button>
  )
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
        {agents.every((a) => a.kind === 'task') && <p>Ninguna sesión abierta.</p>}
        {/* A task's own session is reached from Tasks; its code sessions carry its name. */}
        {agents.filter((a) => a.kind !== 'task').map((a) => (
          <div key={a.session} className="eu-side-item">
            <button className="eu-side-row" aria-current={a.session === opened} onClick={() => onOpen(a.session)}
              title={[a.title || a.profileName, a.cwd, STATE_LABEL[a.state], a.plan && `plan ${a.plan.done}/${a.plan.total}`].filter(Boolean).join('\n')}>
              <span>{a.task?.split('/').pop()?.replace(/-/g, ' ') || a.title || a.profileName || 'Sesión'}</span>
              <i className="eu-side-state" data-state={a.state} role="img" aria-label={STATE_LABEL[a.state]} />
            </button>
            {a.task && <CompleteButton task={{ ref: a.task, title: 'su tarea' }} />}
            {bin(a.session, 'la sesión', () => { if (a.session === opened) onOpen(null); window.eurus?.endSession(a.session) })}
          </div>
        ))}

        <h4>Historial</h4>
        {!conversations?.length && <p>{conversations ? 'Aún no hay conversaciones.' : 'Aparece al conectar con Eurus.'}</p>}
        {conversations?.map((c) => {
          const d = dayOf(c.at)
          const heading = d !== day ? (day = d) : null
          return (
            <React.Fragment key={c.id}>
              {heading && <h5>{heading}</h5>}
              <div className="eu-side-item">
                <button className="eu-side-row" aria-current={(c.current && !opened) || undefined} aria-busy={opening === c.id || undefined}
                  disabled={!!opening} title={`${nameOf(c)}\n${dayOf(c.at)}, ${hour(c.at)}`}
                  onClick={() => (c.current ? onOpen(null) : onConversation(c.id))}>
                  <span>{nameOf(c)}</span>
                </button>
                {/* The current conversation is not deleted: start a new one first. */}
                {!c.current && bin(c.id, 'la conversación', () => void deleteConversation(c.id).then(onDeleted))}
              </div>
            </React.Fragment>
          )
        })}
      </div>
      {call}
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

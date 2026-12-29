import { useEffect, useState } from 'react'
import type { PanelInfo } from '../types/api'
import type { PanelState } from '../types/api'

// Attention order of the sessions and what each state is called (no colour: brightness tells it).
export const STATE_ORDER: PanelState[] = ['needs_permission', 'waiting_answer', 'error', 'working', 'starting', 'idle']
export const STATE_LABEL: Record<PanelState, string> = {
  needs_permission: 'espera permiso', waiting_answer: 'espera respuesta', error: 'error', working: 'trabajando', starting: 'arrancando', idle: 'en espera',
}

export const sessionName = (a: PanelInfo): string => a.task?.split('/').pop()?.replace(/-/g, ' ') || a.title || a.profileName || 'Sesión'

/** The code agents' sessions, always as the ACP host has them, those that need the user first. */
export function useAgents(): PanelInfo[] {
  const [agents, setAgents] = useState<PanelInfo[]>([])
  useEffect(() => {
    const refresh = () => {
      window.eurus?.listPanels(true).then((list) =>
        // Stable sort keeps the backend's order within each state.
        setAgents([...list].sort((a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state))))
        .catch(() => {})
    }
    refresh()
    const offs = [window.eurus?.onPanelsChanged(refresh), window.eurus?.onActivePanelChanged(refresh)]
    return () => offs.forEach((off) => off?.())
  }, [])
  return agents
}

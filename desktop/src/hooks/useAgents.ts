import { useEffect, useState } from 'react'
import type { PanelInfo } from '../types/api'
import type { PanelState } from '../types/api'

// Attention order of the sessions and what each state is called (no colour: brightness tells it).
export const STATE_ORDER: PanelState[] = ['needs_permission', 'waiting_answer', 'error', 'working', 'starting', 'idle']
export const STATE_LABEL: Record<PanelState, string> = {
  needs_permission: 'espera permiso', waiting_answer: 'espera respuesta', error: 'error', working: 'trabajando', starting: 'arrancando', idle: 'en espera',
}

export const sessionName = (a: PanelInfo): string => a.task?.split('/').pop()?.replace(/-/g, ' ') || a.title || a.profileName || 'Sesión'

/** To work with: a routine's session is not while it runs, only to be watched. */
export const isWork = (a: PanelInfo): boolean => a.kind !== 'routine' || !a.busy

/** The code agents' sessions, always as the ACP host has them, those that need the user first.
 *  `all`: also the ones of routines that run. */
export function useAgents(all = false): PanelInfo[] {
  const [agents, setAgents] = useState<PanelInfo[]>([])
  useEffect(() => {
    const refresh = () => {
      window.eurus?.listPanels(true).then((list) =>
        // Stable sort keeps the backend's order within each state.
        setAgents(list.filter((a) => all || isWork(a)).sort((a, b) => STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state))))
        .catch(() => {})
    }
    refresh()
    const offs = [window.eurus?.onPanelsChanged(refresh), window.eurus?.onActivePanelChanged(refresh)]
    return () => offs.forEach((off) => off?.())
  }, [all])
  return agents
}

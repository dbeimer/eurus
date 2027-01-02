import { openSettings } from '../hooks/useUpdate'
import { agentRpc } from './agentRpc'
import { SESSION_ERRORS, type RoutineRun } from './routines'

/** Opens the session of a routine's run in the main window or, if it failed before having one,
 *  the tab of Ajustes that fixes it. Resolves to what went wrong, if anything. */
export async function openRun(run: Pick<RoutineRun, 'id' | 'session' | 'profile' | 'fix'>): Promise<string | null> {
  if (run.fix) { openSettings(run.fix); return null }
  const reply = await agentRpc<{ session?: string }>('routineSession', { id: run.id, session: run.session, profile: run.profile })
  if (!reply?.session) return SESSION_ERRORS[reply?.code ?? ''] ?? 'Eurus no respondió.'
  window.eurus?.routineShow(reply.session)
  return null
}

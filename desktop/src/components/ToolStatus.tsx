import { AlertCircle, Ban, CheckCircle, Clock, Loader, Wrench } from 'lucide-react'
import { HELD_LABEL, toolState } from './toolGroups'

/** A tool call's state in Eurus' chat and in the ACP panels: its icon and, when the call waits for
 *  the user's approval or did not get it, the words. */
export default function ToolStatus({ status, size = 11 }: { status: string; size?: number }) {
  const icon = { size, strokeWidth: 1.5 }
  const held = HELD_LABEL[status]
  if (held) {
    const Icon = status === 'needs_approval' ? Clock : Ban
    return (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', flexShrink: 0, whiteSpace: 'nowrap', color: 'var(--color-fg-2)' }}>
        <Icon {...icon} />{held} ·
      </span>
    )
  }
  const state = toolState(status)
  if (state === 'running') return <Loader {...icon} style={{ flexShrink: 0, color: 'var(--color-orange)', animation: 'spin 2s linear infinite' }} />
  if (state === 'completed') return <CheckCircle {...icon} style={{ flexShrink: 0, color: 'var(--color-status-done)' }} />
  if (state === 'error') return <AlertCircle {...icon} style={{ flexShrink: 0, color: 'var(--color-danger)' }} />
  return <Wrench {...icon} style={{ flexShrink: 0, color: 'var(--color-fg-muted)' }} />
}

export const statusColor = (status: string) => {
  const state = toolState(status)
  return state === 'running' || state === 'needs_approval' ? 'var(--color-status-running)'
    : state === 'completed' ? 'var(--color-status-done)'
      : state === 'error' ? 'var(--color-status-error)'
        : 'var(--color-fg-ghost)'
}

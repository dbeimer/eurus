// Color of a code agent's profile: the dot that names it in panels and the dock, so the header
// need not spell "claude" / "codex". A profile's own `color` wins; known agents get their usual one.
import { useEffect, useState } from 'react'
import type { AgentProfile, AppSettings } from '../types/api'

const KNOWN: [RegExp, string][] = [
  [/claude/i, '#D97757'], // Claude's orange
  [/codex/i, '#5B9BF8'], // light blue
]

export function profileColor(p: Pick<AgentProfile, 'name' | 'command' | 'color'> | undefined): string | null {
  if (!p) return null
  if (p.color) return p.color
  return KNOWN.find(([re]) => re.test(p.name) || re.test(p.command))?.[1] ?? null
}

/** `name → color` from the saved profiles, kept live as Settings change. */
export function useAgentColor(): (profileName: string | null | undefined) => string | null {
  const [profiles, setProfiles] = useState<AgentProfile[]>([])
  useEffect(() => {
    window.eurus?.getSettings().then((s) => setProfiles(s?.profiles ?? [])).catch(() => {})
    return window.eurus?.onSettingsChanged?.((s: AppSettings) => { if (s?.profiles) setProfiles(s.profiles) })
  }, [])
  return (name) => (name ? profileColor(profiles.find((p) => p.name === name)) : null)
}

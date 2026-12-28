// Applies the user's appearance settings to the current window via CSS
// variables on :root: `--app-bg-overlay` (dark overlay alpha) and
// `--app-noise` (grain opacity). Subscribes to `onSettingsChanged` so any
// window in the app updates live when the user moves a slider in Settings.

import type { AppSettings } from '../types/api'

const DEFAULT_INTENSITY = 0.35
const DEFAULT_NOISE = 0.25

const clamp = (v: unknown, d: number) => Math.max(0, Math.min(1, typeof v === 'number' ? v : d))

function apply(s: AppSettings | undefined) {
  const root = document.documentElement.style
  root.setProperty('--app-bg-overlay', `rgb(var(--paper) / ${clamp(s?.appearance?.backgroundIntensity, DEFAULT_INTENSITY)})`)
  root.setProperty('--app-noise', String(clamp(s?.appearance?.noiseIntensity, DEFAULT_NOISE)))
}

export function bootstrapAppearance() {
  // Best-effort initial load. If eurus isn't ready yet (HMR edge case)
  // we just keep the defaults.
  window.eurus?.getSettings()
    .then(apply)
    .catch(() => apply(undefined))

  window.eurus?.onSettingsChanged?.((s: AppSettings) => {
    if (s?.appearance) apply(s)
  })
}

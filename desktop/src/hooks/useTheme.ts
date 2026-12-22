import { useSyncExternalStore } from 'react'

// The app follows the system appearance (light or dark); index.css flips its colours with the
// same media query, this hook is for what CSS can't reach (the 3D cube).
const query = matchMedia('(prefers-color-scheme: dark)')
const subscribe = (cb: () => void) => {
  query.addEventListener('change', cb)
  return () => query.removeEventListener('change', cb)
}

export function useTheme() {
  return { isDark: useSyncExternalStore(subscribe, () => query.matches) }
}

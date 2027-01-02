import { useEffect, useState } from 'react'
import type { UpdateInfo } from '../types/api'

/** The newer release found by the backend's last check (src-tauri/src/app/update.rs), or null. */
export function useUpdate() {
  const [update, setUpdate] = useState<UpdateInfo | null>(null)
  useEffect(() => {
    window.eurus?.getUpdate().then(setUpdate, () => {})
    return window.eurus?.onUpdateState(setUpdate)
  }, [])
  return [update, setUpdate] as const
}

/** Opens Ajustes on a tab (the settings window reads it on mount or on change). */
export function openSettings(tab: string) {
  localStorage.setItem('eurus.settingsTab', tab)
  window.eurus?.openSettingsWindow()
}

export const openUpdates = () => openSettings('updates')

import { createContext, useContext } from 'react'
import type { EurusAPI } from '../types/api'

// The API a session panel talks to the backend with. A floating panel window uses the window's own
// `window.eurus`; a box in the multi-agent window gets one made for its panel (`createApi`).
interface PanelApi { api: EurusAPI; boxed: boolean }

const PanelApiContext = createContext<PanelApi | null>(null)

export const PanelApiProvider = PanelApiContext.Provider

export function usePanelApi(): EurusAPI {
  return useContext(PanelApiContext)?.api ?? window.eurus!
}

/** True inside a box of the multi-agent window (no own window to pin or drag). */
export function usePanelBoxed(): boolean {
  return useContext(PanelApiContext)?.boxed ?? false
}

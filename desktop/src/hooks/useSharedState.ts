import { useState, useEffect } from 'react'
import { SharedState } from '../types/api'

const DEFAULT_STATE: SharedState = {
  assistantState: 'idle',
  clipboardHistory: [],
}

export function useSharedState(): SharedState {
  const [state, setState] = useState<SharedState>(DEFAULT_STATE)

  useEffect(() => {
    window.eurus?.getState().then(setState)
    const remove = window.eurus?.onStateUpdated(setState)
    return () => { remove?.() }
  }, [])

  return state
}

import { useEffect, useState, useCallback, RefObject } from 'react'
import { EURUS_DRAFT, useDraft } from '../lib/drafts'

interface Options {
  inputRef?: RefObject<HTMLTextAreaElement | null>
  canSend?: boolean // false keeps the text: nobody would receive it
  onEscape?: () => void
  beforeSend?: (text: string) => string // last say on the text, e.g. to add the attachments
  connect?: () => Promise<boolean>
  onSent?: () => void
}

export function useMessageComposer(options?: Options) {
  const [value, setValue] = useDraft(EURUS_DRAFT) // only Eurus' box uses this hook
  const [waiting, setWaiting] = useState(false)

  const handleSend = useCallback(() => {
    if (!value.trim()) return
    if (options?.canSend === false) {
      if (!options.connect || waiting) return
      setWaiting(true)
      options.connect().then((connected) => { if (!connected) setWaiting(false) }, () => setWaiting(false))
      return
    }
    const text = value.trim()
    window.eurus?.sendMessage(options?.beforeSend ? options.beforeSend(text) : text)
    setValue('')
    options?.inputRef?.current?.focus()
    options?.onSent?.()
  }, [value, waiting, options?.inputRef, options?.canSend, options?.beforeSend, options?.connect, options?.onSent])

  useEffect(() => {
    if (!waiting || options?.canSend === false) return
    setWaiting(false)
    handleSend()
  }, [waiting, options?.canSend, handleSend])

  const handleKeyDown = useCallback((e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter sends; Shift+Enter (or IME composition) inserts a newline.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      handleSend()
    }
    else if (e.key === 'Escape' && options?.onEscape) options.onEscape()
  }, [value, handleSend, options?.onEscape])

  return {
    value,
    setValue,
    handleSend,
    handleKeyDown,
    waiting,
  }
}

import { useEffect, useState, useCallback, RefObject } from 'react'
import { EURUS_DRAFT, useDraft } from '../lib/drafts'
import { ClipboardData } from '../types/api'

interface Options {
  inputRef?: RefObject<HTMLTextAreaElement | null>
  canSend?: boolean // false keeps the text: nobody would receive it
  onEscape?: () => void
  beforeSend?: (text: string) => string // last say on the text, e.g. to add the attachments
  connect?: () => Promise<boolean>
  onSent?: () => void
}

export function useMessageComposer(clipboardHistory: ClipboardData[], options?: Options) {
  const [value, setValue] = useDraft(EURUS_DRAFT) // only Eurus' box uses this hook
  const [attachedContext, setAttachedContext] = useState<ClipboardData[]>([])
  const [waiting, setWaiting] = useState(false)

  const toggleContext = useCallback((item: ClipboardData) => {
    setAttachedContext((prev) => {
      const exists = prev.find((c) => c.content === item.content)
      if (exists) return prev.filter((c) => c.content !== item.content)
      return [...prev, item]
    })
    options?.inputRef?.current?.focus()
  }, [options?.inputRef])

  const handleSend = useCallback(() => {
    if (!value.trim()) return
    if (options?.canSend === false) {
      if (!options.connect || waiting) return
      setWaiting(true)
      options.connect().then((connected) => { if (!connected) setWaiting(false) }, () => setWaiting(false))
      return
    }
    const opts: { context?: ClipboardData[] } = {}
    if (attachedContext.length) opts.context = attachedContext
    const text = value.trim()
    window.eurus?.sendMessage(options?.beforeSend ? options.beforeSend(text) : text, opts)
    setValue('')
    setAttachedContext([])
    options?.inputRef?.current?.focus()
    options?.onSent?.()
  }, [value, attachedContext, waiting, options?.inputRef, options?.canSend, options?.beforeSend, options?.connect, options?.onSent])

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

  const isAttached = useCallback(
    (item: ClipboardData) => attachedContext.some((c) => c.content === item.content),
    [attachedContext],
  )

  const availableItems = clipboardHistory.filter((item) => !isAttached(item)).slice(0, 5)
  const hasContext = attachedContext.length > 0

  return {
    value,
    setValue,
    attachedContext,
    handleSend,
    handleKeyDown,
    toggleContext,
    isAttached,
    availableItems,
    hasContext,
    waiting,
  }
}

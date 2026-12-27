import { useEffect, useState, type RefObject } from 'react'
import type { ConfirmationRequest } from '../types/api'
import QuestionCard from './QuestionCard'

/** The open questions the backend holds while the chat is in view. */
export function useQuestions(): ConfirmationRequest[] {
  const [open, setOpen] = useState<ConfirmationRequest[]>([])
  useEffect(() => {
    const off = window.eurus?.onQuestionsState(setOpen)
    window.eurus?.confirmationQuestions().then(setOpen).catch(() => {})
    return () => off?.()
  }, [])
  return open
}

/** Tells the backend while a session's panel is in view (its tab, not minimised, its window not
 *  hidden): its questions are answered in it instead of the floating window. */
export function usePanelInView(ref: RefObject<HTMLElement | null>, session: string) {
  useEffect(() => {
    const el = ref.current
    if (!el) return
    let onScreen = false
    const report = () => window.eurus?.confirmationPanel(session, onScreen && !document.hidden)
    const seen = new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; report() })
    seen.observe(el)
    document.addEventListener('visibilitychange', report)
    return () => {
      seen.disconnect()
      document.removeEventListener('visibilitychange', report)
      window.eurus?.confirmationPanel(session, false)
    }
  }, [ref, session])
}

/** The next card waiting: over the text box, the one of the session in view first. In Eurus'
 *  chat its own confirmations are a `bubble` at the end of the conversation instead. A panel
 *  shows only its `own` session's. */
export default function OpenQuestions({ session, bubble, questionsOnly, own }: { session?: string; bubble?: boolean; questionsOnly?: boolean; own?: boolean }) {
  const all = useQuestions()
  const open = all.filter((q) => (own ? q.source === 'question' && q.panelId === session : bubble ? q.source !== 'question' : !questionsOnly || q.source === 'question'))
  const current = open.find((q) => q.panelId === session) ?? open[0]
  if (!current?.card) return null
  const from = current.panelId && current.panelId !== session && `De la sesión ${current.panelId}`
  return (
    <div key={current.id} className="eu-well" ref={bubble ? (el) => el?.scrollIntoView({ block: 'nearest' }) : undefined}
      style={bubble ? { margin: 0, padding: 12, alignSelf: 'flex-start', width: 'min(100%, 420px)', flexShrink: 0 }
        : { margin: own ? '0 var(--eu-gap) var(--eu-gap)' : '0 0 var(--eu-gap)', padding: 12, maxHeight: '55%', overflowY: 'auto', flexShrink: 0 }}>
      {(open.length > 1 || from) && (
        <div style={{ fontSize: 11, color: 'var(--color-fg-tertiary)', marginBottom: 6 }}>
          {[from, open.length > 1 && `${open.length} preguntas esperan`].filter(Boolean).join(' · ')}
        </div>
      )}
      <QuestionCard title={current.card.title} detail={current.card.detail} options={current.options} freeText={current.source === 'question'}
        onAnswer={(optionId, text) => window.eurus?.confirmationRespond({ requestId: current.id, optionId, text })} />
    </div>
  )
}

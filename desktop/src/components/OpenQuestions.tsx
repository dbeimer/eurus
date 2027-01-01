import { useCallback, useEffect, useState, type RefObject } from 'react'
import type { ConfirmationRequest } from '../types/api'
import { sessionName, useAgents } from '../hooks/useAgents'
import { modelOffer } from '../lib/eurusCard'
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
  const agents = useAgents()
  // Estable: en línea se repetiría en cada trozo y arrastraría el chat abajo.
  const reveal = useCallback((el: HTMLDivElement | null) => el?.scrollIntoView({ block: 'nearest' }), [])
  const open = all.filter((q) => (own ? q.source === 'question' && q.panelId === session : bubble ? q.source !== 'question' : !questionsOnly || q.source === 'question'))
  const current = open.find((q) => q.panelId === session) ?? open[0]
  if (!current?.card) return null
  // Eurus's own card comes from nowhere else.
  const from = current.panelId !== session && current.panelId !== 'eurus' ? current.panelId : undefined
  const origin = agents.find((a) => a.session === from)
  return (
    <div key={current.id} className="eu-well eu-asked" data-own={own || undefined} ref={bubble ? reveal : undefined}>
      <div className="eu-asked-scroll">
      <QuestionCard title={current.card.title} detail={current.card.detail} criteria={current.card.criteria} offer={modelOffer(current.card)} options={current.options} freeText={current.source === 'question'}
        origin={(open.length > 1 || from) && (
          <>
            {from && <>De la sesión <button className="eu-info-link eu-origin" onClick={() => window.eurus?.panelShow(from)}>{origin ? sessionName(origin) : 'Sesión'}</button></>}
            {from && open.length > 1 && ' · '}
            {open.length > 1 && `${open.length} preguntas esperan`}
          </>
        )}
        parts={current.card.parts} send={current.card.send} form={current.form && { ...current.form, id: current.id }}
        onAnswer={(optionId, text, model, last) => window.eurus?.confirmationRespond({ requestId: current.id, optionId, text, model, ...last })} />
      </div>
    </div>
  )
}

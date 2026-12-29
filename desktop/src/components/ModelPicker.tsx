import { useState } from 'react'
import type { TaskDetail } from '../hooks/useTasks'
import type { ModelOffer } from '../lib/eurusCard'

/** The models an agent offers now, with Eurus' proposal marked and why. */
export default function ModelPicker({ offer, value, onChange, disabled }: {
  offer: ModelOffer; value: string; onChange: (model: string) => void; disabled?: boolean
}) {
  return (
    <label className="eu-field-label">
      Modelo
      <select className="eu-field" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        {offer.models.map((m) => (
          <option key={m.id} value={m.id}>{m.name}{offer.proposed === m.id ? ' · propuesto' : offer.current === m.id ? ' · en uso' : ''}</option>
        ))}
      </select>
      {offer.proposed && offer.reason ? <span>{offer.reason}</span> : null}
    </label>
  )
}

/** Choose the model and go: the analysis of a new session, or code that was left for later. */
export function StartWithModel({ offer, label, onStart }: { offer: ModelOffer; label: string; onStart: (model?: string) => Promise<unknown> }) {
  const [chosen, setChosen] = useState<string | null>(null)  // until then it follows the proposal, which may come later
  const [starting, setStarting] = useState(false)
  const model = chosen ?? offer.proposed ?? offer.current ?? offer.models[0]?.id
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--eu-gap)' }}>
      {offer.models.length > 1 && <ModelPicker offer={offer} value={model ?? ''} onChange={setChosen} disabled={starting} />}
      <button className="eu-outline-btn" style={{ alignSelf: 'flex-start' }} disabled={starting}
        onClick={() => { setStarting(true); void onStart(model).finally(() => setStarting(false)) }}>{label}</button>
    </div>
  )
}

/** The code left for later, or whose plan was just accepted part by part: nothing starts alone. */
export function StartCode({ task, onStart }: { task: Pick<TaskDetail, 'codeModels' | 'codeModel' | 'codeModelReason'>; onStart: (model?: string) => Promise<unknown> }) {
  const marked = task.codeModelReason ? { proposed: task.codeModel } : { current: task.codeModel }
  return <StartWithModel label="Empezar el código" offer={{ models: task.codeModels ?? [], reason: task.codeModelReason, ...marked }} onStart={onStart} />
}

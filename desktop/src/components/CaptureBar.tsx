import { useEffect, useRef, useState } from 'react'
import { ArrowUp, X } from 'lucide-react'
import { useNewTask, useTasks } from '../hooks/useTasks'
import { projectName } from '../lib/tasks'

const SAVED_MS = 1500

export default function CaptureBar({ onClose }: { onClose: () => void }) {
  const inputRef = useRef<HTMLInputElement>(null)
  const { projects, active } = useTasks(false)
  const [picked, setPicked] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const project = picked ?? active ?? 'general'
  const { title, setTitle, busy, error, add } = useNewTask(project, () => { setSaved(true); window.eurus?.captureDone() })

  useEffect(() => {
    if (!saved || title) return
    const t = setTimeout(onClose, SAVED_MS)
    return () => clearTimeout(t)
  }, [saved, title]) // eslint-disable-line react-hooks/exhaustive-deps

  const cancel = () => { window.eurus?.captureDone(); onClose() }
  const hint = error ?? (saved && !title && `Guardada en ${projectName(project)}`)
  return (
    <form className="eu-well eu-pill" onSubmit={(e) => void add(e)}
      onPointerDown={() => { if (!document.hasFocus()) window.eurus?.inputFocus() }}
      onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); cancel() } }}>
      <div className="eu-pill-row">
        <button type="button" className="eu-ghost" onClick={cancel} title="Cancelar (Esc)"><X size={16} strokeWidth={1.5} /></button>
        <input ref={inputRef} className="eu-input" autoFocus value={title} onFocus={() => setSaved(false)}
          onChange={(e) => setTitle(e.target.value)} aria-label="Nueva tarea" placeholder="Nueva tarea…" />
        {hint && <span className={error ? 'eu-hint eu-info-error' : 'eu-hint'} role={error ? 'alert' : 'status'}>{hint}</span>}
        {projects.length > 0 && (
          <select className="eu-select" value={project} onChange={(e) => { setPicked(e.target.value); inputRef.current?.focus() }}
            aria-label="Dónde se guarda" title="Dónde se guarda">
            {projects.map((p) => <option key={p} value={p}>{projectName(p)}</option>)}
          </select>
        )}
        <button className="eu-send" disabled={!title.trim() || busy} title="Guardar la tarea"><ArrowUp size={16} strokeWidth={2} /></button>
      </div>
    </form>
  )
}

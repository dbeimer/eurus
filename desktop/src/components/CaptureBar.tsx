import { useEffect, useRef, useState } from 'react'
import { ArrowUp, X } from 'lucide-react'
import { taskRpc, whyNot } from '../hooks/useTasks'

const label = (project: string) => (project === 'general' ? 'General' : project)
const SAVED_MS = 1500

/** A new task in one line (⌥⌘T, `/tarea`), straight to its card without Eurus in between, so a
 *  call goes on meanwhile. It goes to the card in use, or to the one picked. */
export default function CaptureBar({ onClose }: { onClose: () => void }) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [title, setTitle] = useState('')
  const [projects, setProjects] = useState(['general'])
  const [picked, setPicked] = useState<string | null>(null)
  const [active, setActive] = useState('general')
  const [state, setState] = useState<'writing' | 'saving' | 'saved'>('writing')
  const [error, setError] = useState<string | null>(null)
  const project = picked ?? active

  useEffect(() => {
    void taskRpc<{ projects?: string[]; active?: string | null }>('taskList', {}).then((r) => {
      if (r?.projects?.length) setProjects(r.projects)
      if (r?.active) setActive(r.active)
    })
  }, [])
  useEffect(() => {
    if (state !== 'saved') return
    window.eurus?.captureDone()
    const t = setTimeout(onClose, SAVED_MS)
    // Asked for again before it closes: the keyboard comes back and this is the next one.
    const again = () => { setTitle(''); setState('writing') }
    window.addEventListener('focus', again)
    return () => { clearTimeout(t); window.removeEventListener('focus', again) }
  }, [state]) // eslint-disable-line react-hooks/exhaustive-deps

  const cancel = () => { window.eurus?.captureDone(); onClose() }
  const save = async () => {
    if (!title.trim() || state === 'saving') return
    setState('saving')
    const r = await taskRpc('taskAction', { action: 'add', title, project })
    setState(r?.ok ? 'saved' : 'writing')
    setError(whyNot(r))
  }

  if (state === 'saved') {
    return <div className="eu-well eu-pill eu-capture"><p role="status">Guardada en {label(project)}</p></div>
  }
  return (
    <form className="eu-well eu-pill eu-capture" onSubmit={(e) => { e.preventDefault(); void save() }}
      // Clicking the main window doesn't activate Eurus: without the keyboard, ask for it.
      onPointerDown={() => { if (!document.hasFocus()) window.eurus?.inputFocus() }}
      onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); cancel() } }}>
      <button type="button" className="eu-ghost" onClick={cancel} title="Cancelar (Esc)"><X size={16} strokeWidth={1.5} /></button>
      <input ref={inputRef} autoFocus value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Nueva tarea" placeholder="Nueva tarea…" />
      {error && <span className="eu-hint" role="alert" title={error}>{error}</span>}
      <select className="eu-select" value={project} onChange={(e) => { setPicked(e.target.value); inputRef.current?.focus() }} aria-label="Dónde se guarda" title="Dónde se guarda">
        {projects.map((p) => <option key={p} value={p}>{label(p)}</option>)}
      </select>
      <button className="eu-send" disabled={!title.trim() || state === 'saving'} title="Guardar la tarea"><ArrowUp size={16} strokeWidth={2} /></button>
    </form>
  )
}

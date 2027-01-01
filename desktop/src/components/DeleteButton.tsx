import { useState } from 'react'
import { Trash2 } from 'lucide-react'

export default function DeleteButton({ what, onDelete, className = 'eu-ghost eu-del', size = 15, disabled }: {
  what: string; onDelete: () => void; className?: string; size?: number; disabled?: boolean
}) {
  const [armed, setArmed] = useState(false)
  const label = armed ? `Pulsa otra vez para borrar ${what}` : `Borrar ${what}`
  return (
    <button type="button" className={className} data-armed={armed || undefined} title={label} aria-label={label} disabled={disabled}
      onBlur={() => setArmed(false)}
      onClick={(e) => { e.stopPropagation(); setArmed(!armed); if (armed) onDelete() }}>
      <Trash2 size={size} strokeWidth={1.5} />
    </button>
  )
}

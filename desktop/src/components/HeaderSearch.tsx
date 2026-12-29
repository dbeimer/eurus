import { Search } from 'lucide-react'

export default function HeaderSearch({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return (
    <label className="eu-ctx-search" data-filled={value ? '' : undefined} title={label}>
      <Search size={15} strokeWidth={1.5} />
      <input value={value} onChange={(e) => onChange(e.target.value)} placeholder={label} aria-label={label} spellCheck={false} />
    </label>
  )
}

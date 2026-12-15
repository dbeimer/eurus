import React from 'react'
import { Plus } from 'lucide-react'
import { ClipboardData } from '../types/api'
import { TYPE_ICONS, truncate } from '../constants/clipboard'

interface ClipboardSuggestionsProps {
  items: ClipboardData[]
  onAttach: (item: ClipboardData) => void
  maxTruncate?: number
  size?: 'sm' | 'md'
}

const SIZE_CLASSES = {
  sm: 'flex items-center gap-1 px-1.5 h-[18px] text-[10px] text-fg-tertiary cursor-pointer whitespace-nowrap shrink-0 transition-colors bg-surface-alt hover:bg-surface-hover hover:text-fg-2',
  md: 'flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] text-fg-tertiary cursor-pointer whitespace-nowrap shrink-0 transition-colors bg-surface-alt border border-edge-soft hover:bg-surface-hover',
} as const

const ICON_SIZE = { sm: 9, md: 10 } as const

const ClipboardSuggestions: React.FC<ClipboardSuggestionsProps> = ({ items, onAttach, maxTruncate = 25, size = 'md' }) => {
  if (items.length === 0) return null
  return (
    <div style={{
      display: 'flex', gap: '6px', overflowX: 'auto', scrollbarWidth: 'none',
      minHeight: size === 'sm' ? '22px' : '24px', alignItems: 'center',
    }}>
      {items.map((item, i) => {
        const Icon = TYPE_ICONS[item.type] || TYPE_ICONS.text
        return (
          <div key={i} onClick={() => onAttach(item)} className={SIZE_CLASSES[size]}>
            <Icon size={ICON_SIZE[size]} strokeWidth={1.5} style={{ opacity: 0.6 }} />
            <span>{item.type === 'image' ? 'Imagen' : truncate(item.content, maxTruncate)}</span>
            <Plus size={ICON_SIZE[size]} strokeWidth={1.5} style={{ opacity: 0.3 }} />
          </div>
        )
      })}
    </div>
  )
}

export default ClipboardSuggestions

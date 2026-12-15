import React from 'react'
import { X } from 'lucide-react'
import { ClipboardData } from '../types/api'
import { TYPE_ICONS, TYPE_ACCENTS, truncate } from '../constants/clipboard'

interface ContextBadgesProps {
  items: ClipboardData[]
  onRemove: (item: ClipboardData) => void
  maxTruncate?: number
}

const ContextBadges: React.FC<ContextBadgesProps> = ({ items, onRemove, maxTruncate = 30 }) => {
  if (items.length === 0) return null

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
      {items.map((item, i) => {
        const Icon = TYPE_ICONS[item.type] || TYPE_ICONS.text
        return (
          <div key={i} onClick={() => onRemove(item)}
            style={{
              display: 'flex', alignItems: 'center', gap: '4px', padding: '2px 8px',
              background: TYPE_ACCENTS[item.type] || TYPE_ACCENTS.text,
              fontSize: '11px', color: 'var(--color-fg-2)', cursor: 'pointer',
            }}>
            <Icon size={11} strokeWidth={1.5} style={{ opacity: 0.7 }} />
            <span>{item.type === 'image' ? 'Imagen' : truncate(item.content, maxTruncate)}</span>
            <X size={10} strokeWidth={1.5} style={{ color: 'var(--color-fg-tertiary)', marginLeft: '2px' }} />
          </div>
        )
      })}
    </div>
  )
}

export default ContextBadges

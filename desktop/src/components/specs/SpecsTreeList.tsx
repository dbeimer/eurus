import React, { useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import type { SpecChange, SpecTree, SpecsSelection } from '../../types/specs'

interface Props {
  trees: SpecTree[]
  warnings: string[]
  selection: SpecsSelection | null
  onSelect: (sel: SpecsSelection) => void
}

const STATUS_LABEL: Record<SpecChange['status'], string> = {
  'in-progress': 'in-progress',
  complete: 'complete',
  'no-tasks': 'no-tasks',
}

const rowStyle = (active: boolean): React.CSSProperties => ({
  display: 'flex', flexDirection: 'column', gap: 3, padding: '6px 12px', cursor: 'pointer', fontSize: 12,
  background: active ? 'var(--color-surface-hover)' : 'transparent',
  color: active ? 'var(--color-fg)' : 'var(--color-fg-muted)',
})

const Progress: React.FC<{ change: SpecChange }> = ({ change }) => {
  if (change.total === 0) return null
  const pct = Math.round((change.done / change.total) * 100)
  return (
    <div style={{ height: 3, borderRadius: 2, background: 'var(--color-edge-soft)', overflow: 'hidden' }}>
      <div style={{ width: `${pct}%`, height: '100%', background: change.status === 'complete' ? 'var(--color-success, var(--color-accent))' : 'var(--color-accent)' }} />
    </div>
  )
}

const ChangeRow: React.FC<{ change: SpecChange; active: boolean; onClick: () => void; archived?: boolean }> = ({ change, active, onClick, archived }) => (
  <div onClick={onClick} style={rowStyle(active)} title={change.error ?? undefined}>
    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
      <span style={{ fontWeight: active ? 600 : 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{change.name}</span>
      <span style={{ fontFamily: 'monospace', fontSize: 11, flexShrink: 0 }}>
        {change.total > 0 ? `${change.done}/${change.total}` : STATUS_LABEL[change.status]}
      </span>
    </div>
    <Progress change={change} />
    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: 'var(--color-fg-ghost)' }}>
      <span>{change.error ? '[error]' : STATUS_LABEL[change.status]}</span>
      <span>{archived ? change.archived_on ?? '' : change.created ?? ''}</span>
    </div>
  </div>
)

const SpecsTreeList: React.FC<Props> = ({ trees, warnings, selection, onSelect }) => {
  const [openArchive, setOpenArchive] = useState<Record<string, boolean>>({})
  return (
    <div style={{ padding: '6px 0 12px' }}>
      {trees.map((tree) => (
        <section key={tree.rel} style={{ marginBottom: 10 }}>
          <div style={{ padding: '8px 12px 4px', fontSize: 11, fontWeight: 600, letterSpacing: 0.3, color: 'var(--color-fg-muted)', textTransform: 'uppercase' }}>
            {tree.rel}
          </div>
          {tree.changes.length === 0 && <div style={{ padding: '2px 12px', fontSize: 11, color: 'var(--color-fg-ghost)' }}>Sin cambios activos</div>}
          {tree.changes.map((c) => (
            <ChangeRow
              key={c.name}
              change={c}
              active={selection?.tree === tree.rel && selection.change === c.name}
              onClick={() => onSelect({ tree: tree.rel, change: c.name, artifact: c.artifacts[0] ?? 'proposal' })}
            />
          ))}
          {tree.archived.length > 0 && (
            <>
              <div
                onClick={() => setOpenArchive((p) => ({ ...p, [tree.rel]: !p[tree.rel] }))}
                style={{ display: 'flex', alignItems: 'center', gap: 4, padding: '6px 12px', fontSize: 11, color: 'var(--color-fg-ghost)', cursor: 'pointer' }}
              >
                {openArchive[tree.rel] ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
                Archivados ({tree.archived.length})
              </div>
              {openArchive[tree.rel] && tree.archived.map((c) => (
                <ChangeRow key={`${c.archived_on}-${c.name}`} change={c} active={false} onClick={() => {}} archived />
              ))}
            </>
          )}
          {tree.specs.length > 0 && (
            <div style={{ padding: '8px 12px 4px', fontSize: 11, color: 'var(--color-fg-ghost)' }}>Specs</div>
          )}
          {tree.specs.map((s) => {
            const active = selection?.tree === tree.rel && selection.spec === s.id
            return (
              <div key={s.id} onClick={() => onSelect({ tree: tree.rel, spec: s.id, artifact: 'spec' })} style={{ ...rowStyle(active), flexDirection: 'row', justifyContent: 'space-between', padding: '4px 12px' }}>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.id}</span>
                <span style={{ fontFamily: 'monospace', fontSize: 11 }}>{s.requirements}</span>
              </div>
            )
          })}
          {tree.warnings.map((w) => <div key={w} style={{ padding: '2px 12px', fontSize: 11, color: 'var(--color-warning, orange)' }}>{w}</div>)}
        </section>
      ))}
      {warnings.map((w) => <div key={w} style={{ padding: '2px 12px', fontSize: 11, color: 'var(--color-warning, orange)' }}>{w}</div>)}
    </div>
  )
}

export default SpecsTreeList

import React, { useEffect, useState } from 'react'
import { MessageSquare, Square, SquareCheck } from 'lucide-react'
import MarkdownRenderer from '../MarkdownRenderer'
import { groupTasks } from '../../lib/specTasks'
import type { SpecChange, SpecMain, SpecTree, SpecTask, SpecsViewResult } from '../../types/specs'

interface Props {
  root: string
  tree: SpecTree
  change?: SpecChange
  spec?: SpecMain
  artifact: string
  version: number // changes on every list reload → refetch the text
  onArtifact: (artifact: string) => void
}

const SpecsDetail: React.FC<Props> = ({ root, tree, change, spec, artifact, version, onArtifact }) => {
  const [view, setView] = useState<SpecsViewResult | null>(null)
  const tabs = change ? change.artifacts : ['spec']
  const current = tabs.includes(artifact) ? artifact : tabs[0]

  useEffect(() => {
    let cancelled = false
    const payload = change
      ? { root, tree: tree.rel, change: change.name, artifact: current }
      : { root, tree: tree.rel, spec: spec?.id ?? '' }
    window.eurus?.specsView(payload).then((res) => {
      if (!cancelled) setView(res ?? { ok: false, code: 'unavailable' })
    })
    return () => { cancelled = true }
  }, [root, tree.rel, change?.name, spec?.id, current, version])

  const title = change ? change.name : `spec ${spec?.id ?? ''}`
  const tasks = view?.ok ? view.tasks : undefined

  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 14px', borderBottom: '1px solid var(--color-edge-soft)', flexShrink: 0 }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--color-fg)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{title}</div>
          <div style={{ fontSize: 11, color: 'var(--color-fg-ghost)' }}>
            {tree.project}/{tree.rel}{change ? ` · ${change.status} · ${change.done}/${change.total}` : spec ? ` · ${spec.requirements} requisitos` : ''}
          </div>
        </div>
        <button
          onClick={() => window.eurus?.specsTalk()}
          title="Lleva el foco al asistente; el contexto llega por el estado compartido"
          style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '4px 10px', borderRadius: 6, border: '1px solid var(--color-edge-soft)', background: 'transparent', color: 'var(--color-fg)', cursor: 'pointer', fontSize: 12 }}
        >
          <MessageSquare size={13} strokeWidth={1.5} /> Hablar de esto
        </button>
      </div>
      {tabs.length > 1 && <div style={{ display: 'flex', gap: 2, padding: '6px 10px 0', flexShrink: 0 }}>
        {tabs.map((t) => (
          <button
            key={t}
            onClick={() => onArtifact(t)}
            style={{
              padding: '4px 10px', borderRadius: 6, border: 'none', cursor: 'pointer', fontSize: 12, fontFamily: 'monospace',
              background: t === current ? 'var(--color-surface-hover)' : 'transparent',
              color: t === current ? 'var(--color-fg)' : 'var(--color-fg-muted)',
            }}
          >
            {t}
          </button>
        ))}
      </div>}
      <div style={{ flex: 1, overflowY: 'auto', padding: '8px 16px 16px' }}>
        {!view ? (
          <span style={{ fontSize: 12, color: 'var(--color-fg-muted)' }}>Cargando…</span>
        ) : view.ok && current === 'tasks' && tasks ? (
          <Checklist tasks={tasks} text={view.text} />
        ) : view.ok ? (
          // The header already names the document: drop a leading H1 that repeats it.
          <MarkdownRenderer content={view.text.replace(/^#\s[^\n]*\n+/, '')} />
        ) : (
          <span style={{ fontSize: 12, color: 'var(--color-warning, orange)' }}>
            {`Error ${view.code}${view.detail ? `: ${view.detail}` : ''}`}
          </span>
        )}
      </div>
    </>
  )
}

// tasks.md as a checklist: progress on top, one section per numbered heading, one row per
// task. The markdown is not shown; the file has a fixed shape and the CLI reads it the same way.
const Checklist: React.FC<{ tasks: SpecTask[]; text: string }> = ({ tasks, text }) => {
  const done = tasks.filter((t) => t.done).length
  const pct = tasks.length ? Math.round((done / tasks.length) * 100) : 0
  return (
    <div style={{ fontSize: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12 }}>
        <div style={{ flex: 1, height: 4, borderRadius: 2, background: 'var(--color-edge-soft)', overflow: 'hidden' }}>
          <div style={{ width: `${pct}%`, height: '100%', background: pct === 100 ? 'var(--color-success, var(--color-accent))' : 'var(--color-accent)' }} />
        </div>
        <span style={{ fontFamily: 'monospace', fontSize: 11, color: 'var(--color-fg-muted)', flexShrink: 0 }}>{done}/{tasks.length} · {pct} %</span>
      </div>
      {groupTasks(tasks, text).map((group) => (
        <section key={group.title} style={{ marginBottom: 12 }}>
          <div style={{ fontWeight: 600, color: 'var(--color-fg-muted)', marginBottom: 4 }}>{group.title}</div>
          {group.tasks.map((t, i) => (
            <div
              key={`${t.id ?? 'x'}-${i}`}
              title={t.text}
              style={{ display: 'flex', alignItems: 'flex-start', gap: 8, padding: '3px 0', color: t.done ? 'var(--color-fg-ghost)' : 'var(--color-fg)' }}
            >
              {t.done
                ? <SquareCheck size={14} strokeWidth={1.5} style={{ flexShrink: 0, marginTop: 1, color: 'var(--color-success, var(--color-accent))' }} />
                : <Square size={14} strokeWidth={1.5} style={{ flexShrink: 0, marginTop: 1 }} />}
              {t.id && <span style={{ fontFamily: 'monospace', flexShrink: 0, color: 'var(--color-fg-muted)' }}>{t.id}</span>}
              <span style={{ textDecoration: t.done ? 'line-through' : 'none', overflow: 'hidden', textOverflow: 'ellipsis', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical' }}>{t.text}</span>
            </div>
          ))}
        </section>
      ))}
    </div>
  )
}

export default SpecsDetail

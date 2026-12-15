import React, { useCallback, useEffect, useRef, useState } from 'react'
import SpecsTreeList from './SpecsTreeList'
import SpecsDetail from './SpecsDetail'
import type { SpecsFocus, SpecsListResult, SpecsSelection } from '../../types/specs'

interface Props {
  root: string
  selection: SpecsSelection | null
  onSelect: (sel: SpecsSelection | null) => void
}

// One project: list on the left, detail on the right. Every load re-syncs the
// disk watch and the shared focus so Eurus sees what the user sees.
const baseName = (p: string) => p.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || p

const SpecsProjectView: React.FC<Props> = ({ root, selection, onSelect }) => {
  const [data, setData] = useState<SpecsListResult | null>(null)
  const [version, setVersion] = useState(0) // bumps on every reload so the detail refetches
  const loading = useRef(false)

  const load = useCallback(async () => {
    if (loading.current) return
    loading.current = true
    try {
      const result = await window.eurus?.specsList(root)
      setData(result ?? { ok: false, code: 'unavailable' })
      setVersion((v) => v + 1)
      window.eurus?.specsWatch(result?.ok ? result.trees.map((t) => t.path) : [])
    } finally {
      loading.current = false
    }
  }, [root])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    const offChanged = window.eurus?.onSpecsChanged(() => { void load() })
    return () => { offChanged?.() }
  }, [load])

  // Shared focus: the active tab's root is published as soon as it is open, so Eurus's
  // `specs` tool knows the project; the selection and its progress are added when there is
  // one. Cleared when this tab unmounts (tab switch or window close).
  useEffect(() => {
    const tree = selection && data?.ok ? data.trees.find((t) => t.rel === selection.tree) : undefined
    const change = tree?.changes.find((c) => c.name === selection?.change)
    const focus: SpecsFocus = {
      root,
      project: data?.ok ? data.trees[0]?.project ?? baseName(root) : baseName(root),
      updatedAt: Date.now(),
      ...(tree && (change || selection?.spec) ? { ...selection, project: tree.project } : {}),
      ...(change ? { status: change.status, done: change.done, total: change.total } : {}),
    }
    window.eurus?.specsFocus(focus)
  }, [root, selection, data])
  useEffect(() => () => { window.eurus?.specsFocus(null) }, [])

  if (!data) return <Message text="Cargando…" />
  if (!data.ok) {
    const text = data.code === 'root-invalid' ? 'La carpeta ya no existe'
      : `Error ${data.code}${data.detail ? `: ${data.detail}` : ''}`
    return <Message text={text} />
  }
  if (data.trees.length === 0) return <Message text="Sin árboles OpenSpec en esta carpeta" />

  const tree = selection ? data.trees.find((t) => t.rel === selection.tree) : undefined
  const change = tree && selection?.change ? tree.changes.find((c) => c.name === selection.change) : undefined
  const spec = tree && selection?.spec ? tree.specs.find((s) => s.id === selection.spec) : undefined

  // A row of its own: the well around it is a column, which stacked the detail under the list.
  return (
    <div style={{ display: 'flex', minHeight: 0, minWidth: 0 }}>
      <div style={{ width: 280, flexShrink: 0, overflowY: 'auto', borderRight: '1px solid var(--color-edge-soft)' }}>
        <SpecsTreeList trees={data.trees} warnings={data.warnings} selection={selection} onSelect={onSelect} />
      </div>
      <div style={{ flex: 1, minWidth: 0, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
        {tree && (change || spec) && selection ? (
          <SpecsDetail
            root={root}
            tree={tree}
            change={change}
            spec={spec}
            artifact={selection.artifact}
            version={version}
            onArtifact={(artifact) => onSelect({ ...selection, artifact })}
          />
        ) : (
          <Message text="Selecciona un cambio o una spec" />
        )}
      </div>
    </div>
  )
}

const Message: React.FC<{ text: string }> = ({ text }) => (
  <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--color-fg-muted)', fontSize: 13 }}>
    {text}
  </div>
)

export default SpecsProjectView

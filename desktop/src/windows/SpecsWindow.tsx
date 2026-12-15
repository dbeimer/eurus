import React, { useCallback, useEffect, useState } from 'react'
import { ListChecks, Plus, X } from 'lucide-react'
import { EuCard, EuHeader } from '../components/EuWindow'
import SpecsProjectView from '../components/specs/SpecsProjectView'
import type { SpecsSelection, SpecsTabs } from '../types/specs'

const baseName = (p: string) => p.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || p

// One tab per project root; only the active tab is mounted, its selection is
// kept here so switching back restores it. Tabs persist in the settings store.
const SpecsWindow: React.FC<{ initialRoot?: string | null }> = ({ initialRoot }) => {
  const [tabs, setTabs] = useState<SpecsTabs | null>(null)
  const [selections, setSelections] = useState<Record<string, SpecsSelection | null>>({})

  const addRoot = useCallback(async (raw: string) => {
    const real = (await window.eurus?.specsRealpath(raw)) || raw
    setTabs((prev) => {
      const roots = prev?.roots ?? []
      return { roots: roots.includes(real) ? roots : [...roots, real], active: real }
    })
  }, [])

  useEffect(() => {
    window.eurus?.specsGetTabs().then(async (saved) => {
      setTabs(saved ?? { roots: [], active: null })
      if (initialRoot) await addRoot(initialRoot)
    })
    const off = window.eurus?.onSpecsAddRoot((root) => { void addRoot(root) })
    return () => { off?.() }
  }, [initialRoot, addRoot])

  useEffect(() => {
    if (tabs) void window.eurus?.specsSetTabs(tabs)
  }, [tabs])

  const pick = async () => {
    const dir = await window.eurus?.acpSelectDirectory()
    if (dir) await addRoot(dir)
  }

  const closeTab = (root: string) => {
    setTabs((prev) => {
      if (!prev) return prev
      const roots = prev.roots.filter((r) => r !== root)
      const active = prev.active === root ? roots[roots.length - 1] ?? null : prev.active
      return { roots, active }
    })
  }

  const active = tabs?.active && tabs.roots.includes(tabs.active) ? tabs.active : tabs?.roots[0] ?? null

  return (
    <EuCard>
      <EuHeader
        mark={<ListChecks size={16} strokeWidth={1.5} />}
        title="Specs"
        tabs={
          <>
            {tabs?.roots.map((root) => (
              <button
                key={root}
                className="eu-tab"
                data-active={root === active}
                onClick={() => setTabs((prev) => (prev ? { ...prev, active: root } : prev))}
                title={root}
              >
                <span>{baseName(root)}</span>
                <span
                  role="button"
                  onClick={(e) => { e.stopPropagation(); closeTab(root) }}
                  title="Cerrar pestaña"
                  style={{ display: 'flex', opacity: 0.6 }}
                >
                  <X size={11} strokeWidth={1.5} />
                </span>
              </button>
            ))}
            <button className="eu-ghost" onClick={pick} title="Añadir proyecto">
              <Plus size={15} strokeWidth={1.5} />
            </button>
          </>
        }
      />

      <div className="eu-well eu-bare eu-fill">
        {active ? (
          <SpecsProjectView
            key={active}
            root={active}
            selection={selections[active] ?? null}
            onSelect={(sel) => setSelections((prev) => ({ ...prev, [active]: sel }))}
          />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 10, color: 'var(--color-fg-muted)', fontSize: 13 }}>
            <span>Ningún proyecto abierto</span>
            <button className="eu-primary" onClick={pick}>
              <Plus size={15} strokeWidth={2} /> Añadir proyecto
            </button>
          </div>
        )}
      </div>
    </EuCard>
  )
}

export default SpecsWindow

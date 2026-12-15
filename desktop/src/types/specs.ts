// Shapes returned by Eurus' `specsList` / `specsView` RPCs and the shared
// focus the specs window publishes as the participant attribute
// `eurus.state.specs`. Contract: openspec/changes/add-spec-window.

export interface SpecTask {
  id: string | null
  text: string
  done: boolean
}

export type ChangeStatus = 'no-tasks' | 'in-progress' | 'complete'

export interface SpecChange {
  name: string
  status: ChangeStatus
  done: number
  total: number
  created: string | null
  archived_on: string | null
  artifacts: string[]
  error: string | null
}

export interface SpecMain {
  id: string
  requirements: number
  path: string
}

export interface SpecTree {
  project: string
  rel: string
  path: string
  changes: SpecChange[]
  archived: SpecChange[]
  specs: SpecMain[]
  warnings: string[]
}

export interface SpecsError {
  ok: false
  code: string
  detail?: string
}

export type SpecsListResult = { ok: true; warnings: string[]; trees: SpecTree[] } | SpecsError
// `tasks` comes with the `tasks` artifact, as `openspec instructions apply` lists them.
export type SpecsViewResult = { ok: true; title: string; text: string; tasks?: SpecTask[]; warning?: string } | SpecsError

export interface SpecsSelection {
  tree: string // tree `rel`
  change?: string
  spec?: string
  artifact: string // proposal | design | tasks | spec:<id> | spec
}

// `root` and `project` are published while the tab is open; the selection fields only
// when something is selected.
export interface SpecsFocus extends Partial<SpecsSelection> {
  root: string
  project: string
  status?: ChangeStatus
  done?: number
  total?: number
  updatedAt: number
}

export interface SpecsTabs {
  roots: string[]
  active: string | null
}

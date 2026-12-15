import type { NodeKind } from '../../types/configGraph'

// Single source of truth for everything that varies per node kind: the
// human-readable label, the column x in auto-layout, the palette color
// (used by both the node shell and the minimap), and whether it belongs to
// the optional architecture layer.
//
// Adding a new kind means adding one entry here — the inspector header,
// the minimap, the layout, the group container and the architecture toggle
// pick it up automatically.

export interface KindMeta {
  /** Inspector header title. */
  label: string
  /** Plural label shown in the group container. */
  groupLabel: string
  /** Belongs to the architecture (Phase 2) layer that can be toggled off. */
  isStatic: boolean
  /** Auto-layout column x. Stored as the *parent group's* x; child positions
   * are computed relative inside the group when grouped mode is on, or as
   * `column.x` when it's off. */
  columnX: number
  /** Inner row height when packing many nodes in this kind's column. */
  rowHeight: number
  /** Inner node width when this kind sits inside a group container. */
  nodeWidth: number
  /** Minimap dot color. */
  miniMapColor: string
  /** Group container border color (rgba with 0.22 alpha). */
  groupAccent: string
  /** Group container badge bg. */
  groupCountBg: string
  /** Optional vertical offset inside the group's column — used when two
   * kinds share an x (storage stacks below bridge endpoints). */
  columnYOffset?: number
}

// All node kinds, in a stable left-to-right order. The order also drives the
// group rendering so dependents appear to the right of providers.
export const KIND_META: Record<NodeKind, KindMeta | undefined> = {
  'external-service': {
    label: 'External service',
    groupLabel: 'External services',
    isStatic: true,
    columnX: -480,
    rowHeight: 130,
    nodeWidth: 200,
    miniMapColor: 'rgba(220,220,220,0.7)',
    groupAccent: 'rgba(255,255,255,0.22)',
    groupCountBg: 'rgba(255,255,255,0.12)',
  },
  'acp-profile': {
    label: 'ACP profile',
    groupLabel: 'ACP profiles',
    isStatic: false,
    columnX: 0,
    rowHeight: 110,
    nodeWidth: 200,
    miniMapColor: 'rgba(255,195,110,0.85)',
    groupAccent: 'rgba(255,195,110,0.22)',
    groupCountBg: 'rgba(255,195,110,0.18)',
  },
  brain: {
    label: 'Cerebro',
    groupLabel: 'Brain',
    isStatic: false,
    columnX: 400,
    rowHeight: 130,
    nodeWidth: 220,
    miniMapColor: 'rgba(255,150,220,0.95)',
    groupAccent: 'rgba(255,150,220,0.22)',
    groupCountBg: 'rgba(255,150,220,0.18)',
  },
  'eurus-mcp': {
    label: 'Eurus MCP',
    groupLabel: 'Eurus MCP',
    isStatic: true,
    columnX: 820,
    rowHeight: 110,
    nodeWidth: 200,
    miniMapColor: 'rgba(180,220,255,0.85)',
    groupAccent: 'rgba(180,220,255,0.22)',
    groupCountBg: 'rgba(180,220,255,0.18)',
  },
  'mcp-server': {
    label: 'MCP server',
    groupLabel: 'MCP servers',
    isStatic: false,
    columnX: 820,
    rowHeight: 110,
    nodeWidth: 200,
    miniMapColor: 'rgba(167,113,247,0.85)',
    groupAccent: 'rgba(167,113,247,0.22)',
    groupCountBg: 'rgba(167,113,247,0.18)',
    // Eurus MCP shares this column and lives at the top — push the regular
    // MCP servers below it.
    columnYOffset: 200,
  },
  'backend-module': {
    label: 'Backend module',
    groupLabel: 'Backend modules',
    isStatic: true,
    columnX: 1100,
    rowHeight: 120,
    nodeWidth: 200,
    miniMapColor: 'rgba(255,170,120,0.8)',
    groupAccent: 'rgba(255,170,120,0.22)',
    groupCountBg: 'rgba(255,170,120,0.18)',
  },
  tool: {
    label: 'MCP tool',
    groupLabel: 'Eurus tools',
    isStatic: true,
    columnX: 1380,
    rowHeight: 90,
    nodeWidth: 200,
    miniMapColor: 'rgba(180,220,200,0.7)',
    groupAccent: 'rgba(180,220,200,0.22)',
    groupCountBg: 'rgba(180,220,200,0.18)',
  },
  'bridge-endpoint': {
    label: 'Bridge endpoint',
    groupLabel: 'Bridge endpoints',
    isStatic: true,
    columnX: 1640,
    rowHeight: 80,
    nodeWidth: 200,
    miniMapColor: 'rgba(220,180,140,0.7)',
    groupAccent: 'rgba(220,180,140,0.22)',
    groupCountBg: 'rgba(220,180,140,0.18)',
  },
  'storage-file': {
    label: 'Storage file',
    groupLabel: 'Storage',
    isStatic: true,
    columnX: 1640,
    rowHeight: 90,
    nodeWidth: 180,
    miniMapColor: 'rgba(140,200,220,0.7)',
    groupAccent: 'rgba(140,200,220,0.22)',
    groupCountBg: 'rgba(140,200,220,0.18)',
    columnYOffset: 600,
  },
  'ipc-channel': {
    label: 'IPC channel',
    groupLabel: 'IPC channels',
    isStatic: true,
    columnX: 2040,
    rowHeight: 80,
    nodeWidth: 180,
    miniMapColor: 'rgba(140,180,220,0.7)',
    groupAccent: 'rgba(140,180,220,0.22)',
    groupCountBg: 'rgba(140,180,220,0.18)',
  },
  hook: {
    label: 'React hook',
    groupLabel: 'React hooks',
    isStatic: true,
    columnX: 2540,
    rowHeight: 90,
    nodeWidth: 180,
    miniMapColor: 'rgba(220,200,160,0.7)',
    groupAccent: 'rgba(220,200,160,0.22)',
    groupCountBg: 'rgba(220,200,160,0.18)',
  },
  component: {
    label: 'React component',
    groupLabel: 'React components',
    isStatic: true,
    columnX: 3040,
    rowHeight: 80,
    nodeWidth: 180,
    miniMapColor: 'rgba(160,220,160,0.7)',
    groupAccent: 'rgba(160,220,160,0.22)',
    groupCountBg: 'rgba(160,220,160,0.18)',
  },
  window: {
    label: 'Window',
    groupLabel: 'Windows',
    isStatic: true,
    columnX: 3540,
    rowHeight: 110,
    nodeWidth: 200,
    miniMapColor: 'rgba(180,200,220,0.7)',
    groupAccent: 'rgba(180,200,220,0.22)',
    groupCountBg: 'rgba(180,200,220,0.18)',
  },
  // Future kinds — kept undefined so the type stays exhaustive.
  session: undefined,
  'tool-call': undefined,
  'voice-agent': undefined,
}

// Convenience set used by ConfigGraph to filter the architecture layer.
export const STATIC_KINDS = new Set<NodeKind>(
  (Object.entries(KIND_META) as [NodeKind, KindMeta | undefined][])
    .filter(([, m]) => m?.isStatic)
    .map(([k]) => k),
)

// Edge color palette. Centralized so the same map drives MiniMap-style
// previews if we ever need them.
export const EDGE_COLOR: Record<string, string> = {
  'uses-acp': 'rgba(255,195,110,0.6)',
  'uses-mcp': 'rgba(167,113,247,0.6)',
  'exposes-tool': 'rgba(180,220,200,0.45)',
  'calls-endpoint': 'rgba(220,180,140,0.55)',
  'sends-ipc': 'rgba(167,113,247,0.45)',
  'listens-ipc': 'rgba(126,231,135,0.45)',
  'uses-hook': 'rgba(180,200,220,0.45)',
  'uses-component': 'rgba(160,220,160,0.45)',
  'requires-module': 'rgba(255,170,120,0.55)',
  'handles-ipc': 'rgba(255,215,110,0.5)',
  'emits-ipc': 'rgba(126,231,135,0.5)',
  'persists-to': 'rgba(140,200,220,0.55)',
  'connects-to': 'rgba(180,180,255,0.55)',
  logical: 'rgba(220,200,160,0.5)',
}

export function edgeColor(kind: string): string {
  return EDGE_COLOR[kind] ?? 'rgba(255,255,255,0.35)'
}

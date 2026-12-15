import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  applyNodeChanges,
  type Node,
  type Edge,
  type NodeTypes,
  type Connection,
  type NodeChange,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Plus, Loader2, RotateCcw, Network, Layers } from 'lucide-react'
import { useConfigGraph } from '../../hooks/useConfigGraph'
import type {
  ConfigGraph as ConfigGraphData,
  ConfigGraphNode,
} from '../../types/configGraph'
import { AcpProfileNode } from './nodes/AcpProfileNode'
import { McpServerNode } from './nodes/McpServerNode'
import { BrainNode } from './nodes/BrainNode'
import { EurusMcpNode } from './nodes/EurusMcpNode'
import { IpcChannelNode } from './nodes/IpcChannelNode'
import { ToolNode } from './nodes/ToolNode'
import { BridgeEndpointNode } from './nodes/BridgeEndpointNode'
import { HookNode } from './nodes/HookNode'
import { WindowNode } from './nodes/WindowNode'
import { ComponentNode } from './nodes/ComponentNode'
import { BackendModuleNode } from './nodes/BackendModuleNode'
import { StorageFileNode } from './nodes/StorageFileNode'
import { ExternalServiceNode } from './nodes/ExternalServiceNode'
import { GroupNode } from './nodes/GroupNode'
import { NodeInspector } from './inspector/NodeInspector'
import { KIND_META, STATIC_KINDS, edgeColor } from './kindMeta'
import type { NodeKind } from '../../types/configGraph'

const nodeTypes: NodeTypes = {
  'acp-profile': AcpProfileNode as never,
  'mcp-server': McpServerNode as never,
  brain: BrainNode as never,
  'eurus-mcp': EurusMcpNode as never,
  'ipc-channel': IpcChannelNode as never,
  tool: ToolNode as never,
  'bridge-endpoint': BridgeEndpointNode as never,
  hook: HookNode as never,
  window: WindowNode as never,
  component: ComponentNode as never,
  'backend-module': BackendModuleNode as never,
  'storage-file': StorageFileNode as never,
  'external-service': ExternalServiceNode as never,
  'cg-group': GroupNode as never,
}

const GROUP_HEADER_HEIGHT = 40
const GROUP_PADDING_X = 16
const GROUP_PADDING_BOTTOM = 16

const groupIdForKind = (kind: NodeKind) => `g-${kind}`

const POS_STORAGE_KEY = 'configGraph:positions'

type PositionMap = Record<string, { x: number; y: number }>

function loadStoredPositions(): PositionMap {
  try {
    const raw = localStorage.getItem(POS_STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? (parsed as PositionMap) : {}
  } catch {
    return {}
  }
}

function saveStoredPositions(positions: PositionMap) {
  try {
    localStorage.setItem(POS_STORAGE_KEY, JSON.stringify(positions))
  } catch {
    /* localStorage may be disabled — ignore. */
  }
}

function computeLayout(graph: ConfigGraphData): Map<string, { x: number; y: number }> {
  const positions = new Map<string, { x: number; y: number }>()

  // Bucket nodes by kind so we can lay each column independently.
  const byKind = new Map<NodeKind, typeof graph.nodes>()
  for (const n of graph.nodes) {
    if (!byKind.has(n.kind)) byKind.set(n.kind, [])
    byKind.get(n.kind)!.push(n)
  }

  for (const [kind, kindNodes] of byKind.entries()) {
    const meta = KIND_META[kind]
    if (!meta) continue
    const baseY = meta.columnYOffset ?? 0
    kindNodes.forEach((n, i) => {
      positions.set(n.id, {
        x: meta.columnX,
        y: baseY + i * meta.rowHeight,
      })
    })
  }

  return positions
}

const ARCH_STORAGE_KEY = 'configGraph:showArchitecture'
const GROUPED_STORAGE_KEY = 'configGraph:grouped'

function ConfigGraphInner() {
  const { graph, isLoading, error, updateNode, createNode, deleteNode } = useConfigGraph()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [createBusy, setCreateBusy] = useState<'acp' | 'mcp' | null>(null)
  const [showArchitecture, setShowArchitecture] = useState<boolean>(() => {
    try {
      return localStorage.getItem(ARCH_STORAGE_KEY) === '1'
    } catch {
      return false
    }
  })
  const [grouped, setGrouped] = useState<boolean>(() => {
    try {
      return localStorage.getItem(GROUPED_STORAGE_KEY) === '1'
    } catch {
      return false
    }
  })
  // Internal node state. We keep React Flow as the source of truth for
  // positions during interaction (drag, pan, zoom) and only re-derive from
  // `graph` when the backend payload actually changes — that way drag ticks
  // don't trigger a full rebuild of the nodes array.
  const [rfNodes, setRfNodes] = useState<Node[]>([])
  // Position cache that survives reloads. We read it during sync but never
  // re-render off of it — it's a static lookup, not part of state.
  const storedPositionsRef = useRef<PositionMap>(loadStoredPositions())

  const layout = useMemo(() => (graph ? computeLayout(graph) : new Map()), [graph])

  // Sync backend graph → internal node state. Preserves position from the
  // current React Flow state (which includes any drag the user just did).
  useEffect(() => {
    if (!graph) {
      setRfNodes([])
      return
    }
    setRfNodes((prev) => {
      const prevById = new Map(prev.map((n) => [n.id, n]))
      const stored = storedPositionsRef.current
      const visible = showArchitecture
        ? graph.nodes
        : graph.nodes.filter((n) => !STATIC_KINDS.has(n.kind))

      if (!grouped) {
        return visible.map((n) => {
          const existing = prevById.get(n.id)
          const position =
            existing?.position ?? stored[n.id] ?? layout.get(n.id) ?? { x: 0, y: 0 }
          return {
            id: n.id,
            type: n.kind,
            position,
            data: n.data,
            draggable: true,
            selected: existing?.selected ?? false,
          } as Node
        })
      }

      // Grouped mode: bucket by kind, emit parent group + relatively-positioned children.
      const buckets = new Map<NodeKind, typeof visible>()
      for (const n of visible) {
        if (!buckets.has(n.kind)) buckets.set(n.kind, [])
        buckets.get(n.kind)!.push(n)
      }

      const groupNodes: Node[] = []
      const childNodes: Node[] = []

      for (const [kind, kindNodes] of buckets.entries()) {
        const meta = KIND_META[kind]
        if (!meta || kindNodes.length === 0) {
          // No layout meta — fall back to flat layout for this kind.
          for (const n of kindNodes) {
            const existing = prevById.get(n.id)
            const position =
              existing?.position ?? stored[n.id] ?? layout.get(n.id) ?? { x: 0, y: 0 }
            childNodes.push({
              id: n.id,
              type: n.kind,
              position,
              data: n.data,
              draggable: true,
              selected: existing?.selected ?? false,
            } as Node)
          }
          continue
        }

        const groupId = groupIdForKind(kind)
        const width = meta.nodeWidth + GROUP_PADDING_X * 2
        const height =
          GROUP_HEADER_HEIGHT + kindNodes.length * meta.rowHeight + GROUP_PADDING_BOTTOM
        const groupY = meta.columnYOffset ?? 0

        const prevGroup = prevById.get(groupId)
        const groupPos =
          prevGroup?.position ?? stored[groupId] ?? { x: meta.columnX, y: groupY }

        groupNodes.push({
          id: groupId,
          type: 'cg-group',
          position: groupPos,
          data: {
            label: meta.groupLabel,
            count: kindNodes.length,
            width,
            height,
            accent: meta.groupAccent,
            countBg: meta.groupCountBg,
          },
          draggable: true,
          selectable: false,
          style: { width, height, zIndex: 0 },
        } as Node)

        kindNodes.forEach((n, i) => {
          const existing = prevById.get(n.id)
          childNodes.push({
            id: n.id,
            type: n.kind,
            parentId: groupId,
            extent: 'parent',
            position: {
              x: GROUP_PADDING_X,
              y: GROUP_HEADER_HEIGHT + i * meta.rowHeight,
            },
            data: n.data,
            draggable: true,
            selected: existing?.selected ?? false,
          } as Node)
        })
      }

      // Parent nodes MUST appear before their children in the array.
      return [...groupNodes, ...childNodes]
    })
  }, [graph, layout, showArchitecture, grouped])

  // Set of node IDs in the selected node's immediate neighborhood — the node
  // itself plus everything connected by an edge. Null when nothing is selected
  // (all nodes treated as "in scope" so nothing is dimmed).
  const neighborIds = useMemo<Set<string> | null>(() => {
    if (!selectedId || !graph) return null
    const set = new Set<string>([selectedId])
    for (const e of graph.edges) {
      if (e.source === selectedId) set.add(e.target)
      if (e.target === selectedId) set.add(e.source)
    }
    return set
  }, [selectedId, graph])

  // Sync selectedId → React Flow's internal `selected` flag so the custom
  // node components receive `selected: true` and apply their highlight.
  // Also apply a dim opacity to nodes that aren't neighbors of the selection.
  useEffect(() => {
    setRfNodes((prev) => {
      const changes: NodeChange[] = prev.map((n) => ({
        type: 'select' as const,
        id: n.id,
        selected: n.id === selectedId,
      }))
      const next = applyNodeChanges(changes, prev) as Node[]
      return next.map((n) => {
        // Group containers stay fully visible — they're scaffolding.
        if (n.type === 'cg-group') return n
        const inScope = !neighborIds || neighborIds.has(n.id)
        const targetOpacity = inScope ? 1 : 0.22
        const currentOpacity = (n.style?.opacity as number | undefined) ?? 1
        if (currentOpacity === targetOpacity) return n
        return { ...n, style: { ...n.style, opacity: targetOpacity } }
      })
    })
  }, [selectedId, neighborIds])

  // applyNodeChanges keeps node refs stable for nodes that didn't change in
  // this tick. Drag-end is the only moment we touch localStorage.
  const handleNodesChange = useCallback((changes: NodeChange[]) => {
    setRfNodes((prev) => {
      const next = applyNodeChanges(changes, prev)
      // Persist only positions of top-level nodes (groups in grouped mode,
      // raw nodes otherwise). Children inside groups have positions relative
      // to their parent and shouldn't be cached as absolute.
      let dirty = false
      const nodeById = new Map(next.map((n) => [n.id, n]))
      for (const ch of changes) {
        if (ch.type !== 'position' || ch.dragging !== false || !ch.position) continue
        const node = nodeById.get(ch.id)
        if (!node) continue
        const isChildOfGroup = !!(node as Node & { parentId?: string }).parentId
        if (isChildOfGroup) continue
        storedPositionsRef.current[ch.id] = ch.position
        dirty = true
      }
      if (dirty) saveStoredPositions(storedPositionsRef.current)
      return next
    })
  }, [])

  const handleResetLayout = useCallback(() => {
    storedPositionsRef.current = {}
    saveStoredPositions({})
    // Snap nodes back to the auto-layout without losing data/selection.
    setRfNodes((prev) =>
      prev.map((n) => ({
        ...n,
        position: layout.get(n.id) ?? { x: 0, y: 0 },
      })),
    )
  }, [layout])

  const handleToggleArchitecture = useCallback(() => {
    setShowArchitecture((prev) => {
      const next = !prev
      try {
        localStorage.setItem(ARCH_STORAGE_KEY, next ? '1' : '0')
      } catch {
        /* ignore */
      }
      return next
    })
  }, [])

  const handleToggleGrouped = useCallback(() => {
    setGrouped((prev) => {
      const next = !prev
      try {
        localStorage.setItem(GROUPED_STORAGE_KEY, next ? '1' : '0')
      } catch {
        /* ignore */
      }
      return next
    })
  }, [])

  const rfEdges: Edge[] = useMemo(() => {
    if (!graph) return []
    const visibleNodeIds = new Set(
      (showArchitecture
        ? graph.nodes
        : graph.nodes.filter((n) => !STATIC_KINDS.has(n.kind))
      ).map((n) => n.id),
    )
    return graph.edges
      .filter((e) => visibleNodeIds.has(e.source) && visibleNodeIds.has(e.target))
      .map((e) => {
        const incident =
          !!selectedId && (e.source === selectedId || e.target === selectedId)
        const dimmed = !!selectedId && !incident
        const baseOpacity = e.edgeSource === 'static' ? 0.55 : 0.85
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          type: 'smoothstep',
          animated: incident || e.edgeSource === 'runtime',
          label: incident ? e.kind : undefined,
          labelStyle: incident
            ? {
                fontSize: 9,
                fill: 'rgba(255,255,255,0.85)',
                fontFamily: 'ui-monospace, SFMono-Regular, monospace',
              }
            : undefined,
          labelBgStyle: incident
            ? { fill: 'rgba(20,18,14,0.85)' }
            : undefined,
          labelBgPadding: incident ? ([4, 2] as [number, number]) : undefined,
          labelBgBorderRadius: incident ? 4 : undefined,
          style: {
            stroke: edgeColor(e.kind),
            strokeWidth: incident ? 2.2 : 1.2,
            strokeDasharray: e.edgeSource === 'static' ? '4 3' : undefined,
            opacity: dimmed ? 0.08 : baseOpacity,
          },
          zIndex: incident ? 10 : 0,
        }
      })
  }, [graph, showArchitecture, selectedId])

  const handleNodeClick = useCallback(
    (_e: React.MouseEvent, n: Node) => {
      // Group containers aren't real graph nodes — skip them.
      if (n.type === 'cg-group') return
      setSelectedId(n.id)
    },
    [],
  )
  const handlePaneClick = useCallback(() => setSelectedId(null), [])

  const handleConnect = useCallback(
    (conn: Connection) => {
      if (!graph || !conn.source || !conn.target) return
      // Only the Brain node can originate config edges in Phase 1.
      if (conn.source !== 'brain') return
      const target = graph.nodes.find((n) => n.id === conn.target)
      if (!target) return
      const brain = graph.nodes.find((n): n is Extract<ConfigGraphNode, { kind: 'brain' }> => n.kind === 'brain')
      if (!brain) return

      if (target.kind === 'acp-profile') {
        updateNode('brain', 'brain', { acpProfileId: target.data.profileId })
      } else if (target.kind === 'mcp-server') {
        const next = brain.data.mcpServerIds.includes(target.data.serverId)
          ? brain.data.mcpServerIds
          : [...brain.data.mcpServerIds, target.data.serverId]
        updateNode('brain', 'brain', { mcpServerIds: next })
      }
    },
    [graph, updateNode],
  )

  const selected = useMemo(
    () => (selectedId ? graph?.nodes.find((n) => n.id === selectedId) ?? null : null),
    [graph, selectedId],
  )

  const handleCreateAcp = async () => {
    setCreateBusy('acp')
    try {
      const id = await createNode({
        kind: 'acp-profile',
        data: { name: 'nuevo perfil', command: '' },
      })
      setSelectedId(id)
    } finally {
      setCreateBusy(null)
    }
  }

  const handleCreateMcp = async () => {
    setCreateBusy('mcp')
    try {
      const serverId = `mcp-${Date.now().toString(36)}`
      const id = await createNode({
        kind: 'mcp-server',
        data: { serverId, type: 'stdio', command: '' },
      })
      setSelectedId(id)
    } finally {
      setCreateBusy(null)
    }
  }

  return (
    <div
      style={{
        position: 'relative',
        width: '100%',
        height: '100%',
        overflow: 'hidden',
      }}
    >
      <style>{`
        .cg-flow,
        .cg-flow .react-flow__renderer,
        .cg-flow .react-flow__viewport { background: transparent !important; }
        .cg-flow .react-flow__attribution { display: none; }
        .cg-flow .react-flow__background { opacity: 0.3; }
        .cg-flow .react-flow__pane { cursor: grab; }
        .cg-flow .react-flow__pane.dragging { cursor: grabbing; }
        .cg-flow .react-flow__node { cursor: grab; }
        .cg-flow .react-flow__node.dragging,
        .cg-flow .react-flow__node:active { cursor: grabbing; }
        .cg-flow .react-flow__handle {
          width: 8px;
          height: 8px;
          background: rgba(255,195,110,0.85);
          border: 1px solid rgba(15,12,8,0.9);
          opacity: 0;
          transition: opacity 160ms ease, transform 160ms ease;
        }
        .cg-flow .react-flow__node:hover .react-flow__handle {
          opacity: 0.9;
          transform: scale(1.15);
        }
        .cg-flow .react-flow__handle.connectable:hover {
          opacity: 1;
          transform: scale(1.4);
        }
        .cg-flow .react-flow__edge-path {
          stroke-linecap: round;
        }
        .cg-flow .react-flow__edge.selected .react-flow__edge-path {
          stroke-width: 2.4 !important;
        }
        .cg-flow .react-flow__controls {
          box-shadow: none;
          border: 1px solid rgba(255,195,110,0.18);
          border-radius: 6px;
          overflow: hidden;
          backdrop-filter: blur(10px);
          -webkit-backdrop-filter: blur(10px);
        }
        .cg-flow .react-flow__controls button {
          background: rgba(20,15,10,0.45);
          border-bottom: 1px solid rgba(255,195,110,0.12);
          color: rgba(255,195,110,0.8);
        }
        .cg-flow .react-flow__controls button:hover {
          background: rgba(40,30,15,0.6);
        }
        .cg-flow .react-flow__minimap {
          backdrop-filter: blur(10px);
          -webkit-backdrop-filter: blur(10px);
        }
        @keyframes cg-spin { to { transform: rotate(360deg); } }
        .cg-spin { animation: cg-spin 0.8s linear infinite; }
      `}</style>

      {/* Header + acciones */}
      <div
        style={{
          position: 'absolute',
          top: 0,
          left: 0,
          right: 0,
          padding: '12px 16px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          zIndex: 10,
          pointerEvents: 'none',
        }}
      >
        <div style={{ pointerEvents: 'auto' }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: 'rgba(255,255,255,0.92)' }}>
            Configuración del asistente
          </div>
          <div style={{ fontSize: 10, color: 'rgba(255,255,255,0.45)' }}>
            Edición bidireccional · cambios persisten en acp-settings.json
          </div>
        </div>
        <div style={{ display: 'flex', gap: 6, pointerEvents: 'auto' }}>
          <ToolbarButton
            label="ACP"
            busy={createBusy === 'acp'}
            onClick={handleCreateAcp}
          />
          <ToolbarButton
            label="MCP"
            busy={createBusy === 'mcp'}
            onClick={handleCreateMcp}
          />
          <button
            onClick={handleToggleArchitecture}
            title="Mostrar/ocultar capa estática (IPC, tools, hooks, ventanas)"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              padding: '5px 9px',
              background: showArchitecture
                ? 'rgba(140,180,220,0.14)'
                : 'rgba(255,255,255,0.04)',
              border: showArchitecture
                ? '1px solid rgba(140,180,220,0.45)'
                : '1px solid rgba(255,255,255,0.12)',
              borderRadius: 6,
              color: showArchitecture
                ? 'rgba(180,210,235,0.95)'
                : 'rgba(255,255,255,0.7)',
              fontSize: 10,
              fontWeight: 600,
              letterSpacing: '0.04em',
              cursor: 'pointer',
            }}
          >
            <Network size={11} strokeWidth={1.8} />
            Arquitectura
          </button>
          <button
            onClick={handleToggleGrouped}
            title="Agrupar nodos por tipo"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              padding: '5px 9px',
              background: grouped
                ? 'rgba(220,200,160,0.14)'
                : 'rgba(255,255,255,0.04)',
              border: grouped
                ? '1px solid rgba(220,200,160,0.45)'
                : '1px solid rgba(255,255,255,0.12)',
              borderRadius: 6,
              color: grouped
                ? 'rgba(235,215,170,0.95)'
                : 'rgba(255,255,255,0.7)',
              fontSize: 10,
              fontWeight: 600,
              letterSpacing: '0.04em',
              cursor: 'pointer',
            }}
          >
            <Layers size={11} strokeWidth={1.8} />
            Agrupar
          </button>
          <button
            onClick={handleResetLayout}
            title="Volver al layout automático"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              padding: '5px 9px',
              background: 'rgba(255,255,255,0.04)',
              border: '1px solid rgba(255,255,255,0.12)',
              borderRadius: 6,
              color: 'rgba(255,255,255,0.7)',
              fontSize: 10,
              fontWeight: 600,
              letterSpacing: '0.04em',
              cursor: 'pointer',
            }}
          >
            <RotateCcw size={11} strokeWidth={1.8} />
            Reset
          </button>
        </div>
      </div>

      {error && (
        <div
          style={{
            position: 'absolute',
            top: 50,
            left: 16,
            right: selected ? 360 : 16,
            padding: '6px 10px',
            background: 'rgba(255,123,123,0.1)',
            border: '1px solid rgba(255,123,123,0.35)',
            borderRadius: 6,
            color: '#ff7b7b',
            fontSize: 11,
            zIndex: 9,
          }}
        >
          {error}
        </div>
      )}

      {isLoading && !graph && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'rgba(255,255,255,0.5)',
            gap: 6,
            fontSize: 12,
          }}
        >
          <Loader2 size={14} className="cg-spin" /> Cargando configuración…
        </div>
      )}

      <ReactFlow
        className="cg-flow"
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        onNodeClick={handleNodeClick}
        onPaneClick={handlePaneClick}
        onConnect={handleConnect}
        onNodesChange={handleNodesChange}
        proOptions={{ hideAttribution: true }}
        fitView
        fitViewOptions={{ padding: 0.3, maxZoom: 1.0 }}
        nodesDraggable
        nodesConnectable
        elementsSelectable
        selectNodesOnDrag={false}
        panOnDrag
        panOnScroll
        zoomOnScroll
        zoomOnPinch
        zoomOnDoubleClick={false}
        minZoom={0.3}
        maxZoom={1.6}
      >
        <Background color="rgba(255,195,110,0.08)" gap={28} />
        <Controls showInteractive={false} />
        <MiniMap
          pannable
          zoomable
          ariaLabel="Mapa de la configuración"
          maskColor="rgba(0,0,0,0.55)"
          nodeColor={(node) =>
            (node.type && KIND_META[node.type as NodeKind]?.miniMapColor) ||
            'rgba(255,255,255,0.6)'
          }
          style={{
            background: 'rgba(15,12,8,0.6)',
            border: '1px solid rgba(255,195,110,0.18)',
            borderRadius: 6,
          }}
        />
      </ReactFlow>

      {selected && graph && (
        <NodeInspector
          node={selected}
          graph={graph}
          onClose={() => setSelectedId(null)}
          onUpdate={updateNode}
          onDelete={deleteNode}
        />
      )}
    </div>
  )
}

function ToolbarButton({
  label,
  busy,
  onClick,
}: {
  label: string
  busy: boolean
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      disabled={busy}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        padding: '5px 9px',
        background: 'rgba(255,195,110,0.08)',
        border: '1px solid rgba(255,195,110,0.3)',
        borderRadius: 6,
        color: 'rgba(255,195,110,0.95)',
        fontSize: 10,
        fontWeight: 600,
        letterSpacing: '0.04em',
        cursor: busy ? 'wait' : 'pointer',
      }}
    >
      {busy ? <Loader2 size={11} className="cg-spin" /> : <Plus size={11} strokeWidth={2} />}
      {label}
    </button>
  )
}

export default function ConfigGraph() {
  return (
    <ReactFlowProvider>
      <ConfigGraphInner />
    </ReactFlowProvider>
  )
}

import { useMemo, useState, useCallback } from 'react'
import {
  ReactFlow,
  Background,
  Controls,
  type Node,
  type Edge,
  type NodeTypes,
  Handle,
  Position,
  ReactFlowProvider,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Wrench, Lock, FileText, X, Mic, Type, ChevronDown, ChevronRight } from 'lucide-react'
import type { ConversationGraph, ConversationNode } from '../types/conversation'

const ORB_SPACING_X = 220
const AURA_DIAMETER = 110      // outer wide soft aura
const HALO_DIAMETER = 56       // mid glow halo
const CORE_DIAMETER = 6        // bright inner dot

interface OrbNodeData extends Record<string, unknown> {
  node: ConversationNode
  index: number
  selected: boolean
}

function OrbNode({ data }: { data: OrbNodeData }) {
  const { node, index, selected } = data
  const status = node.status
  const hasLink = !!node.linkedAcpSession
  const toolCount = node.toolCalls.length

  const isError = status === 'error'
  const isRunning = status === 'in_progress'

  // Stellar palette: bright core + amber halo. Error swaps to red.
  const coreColor = isError ? '#ffd1d1' : 'rgb(var(--ink))'
  const auraInner = isError ? 'rgba(255,140,140,0.55)' : 'rgb(var(--ink) / 0.55)'
  const auraOuter = isError ? 'rgba(255,80,80,0)' : 'rgb(var(--ink) / 0)'
  const haloInner = isError ? 'rgba(255,180,180,0.95)' : 'rgb(var(--ink) / 0.95)'
  const haloOuter = isError ? 'rgba(255,80,80,0)' : 'rgb(var(--ink) / 0)'

  const summaryRaw = node.userInput?.text?.trim() || (node.assistantResponse?.text?.trim() ?? '')
  const summary = summaryRaw.length > 26 ? summaryRaw.slice(0, 26) + '…' : summaryRaw || 'Saludo'
  const date = new Date(node.timestamp)
  const dateLabel = date.toLocaleDateString([], { month: 'short', day: 'numeric' })

  // Bounding box: AURA defines the visual size; we add a tail below for label.
  return (
    <div
      style={{
        position: 'relative',
        width: AURA_DIAMETER,
        height: AURA_DIAMETER + 36,
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        cursor: 'pointer',
      }}
    >
      <Handle type="target" position={Position.Left} style={{ opacity: 0, top: AURA_DIAMETER / 2 }} />
      <Handle type="source" position={Position.Right} style={{ opacity: 0, top: AURA_DIAMETER / 2 }} />

      {/* Outer aura (wide, soft) */}
      <div
        style={{
          position: 'absolute',
          top: 0,
          left: 0,
          width: AURA_DIAMETER,
          height: AURA_DIAMETER,
          borderRadius: '50%',
          background: `radial-gradient(circle, ${auraInner} 0%, ${auraOuter} 65%)`,
          filter: 'blur(2px)',
          opacity: selected ? 1 : 0.65,
          transition: 'opacity 220ms ease, transform 220ms ease',
          transform: selected ? 'scale(1.12)' : 'scale(1)',
          animation: isRunning ? 'cm-aura-pulse 2.2s ease-in-out infinite' : undefined,
          pointerEvents: 'none',
        }}
      />

      {/* Mid halo (sharper bloom) */}
      <div
        style={{
          position: 'absolute',
          top: (AURA_DIAMETER - HALO_DIAMETER) / 2,
          left: (AURA_DIAMETER - HALO_DIAMETER) / 2,
          width: HALO_DIAMETER,
          height: HALO_DIAMETER,
          borderRadius: '50%',
          background: `radial-gradient(circle, ${haloInner} 0%, ${haloOuter} 70%)`,
          opacity: selected ? 1 : 0.9,
          transition: 'opacity 220ms ease',
          animation: isRunning ? 'cm-halo-pulse 1.6s ease-in-out infinite' : undefined,
          pointerEvents: 'none',
        }}
      />

      {/* Bright core */}
      <div
        style={{
          position: 'absolute',
          top: AURA_DIAMETER / 2 - CORE_DIAMETER / 2,
          left: AURA_DIAMETER / 2 - CORE_DIAMETER / 2,
          width: CORE_DIAMETER,
          height: CORE_DIAMETER,
          borderRadius: '50%',
          background: coreColor,
          boxShadow: `
            0 0 4px ${coreColor},
            0 0 10px ${haloInner},
            0 0 22px ${auraInner}
          `,
        }}
      />

      {/* Selection ring (very subtle, only when selected) */}
      {selected && (
        <div
          style={{
            position: 'absolute',
            top: AURA_DIAMETER / 2 - HALO_DIAMETER / 2 - 6,
            left: AURA_DIAMETER / 2 - HALO_DIAMETER / 2 - 6,
            width: HALO_DIAMETER + 12,
            height: HALO_DIAMETER + 12,
            borderRadius: '50%',
            border: '1px dashed rgb(var(--ink) / 0.35)',
            pointerEvents: 'none',
            animation: 'cm-ring-spin 16s linear infinite',
          }}
        />
      )}

      {/* Tool count badge — anchored to the halo edge (north-east) */}
      {toolCount > 0 && (
        <div
          style={{
            position: 'absolute',
            top: AURA_DIAMETER / 2 - HALO_DIAMETER / 2 - 4,
            left: AURA_DIAMETER / 2 + HALO_DIAMETER / 2 - 6,
            minWidth: 16,
            height: 16,
            borderRadius: 8,
            padding: '0 4px',
            background: 'var(--eu-glass), rgb(var(--paper-pop) / 0.92)',
            border: '1px solid rgb(var(--ink) / 0.5)',
            color: 'rgb(var(--ink) / 0.85)',
            fontSize: 9,
            fontWeight: 700,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 2,
            backdropFilter: 'blur(6px)',
            WebkitBackdropFilter: 'blur(6px)',
            zIndex: 2,
          }}
        >
          <Wrench size={8} strokeWidth={2} />
          {toolCount}
        </div>
      )}

      {/* ACP-link badge */}
      {hasLink && (
        <div
          style={{
            position: 'absolute',
            top: AURA_DIAMETER / 2 + HALO_DIAMETER / 2 - 4,
            background: 'var(--eu-glass), rgb(var(--paper-pop) / 0.92)',
            border: '1px solid rgb(var(--ink) / 0.5)',
            borderRadius: 8,
            padding: '1px 6px',
            fontSize: 8,
            color: 'rgb(var(--ink) / 0.85)',
            whiteSpace: 'nowrap',
            fontWeight: 600,
            letterSpacing: '0.04em',
            backdropFilter: 'blur(6px)',
            WebkitBackdropFilter: 'blur(6px)',
            zIndex: 2,
          }}
        >
          ↳ {node.linkedAcpSession?.profile}
        </div>
      )}

      {/* Label under the orb */}
      <div
        style={{
          position: 'absolute',
          top: AURA_DIAMETER + 2,
          left: '50%',
          transform: 'translateX(-50%)',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: 2,
          textAlign: 'center',
          pointerEvents: 'none',
        }}
      >
        <span
          style={{
            fontSize: 10,
            color: selected ? 'rgb(var(--ink) / 0.95)' : 'rgb(var(--ink) / 0.78)',
            fontWeight: 600,
            letterSpacing: '0.01em',
            maxWidth: 160,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          <span style={{ color: 'rgb(var(--ink) / 0.6)', marginRight: 4, fontWeight: 700 }}>{index + 1}.</span>
          {summary}
        </span>
        <span style={{ fontSize: 9, color: 'rgb(var(--ink) / 0.4)', letterSpacing: '0.04em' }}>
          {dateLabel}
        </span>
      </div>
    </div>
  )
}

const nodeTypes: NodeTypes = { orb: OrbNode }

interface ConversationMapProps {
  graph: ConversationGraph
  onClose?: () => void
  onDrillDown?: (acpSessionId: string) => void
}

function ConversationMapInner({ graph, onClose, onDrillDown }: ConversationMapProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const { rfNodes, rfEdges } = useMemo(() => {
    const sortedNodes = [...graph.nodes].sort((a, b) => a.timestamp - b.timestamp)
    const rfNodes: Node[] = sortedNodes.map((n, i) => ({
      id: n.id,
      type: 'orb',
      position: { x: i * ORB_SPACING_X, y: 0 },
      data: { node: n, index: i, selected: n.id === selectedId },
      draggable: false,
    }))
    const rfEdges: Edge[] = []
    for (let i = 1; i < sortedNodes.length; i++) {
      rfEdges.push({
        id: `e-${i}`,
        source: sortedNodes[i - 1].id,
        target: sortedNodes[i].id,
        type: 'smoothstep',
        style: {
          stroke: 'rgb(var(--ink) / 0.55)',
          strokeWidth: 1.25,
          filter: 'drop-shadow(0 0 6px rgb(var(--ink) / 0.45))',
        },
        animated: sortedNodes[i].status === 'in_progress',
      })
    }
    return { rfNodes, rfEdges }
  }, [graph, selectedId])

  const selected = selectedId ? graph.nodes.find((n) => n.id === selectedId) ?? null : null

  const handleNodeClick = useCallback(
    (_e: React.MouseEvent, n: Node) => {
      setSelectedId(n.id)
    },
    [],
  )

  const handlePaneClick = useCallback(() => setSelectedId(null), [])

  return (
    <div
      style={{
        position: 'relative',
        width: '100%',
        height: '100%',
        // No background here — inherit the app-wide overlay from #root so
        // the map matches the rest of the app and doesn't double-darken.
        overflow: 'hidden',
      }}
    >
      <style>{`
        @keyframes cm-halo-pulse {
          0%, 100% { opacity: 0.9; transform: scale(1); }
          50% { opacity: 1; transform: scale(1.06); }
        }
        @keyframes cm-aura-pulse {
          0%, 100% { opacity: 0.55; transform: scale(1); }
          50% { opacity: 0.85; transform: scale(1.15); }
        }
        @keyframes cm-ring-spin {
          from { transform: rotate(0deg); }
          to { transform: rotate(360deg); }
        }
        .cm-flow,
        .cm-flow .react-flow__renderer,
        .cm-flow .react-flow__viewport { background: transparent !important; }
        .cm-flow .react-flow__attribution { display: none; }
        .cm-flow .react-flow__background { opacity: 0.35; }
        .cm-flow .react-flow__controls {
          box-shadow: none;
          border: 1px solid rgb(var(--ink) / 0.18);
          border-radius: 6px;
          overflow: hidden;
          backdrop-filter: blur(10px);
          -webkit-backdrop-filter: blur(10px);
        }
        .cm-flow .react-flow__controls button {
          background: rgb(var(--paper-pop) / 0.6);
          border-bottom: 1px solid rgb(var(--ink) / 0.12);
          color: rgb(var(--ink) / 0.8);
        }
        .cm-flow .react-flow__controls button:hover {
          background: rgb(var(--ink) / 0.12);
        }
      `}</style>

      {/* Header */}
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
          zIndex: 10,
          pointerEvents: 'none',
        }}
      >
        <div style={{ pointerEvents: 'auto' }}>
          <div style={{ fontSize: 13, color: 'rgb(var(--ink) / 0.92)', fontWeight: 600 }}>
            Memoria
          </div>
          <div style={{ fontSize: 10, color: 'rgb(var(--ink) / 0.4)' }}>
            Tu línea de pensamiento con Eurus
            {' · '}
            {graph.nodes.length} {graph.nodes.length === 1 ? 'turno' : 'turnos'}
          </div>
        </div>
        {onClose && (
          <button
            onClick={onClose}
            style={{
              pointerEvents: 'auto',
              background: 'rgb(var(--ink) / 0.06)',
              border: '1px solid rgb(var(--ink) / 0.12)',
              color: 'rgb(var(--ink) / 0.7)',
              borderRadius: 6,
              padding: '4px 8px',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              gap: 4,
              fontSize: 11,
            }}
          >
            <X size={12} strokeWidth={1.5} /> Cerrar
          </button>
        )}
      </div>

      <ReactFlow
        className="cm-flow"
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        onNodeClick={handleNodeClick}
        onPaneClick={handlePaneClick}
        fitView
        fitViewOptions={{ padding: 0.4, maxZoom: 1.1 }}
        proOptions={{ hideAttribution: true }}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable
      >
        <Background color="rgb(var(--ink) / 0.08)" gap={28} />
        <Controls showInteractive={false} />
      </ReactFlow>

      {/* Custom labels under each orb (rendered in screen space, kept aligned by react-flow viewport via simple translation). For MVP we render a parallel layer of fixed-position labels using the same coords; users see them clearly when fitView places nodes. */}

      {selected && (
        <NodeDetailPanel
          node={selected}
          index={graph.nodes.findIndex((n) => n.id === selected.id)}
          onClose={() => setSelectedId(null)}
          onDrillDown={onDrillDown}
        />
      )}

      {graph.nodes.length === 0 && (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'rgb(var(--ink) / 0.4)',
            fontSize: 12,
            fontStyle: 'italic',
          }}
        >
          Aún no hay turnos en esta conversación.
        </div>
      )}
    </div>
  )
}

export default function ConversationMap(props: ConversationMapProps) {
  return (
    <ReactFlowProvider>
      <ConversationMapInner {...props} />
    </ReactFlowProvider>
  )
}

function NodeDetailPanel({
  node,
  index,
  onClose,
  onDrillDown,
}: {
  node: ConversationNode
  index: number
  onClose: () => void
  onDrillDown?: (acpSessionId: string) => void
}) {
  const time = new Date(node.timestamp).toLocaleString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })

  return (
    <div
      style={{
        position: 'absolute',
        top: 60,
        right: 16,
        bottom: 16,
        width: 320,
        background: 'var(--eu-glass), rgb(var(--paper-pop) / 0.7)',
        backdropFilter: 'blur(22px) saturate(140%)',
        WebkitBackdropFilter: 'blur(22px) saturate(140%)',
        border: '1px solid rgb(var(--ink) / 0.18)',
        borderRadius: 12,
        boxShadow: 'var(--eu-shadow-lift), 0 0 60px rgb(var(--ink) / 0.06)',
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
        zIndex: 20,
        animation: 'cm-panel-in 200ms ease-out',
      }}
    >
      <style>{`
        @keyframes cm-panel-in {
          from { opacity: 0; transform: translateX(8px); }
          to { opacity: 1; transform: translateX(0); }
        }
      `}</style>

      {/* Panel header */}
      <div
        style={{
          padding: '12px 14px',
          borderBottom: '1px solid transparent', borderImage: 'var(--eu-line)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
        }}
      >
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ fontSize: 9, color: 'rgb(var(--ink) / 0.7)', fontWeight: 700, letterSpacing: '0.08em', textTransform: 'uppercase' }}>
            Nodo {index + 1}
          </div>
          <div style={{ fontSize: 13, color: 'rgb(var(--ink) / 0.95)', fontWeight: 600, marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {node.userInput?.text || 'Saludo'}
          </div>
          <div style={{ fontSize: 10, color: 'rgb(var(--ink) / 0.4)', marginTop: 2 }}>{time}</div>
        </div>
        <button
          onClick={onClose}
          style={{
            background: 'transparent',
            border: 'none',
            color: 'rgb(var(--ink) / 0.5)',
            cursor: 'pointer',
            display: 'flex',
            padding: 0,
          }}
        >
          <X size={14} strokeWidth={1.5} />
        </button>
      </div>

      {/* Body */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 12 }}>
        {/* Linked ACP */}
        {node.linkedAcpSession && (
          <div
            style={{
              padding: '8px 10px',
              borderRadius: 8,
              border: '1px solid rgb(var(--ink) / 0.3)',
              background: 'rgb(var(--ink) / 0.06)',
              cursor: onDrillDown ? 'pointer' : 'default',
            }}
            onClick={() => onDrillDown?.(node.linkedAcpSession!.sessionId)}
          >
            <div style={{ fontSize: 10, color: 'rgb(var(--ink) / 0.85)', fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase' }}>
              ↳ Submapa ACP
            </div>
            <div style={{ fontSize: 12, color: 'rgb(var(--ink) / 0.9)', marginTop: 4, fontWeight: 600 }}>
              {node.linkedAcpSession.profile}
            </div>
            {node.linkedAcpSession.summary && (
              <div style={{ fontSize: 11, color: 'rgb(var(--ink) / 0.55)', marginTop: 2 }}>
                {node.linkedAcpSession.summary}
              </div>
            )}
          </div>
        )}

        {/* User input */}
        {node.userInput && (
          <Section
            label="Tu mensaje"
            icon={node.userInput.source === 'voice' ? <Mic size={11} /> : <Type size={11} />}
          >
            <p style={{ margin: 0, fontSize: 12, color: 'rgb(var(--ink) / 0.85)', whiteSpace: 'pre-wrap', lineHeight: 1.45 }}>
              {node.userInput.text}
            </p>
          </Section>
        )}

        {/* Agent response */}
        {node.assistantResponse && (
          <Section label="Respuesta">
            <p style={{ margin: 0, fontSize: 12, color: 'rgb(var(--ink) / 0.85)', whiteSpace: 'pre-wrap', lineHeight: 1.45 }}>
              {node.assistantResponse.text}
              {node.assistantResponse.streaming && <span style={{ opacity: 0.6 }}>▍</span>}
            </p>
          </Section>
        )}

        {/* Tool calls */}
        {node.toolCalls.length > 0 && (
          <Section
            label={`Herramientas (${node.toolCalls.length})`}
            icon={<Wrench size={11} />}
          >
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {node.toolCalls.map((tc) => (
                <ToolCallCard key={tc.id} tc={tc} />
              ))}
            </div>
          </Section>
        )}

        {/* Permissions */}
        {node.permissions.length > 0 && (
          <Section label={`Permisos (${node.permissions.length})`} icon={<Lock size={11} />}>
            {node.permissions.map((p) => (
              <div key={p.id} style={{ fontSize: 11, color: 'rgb(var(--ink) / 0.8)', padding: '4px 0' }}>
                <span style={{ marginRight: 6 }}>{p.question}</span>
                <span style={{ color: p.decision === 'allow' ? 'rgb(var(--ink))' : p.decision === 'deny' ? 'var(--color-danger)' : 'rgb(var(--ink) / 0.6)' }}>
                  {p.decision}
                </span>
              </div>
            ))}
          </Section>
        )}

        {/* Opened content */}
        {node.openedContent.length > 0 && (
          <Section label={`Contenido (${node.openedContent.length})`} icon={<FileText size={11} />}>
            {node.openedContent.map((c) => (
              <div key={c.id} style={{ fontSize: 11, color: 'rgb(var(--ink) / 0.8)', padding: '2px 0' }}>
                {c.title} <span style={{ color: 'rgb(var(--ink) / 0.4)' }}>({c.type})</span>
              </div>
            ))}
          </Section>
        )}

      </div>
    </div>
  )
}

function formatPayload(v: unknown): string {
  if (v == null) return ''
  if (typeof v === 'string') return v
  try {
    return JSON.stringify(v, null, 2)
  } catch {
    return String(v)
  }
}

function previewPayload(v: unknown, max = 80): string {
  const s = formatPayload(v).replace(/\s+/g, ' ').trim()
  return s.length > max ? s.slice(0, max) + '…' : s
}

function CodeBlock({ children, label }: { children: string; label?: string }) {
  if (!children) return null
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
      {label && (
        <div style={{ fontSize: 9, color: 'rgb(var(--ink) / 0.6)', fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase' }}>
          {label}
        </div>
      )}
      <pre style={{
        margin: 0,
        fontSize: 10,
        color: 'rgb(var(--ink) / 0.82)',
        fontFamily: 'ui-monospace, monospace',
        whiteSpace: 'pre-wrap',
        wordBreak: 'break-word',
        background: 'rgb(var(--paper) / 0.28)',
        border: '1px solid rgb(var(--ink) / 0.06)',
        borderRadius: 4,
        padding: '6px 8px',
        maxHeight: 200,
        overflow: 'auto',
        lineHeight: 1.45,
      }}>{children}</pre>
    </div>
  )
}

function ToolCallCard({ tc }: { tc: import('../types/conversation').ToolCall }) {
  const time = new Date(tc.ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })

  const hasInput = tc.rawInput != null && (typeof tc.rawInput !== 'object' || Object.keys(tc.rawInput as object).length > 0)
  const hasContent = tc.content != null && (typeof tc.content !== 'object' || (Array.isArray(tc.content) ? tc.content.length > 0 : Object.keys(tc.content as object).length > 0))
  const hasMore = hasInput || hasContent || !!tc.text || tc.bytes != null || (tc.paths && tc.paths.length > 1)

  const [open, setOpen] = useState<boolean>(hasInput || hasContent)

  const inputStr = formatPayload(tc.rawInput)
  const contentStr = formatPayload(tc.content)

  return (
    <div
      style={{
        padding: '8px 10px',
        borderRadius: 8,
        border: '1px solid rgb(var(--ink) / 0.08)',
        background: 'rgb(var(--ink) / 0.03)',
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
      }}
    >
      {/* Header: name + kind + status */}
      <button
        type="button"
        onClick={() => hasMore && setOpen((v) => !v)}
        disabled={!hasMore}
        style={{
          all: 'unset',
          width: '100%',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 6,
          cursor: hasMore ? 'pointer' : 'default',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0 }}>
          {hasMore && (
            <span style={{ display: 'flex', color: 'rgb(var(--ink) / 0.5)' }}>
              {open ? <ChevronDown size={10} /> : <ChevronRight size={10} />}
            </span>
          )}
          <span style={{ fontSize: 11, color: 'rgb(var(--ink) / 0.92)', fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {tc.name}
          </span>
          {(tc.toolKind || tc.kind) && (
            <span style={{
              fontSize: 9,
              fontFamily: 'ui-monospace, monospace',
              color: 'rgb(var(--ink) / 0.8)',
              background: 'rgb(var(--ink) / 0.08)',
              border: '1px solid rgb(var(--ink) / 0.18)',
              padding: '0 4px',
              borderRadius: 3,
              flexShrink: 0,
            }}>
              {tc.toolKind || tc.kind}
            </span>
          )}
        </div>
        <StatusPill status={tc.status} />
      </button>

      {/* Always visible: first path + a one-liner preview of input */}
      {tc.paths && tc.paths.length > 0 && (
        <code style={{
          fontSize: 10,
          color: 'rgb(var(--ink) / 0.55)',
          fontFamily: 'ui-monospace, monospace',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}>
          {tc.paths[0]}
          {tc.paths.length > 1 && (
            <span style={{ color: 'rgb(var(--ink) / 0.35)' }}> +{tc.paths.length - 1}</span>
          )}
        </code>
      )}
      {!open && hasInput && (
        <div style={{
          fontSize: 10,
          color: 'rgb(var(--ink) / 0.5)',
          fontFamily: 'ui-monospace, monospace',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}>
          → {previewPayload(tc.rawInput)}
        </div>
      )}

      {/* Expanded: full input/output */}
      {open && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingTop: 4, borderTop: '1px solid transparent', borderImage: 'var(--eu-line)' }}>
          {tc.paths && tc.paths.length > 1 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
              <div style={{ fontSize: 9, color: 'rgb(var(--ink) / 0.6)', fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase' }}>
                Rutas ({tc.paths.length})
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                {tc.paths.map((p, i) => (
                  <code
                    key={i}
                    style={{
                      fontSize: 10,
                      color: 'rgb(var(--ink) / 0.7)',
                      fontFamily: 'ui-monospace, monospace',
                      wordBreak: 'break-all',
                      lineHeight: 1.4,
                    }}
                  >
                    {p}
                  </code>
                ))}
              </div>
            </div>
          )}
          {hasInput && <CodeBlock label="Argumentos">{inputStr}</CodeBlock>}
          {hasContent && <CodeBlock label="Resultado">{contentStr}</CodeBlock>}
          {tc.text && <CodeBlock label="Detalle">{tc.text}</CodeBlock>}
          {tc.bytes != null && (
            <div style={{ fontSize: 10, color: 'rgb(var(--ink) / 0.55)' }}>
              <span style={{ color: 'rgb(var(--ink) / 0.6)', fontWeight: 700, letterSpacing: '0.06em', textTransform: 'uppercase', marginRight: 6 }}>Bytes</span>
              {tc.bytes}
            </div>
          )}
          <div style={{ fontSize: 10, color: 'rgb(var(--ink) / 0.4)', marginTop: 2 }}>
            {time}
          </div>
        </div>
      )}
    </div>
  )
}

function Section({ label, icon, children }: { label: string; icon?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 9, color: 'rgb(var(--ink) / 0.65)', fontWeight: 700, letterSpacing: '0.08em', textTransform: 'uppercase', marginBottom: 6 }}>
        {icon}
        {label}
      </div>
      {children}
    </div>
  )
}

function StatusPill({ status }: { status: string }) {
  const map: Record<string, { bg: string; fg: string; label: string }> = {
    completed: { bg: 'rgb(var(--ink) / 0.12)', fg: 'rgb(var(--ink))', label: 'ok' },
    failed: { bg: 'rgba(255,123,123,0.12)', fg: 'var(--color-danger)', label: 'error' },
    error: { bg: 'rgba(255,123,123,0.12)', fg: 'var(--color-danger)', label: 'error' },
    cancelled: { bg: 'rgb(var(--ink) / 0.06)', fg: 'rgb(var(--ink) / 0.5)', label: 'cancelado' },
    in_progress: { bg: 'rgb(var(--ink) / 0.14)', fg: 'rgb(var(--ink) / 0.6)', label: 'en curso' },
    pending: { bg: 'rgb(var(--ink) / 0.14)', fg: 'rgb(var(--ink) / 0.6)', label: 'pendiente' },
  }
  const s = map[status] ?? map.completed
  return (
    <span
      style={{
        background: s.bg,
        color: s.fg,
        fontSize: 9,
        fontWeight: 600,
        padding: '2px 6px',
        borderRadius: 4,
        letterSpacing: '0.04em',
        textTransform: 'uppercase',
      }}
    >
      {s.label}
    </span>
  )
}

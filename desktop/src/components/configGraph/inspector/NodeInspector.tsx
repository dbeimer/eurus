import { useState } from 'react'
import { Loader2, Trash2, X } from 'lucide-react'
import type { ConfigGraph, ConfigGraphNode } from '../../../types/configGraph'
import { KIND_META } from '../kindMeta'
import { summarize } from '../utils/summarize'
import { AcpProfileForm } from './forms/AcpProfileForm'
import { McpServerForm } from './forms/McpServerForm'
import { BrainForm } from './forms/BrainForm'
import { EurusMcpInfo } from './info/EurusMcpInfo'
import { IpcChannelInfo } from './info/IpcChannelInfo'
import { ToolInfo } from './info/ToolInfo'
import { BridgeEndpointInfo } from './info/BridgeEndpointInfo'
import { HookInfo } from './info/HookInfo'
import { WindowInfo } from './info/WindowInfo'
import { ComponentInfo } from './info/ComponentInfo'
import { BackendModuleInfo } from './info/BackendModuleInfo'
import { StorageFileInfo } from './info/StorageFileInfo'
import { ExternalServiceInfo } from './info/ExternalServiceInfo'

interface NodeInspectorProps {
  node: ConfigGraphNode
  graph: ConfigGraph
  onClose: () => void
  onUpdate: (
    id: string,
    kind: ConfigGraphNode['kind'],
    patch: Record<string, unknown>,
  ) => Promise<void>
  onDelete: (id: string) => Promise<void>
}

const DELETABLE_KINDS = new Set(['acp-profile', 'mcp-server'])

export function NodeInspector({ node, graph, onClose, onUpdate, onDelete }: NodeInspectorProps) {
  return (
    <div
      style={{
        position: 'absolute',
        top: 16,
        right: 16,
        bottom: 16,
        width: 320,
        background: 'var(--eu-glass), rgba(15,12,8,0.65)',
        backdropFilter: 'blur(22px) saturate(140%)',
        WebkitBackdropFilter: 'blur(22px) saturate(140%)',
        border: '1px solid rgba(255,195,110,0.18)',
        borderRadius: 12,
        boxShadow: '0 12px 32px rgba(0,0,0,0.55)',
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
        zIndex: 20,
      }}
    >
      <Header kind={node.kind} summary={summarize(node)} onClose={onClose} />
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '14px 16px',
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
        }}
      >
        <Body node={node} graph={graph} onUpdate={onUpdate} />
      </div>
      {DELETABLE_KINDS.has(node.kind) && (
        <DeleteFooter node={node} onDelete={onDelete} onClose={onClose} />
      )}
    </div>
  )
}

// Dispatch table — picks the right view based on the node's kind. Centralized
// here so adding a new kind only means: (1) implement <KindForm/Info>,
// (2) add an entry below.
function Body({
  node,
  graph,
  onUpdate,
}: {
  node: ConfigGraphNode
  graph: ConfigGraph
  onUpdate: NodeInspectorProps['onUpdate']
}) {
  switch (node.kind) {
    case 'acp-profile':
      return <AcpProfileForm node={node} onUpdate={onUpdate} />
    case 'mcp-server':
      return <McpServerForm node={node} onUpdate={onUpdate} />
    case 'brain':
      return <BrainForm node={node} graph={graph} onUpdate={onUpdate} />
    case 'eurus-mcp':
      return <EurusMcpInfo node={node} />
    case 'ipc-channel':
      return <IpcChannelInfo node={node} />
    case 'tool':
      return <ToolInfo node={node} graph={graph} />
    case 'bridge-endpoint':
      return <BridgeEndpointInfo node={node} graph={graph} />
    case 'hook':
      return <HookInfo node={node} graph={graph} />
    case 'window':
      return <WindowInfo node={node} />
    case 'component':
      return <ComponentInfo node={node} graph={graph} />
    case 'backend-module':
      return <BackendModuleInfo node={node} graph={graph} />
    case 'storage-file':
      return <StorageFileInfo node={node} />
    case 'external-service':
      return <ExternalServiceInfo node={node} />
    default:
      return null
  }
}

function Header({
  kind,
  summary,
  onClose,
}: {
  kind: ConfigGraphNode['kind']
  summary: string
  onClose: () => void
}) {
  const label = KIND_META[kind]?.label ?? kind
  return (
    <div
      style={{
        padding: '12px 16px',
        borderBottom: '1px solid rgba(255,195,110,0.12)',
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'space-between',
        gap: 8,
      }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        <div
          style={{
            fontSize: 9,
            fontWeight: 700,
            color: 'rgba(255,195,110,0.75)',
            letterSpacing: '0.1em',
            textTransform: 'uppercase',
          }}
        >
          {label}
        </div>
        <div
          style={{
            marginTop: 4,
            fontSize: 11,
            color: 'rgba(255,255,255,0.78)',
            lineHeight: 1.4,
          }}
        >
          {summary}
        </div>
      </div>
      <button
        onClick={onClose}
        style={{
          background: 'transparent',
          border: 'none',
          color: 'rgba(255,255,255,0.55)',
          cursor: 'pointer',
          padding: 0,
          marginTop: 2,
          display: 'flex',
          flexShrink: 0,
        }}
      >
        <X size={14} strokeWidth={1.5} />
      </button>
    </div>
  )
}

function DeleteFooter({
  node,
  onDelete,
  onClose,
}: {
  node: ConfigGraphNode
  onDelete: (id: string) => Promise<void>
  onClose: () => void
}) {
  const [busy, setBusy] = useState(false)
  return (
    <div
      style={{
        padding: '10px 16px',
        borderTop: '1px solid rgba(255,255,255,0.08)',
      }}
    >
      <button
        onClick={async () => {
          if (busy) return
          if (!(await confirm('¿Eliminar este nodo?'))) return
          setBusy(true)
          try {
            await onDelete(node.id)
            onClose()
          } finally {
            setBusy(false)
          }
        }}
        style={{
          width: '100%',
          padding: '6px 10px',
          background: 'rgba(255,123,123,0.08)',
          border: '1px solid rgba(255,123,123,0.3)',
          borderRadius: 6,
          color: '#ff7b7b',
          fontSize: 11,
          fontWeight: 600,
          cursor: busy ? 'wait' : 'pointer',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 6,
        }}
      >
        {busy ? <Loader2 size={12} className="cg-spin" /> : <Trash2 size={12} strokeWidth={1.6} />}
        Eliminar
      </button>
    </div>
  )
}

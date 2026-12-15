import type { ConfigGraphNode, GraphAnnotations, NodeKind } from '../../../types/configGraph'

// Helper for use inside individual NodeComponents that only have `kind + data`
// in scope (they don't see id/source). Wraps `summarize` with a fake shell.
export function summarizeData(kind: NodeKind, data: unknown): string {
  return summarize({ kind, source: 'static', id: '', data } as ConfigGraphNode)
}

// One-line, human-friendly summary for any node. The `@graph-summary` JSDoc
// annotation always wins over the auto-generated text — that's the point of
// the annotation: to enrich what we'd otherwise infer.
export function summarize(node: ConfigGraphNode): string {
  const ann = (node.data as { annotations?: GraphAnnotations }).annotations
  if (ann?.summary) return ann.summary

  switch (node.kind) {
    case 'acp-profile': {
      const d = node.data
      const cmd = [d.command, ...(d.args || []).slice(0, 1)].filter(Boolean).join(' ')
      return `Perfil ACP "${d.name || d.profileId}"${d.active ? ' · activo' : ''}. Spawnea: ${cmd || '—'}.`
    }
    case 'mcp-server': {
      const d = node.data
      const target = d.type === 'http' ? d.url || '—' : [d.command, ...(d.args || []).slice(0, 1)].filter(Boolean).join(' ') || '—'
      return `MCP server (${d.type}). ${target}${d.disabled ? ' · deshabilitado' : ''}.`
    }
    case 'brain': {
      const d = node.data
      return `Cerebro (voice agent). ACP=${d.acpProfileId ?? '—'} · modelo=${d.modelId ?? '—'} · ${d.mcpServerIds.length} MCP(s) asignado(s).`
    }
    case 'eurus-mcp': {
      const tools = node.data.tools || []
      return `Servidor MCP integrado, siempre cargado con el cerebro. Expone ${tools.length} tool${tools.length === 1 ? '' : 's'} de UI.`
    }
    case 'tool': {
      const d = node.data
      if (d.description) return d.description
      const reqs = (d.params || []).filter((p) => p.required).length
      return `Tool MCP "${d.toolName}" (${d.serverId}). ${reqs}/${(d.params || []).length} param. obligatorios.`
    }
    case 'bridge-endpoint': {
      const d = node.data
      const deps = (d.depsCalls || []).map((x) => `deps.${x}`).join(', ') || '—'
      return `Endpoint HTTP ${d.method} ${d.path}. Invoca en main: ${deps}.`
    }
    case 'ipc-channel': {
      const d = node.data
      const dirs = Array.from(new Set(d.exposures.map((e) => e.direction))).join(' / ')
      const handler = d.hasMainHandler
        ? `handler ${d.handlerKind} en app/ipc.rs:${d.handlerLine ?? '?'}`
        : 'sin handler en main'
      return `Canal IPC '${d.channel}'. ${d.exposures.length} exposici${d.exposures.length === 1 ? 'ón' : 'ones'} (${dirs}). ${handler}.`
    }
    case 'hook': {
      const d = node.data
      if (d.apiMethods.length === 0) return 'Hook React presentacional (no usa eurus).'
      return `Hook React. Llama ${d.apiMethods.length} método${d.apiMethods.length === 1 ? '' : 's'} de eurus.`
    }
    case 'window': {
      const d = node.data
      const parts: string[] = []
      if (d.hooks.length > 0) parts.push(`${d.hooks.length} hook${d.hooks.length === 1 ? '' : 's'}`)
      if (d.components.length > 0) parts.push(`${d.components.length} componente${d.components.length === 1 ? '' : 's'}`)
      return `Ventana del overlay${parts.length ? ` · usa ${parts.join(' y ')}` : ''}.`
    }
    case 'component': {
      const d = node.data
      const where = d.subPath ? ` en ${d.subPath}/` : ''
      const parts: string[] = []
      if (d.hooks.length > 0) parts.push(`${d.hooks.length} hook${d.hooks.length === 1 ? '' : 's'}`)
      if (d.components.length > 0) parts.push(`${d.components.length} sub-comp.`)
      if (parts.length === 0) return `Componente React${where} · presentacional.`
      return `Componente React${where} · usa ${parts.join(', ')}.`
    }
    case 'backend-module': {
      const d = node.data
      const bits = [
        `${d.handlersCount} handler${d.handlersCount === 1 ? '' : 's'} IPC`,
        `${d.emitsCount} emit${d.emitsCount === 1 ? '' : 's'}`,
      ]
      if (d.internalEvents.length > 0) bits.push(`${d.internalEvents.length} evento${d.internalEvents.length === 1 ? '' : 's'} interno${d.internalEvents.length === 1 ? '' : 's'}`)
      bits.push(`${d.exports.length} export${d.exports.length === 1 ? '' : 's'}`)
      return `Módulo backend (${d.filePath}). ${bits.join(' · ')}.`
    }
    case 'storage-file': {
      const d = node.data
      if (d.description) return d.description
      return `Archivo de persistencia: ${d.label}.`
    }
    case 'external-service': {
      const d = node.data
      if (d.description) return d.description
      return `Servicio externo (${d.serviceKind}): ${d.serviceName}.`
    }
  }
}

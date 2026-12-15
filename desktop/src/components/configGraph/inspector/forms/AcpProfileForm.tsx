import type { ConfigGraphNode } from '../../../../types/configGraph'
import {
  Field,
  MultilineField,
  TextField,
  linesToRecord,
  recordToLines,
  type NodeInspectorProps,
} from '../primitives'

export function AcpProfileForm({
  node,
  onUpdate,
}: {
  node: Extract<ConfigGraphNode, { kind: 'acp-profile' }>
  onUpdate: NodeInspectorProps['onUpdate']
}) {
  const data = node.data
  const apply = (patch: Record<string, unknown>) => onUpdate(node.id, 'acp-profile', patch)
  return (
    <>
      <Field label="Nombre">
        <TextField value={data.name} onCommit={(v) => apply({ name: v })} />
      </Field>
      <Field label="Comando">
        <TextField value={data.command} onCommit={(v) => apply({ command: v })} mono />
      </Field>
      <Field label="Args (uno por línea)">
        <MultilineField
          value={(data.args || []).join('\n')}
          onCommit={(v) =>
            apply({ args: v.split('\n').map((s) => s.trim()).filter(Boolean) })
          }
        />
      </Field>
      <Field label="Env (KEY=valor por línea)">
        <MultilineField
          value={recordToLines(data.env)}
          onCommit={(v) => apply({ env: linesToRecord(v) })}
        />
      </Field>
      {!data.active && (
        <button
          onClick={() => apply({ active: true })}
          style={{
            padding: '6px 10px',
            background: 'rgba(126,231,135,0.08)',
            border: '1px solid rgba(126,231,135,0.35)',
            borderRadius: 6,
            color: '#7ee787',
            fontSize: 11,
            fontWeight: 600,
            cursor: 'pointer',
          }}
        >
          Marcar como activo
        </button>
      )}
    </>
  )
}

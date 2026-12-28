import { Bot, CheckCircle, AlertCircle, Loader, Wrench } from 'lucide-react'
import type { ToolCallPart } from '../types/acp'
import MarkdownRenderer from './MarkdownRenderer'

// A Claude Code subagent delegation (`Agent` tool call) with the tool calls it ran nested
// underneath. Animated while the subagent is still working.
interface Props {
  part: ToolCallPart
  children: ToolCallPart[]
}

const working = (status: string) => status !== 'completed' && status !== 'error'

export default function SubagentCard({ part, children }: Props) {
  const active = working(part.status)
  const accent = active
    ? 'var(--color-status-running)'
    : part.status === 'error'
      ? 'var(--color-status-error)'
      : 'var(--color-status-done)'
  const name = part.subagent ?? 'subagente'
  const description = part.rawInput && typeof part.rawInput === 'object'
    ? (part.rawInput as { description?: string }).description
    : undefined
  const visible = children.filter((c) => c.meta?.toolName !== 'SubagentHandback')

  return (
    <>
      <style>{`
        @keyframes subagent-sweep { from { background-position: 200% 0; } to { background-position: -200% 0; } }
        .subagent-card[data-active="true"] { animation: border-pulse 1.6s ease-in-out infinite; }
        .subagent-card[data-active="true"] .subagent-bar {
          background: linear-gradient(90deg, transparent 0%, var(--color-status-running) 50%, transparent 100%);
          background-size: 200% 100%;
          animation: subagent-sweep 1.8s linear infinite;
        }
      `}</style>
      <div
        className="subagent-card"
        data-active={active}
        style={{
          borderRadius: '8px',
          border: `1px solid ${accent}`,
          background: 'var(--eu-glass), var(--color-surface-tool)',
          fontSize: '11px',
          overflow: 'hidden',
          maxWidth: '100%',
        }}
      >
        <div className="subagent-bar" style={{ height: '2px', background: active ? undefined : accent }} />
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', padding: '6px 10px' }}>
          {active
            ? <Loader size={12} strokeWidth={1.5} style={{ color: accent, animation: 'spin 2s linear infinite' }} />
            : part.status === 'error'
              ? <AlertCircle size={12} strokeWidth={1.5} style={{ color: accent }} />
              : <CheckCircle size={12} strokeWidth={1.5} style={{ color: accent }} />}
          <Bot size={12} strokeWidth={1.5} style={{ color: accent }} />
          <span style={{ fontSize: '9px', fontWeight: 700, letterSpacing: '0.08em', textTransform: 'uppercase', color: accent }}>
            Subagente
          </span>
          <span style={{ color: 'var(--color-fg)', fontWeight: 600 }}>{name}</span>
          {part.elapsedSeconds !== undefined && active && (
            <span style={{ marginLeft: 'auto', fontSize: '10px', color: 'var(--color-fg-placeholder)' }}>
              {part.elapsedSeconds}s
            </span>
          )}
        </div>
        {description && (
          <div style={{ padding: '0 10px 6px', color: 'var(--color-fg-2)' }}>{description}</div>
        )}
        {visible.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px', padding: '0 10px 8px 22px' }}>
            {visible.map((c) => (
              <div key={c.toolCallId} style={{ display: 'flex', alignItems: 'center', gap: '6px', color: 'var(--color-fg-tertiary)' }}>
                {working(c.status)
                  ? <Loader size={10} strokeWidth={1.5} style={{ animation: 'spin 2s linear infinite', flexShrink: 0 }} />
                  : <Wrench size={10} strokeWidth={1.5} style={{ flexShrink: 0 }} />}
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.title}</span>
              </div>
            ))}
          </div>
        )}
        {part.report && (
          <details open style={{ borderTop: '1px solid transparent', borderImage: 'var(--eu-line)', padding: '6px 10px' }}>
            <summary style={{ cursor: 'pointer', fontSize: '10px', color: 'var(--color-fg-placeholder)', userSelect: 'none' }}>
              Informe de {name}
            </summary>
            <div style={{ marginTop: '4px' }}>
              <MarkdownRenderer content={part.report} />
            </div>
          </details>
        )}
      </div>
    </>
  )
}

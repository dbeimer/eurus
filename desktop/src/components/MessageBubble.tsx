import { createContext, memo, useContext, useSyncExternalStore, useState } from 'react'
import { sentOfCard, watchSent } from '../lib/sentCards'
import { usePanelApi } from '../hooks/usePanelApi'
import { FileText, FilePen, ArrowUpRight, Play, Music, Film, Image as ImageIcon } from 'lucide-react'
import type { Message, Part } from '../types/acp'
import { diffsOf, groupToolRuns, HELD_LABEL, summarizeCounts, toolState } from './toolGroups'
import ToolStatus, { statusColor } from './ToolStatus'
import { toolMedia, type ToolMedia } from './toolMedia'
import MarkdownRenderer from './MarkdownRenderer'
import QuestionCard from './QuestionCard'
import { CANCELLED, answerOf, onlyAnswer, partialCard, sentOf, splitCard, type CardValue, type EurusCard } from '../lib/eurusCard'
import { useQuestions } from './OpenQuestions'
import { mentionedTask } from '../lib/tasks'
import { openRun } from '../lib/openRun'
import { isRoutineRun, parseRuns, runLabel, type RoutineRun } from '../lib/routines'
import { isSources, parseSources, sourceName, type Source } from '../lib/sources'
import { CompleteButton } from './TasksBar'
import RawDebug from './RawDebug'
import DiffView from './DiffView'
import Collapsible from './Collapsible'
import StreamingCard from './StreamingCard'
import SubagentCard from './SubagentCard'
import { fileIcon, withMentions } from './SlashMenu'
import type { ToolCallPart } from '../types/acp'

interface MessageBubbleProps {
  message: Message
  agentName: string
  panelId?: string
  /** The main window's conversation: tools as one quiet line, no raw-data buttons unless `raw`. */
  quiet?: boolean
  /** Each part's `{ }` button with the events behind it. */
  raw?: boolean
}

// A tool's output: content[] text blocks, or rawOutput as a string / text-block list.
const blockTexts = (blocks: unknown): string[] =>
  Array.isArray(blocks)
    ? blocks.map((b) => {
      const c = (b as { content?: { text?: string }; text?: string })
      return c.content?.text ?? c.text ?? ''
    }).filter(Boolean)
    : typeof blocks === 'string' ? [blocks] : []
const outputOf = (part: ToolCallPart) =>
  [...blockTexts(part.content), ...(part.content?.length ? [] : blockTexts(part.rawOutput))].join('\n')
const mono = 'ui-monospace, SFMono-Regular, Menlo, monospace'

/** Any tool call, opened like the terminal's: what it was given and what it answered. */
function ToolDetails({ part, quiet }: { part: ToolCallPart; quiet?: boolean }) {
  const input = part.rawInput && typeof part.rawInput === 'object' ? part.rawInput as Record<string, unknown> : null
  const diffs = diffsOf(part)
  const args = !diffs.length && input && Object.keys(input).length ? JSON.stringify(input, null, 2) : null
  const output = outputOf(part)
  const state = toolState(part.status)
  const verb = state in HELD_LABEL ? '' : state === 'running' ? 'Usando ' : state === 'error' ? 'Falló ' : 'Usó '
  const pre: React.CSSProperties = { margin: '4px 0 0', fontSize: '10px', color: 'var(--color-fg-tertiary)', whiteSpace: 'pre-wrap', maxHeight: '240px', overflow: 'auto', lineHeight: 1.5, fontFamily: mono }
  const label: React.CSSProperties = { margin: '6px 0 0', fontSize: '9px', fontWeight: 600, letterSpacing: '0.05em', textTransform: 'uppercase', color: 'var(--color-fg-placeholder)' }
  return (
    <details open={diffs.length > 0 || undefined} style={{ margin: 0, fontSize: '11px', borderLeft: `2px solid ${statusColor(part.status)}`, paddingLeft: '10px' }}>
      <summary style={{ cursor: 'pointer', listStyle: 'none', display: 'flex', alignItems: 'center', gap: '6px', userSelect: 'none', color: 'var(--color-fg-tertiary)', minWidth: 0 }}>
        <ToolStatus status={part.status} />
        <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {quiet ? `${verb}${part.title.replace(/_/g, ' ')}` : <code style={{ fontFamily: mono, color: 'var(--color-fg-2)' }}>{part.title}</code>}
        </span>
      </summary>
      {diffs.map((d, i) => <DiffView key={i} path={d.path} oldText={d.oldText ?? null} newText={d.newText} />)}
      {args && <><p style={label}>Entrada</p><Collapsible text={args}>{(t) => <pre style={pre}>{t}</pre>}</Collapsible></>}
      {output && <><p style={label}>Salida</p><Collapsible text={output}>{(t) => <pre style={pre}>{t}</pre>}</Collapsible></>}
    </details>
  )
}

// Media that shows up again in a conversation (the same image read, listed or polled twice) is
// shown once, under the first tool call that brought it: bare src → that call's id.
export function mediaOwners(messages: Message[]): Map<string, string> {
  const owners = new Map<string, string>()
  for (const msg of messages) {
    for (const p of msg.parts) {
      if (p.type !== 'tool_call' || p.meta?.parentToolUseId || p.meta?.toolName === 'Agent' || closes(p)) continue
      for (const m of toolMedia([p])) {
        const bare = m.src.split('?')[0]
        if (!owners.has(bare)) owners.set(bare, p.toolCallId)
      }
    }
  }
  return owners
}
export const MediaOwners = createContext<Map<string, string> | null>(null)

/** What the next message answered to the card a message ends with; `merged` marks that reply, not
 *  drawn when the card itself shows what it said. */
interface Answer { said?: string; sent?: Record<string, CardValue>; merged?: boolean; /** Another message follows: nothing of this one is still arriving. */ over?: boolean }
export function cardAnswers(messages: Message[]): Map<string, Answer> {
  const answers = new Map<string, Answer>()
  const textOf = (m: Message) => m.parts.map((p) => (p.type === 'text' ? p.text : '')).join('')
  for (let i = 0; i + 1 < messages.length; i++) {
    const set = (j: number, more: Answer) => answers.set(messages[j].id, { ...answers.get(messages[j].id), ...more })
    set(i, { over: true })
    const reply = textOf(messages[i + 1])
    const said = answerOf(reply)
    if (!said) continue
    const sent = sentOf(reply) ?? undefined
    set(i, { said, sent })
    const shownByCard = said === CANCELLED || (sent && !reply.includes('\nCon estas palabras: ') && messages[i].parts.some((p) => p.type === 'text' && splitCard(p.text)?.card.kind === 'form'))
    if (shownByCard && onlyAnswer(reply)) set(i + 1, { merged: true })
  }
  return answers
}
export const CardAnswers = createContext<Map<string, Answer> | null>(null)

/** The card in the history. While it is still open it is the live one over the text box: not twice. */
function HistoryCard({ card, session, answered }: { card: EurusCard; session?: string; answered?: Answer }) {
  const info = card.kind === 'info' // nothing to answer: never the open one, never answered
  const open = useQuestions().some((q) => q.panelId === (session ?? 'eurus') && q.source === 'question' && q.card?.title === card.title)
  // Eurus's own has no next message with what was sent: it arrives apart.
  const kept = useSyncExternalStore(watchSent, () => (session ? undefined : sentOfCard(card.title, card.parts)))
  if (!info && open && !answered && !kept) return null
  return (
    <div className="eu-well" style={{ padding: 'var(--eu-gap)', margin: 'var(--eu-gap) 0' }}>
      <QuestionCard title={card.title} detail={card.detail} criteria={card.criteria} options={card.options} parts={answered?.said === CANCELLED ? undefined : card.parts} info={info} answered={info ? undefined : answered?.said} sent={info ? undefined : answered?.sent ?? kept} />
    </div>
  )
}

/** Agent text, with its `eurus-card` and `eurus-result` blocks drawn as cards. */
function AgentText({ text, session, answered, over }: { text: string; session?: string; answered?: Answer; over?: boolean }) {
  const split = splitCard(text)
  const partial = split || over ? null : partialCard(text) // cut short, it stays as code
  if (partial) {
    return <>{partial.before && <MarkdownRenderer content={partial.before} />}<StreamingCard card={partial.card} next={partial.next} /></>
  }
  if (!split) return <MarkdownRenderer content={text} />
  return (
    <>
      {split.before && <AgentText text={split.before} session={session} answered={answered} over={over} />}
      <HistoryCard card={split.card} session={session} answered={answered} />
      {split.after && <AgentText text={split.after} session={session} answered={answered} over={over} />}
    </>
  )
}

// Horizontal strip of the media some tool calls returned (images, video, audio, local files);
// a click opens it in a content window.
function MediaStrip({ parts, panelId }: { parts: ToolCallPart[]; panelId?: string }) {
  const eurus = usePanelApi()
  const owners = useContext(MediaOwners)
  const ids = new Set(parts.map((p) => p.toolCallId))
  const media = toolMedia(parts).filter((m) => {
    const owner = owners?.get(m.src.split('?')[0])
    return !owner || ids.has(owner)
  })
  if (!media.length) return null
  const open = (m: ToolMedia) => eurus.contentShow({
    type: m.kind,
    title: m.local ? m.src.split('/').pop()! : parts[0]?.title || 'Multimedia',
    ...(m.local ? { path: m.src } : { content: m.src }),
    source: { sourceType: 'panel', sourceId: panelId || 'unknown' },
  })
  const tile: React.CSSProperties = { height: '120px', flexShrink: 0, borderRadius: '8px', border: '1px solid var(--color-edge-soft)', cursor: 'zoom-in', background: 'var(--color-surface-tool)', objectFit: 'cover' }
  return (
    <div style={{ display: 'flex', gap: '6px', overflowX: 'auto', padding: '4px 0 2px', alignItems: 'center' }}>
      {media.map((m) => {
        if (m.kind === 'image' && !m.local) {
          return <img key={m.src} src={m.thumb ?? m.src} alt="" loading="lazy" title="Abrir" onClick={() => open(m)} style={{ ...tile, width: 'auto' }} />
        }
        if (m.kind === 'video' && !m.local) {
          return (
            <div key={m.src} onClick={() => open(m)} title="Reproducir" style={{ position: 'relative', flexShrink: 0 }}>
              <video src={m.src} preload="metadata" muted playsInline style={{ ...tile, display: 'block', pointerEvents: 'none' }} />
              <Play size={22} strokeWidth={1.5} style={{ position: 'absolute', inset: 0, margin: 'auto', color: '#fff', filter: 'drop-shadow(0 1px 3px rgba(0,0,0,0.6))', pointerEvents: 'none' }} />
            </div>
          )
        }
        // Audio and local files: a chip with the file name.
        const Icon = m.kind === 'audio' ? Music : m.kind === 'video' ? Film : ImageIcon
        const name = m.src.startsWith('data:') ? m.kind : decodeURIComponent(m.src.split('?')[0].split('/').pop() || m.kind)
        return (
          <button key={m.src} onClick={() => open(m)} title={m.src.startsWith('data:') ? 'Abrir' : m.src}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0, maxWidth: 220, padding: '5px 10px', borderRadius: 8, border: '1px solid var(--color-edge-soft)', background: 'var(--color-surface-tool)', color: 'var(--color-fg-2)', fontSize: 11, cursor: 'pointer' }}>
            <Icon size={13} strokeWidth={1.5} style={{ flexShrink: 0 }} />
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</span>
          </button>
        )
      })}
    </div>
  )
}

/** Opens a task's details beside the chat. Only a window with a right bar gives it. */
export const OpenTask = createContext<((ref: string) => void) | null>(null)

// The tasks Eurus named with its `task` tool, each one to complete from the chat.
function TaskMentions({ parts }: { parts: ToolCallPart[] }) {
  const open = useContext(OpenTask)
  const tasks = new Map(parts.flatMap((p) => {
    const task = mentionedTask(p.title, outputOf(p))
    return task ? [[task.ref, task] as const] : []
  }))
  return [...tasks.values()].map((task) => (
    <div key={task.ref} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
      <CompleteButton task={task} />
      {open
        ? <button className="eu-task-link" title="Ver los detalles de la tarea" onClick={() => open(task.ref)}>{task.title}</button>
        : <span>{task.title}</span>}
    </div>
  ))
}

/** The notes the reply rests on: one quiet line, opened to their exact text. */
function SourcesLine({ sources }: { sources: Source[] }) {
  if (!sources.length) return null
  return (
    <details style={{ marginTop: 'calc(var(--eu-gap) - 6px)', fontSize: 11, color: 'var(--color-fg-tertiary)' }}>
      <summary style={{ cursor: 'pointer', listStyle: 'none', userSelect: 'none', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
        Fuentes: {[...new Set(sources.map(sourceName))].join(' · ')}
      </summary>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--eu-gap)', marginTop: 'var(--eu-gap)' }}>
        {sources.map((s, i) => (
          <div key={i} className="eu-well" style={{ padding: 'var(--eu-gap)' }}>
            <div style={{ fontWeight: 600, color: 'var(--color-fg-2)' }}>{sourceName(s)}</div>
            <p style={{ margin: 'var(--eu-gap) 0 0', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 240, overflow: 'auto', lineHeight: 1.5 }}>{s.text}</p>
            {s.link && (
              <button onClick={() => window.eurus?.openExternal(s.link)}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 'var(--eu-gap)', padding: '4px 9px', borderRadius: 8, border: '1px solid var(--color-edge-soft)', background: 'var(--color-surface-tool)', color: 'var(--color-fg-2)', fontSize: 11, cursor: 'pointer' }}>
                Abrir en Obsidian <ArrowUpRight size={11} strokeWidth={1.5} />
              </button>
            )}
          </div>
        ))}
      </div>
    </details>
  )
}

const closes = (p: Part) => isSources(p) || isRoutineRun(p)

/** The routine a notice comes from: its session or, if it had none, where to fix it. */
function RunLine({ run }: { run: RoutineRun }) {
  const [opening, setOpening] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const open = async () => { setOpening(true); setError(await openRun(run)); setOpening(false) }
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 'var(--eu-gap)', marginTop: 'var(--eu-gap)', fontSize: 11, color: 'var(--color-fg-tertiary)' }}>
      <button className="eu-outline-btn" disabled={opening} onClick={open}>{runLabel(run)}</button>
      <span>{run.name}</span>
      {error && <span role="alert" style={{ color: 'var(--color-danger)' }}>{error}</span>}
    </div>
  )
}

// Memo: the draft lives above the thread, so each keystroke would re-render every bubble.
export default memo(MessageBubble)

function MessageBubble({ message, agentName, panelId, quiet, raw = !quiet }: MessageBubbleProps) {
  const eurus = usePanelApi()
  const isUser = message.role === 'user'
  const isAgent = message.role === 'agent'
  const answered = useContext(CardAnswers)?.get(message.id)

  // Tool calls run by a subagent carry `parentToolUseId`; group them under their `Agent`
  // call and hide them from the top level. Orphans (no matching parent) stay flat.
  const toolCalls = message.parts.filter((p): p is ToolCallPart & { _raw?: unknown } => p.type === 'tool_call')
  const agentIds = new Set(toolCalls.filter((p) => p.meta?.toolName === 'Agent').map((p) => p.toolCallId))
  const childrenOf = new Map<string, ToolCallPart[]>()
  for (const p of toolCalls) {
    const parent = p.meta?.parentToolUseId
    if (parent && agentIds.has(parent)) childrenOf.set(parent, [...(childrenOf.get(parent) ?? []), p])
  }
  const nested = new Set([...childrenOf.values()].flat().map((p) => p.toolCallId))
  if (answered?.merged) return null // its card shows it

  // Subagent children render inside their SubagentCard, so they never join a top-level run.
  // The sources and a routine's run are not tool rows: they close the message.
  const visibleParts = message.parts.filter((p) => !(p.type === 'tool_call' && nested.has(p.toolCallId)) && !closes(p))
  const sources = parseSources(toolCalls.filter(isSources).map((p) => p.rawOutput))
  const runs = parseRuns(toolCalls.filter(isRoutineRun).map((p) => p.rawOutput))

  const renderPart = (part: Part, i: number, inGroup = false) => {
    let content: React.ReactNode = null

    if (part.type === 'text') {
      content = isUser ? (
        <p style={{ margin: 0, whiteSpace: 'pre-wrap', lineHeight: 1.6, color: 'var(--color-fg)', fontSize: '13px' }}>
          {withMentions(part.text, [...(message.files ?? []), ...(message.images ?? []).flatMap((img) => img.name ? [img.name] : [])])}
        </p>
      ) : (
        <AgentText text={part.text} session={panelId} answered={answered} over={!!message.stopReason || answered?.over} />
      )
    } else if (part.type === 'thought') {
      content = (
        <details style={{ margin: 0, fontSize: '12px', color: 'var(--color-fg-tertiary)', borderLeft: '2px solid var(--color-edge-secondary)', paddingLeft: '10px' }}>
          <summary style={{ cursor: 'pointer', fontStyle: 'italic', fontSize: '11px', color: 'var(--color-fg-placeholder)', userSelect: 'none', listStyle: 'none', display: 'flex', alignItems: 'center', gap: '4px' }}>
            <span style={{ fontSize: '8px', transition: 'transform 0.15s' }} className="thought-arrow">{'\u25B6'}</span>
            Pensamiento
          </summary>
          <p style={{ margin: '6px 0 0', whiteSpace: 'pre-wrap', lineHeight: 1.5, color: 'var(--color-fg-tertiary)', fontStyle: 'italic', fontSize: '12px' }}>
            {part.text}
          </p>
        </details>
      )
    } else if (part.type === 'tool_call' && nested.has(part.toolCallId)) {
      return null
    } else if (part.type === 'tool_call' && part.meta?.toolName === 'Agent') {
      content = <SubagentCard part={part} children={childrenOf.get(part.toolCallId) ?? []} />
    } else if (part.type === 'tool_call' && typeof (part.rawInput as { command?: unknown } | undefined)?.command === 'string') {
      // Terminal: the command is the headline; description + output only when expanded.
      const input = part.rawInput as { command: string; description?: string }
      // Output arrives as content[] text blocks, or rawOutput as a string / text-block list.
      const texts = (blocks: unknown): string[] =>
        Array.isArray(blocks)
          ? blocks.map((b) => {
            const c = (b as { content?: { text?: string }; text?: string })
            return c.content?.text ?? c.text ?? ''
          }).filter(Boolean)
          : typeof blocks === 'string' ? [blocks] : []
      const output = [...texts(part.content), ...(part.content?.length ? [] : texts(part.rawOutput))]
        .map((t) => t.replace(/^```\w*\n|\n```\s*$/g, '')).join('\n') // Claude Code fences it
      content = (
        <details style={{ margin: 0, fontSize: '11px', borderLeft: `2px solid ${statusColor(part.status)}`, paddingLeft: '10px' }}>
          <summary style={{ cursor: 'pointer', listStyle: 'none', display: 'flex', alignItems: 'center', gap: '6px', userSelect: 'none' }}>
            {quiet && part.status === 'completed'
              ? <span style={{ fontSize: '8px' }} className="thought-arrow">{'\u25B6'}</span> // like a group: it opens
              : <ToolStatus status={part.status} />}
            <code style={{ fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: '11px', color: 'var(--color-fg-faint)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: '100%' }}>
              {input.command}
            </code>
          </summary>
          {input.description && (
            <p style={{ margin: '4px 0 0', color: 'var(--color-fg-tertiary)', fontStyle: 'italic' }}>{input.description}</p>
          )}
          {output && (
            <Collapsible text={output}>
              {(t) => (
                <pre style={{ margin: '4px 0 0', fontSize: '10px', color: 'var(--color-fg-tertiary)', whiteSpace: 'pre-wrap', maxHeight: '240px', overflow: 'auto', lineHeight: 1.5 }}>
                  {t}
                </pre>
              )}
            </Collapsible>
          )}
        </details>
      )
    } else if (part.type === 'tool_call') {
      content = <ToolDetails part={part} quiet={quiet} />
    } else if (part.type === 'fs_read') {
      content = (
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '11px', color: 'var(--color-fg-tertiary)', padding: '2px 6px', borderRadius: '4px' }}>
          <FileText size={11} strokeWidth={1.5} style={{ color: 'var(--color-fg-icon)' }} />
          <span style={{ fontWeight: 600, color: 'var(--color-fg-secondary)' }}>Read</span>
          <code style={{ fontSize: '10px', color: 'var(--color-fg-icon)', fontFamily: 'ui-monospace, monospace' }}>{part.path}</code>
          <button
            onClick={async () => {
              if (/\.(md|markdown|mdx)$/i.test(part.path)) { // the Markdown view, which follows the file
                eurus.contentShow({ type: 'markdown', title: part.path, path: part.path, source: { sourceType: 'panel', sourceId: panelId || 'unknown' } })
                return
              }
              const fileContent = await eurus.acpReadFile(part.path)
              if (fileContent != null) {
                eurus.contentShow({
                  type: 'text', title: part.path, path: part.path,
                  content: fileContent,
                  source: { sourceType: 'panel', sourceId: panelId || 'unknown' },
                })
              }
            }}
            style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: '1px', color: 'var(--color-fg-muted)', display: 'flex', alignItems: 'center' }}
            title="View file"
          >
            <ArrowUpRight size={11} strokeWidth={1.5} />
          </button>
        </div>
      )
    } else if (part.type === 'fs_write') {
      content = (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '11px', color: 'var(--color-fg-tertiary)', padding: '2px 6px', borderRadius: '4px' }}>
            <FilePen size={11} strokeWidth={1.5} style={{ color: 'var(--color-fg-icon)' }} />
            <span style={{ fontWeight: 600, color: 'var(--color-fg-secondary)' }}>Write</span>
            <code style={{ fontSize: '10px', color: 'var(--color-fg-icon)', fontFamily: 'ui-monospace, monospace' }}>{part.path}</code>
            {part.newText != null && (
              <button
                onClick={() => eurus.contentShow({
                  type: 'diff', title: part.path, path: part.path,
                  oldText: part.oldText ?? '', newText: part.newText!,
                  source: { sourceType: 'panel', sourceId: panelId || 'unknown' },
                })}
                style={{ background: 'transparent', border: 'none', cursor: 'pointer', padding: '1px', color: 'var(--color-fg-muted)', display: 'flex', alignItems: 'center' }}
                title="Pop out"
              >
                <ArrowUpRight size={11} strokeWidth={1.5} />
              </button>
            )}
          </div>
          {part.newText != null && (
            <Collapsible text={part.newText}>
              {() => <DiffView path={part.path} oldText={part.oldText ?? null} newText={part.newText!} />}
            </Collapsible>
          )}
        </div>
      )
    } else if (part.type === 'system') {
      content = (
        <pre style={{ margin: 0, fontSize: '10px', color: 'var(--color-fg-placeholder)', whiteSpace: 'pre-wrap', borderLeft: '2px solid var(--color-edge-soft)', paddingLeft: '10px', lineHeight: 1.6 }}>
          {part.text}
        </pre>
      )
    }

    if (!content) return null
    // A group shows its media once, under its summary.
    const strip = part.type === 'tool_call' && !inGroup && part.meta?.toolName !== 'Agent'
      ? <MediaStrip parts={[part]} panelId={panelId} /> : null
    return (
      <div key={i} className={`eu-part-${part.type}`} style={{ display: 'flex', alignItems: 'flex-start', gap: '6px' }}>
        <div style={{ flex: 1, minWidth: 0 }}>{content}{strip}{part.type === 'tool_call' && !inGroup && <TaskMentions parts={[part]} />}</div>
        {raw && part._raw !== undefined && <RawDebug data={part._raw} chunks={part._chunks} />}
      </div>
    )
  }

  return (
    <div className={`eu-msg eu-msg-${message.role}`} style={{ display: 'flex', flexDirection: 'column', gap: '4px', maxWidth: '100%', contentVisibility: 'auto', containIntrinsicSize: 'auto 120px' }}>
      {(isUser || isAgent) && (
        <div
          className="eu-msg-who"
          style={{
            fontSize: '10px',
            fontWeight: 700,
            letterSpacing: '0.06em',
            textTransform: 'uppercase',
            color: isUser ? 'var(--color-accent)' : 'var(--color-green)',
          }}
        >
          {isUser ? 'Tu' : agentName}
        </div>
      )}
      {/* User-attached images */}
      {message.images && message.images.length > 0 && (
        <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
          {message.images.map((img, i) => (
            <img
              key={i}
              src={`data:${img.mimeType};base64,${img.data}`}
              alt=""
              style={{ maxWidth: '160px', maxHeight: '120px', objectFit: 'cover', borderRadius: '8px', border: '1px solid var(--color-edge-soft)' }}
            />
          ))}
        </div>
      )}
      {message.files && message.files.length > 0 && (
        <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
          {message.files.map((name, i) => (
            <span key={i} title={name} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, maxWidth: 200, padding: '3px 8px', borderRadius: 6, border: '1px solid var(--color-edge-soft)', fontSize: 12, color: 'var(--color-fg-2)' }}>
              {fileIcon(name)}
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</span>
            </span>
          ))}
        </div>
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
        {groupToolRuns(visibleParts).map((seg) => {
          if (seg.type === 'part') return renderPart(seg.part, seg.index)
          if (seg.type === 'edits') {
            return ( // Edits of one file in a row: one block, their diffs in order.
              <details key={seg.items[0].part.toolCallId} open style={{ margin: 0, fontSize: '11px', borderLeft: '2px solid var(--color-edge-secondary)', paddingLeft: '10px' }}>
                <summary style={{ cursor: 'pointer', listStyle: 'none', display: 'flex', alignItems: 'center', gap: '6px', userSelect: 'none', color: 'var(--color-fg-tertiary)' }} title={seg.path}>
                  {seg.running ? <ToolStatus status="running" /> : <FilePen size={11} strokeWidth={1.5} />}
                  {seg.items.length} ediciones · {seg.path.split('/').pop()}
                </summary>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', marginTop: '6px' }}>
                  {seg.items.map(({ part, index }) => renderPart(part, index, true))}
                </div>
              </details>
            )
          }
          return (
            <div key={seg.items[0].part.toolCallId}>
            <details style={{ margin: 0, fontSize: '11px', borderLeft: '2px solid var(--color-edge-secondary)', paddingLeft: '10px' }}>
              <summary style={{ cursor: 'pointer', listStyle: 'none', display: 'flex', alignItems: 'center', gap: '6px', userSelect: 'none', color: 'var(--color-fg-tertiary)' }}>
                {seg.running ? <ToolStatus status="running" /> : <span style={{ fontSize: '8px' }} className="thought-arrow">{'\u25B6'}</span>}
                {summarizeCounts(seg.counts)}
              </summary>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', marginTop: '6px' }}>
                {seg.items.map(({ part, index }) => renderPart(part, index, true))}
              </div>
            </details>
            <MediaStrip parts={seg.items.map(({ part }) => part)} panelId={panelId} />
            <TaskMentions parts={seg.items.map(({ part }) => part)} />
            </div>
          )
        })}
        <SourcesLine sources={sources} />
        {runs.map((run) => <RunLine key={`${run.id}_${run.at}`} run={run} />)}
        {/* 'stop' is Eurus' end-of-turn marker (useEurusMessages), not worth showing. */}
        {message.stopReason && message.stopReason !== 'stop' && (
          <div style={{ fontSize: '10px', color: 'var(--color-fg-faint)', marginTop: '4px' }}>
            [{message.stopReason}]
          </div>
        )}
      </div>
    </div>
  )
}

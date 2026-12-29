import { useMemo } from 'react'
import type { Message, Part } from '../types/acp'
import type { BrainEvent } from './useLiveKit'
import { HELD_LABEL } from '../components/toolGroups'
import type { UserSentMessage } from '../components/ConversationTranscript'

export interface SegmentLike {
  id: string
  text: string
  final?: boolean
  firstReceivedTime?: number
  lastReceivedTime?: number
}

interface OrderedItem {
  ts: number
  kind: 'user-text' | 'user-voice' | 'agent-voice' | 'brain'
  id: string
  payload: unknown
}

function getSegTs(seg: { firstReceivedTime?: number; lastReceivedTime?: number }): number {
  return seg.firstReceivedTime ?? seg.lastReceivedTime ?? Date.now()
}

/** The skill a call loads (`skill_view`, also through `tool_call`), shown as such in the chat:
 *  «Skill · name», plus how many tools it brought (`tools:` in its SKILL.md); and the model's
 *  own `tool_load`: «Tools cargadas / descargadas · names». */
function skillTitle(e: BrainEvent): string | null {
  const input = (e.rawInput ?? {}) as Record<string, any>
  const inner = e.title === 'tool_call' ? input.name : e.title
  const args = (e.title === 'tool_call' ? input.arguments : input) ?? {}
  const name = typeof inner === 'string' && inner.startsWith('skill:') ? inner.slice(6)
    : inner === 'skill_view' && !args.file_path ? args.skill_name : null
  if (inner === 'tool_load') {
    const names: string[] = Array.isArray(args.names) ? args.names : []
    return `${args.unload ? 'Tools descargadas' : 'Tools cargadas'} · ${names.join(', ')}`
  }
  if (!name) return null
  const tools = /^Tools loaded for this skill: ([^.]*)\./.exec(typeof e.content === 'string' ? e.content : '')
  const count = tools ? tools[1].split(', ').length : 0
  return `Skill · ${name}${count ? ` · ${count} tools` : ''}`
}

function brainEventToPart(e: BrainEvent): Part | null {
  if (e.kind === 'thought') {
    return { type: 'thought', text: e.text ?? '', _raw: e }
  }
  if (e.kind === 'card') {
    return { type: 'text', text: e.text ?? '', _raw: e }
  }
  if (e.kind === 'fs_read') {
    return { type: 'fs_read', path: e.path ?? '', _raw: e }
  }
  if (e.kind === 'fs_write') {
    return {
      type: 'fs_write',
      path: e.path ?? '',
      oldText: undefined,
      newText: undefined,
      _raw: e,
    }
  }
  if (e.kind === 'tool_call') {
    // Map BrainEvent's status enum (in_progress/completed/failed/...) to
    // MessageBubble's expected enum (running/completed/error). Anything
    // unknown stays as-is so we don't lose info.
    const status =
      e.status === 'in_progress' || e.status === 'pending'
        ? 'running'
        : e.status === 'failed'
          ? 'error'
          : e.status ?? 'completed'
    return {
      type: 'tool_call',
      toolCallId: e.toolCallId ?? `evt-${e.id}`,
      title: skillTitle(e) || e.title || e.toolKind || 'tool',
      status,
      locations: (e.locations || []).map((p) => ({ path: p })),
      kind: e.toolKind,
      content: undefined,
      rawInput: e.rawInput,
      rawOutput: e.content, // scanned for images (toolMedia); shown as the tool's output
      _raw: e,
    }
  }
  return null
}

/**
 * Produces a unified Message[] for the Eurus conversation, mirroring the
 * shape used by ACP panels so the same MessageBubble can render everything.
 *
 * Turn boundaries: every user input (typed or finalized voice) starts a new
 * turn. Agent transcriptions and brain events that arrive while a turn is
 * "open" (the most recent user input) attach to the current agent message
 * — text accumulates on a `text` part; brain events become individual parts
 * (thought / tool_call / fs_read / fs_write).
 */
export function useEurusMessages(
  userMessages: UserSentMessage[],
  userVoiceSegments: SegmentLike[],
  agentTranscriptions: SegmentLike[],
  brainEvents: BrainEvent[],
): Message[] {
  return useMemo(() => {
    const items: OrderedItem[] = []

    for (const m of userMessages) {
      items.push({ ts: m.timestamp, kind: 'user-text', id: m.id, payload: m })
    }
    for (const seg of userVoiceSegments ?? []) {
      if (!seg.text) continue
      items.push({ ts: getSegTs(seg), kind: 'user-voice', id: seg.id, payload: seg })
    }
    for (const seg of agentTranscriptions ?? []) {
      if (!seg.text) continue
      items.push({ ts: getSegTs(seg), kind: 'agent-voice', id: seg.id, payload: seg })
    }
    for (const e of brainEvents) {
      items.push({ ts: e.ts, kind: 'brain', id: String(e.id), payload: e })
    }

    items.sort((a, b) => a.ts - b.ts)

    const messages: Message[] = []
    let currentAgentId: string | null = null
    // Calls that waited for approval: the outcome lands in their card, messages later.
    const held = new Map<string, { msg: Message; index: number }>()

    // The id is the bubble's React key, and this runs again on every live word: it must come out the
    // same (from the message it answers), or each word remounts every reply and the chat flickers.
    const ensureAgentMessage = (ts: number): Message => {
      if (currentAgentId) {
        const existing = messages.find((m) => m.id === currentAgentId)
        if (existing) return existing
      }
      const id = `agent-after-${messages[messages.length - 1]?.id ?? 'start'}`
      const msg: Message = { id, role: 'agent', parts: [], ts }
      messages.push(msg)
      currentAgentId = id
      return msg
    }

    for (const item of items) {
      if (item.kind === 'user-text') {
        const m = item.payload as UserSentMessage
        messages.push({
          id: `user-text-${m.id}`,
          role: 'user',
          parts: [{ type: 'text', text: m.text, _raw: m }],
          images: m.images,
          files: m.files,
          ts: item.ts,
        })
        currentAgentId = null
        continue
      }

      if (item.kind === 'user-voice') {
        const seg = item.payload as SegmentLike
        // Update existing voice message with same id, or create new.
        const id = `user-voice-${seg.id}`
        const existing = messages.find((m) => m.id === id)
        if (existing) {
          existing.parts = [{ type: 'text', text: seg.text, _raw: seg }]
        } else {
          messages.push({
            id,
            role: 'user',
            parts: [{ type: 'text', text: seg.text, _raw: seg }],
            ts: item.ts,
          })
          currentAgentId = null
        }
        continue
      }

      if (item.kind === 'agent-voice') {
        const seg = item.payload as SegmentLike
        const msg = ensureAgentMessage(item.ts)
        // One text part per spoken segment, placed where it started, so text and
        // tools read in the order they happened (like ACP sessions). Updates of
        // the same segment land in its part; each payload is kept as a "chunk"
        // for the raw debug view.
        const textPart = msg.parts.find(
          (p) => p.type === 'text' && (p._raw as SegmentLike | undefined)?.id === seg.id,
        ) as { type: 'text'; text: string; _raw?: unknown; _chunks?: unknown[] } | undefined
        if (textPart) {
          textPart.text = seg.text.length > textPart.text.length ? seg.text : textPart.text
          textPart._raw = seg
          const prevChunks = textPart._chunks ?? []
          textPart._chunks = [...prevChunks, seg]
        } else {
          msg.parts.push({
            type: 'text',
            text: seg.text,
            _raw: seg,
            _chunks: [seg],
          })
        }
        if (seg.final) msg.stopReason = msg.stopReason ?? 'stop'
        continue
      }

      if (item.kind === 'brain') {
        const e = item.payload as BrainEvent
        const part = brainEventToPart(e)
        if (!part) continue
        const waited = part.type === 'tool_call' ? held.get(part.toolCallId) : undefined
        if (waited) {
          const at = (waited.msg.parts[waited.index]._raw as BrainEvent).ts // saved where it was asked
          waited.msg.parts[waited.index] = { ...part, _raw: { ...e, ts: at } }
          continue
        }
        const msg = ensureAgentMessage(item.ts)
        if (part.type === 'tool_call' && part.status in HELD_LABEL) {
          const index = msg.parts.findIndex((p) => p.type === 'tool_call' && p.toolCallId === part.toolCallId)
          held.set(part.toolCallId, { msg, index: index < 0 ? msg.parts.length : index })
        }

        // Merge tool_call updates: same toolCallId → replace existing,
        // but accumulate the raw events as _chunks so raw debug shows the
        // full status transition history.
        if (part.type === 'tool_call') {
          const idx = msg.parts.findIndex(
            (p) => p.type === 'tool_call' && p.toolCallId === part.toolCallId,
          )
          if (idx >= 0) {
            const prev = msg.parts[idx]
            const prevChunks = prev._chunks ?? (prev._raw !== undefined ? [prev._raw] : [])
            msg.parts[idx] = {
              ...part,
              _chunks: [...prevChunks, part._raw],
            }
            continue
          }
          part._chunks = part._raw !== undefined ? [part._raw] : undefined
        }

        // Merge thoughts: append text into trailing thought if same messageId.
        if (part.type === 'thought') {
          const last = msg.parts[msg.parts.length - 1]
          if (last?.type === 'thought') {
            last.text = (last.text ? last.text + '\n' : '') + part.text
            const prevChunks = last._chunks ?? (last._raw !== undefined ? [last._raw] : [])
            last._raw = part._raw
            last._chunks = [...prevChunks, part._raw]
            continue
          }
          part._chunks = part._raw !== undefined ? [part._raw] : undefined
        }

        msg.parts.push(part)
        continue
      }
    }

    return messages
  }, [userMessages, userVoiceSegments, agentTranscriptions, brainEvents])
}

import { useMemo } from 'react'
import type { TranscriptionSegment } from 'livekit-client'

// LiveKit segments may be augmented with timestamps client-side. Match the
// shape we actually consume without depending on the unstable export.
interface SegmentLike {
  id: string
  text: string
  final?: boolean
  firstReceivedTime?: number
  lastReceivedTime?: number
}
import type { BrainEvent } from './useLiveKit'
import type { UserSentMessage } from '../components/ConversationTranscript'
import type {
  ConversationGraph,
  ConversationNode,
  ToolCall,
} from '../types/conversation'

interface OrderedItem {
  ts: number
  kind: 'user-text' | 'user-voice' | 'agent-voice' | 'brain'
  id: string
  payload: unknown
}

function brainEventToToolCall(e: BrainEvent): ToolCall | null {
  // Only "tool_call" / fs_read / fs_write events become tool calls in the
  // graph. Plain "thought" events are kept as part of the assistant response
  // detail elsewhere; for the orb summary we surface real actions.
  if (e.kind === 'thought') return null
  // Stable id: prefer the explicit toolCallId so streaming updates merge.
  const stableId = e.toolCallId ? `tc-${e.toolCallId}` : `ev-${e.id}`
  return {
    id: stableId,
    name: e.title || e.toolKind || e.kind,
    status: (e.status as ToolCall['status']) ?? 'completed',
    kind: e.kind,
    toolKind: e.toolKind,
    title: e.title,
    paths: e.locations || (e.path ? [e.path] : undefined),
    text: e.text,
    bytes: e.bytes,
    rawInput: e.rawInput,
    content: e.content,
    ts: e.ts,
  }
}

function makeNodeId(seed: string): string {
  return `n-${seed}`
}

/**
 * Derives the Eurus master conversation graph from the existing event
 * streams emitted by the voice pipeline. Pure derivation — no persistence.
 *
 * Turn boundaries: a new node opens whenever a user message (typed or
 * voice) appears. Agent transcriptions and brain events arriving after
 * that user message attach to the same node until the next user message.
 */
export function useEurusConversationGraph(
  graphId: string,
  userMessages: UserSentMessage[],
  userVoiceSegments: SegmentLike[] | TranscriptionSegment[],
  agentTranscriptions: SegmentLike[] | TranscriptionSegment[],
  brainEvents: BrainEvent[],
): ConversationGraph {
  return useMemo(() => {
    // 1. Build a flat ordered list across all sources, by timestamp.
    const items: OrderedItem[] = []

    for (const m of userMessages) {
      items.push({
        ts: m.timestamp,
        kind: 'user-text',
        id: m.id,
        payload: m,
      })
    }
    for (const seg of userVoiceSegments ?? []) {
      if (!seg.text) continue
      items.push({
        ts: getSegTs(seg),
        kind: 'user-voice',
        id: seg.id,
        payload: seg,
      })
    }
    for (const seg of agentTranscriptions ?? []) {
      if (!seg.text) continue
      items.push({
        ts: getSegTs(seg),
        kind: 'agent-voice',
        id: seg.id,
        payload: seg,
      })
    }
    for (const e of brainEvents) {
      items.push({
        ts: e.ts,
        kind: 'brain',
        id: String(e.id),
        payload: e,
      })
    }

    items.sort((a, b) => a.ts - b.ts)

    // 2. Walk the timeline. Each user-* item starts a new node.
    const nodes: ConversationNode[] = []
    const agentTextById = new Map<string, string>()
    const brainSeen = new Set<string>()
    let current: ConversationNode | null = null
    let prevId: string | null = null

    const ensureNode = (
      ts: number,
      input: ConversationNode['userInput'],
      seedId: string,
    ): ConversationNode => {
      const node: ConversationNode = {
        id: makeNodeId(seedId),
        graphId,
        timestamp: ts,
        parentId: prevId,
        userInput: input,
        assistantResponse: null,
        toolCalls: [],
        permissions: [],
        openedContent: [],
        status: 'in_progress',
      }
      nodes.push(node)
      prevId = node.id
      return node
    }

    for (const item of items) {
      if (item.kind === 'user-text') {
        const m = item.payload as UserSentMessage
        // Close out the previous node before opening a new one.
        if (current) current.status = 'completed'
        current = ensureNode(item.ts, { text: m.text, source: 'text' }, m.id)
      } else if (item.kind === 'user-voice') {
        const seg = item.payload as SegmentLike
        // Voice user segments come in chunks. We open a node on the first
        // chunk of a segment id and update its text on subsequent chunks.
        const existing = nodes.find((n) => n.id === makeNodeId(seg.id))
        if (existing) {
          existing.userInput = { text: seg.text, source: 'voice' }
        } else {
          if (current) current.status = 'completed'
          current = ensureNode(
            item.ts,
            { text: seg.text, source: 'voice' },
            seg.id,
          )
        }
      } else if (item.kind === 'agent-voice') {
        const seg = item.payload as SegmentLike
        agentTextById.set(seg.id, seg.text)
        if (!current) {
          // No user node yet — open a synthetic one (rare, e.g., agent
          // greeted first). Mark as having no user input.
          current = ensureNode(item.ts, null, `auto-${seg.id}`)
        }
        const merged = mergeAgentText(current.assistantResponse?.text, seg.text)
        current.assistantResponse = {
          text: merged,
          streaming: !seg.final,
        }
      } else if (item.kind === 'brain') {
        const e = item.payload as BrainEvent
        if (!current) continue
        const tc = brainEventToToolCall(e)
        if (!tc) continue
        const key = `${current.id}:${tc.id}`
        const idx = current.toolCalls.findIndex((c) => c.id === tc.id)
        if (idx >= 0) {
          // Merge: keep fields that arrived earlier, overwrite with non-empty newer ones.
          const prev = current.toolCalls[idx]
          current.toolCalls[idx] = {
            ...prev,
            ...Object.fromEntries(
              Object.entries(tc).filter(([, v]) => v !== undefined && v !== null && v !== ''),
            ),
          } as ToolCall
        } else {
          current.toolCalls.push(tc)
          brainSeen.add(key)
        }
      }
    }

    // Final node still open: treat as in-progress (UI can render an
    // animated state). When everything has finished streaming we mark it
    // complete via a heuristic: if the last assistantResponse is not
    // streaming we treat this turn as completed.
    if (current && current.assistantResponse && !current.assistantResponse.streaming) {
      current.status = 'completed'
    }

    return {
      id: graphId,
      rootNodeId: nodes[0]?.id ?? null,
      nodes,
      createdAt: nodes[0]?.timestamp ?? Date.now(),
    }
  }, [graphId, userMessages, userVoiceSegments, agentTranscriptions, brainEvents])
}

function getSegTs(seg: { firstReceivedTime?: number; lastReceivedTime?: number }): number {
  return seg.firstReceivedTime ?? seg.lastReceivedTime ?? Date.now()
}

function mergeAgentText(prev: string | undefined, next: string): string {
  // The track-transcription stream emits incremental segments with the same
  // id; latest text supersedes previous. So "merge" is just "use latest".
  if (!prev) return next
  return next.length >= prev.length ? next : prev
}

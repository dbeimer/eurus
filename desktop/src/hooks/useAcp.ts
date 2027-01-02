import { usePanelApi } from './usePanelApi'
import { useState, useEffect, useRef, useCallback } from 'react'
import { thumbnail } from '../lib/thumbnail'
import type { Part, TextPart, Message, ImageAttachment, Attachment, ToolCallContentItem, ToolCallPart, PlanEntry, AcpUsage } from '../types/acp'
import type { AcpCommand, AgentSessionInfo, AcpCapabilities, ContentBlock, EffortState, AcpOptionState } from '../types/api'
import type { ContentEditorContext } from '../types/content'
import { splitAttachments } from '../utils/files'

function editorContextToBlocks(ctx: ContentEditorContext): ContentBlock[] {
  // Only attach when user has an active selection — otherwise it's noise
  if (!ctx.path || ctx.isPreview || !ctx.editor?.selectedText) return []

  const sel = ctx.editor
  const uri = `file://${ctx.path}#L${sel.selectionStartLine}-L${sel.selectionEndLine}`
  return [{
    type: 'resource',
    resource: {
      text: `[Editor context: ${ctx.path} lines ${sel.selectionStartLine}-${sel.selectionEndLine}]\n${sel.selectedText}`,
      uri,
      mimeType: 'text/plain',
    },
  }]
}

// Claude Code puts the real tool name, the parent call (for tools run by a subagent), the
// delegated subagent and its final report under `_meta.claudeCode`. Merge what this update adds.
function subagentFields(
  update: { [k: string]: unknown },
  prev: ToolCallPart | undefined,
): Pick<ToolCallPart, 'meta' | 'subagent' | 'elapsedSeconds' | 'report'> {
  const cc = ((update._meta as { claudeCode?: Record<string, unknown> } | undefined)?.claudeCode) || {}
  const response = (cc.toolResponse as Record<string, unknown> | undefined) || {}
  const rawInput = (update.rawInput as Record<string, unknown> | undefined) || {}
  const out: Pick<ToolCallPart, 'meta' | 'subagent' | 'elapsedSeconds' | 'report'> = {}
  const toolName = (cc.toolName as string | undefined) ?? prev?.meta?.toolName
  const parentToolUseId = (cc.parentToolUseId as string | undefined) ?? prev?.meta?.parentToolUseId
  if (toolName || parentToolUseId) out.meta = { toolName, parentToolUseId }
  const subagent = (rawInput.subagent_type as string | undefined) ?? (response.agentType as string | undefined)
  if (subagent) out.subagent = subagent
  if (typeof response.elapsedTimeSeconds === 'number') out.elapsedSeconds = response.elapsedTimeSeconds
  const report = (response.handbackReport as { text?: string } | undefined)?.text
  if (report) out.report = report
  return out
}

export function useAcp(initialMessage?: string, initialTurnId?: string, initialCwd?: string, initialEditorContext?: ContentEditorContext | null, initialAttachments?: Attachment[] | null) {
  const eurus = usePanelApi()
  const [messages, setMessages] = useState<Message[]>([])
  const [connected, setConnected] = useState(false)
  const [connecting, setConnecting] = useState(false)
  const [sending, setSending] = useState(false)
  // External messages that arrived mid-turn wait here instead of being dropped.
  const [cwd, setCwd] = useState(initialCwd || '')
  const [agentName, setAgentName] = useState('agent')
  const [title, setTitle] = useState<string | null>(null) // the agent's own title for the conversation
  const [availableModels, setAvailableModels] = useState<{ modelId: string; name: string }[]>([])
  const [currentModelId, setCurrentModelId] = useState<string | null>(null)
  const [effort, setEffortState] = useState<EffortState | null>(null)
  const [agentOption, setAgentOptionState] = useState<EffortState | null>(null)
  const [mode, setModeState] = useState<EffortState | null>(null)
  const [plan, setPlan] = useState<PlanEntry[] | null>(null)
  const [usage, setUsage] = useState<AcpUsage | null>(null)
  const [availableCommands, setAvailableCommands] = useState<AcpCommand[]>([])
  const [capabilities, setCapabilities] = useState<AcpCapabilities | null>(null)
  const [agentSessions, setAgentSessions] = useState<AgentSessionInfo[]>([])
  const [loadingSession, setLoadingSession] = useState(false)
  const [attachments, setAttachmentsState] = useState<Attachment[]>([])
  const attachmentsRef = useRef<Attachment[]>([])
  const setAttachments = useCallback((next: Attachment[]) => { attachmentsRef.current = next; setAttachmentsState(next) }, [])

  const cwdRef = useRef(initialCwd || '')
  const currentAgentMsgId = useRef<string | null>(null)
  const agentTextRef = useRef<string>('')
  const sessionIdRef = useRef<string | null>(null)
  const canLoadRef = useRef(false)
  const [released, setReleased] = useState(false)
  const initialMessageSent = useRef(false)
  // Reloaded panel back on its live session: never sends the initial message, and a turn
  // already running ends with `acp:turn-ended` instead of its own sendMessage.
  const reattached = useRef(false)
  const applyUpdate = useRef<(raw: unknown) => void>(() => {})

  // Keep CWD ref in sync with initialCwd (arrives async from panel data)
  useEffect(() => {
    if (initialCwd) {
      cwdRef.current = initialCwd
      setCwd(initialCwd)
    }
  }, [initialCwd])

  const addSystemMessage = useCallback((text: string) => {
    setMessages((prev) => [
      ...prev,
      { id: crypto.randomUUID(), role: 'system', parts: [{ type: 'system', text }] },
    ])
  }, [])

  const currentUserMsgId = useRef<string | null>(null)

  const appendToUserMessage = useCallback((part: Part) => {
    // Replay-only path: ACP history sends user_message_chunk updates. Group
    // consecutive chunks into one user message and reset the agent-message
    // pointer so the next agent_* chunk starts a fresh agent message.
    if (!currentUserMsgId.current) {
      currentUserMsgId.current = crypto.randomUUID()
    }
    const id = currentUserMsgId.current
    setMessages((prev) => {
      const last = prev[prev.length - 1]
      if (last?.id === id && last.role === 'user') {
        const lastPart = last.parts[last.parts.length - 1]
        if (part.type === 'text' && lastPart?.type === 'text') {
          const merged = { ...lastPart, text: lastPart.text + (part as TextPart).text }
          return [...prev.slice(0, -1), { ...last, parts: [...last.parts.slice(0, -1), merged] }]
        }
        return [...prev.slice(0, -1), { ...last, parts: [...last.parts, part] }]
      }
      return [...prev, { id, role: 'user', parts: [part] }]
    })
    // Any new user input closes the previous agent message group.
    currentAgentMsgId.current = null
    agentTextRef.current = ''
  }, [])

  // Swaps a sent image for its thumbnail: the agent already has the full one.
  const shrinkImage = useCallback((id: string, image: ImageAttachment) => {
    thumbnail(image).then((t) => setMessages((prev) => prev.map((m) =>
      m.id === id && m.images ? { ...m, images: m.images.map((i) => (i === image ? t : i)) } : m)))
  }, [])

  // Images of a replayed user turn (session/load or a reattached panel) join its bubble.
  const appendUserImage = useCallback((image: ImageAttachment) => {
    if (!currentUserMsgId.current) currentUserMsgId.current = crypto.randomUUID()
    const id = currentUserMsgId.current
    setMessages((prev) => {
      const last = prev[prev.length - 1]
      if (last?.id === id && last.role === 'user') {
        return [...prev.slice(0, -1), { ...last, images: [...(last.images ?? []), image] }]
      }
      return [...prev, { id, role: 'user', parts: [], images: [image] }]
    })
    currentAgentMsgId.current = null
    agentTextRef.current = ''
    shrinkImage(id, image)
  }, [shrinkImage])

  // A file attached to a replayed user message (`resource_link`): a chip, like when it was sent.
  const appendUserFile = useCallback((name: string) => {
    if (!currentUserMsgId.current) currentUserMsgId.current = crypto.randomUUID()
    const id = currentUserMsgId.current
    setMessages((prev) => {
      const last = prev[prev.length - 1]
      if (last?.id === id && last.role === 'user') return [...prev.slice(0, -1), { ...last, files: [...(last.files ?? []), name] }]
      return [...prev, { id, role: 'user', parts: [], files: [name] }]
    })
    currentAgentMsgId.current = null
    agentTextRef.current = ''
  }, [])

  const appendToAgentMessage = useCallback((part: Part) => {
    // Receiving an agent chunk after a user chunk → end of user-message group.
    if (currentUserMsgId.current) currentUserMsgId.current = null
    if (!currentAgentMsgId.current) {
      currentAgentMsgId.current = crypto.randomUUID()
    }
    const id = currentAgentMsgId.current

    setMessages((prev) => {
      const last = prev[prev.length - 1]
      if (last?.id === id) {
        const lastPart = last.parts[last.parts.length - 1]
        if (
          (part.type === 'text' && lastPart?.type === 'text') ||
          (part.type === 'thought' && lastPart?.type === 'thought')
        ) {
          const prevChunks =
            lastPart._chunks ?? (lastPart._raw !== undefined ? [lastPart._raw] : [])
          const merged = {
            ...lastPart,
            text: (lastPart as TextPart).text + (part as TextPart).text,
            _raw: part._raw,
            _chunks: part._raw !== undefined ? [...prevChunks, part._raw] : prevChunks,
          }
          return [...prev.slice(0, -1), { ...last, parts: [...last.parts.slice(0, -1), merged] }]
        }
        return [...prev.slice(0, -1), { ...last, parts: [...last.parts, part] }]
      }
      return [...prev, { id, role: 'agent', parts: [part] }]
    })
  }, [])

  // Listen for ACP events
  useEffect(() => {
    const api = eurus
    if (!api) return

    const onUpdate = (raw: unknown) => {
      const update = raw as { sessionUpdate: string; [k: string]: unknown }
      // Diagnostic: surface every sessionUpdate kind so we can see what
      // events arrive during history replay vs live convo.
      console.debug('[acp:update]', update.sessionUpdate, update)
      switch (update.sessionUpdate) {
        case 'user_message_chunk': {
          const content = update.content as { type: string; text?: string; data?: string; mimeType?: string; name?: string }
          if (content?.type === 'text' && content.text) {
            appendToUserMessage({ type: 'text', text: content.text, _raw: update })
          } else if (content?.type === 'image' && content.data && content.mimeType) {
            appendUserImage({ data: content.data, mimeType: content.mimeType })
          } else if (content?.type === 'resource_link' && content.name) {
            appendUserFile(content.name)
          }
          break
        }
        case 'agent_message_chunk': {
          const content = update.content as { type: string; text?: string }
          if (content?.type === 'text' && content.text) {
            agentTextRef.current += content.text
            appendToAgentMessage({ type: 'text', text: content.text, _raw: update })
          }
          break
        }
        case 'agent_thought_chunk': {
          const content = update.content as { type: string; text?: string }
          if (content?.type === 'text' && content.text) {
            appendToAgentMessage({ type: 'thought', text: content.text, _raw: update })
          }
          break
        }
        case 'tool_call': {
          const extra = subagentFields(update, undefined)
          appendToAgentMessage({
            type: 'tool_call',
            toolCallId: update.toolCallId as string,
            title: update.title as string,
            status: update.status as string,
            content: update.content as ToolCallContentItem[] | undefined,
            locations: update.locations as { path: string; line?: number }[] | undefined,
            kind: update.kind as string | undefined,
            // Preserve arguments + raw output so the debug graph can
            // show what the LLM actually called and got back.
            rawInput: update.rawInput,
            rawOutput: update.rawOutput,
            ...extra,
            _raw: update,
          })
          break
        }
        case 'tool_call_update': {
          // Tool calls almost always live in the latest agent message. Walk
          // backwards with early-exit instead of `prev.map` over every part
          // — that path was O(messages * parts) per delta and noticeable
          // during long tool-heavy responses.
          const targetId = update.toolCallId as string
          setMessages((prev) => {
            for (let i = prev.length - 1; i >= 0; i--) {
              const msg = prev[i]
              for (let j = msg.parts.length - 1; j >= 0; j--) {
                const p = msg.parts[j]
                if (p.type === 'tool_call' && p.toolCallId === targetId) {
                  const prevChunks = (p._chunks as unknown[] | undefined) || []
                  const extra = subagentFields(update, p)
                  const newPart: Part = {
                    ...p,
                    ...extra,
                    status: (update.status as string | undefined) ?? p.status,
                    ...(update.content ? { content: update.content as ToolCallContentItem[] } : {}),
                    ...(update.locations ? { locations: update.locations as { path: string; line?: number }[] } : {}),
                    ...(update.kind ? { kind: update.kind as string } : {}),
                    ...(update.rawInput !== undefined ? { rawInput: update.rawInput } : {}),
                    ...(update.rawOutput !== undefined ? { rawOutput: update.rawOutput } : {}),
                    _raw: update,
                    _chunks: [...prevChunks, update],
                  }
                  const newParts = msg.parts.slice()
                  newParts[j] = newPart
                  const next = prev.slice()
                  next[i] = { ...msg, parts: newParts }
                  return next
                }
              }
            }
            return prev
          })
          break
        }
        case 'fs_read':
          appendToAgentMessage({ type: 'fs_read', path: update.path as string, _raw: update })
          break
        case 'fs_write':
          appendToAgentMessage({
            type: 'fs_write',
            path: update.path as string,
            oldText: update.oldText as string | undefined,
            newText: update.newText as string | undefined,
            _raw: update,
          })
          break
        case 'session_loading': {
          // Main is about to replay a saved session into this panel (voice resume).
          setMessages([])
          currentAgentMsgId.current = null
          currentUserMsgId.current = null
          agentTextRef.current = ''
          setPlan(null)
          setUsage(null)
          break
        }
        case 'plan':
          setPlan((update.entries as PlanEntry[] | undefined) ?? [])
          break
        case 'current_mode_update': {
          const current = update.currentModeId as string
          setModeState((prev) => (prev ? { ...prev, current } : prev))
          break
        }
        case 'config_option_update': {
          // The agent re-publishes its options (e.g. effort levels change with the model).
          if (update.effort !== undefined) setEffortState(update.effort as EffortState | null)
          if (update.agent !== undefined) setAgentOptionState(update.agent as EffortState | null)
          if (update.mode !== undefined) setModeState(update.mode as EffortState | null)
          // Model changes made outside this panel's selector (voice, MCP) arrive only here.
          const models = update.models as AcpOptionState['models'] | undefined
          if (models) {
            if (models.availableModels.length) setAvailableModels(models.availableModels)
            setCurrentModelId(models.currentModelId)
          }
          break
        }
        case 'available_commands_update': {
          const cmds = (update.availableCommands as AcpCommand[]) || []
          setAvailableCommands(cmds.map((c) => ({
            name: c.name,
            description: c.description,
            hint: c.hint || null,
          })))
          break
        }
        case 'usage_update':
          // Header meter only; updates without a window size can't give a percentage.
          if (typeof update.size === 'number') {
            setUsage({ used: update.used as number, size: update.size, cost: update.cost as AcpUsage['cost'] })
          }
          break
        case 'session_info_update':
          // Only a present `title` changes it (null clears it); a bare update carries other news.
          if ('title' in update) setTitle(typeof update.title === 'string' && update.title.trim() ? update.title.trim() : null)
          break
        default:
          appendToAgentMessage({ type: 'system', text: update.sessionUpdate, _raw: update })
      }
    }
    applyUpdate.current = onUpdate
    const offUpdate = api.onAcpUpdate(onUpdate)
    const offTurnEnded = api.onAcpTurnEnded(() => {
      if (!reattached.current) return // own turns end in sendMessage
      setSending(false)
      currentAgentMsgId.current = null
    })

    // Permission flows are handled by the main process + ConfirmationWindow.
    // This hook no longer subscribes to acp:permission.

    const offError = api.onAcpError((msg) => {
      addSystemMessage(`Error: ${msg}`)
      // If the agent process exited, mark as disconnected so user can reconnect
      if (msg.includes('Agent process exited')) {
        setConnected(false)
        setSending(false)
        // Free the history if the agent can replay it on reconnect.
        if (canLoadRef.current) {
          setMessages([])
          setReleased(true)
        }
      }
    })

    return () => {
      offUpdate()
      offTurnEnded()
      offError()
    }
  }, [appendToAgentMessage, appendToUserMessage, appendUserImage, addSystemMessage])

  // Connect to ACP
  const connect = useCallback(async (): Promise<void> => {
    setConnecting(true)
    try {
      const result = await eurus.acpInitialize(cwdRef.current || undefined)
      setConnected(true)
      setCwd(result.cwd)
      cwdRef.current = result.cwd
      setAgentName(result.profileName)
      setCapabilities(result.capabilities || null)
      canLoadRef.current = !!result.capabilities?.loadSession
      sessionIdRef.current = result.sessionId
      if (result.models) {
        setAvailableModels(result.models.availableModels)
        setCurrentModelId(result.models.currentModelId)
      } else {
        setAvailableModels([])
        setCurrentModelId(null)
      }
      setEffortState(result.effort ?? null)
      setAgentOptionState(result.agent ?? null)
      setModeState(result.mode ?? null)
      if (result.reattached) {
        // Same path as a loaded session: wipe, then what main showed this panel so far.
        reattached.current = true
        applyUpdate.current({ sessionUpdate: 'session_loading' })
        if (result.replayTrimmed) addSystemMessage('Historial recortado: solo se muestra lo más reciente.')
        for (const update of result.replay || []) applyUpdate.current(update)
        currentAgentMsgId.current = null
        currentUserMsgId.current = null
        if (result.busy) setSending(true)
        return
      }
      addSystemMessage(
        `Conectado (protocolo v${result.protocolVersion})\nSesion: ${result.sessionId}\nCWD: ${result.cwd}`,
      )
    } catch (err: unknown) {
      addSystemMessage(`Error al conectar: ${(err as Error).message}`)
    } finally {
      setConnecting(false)
    }
  }, [addSystemMessage])

  // Send message — returns agent's text response (if any)
  const sendMessage = useCallback(
    async (text: string, images?: ImageAttachment[], extraBlocks?: ContentBlock[], turnId?: string): Promise<string | null> => {
      if (!text.trim() || sending || !connected) return null

      setSending(true)
      reattached.current = false
      currentAgentMsgId.current = null
      currentUserMsgId.current = null
      agentTextRef.current = ''

      const userMsgId = crypto.randomUUID()
      setMessages((prev) => [
        ...prev,
        {
          id: userMsgId,
          role: 'user',
          parts: [{ type: 'text', text: text.trim() }],
          images: images?.length ? images : undefined,
          files: extraBlocks?.flatMap((b) => (b.type === 'resource_link' ? [b.name] : [])),
        },
      ])

      // `images` only show in the bubble: attachments reach the agent as `extraBlocks`
      // (splitAttachments), each in its own ACP block.
      const blocks: ContentBlock[] = [{ type: 'text', text: text.trim() }]
      if (extraBlocks?.length) {
        blocks.push(...extraBlocks)
      }

      try {
        // With a turnId, main announces the end of the turn to Eurus, reload or not.
        const result = await eurus.acpSendMessage(blocks, turnId ? { turnId } : undefined)
        setMessages((prev) => {
          const agentId = currentAgentMsgId.current
          if (!agentId) return prev
          return prev.map((msg) =>
            msg.id === agentId ? { ...msg, stopReason: result.stopReason } : msg,
          )
        })
      } catch (err: unknown) {
        // The session may have been loaded again before it failed: what was written is not lost.
        setMessages((prev) => (prev.some((m) => m.role === 'user' && m.parts.some((p) => p.type === 'text' && p.text === text.trim())) ? prev
          : [...prev, { id: userMsgId, role: 'user', parts: [{ type: 'text', text: text.trim() }] }]))
        addSystemMessage(`Error: ${(err as Error).message}`)
      } finally {
        setSending(false)
        currentAgentMsgId.current = null
        images?.forEach((img) => shrinkImage(userMsgId, img))
      }
      return agentTextRef.current || null
    },
    [connected, sending, addSystemMessage, shrinkImage],
  )

  // Auto-connect (always) and track if initial message was handled
  useEffect(() => {
    if (!initialMessageSent.current) {
      initialMessageSent.current = true
      connect()
    }
  }, [connect])

  // After connection, send initial message
  useEffect(() => {
    if (connected && initialMessage && messages.length === 1 && !sending && !reattached.current) {
      // messages.length === 1 means only the system "connected" message exists
      const { images, blocks } = splitAttachments(initialAttachments ?? [], capabilities)
      if (initialEditorContext) blocks.push(...editorContextToBlocks(initialEditorContext))
      // Event mode: main announces the finished turn to the voice agent, even with no text.
      void sendMessage(initialMessage, images.length ? images : undefined, blocks.length ? blocks : undefined, initialTurnId)
    }
  }, [connected, initialMessage, initialTurnId, initialEditorContext, initialAttachments, capabilities, messages.length, sending, sendMessage])

  // Cancel the ongoing prompt (session stays alive)
  const cancel = useCallback(async (): Promise<void> => {
    await eurus.acpCancel()
  }, [])

  // Apply what the agent reports back (a model change can alter the effort levels).
  const applyOptionState = useCallback((state: AcpOptionState | null) => {
    if (!state) return
    if (state.models) {
      setAvailableModels(state.models.availableModels)
      setCurrentModelId(state.models.currentModelId)
    }
    setEffortState(state.effort)
    if (state.agent !== undefined) setAgentOptionState(state.agent)
    if (state.mode !== undefined) setModeState(state.mode)
  }, [])

  const setModel = useCallback(async (modelId: string): Promise<void> => {
    const state = await eurus.acpSetModel(modelId)
    if (state) applyOptionState(state)
    else setCurrentModelId(modelId)
  }, [applyOptionState])

  const setAgentOption = useCallback(async (agent: string): Promise<void> => {
    const state = await eurus.acpSetConfigOption('agent', agent)
    if (state) applyOptionState(state)
    else setAgentOptionState((prev) => (prev ? { ...prev, current: agent } : prev))
  }, [applyOptionState])

  const setEffort = useCallback(async (level: string): Promise<void> => {
    const state = await eurus.acpSetConfigOption('effort', level)
    if (state) applyOptionState(state)
    else setEffortState((prev) => (prev ? { ...prev, current: level } : prev))
  }, [applyOptionState])

  const setMode = useCallback(async (value: string): Promise<void> => {
    const state = await eurus.acpSetConfigOption('mode', value)
    if (state) applyOptionState(state)
    else setModeState((prev) => (prev ? { ...prev, current: value } : prev))
  }, [applyOptionState])

  const listAgentSessions = useCallback(async (): Promise<AgentSessionInfo[]> => {
    if (!capabilities?.listSessions) return []
    try {
      const sessions = await eurus.acpListAgentSessions(cwdRef.current || undefined)
      setAgentSessions(sessions)
      return sessions
    } catch {
      return []
    }
  }, [capabilities?.listSessions])

  const loadSession = useCallback(async (sessionId: string): Promise<void> => {
    if (!capabilities?.loadSession || !connected) return
    setLoadingSession(true)
    setMessages([])
    currentAgentMsgId.current = null
    currentUserMsgId.current = null
    agentTextRef.current = ''
    try {
      // loadSession only replays history via sessionUpdate — no new prompt is sent
      await eurus.acpLoadAgentSession(sessionId)
    } catch (err: unknown) {
      addSystemMessage(`Error al cargar sesión: ${(err as Error).message}`)
    } finally {
      setLoadingSession(false)
    }
  }, [capabilities?.loadSession, connected, addSystemMessage])

  const addAttachments = useCallback((items: Attachment[]) => {
    // The same file dropped twice counts once.
    const prev = attachmentsRef.current
    setAttachments([...prev, ...items.filter((a) => !a.path || !prev.some((p) => p.path === a.path))])
  }, [setAttachments])

  const removeAttachment = useCallback((index: number) => {
    setAttachments(attachmentsRef.current.filter((_, i) => i !== index))
  }, [setAttachments])

  /** Takes the pending attachments for a message typed in the panel. */
  const takeAttachments = useCallback(() => {
    const split = splitAttachments(attachmentsRef.current, capabilities)
    setAttachments([])
    return split
  }, [setAttachments, capabilities])

  // Wipe the agent's chat context: ask main to create a fresh session and
   // drop all locally rendered messages. The panel + agent process stay
   // alive. Best-effort — falls back to clearing the UI even if the RPC
   // call fails so the user isn't stuck with stale messages.
  const resetSession = useCallback(async (): Promise<void> => {
    try {
      const result = await eurus.acpResetSession()
      if (result?.models) {
        setAvailableModels(result.models.availableModels ?? [])
        setCurrentModelId(result.models.currentModelId ?? null)
      }
      if (result?.effort !== undefined) setEffortState(result.effort)
      if (result?.agent !== undefined) setAgentOptionState(result.agent)
    } catch (err: unknown) {
      console.warn('[ACP] resetSession failed:', err)
    }
    setMessages([])
    currentAgentMsgId.current = null
    currentUserMsgId.current = null
    agentTextRef.current = ''
  }, [])

  const reconnect = useCallback(async (): Promise<void> => {
    setConnected(false)
    setAvailableModels([])
    setCurrentModelId(null)
    currentAgentMsgId.current = null
    agentTextRef.current = ''
    const restore = released ? sessionIdRef.current : null
    await connect()
    if (restore) {
      setReleased(false)
      setLoadingSession(true)
      try {
        await eurus.acpLoadAgentSession(restore)
      } catch (err: unknown) {
        addSystemMessage(`Error al cargar sesión: ${(err as Error).message}`)
      } finally {
        setLoadingSession(false)
      }
    }
  }, [connect, released, addSystemMessage])

  const lastMessage = messages[messages.length - 1]
  const isAgentTyping = sending && (!lastMessage || lastMessage.role !== 'agent')

  return {
    messages,
    connected,
    connecting,
    sending,
    isAgentTyping,
    cwd,
    agentName,
    title,
    availableModels,
    currentModelId,
    effort,
    setEffort,
    agentOption,
    setAgentOption,
    mode,
    setMode,
    plan,
    usage,
    availableCommands,
    capabilities,
    agentSessions,
    loadingSession,
    connect,
    reconnect,
    released,
    cancel,
    sendMessage,
    setModel,
    listAgentSessions,
    loadSession,
    resetSession,
    attachments,
    addAttachments,
    removeAttachment,
    clearAttachments: () => setAttachments([]),
    takeAttachments,
  }
}

import { useRef, useState, useCallback, useEffect } from "react";
import { keepSent } from "../lib/sentCards";
import { ConnectionState, type LocalAudioTrack, Room, RoomEvent, RpcInvocationData, RemoteParticipant, Track } from "livekit-client";
import { isSpeaking } from "./useSounds";
import pkg from "../../package.json";
import { mcpAdd, mcpConnect, mcpDisable, mcpEnable, mcpList, mcpRemove, mcpTest } from "../lib/mcpManage";
import { CONTENT_TYPES as ADVERTISED_CONTENT_TYPES, desktopClient, desktopContexts, desktopTools, desktopWindowTypes } from "../client-capabilities";
import type { ContentWindowType } from "../types/content";
import type { SharedTool, SharedToolsState } from "../types/capabilities";
import { openRun } from "../lib/openRun";

const APP_VERSION: string = (pkg as { version: string }).version;
// Single source of truth: the same list the capabilities manifest advertises.
const CONTENT_TYPES: ReadonlySet<ContentWindowType> = new Set(ADVERTISED_CONTENT_TYPES);

const REJOIN = "eurus.rejoin";
const AGENT_JOIN_MS = 30_000;
const AGENT_BACK_MS = 3_000;

export type LiveKitStatus =
  | "disconnected"
  | "connecting"
  | "connected"
  | "lost"
  | "error";

export interface BrainEvent {
  id: number;
  ts: number;
  kind: string;
  toolCallId?: string;
  messageId?: string;
  title?: string;
  toolKind?: string;
  status?: string;
  path?: string;
  locations?: string[];
  bytes?: number;
  text?: string;
  rawInput?: unknown;
  content?: unknown;
  /** When it began to wait for approval: its card stays there once answered. */
  heldAt?: number;
}

// ACP replies keep `success`/`error`, which AcpVoice and the panel read, and add the
// standard `ok`/`code` (eurus-agent/docs/client-contexts.md): a session or agent that no
// longer exists is `state_gone`, so Eurus releases its `code` context (`no_agent` only means
// no panel is open: not a gone session).
const GONE = new Set(["session_not_found"]);
function acpReply(result: object): string {
  const r = result as { success?: unknown; error?: unknown };
  const failed = r.success === false || (r.success === undefined && r.error !== undefined);
  if (!failed) return JSON.stringify({ ...result, ok: true });
  const error = typeof r.error === "string" ? r.error : "";
  const code = GONE.has(error) ? "state_gone" : /^[a-z_]+$/.test(error) ? error : "failed";
  return JSON.stringify({ ...result, ok: false, code });
}

export function useLiveKit() {
  const roomRef = useRef<Room | null>(null);
  if (!roomRef.current) {
    roomRef.current = new Room({
      publishDefaults: {
        red: false, // disable RED (Redundant Encoding) — fixes OPUS payload_type=111 collision
        dtx: false,
        // Mic off = capture closed: otherwise macOS keeps the mic open (indicator on) and its
        // voice processing ducks the system audio while muted or outside a call.
        stopMicTrackOnMute: true,
      },
    });
  }
  const room = roomRef.current;

  const [status, setStatus] = useState<LiveKitStatus>("disconnected");
  const [error, setError] = useState<string | null>(null);
  const [voiceActive, setVoiceActive] = useState<boolean>(false);
  const connecting = useRef<Promise<boolean> | null>(null);
  const hungUp = useRef(true);
  const attending = useRef<string | null>(null);
  const micOpen = useRef(false);
  // Brain permission requests are forwarded directly to main, which enqueues
  // them in the global ConfirmationWindow. The RPC handler awaits main's
  // response and replies to the voice agent.
  const [brainEvents, setBrainEvents] = useState<BrainEvent[]>([]);
  const brainEventCounterRef = useRef(0);
  // How long data takes to get here: pushed events (by `sentAt`) and RPC round trips. Sent back
  // to Eurus every 30 s, which logs it next to the voice latencies (docs/observability.md).
  const timing = useRef<[string, number][]>([]);

  const getVoiceAgent = useCallback((): RemoteParticipant | null => {
    const remotes = Array.from(room.remoteParticipants.values());
    return remotes[0] ?? null;
  }, [room]);

  const findAttending = useCallback(() => Array.from(room.remoteParticipants.values())
    .find((p) => p.isAgent && (!attending.current || p.identity === attending.current)), [room]);

  useEffect(() => {
    // Capability handshake: the agent invokes `getCapabilities` shortly
    // after this participant connects to learn which RPC-backed tools the
    // desktop client can execute. Registering it first (before any other
    // handler) and before `room.connect(...)` runs guarantees the agent's
    // 1-second handshake window finds a handler. The manifest itself is
    // declared in `src/client-capabilities.ts`.
    room.localParticipant.registerRpcMethod(
      "getCapabilities",
      async () => {
        const manifest = {
          platform: "desktop" as const,
          version: APP_VERSION,
          client_id: room.localParticipant.identity,
          client: desktopClient(window.eurus?.platform ?? "", APP_VERSION),
          contexts: desktopContexts,
          window_types: desktopWindowTypes,
          tools: desktopTools(window.eurus?.platform ?? ""),
        };
        // LiveKit caps an RPC payload at 15 KiB and the manifest is past it: gzip +
        // base64 (about 4 KB). The agent accepts both forms. Size guarded by
        // scripts/check-capabilities-drift.ts.
        const json = JSON.stringify(manifest);
        const gz = await new Response(
          new Blob([json]).stream().pipeThrough(new CompressionStream("gzip")),
        ).arrayBuffer();
        return btoa(String.fromCharCode(...new Uint8Array(gz)));
      },
    );



    // «Contexto en vivo»: Eurus pushes each change; one over 12 KB arrives in parts
    // {id, index, count, part} that are joined here. The window gets the whole JSON.
    // Eurus keeps the state, and replays it when the window asks (`contextSnapshot`).
    const contextParts = new Map<string, string[]>();
    room.localParticipant.registerRpcMethod("contextEvent", async (data: RpcInvocationData) => {
      const raw = data.payload || "{}";
      const msg = JSON.parse(raw);
      if (typeof msg.part !== "string") {
        window.eurus?.contextEvent(raw);
        return "ok";
      }
      const parts = contextParts.get(msg.id) ?? [];
      parts[msg.index] = msg.part;
      contextParts.set(msg.id, parts);
      if (parts.filter((p) => p !== undefined).length === msg.count) {
        contextParts.delete(msg.id);
        window.eurus?.contextEvent(parts.join(""));
      }
      return "ok";
    });

    room.localParticipant.registerRpcMethod(
      "showFlows",
      async (data: RpcInvocationData) => {
        const { flow, run } = JSON.parse(data.payload || "{}");
        const str = (v: unknown) => (typeof v === "string" && v ? v : null);
        window.eurus?.openFlowsWindow(str(flow), str(run));
        return JSON.stringify({ ok: true, code: "opened" });
      },
    );

    // Design windows (add-architecture-canvas): each tool is one op of src/components/canvas/ops.ts,
    // run inside the window (`canvas:command`). `windowId` omitted = the active design window.
    const canvasTarget = async (windowId?: string) => {
      const snap = await window.eurus?.windowsGet();
      const canvases = (snap?.windows ?? []).filter((w) => w.type === "canvas");
      if (windowId) return canvases.some((w) => w.id === windowId) ? windowId : null;
      return canvases.find((w) => w.id === snap?.active)?.id ?? canvases[canvases.length - 1]?.id ?? null;
    };
    const canvasOp = (op: string) => async (data: RpcInvocationData) => {
      const { windowId, ...args } = JSON.parse(data.payload || "{}");
      const id = await canvasTarget(windowId);
      if (!id) return JSON.stringify({ ok: false, code: "state_gone" });
      const r = await window.eurus?.canvasCommand(id, { op, args });
      if (op === "get_context" && typeof r?.summary === "string" && r.summary.length > 4000) {
        r.summary = `${r.summary.slice(0, 4000)}\n%% … resumen recortado`;
      }
      return JSON.stringify({ window: id, ...(r ?? { ok: false, code: "unavailable" }) });
    };
    room.localParticipant.registerRpcMethod("tasksOpen", async (data: RpcInvocationData) => {
      const { ref, focus } = JSON.parse(data.payload || "{}");
      if (!ref) return JSON.stringify({ ok: false, code: "invalid_value" });
      window.eurus?.tasksOpen(ref, focus);
      return JSON.stringify({ ok: true });
    });
    room.localParticipant.registerRpcMethod("canvasShow", async (data: RpcInvocationData) => {
      const { name, path } = JSON.parse(data.payload || "{}");
      try {
        const r = await window.eurus?.canvasShow(name ?? null, path ?? null);
        return JSON.stringify(r?.id ? { ok: true, ...r } : { ok: false, code: "unavailable" });
      } catch (e) {
        return JSON.stringify({ ok: false, code: "error", message: String(e) });
      }
    });
    room.localParticipant.registerRpcMethod("canvasGetContext", canvasOp("get_context"));
    room.localParticipant.registerRpcMethod("canvasWrite", canvasOp("write"));
    room.localParticipant.registerRpcMethod("canvasEdit", canvasOp("edit"));
    room.localParticipant.registerRpcMethod("canvasSelect", canvasOp("select"));
    room.localParticipant.registerRpcMethod("canvasMove", canvasOp("move"));
    room.localParticipant.registerRpcMethod("canvasConnect", canvasOp("connect"));
    room.localParticipant.registerRpcMethod("canvasDisconnect", canvasOp("disconnect"));
    room.localParticipant.registerRpcMethod("canvasRemove", canvasOp("remove"));
    // `client_canvas_history(action: undo | redo, steps)`: one tool, the two native ops.
    room.localParticipant.registerRpcMethod("canvasHistory", async (data: RpcInvocationData) => {
      const { action, ...rest } = JSON.parse(data.payload || "{}");
      if (action !== "undo" && action !== "redo") return JSON.stringify({ ok: false, code: "bad_args" });
      return canvasOp(action)({ ...data, payload: JSON.stringify(rest) });
    });

    room.localParticipant.registerRpcMethod("cardSent", async (data: RpcInvocationData) => {
      // A card Eurus wrote was answered: the one in the chat stays as left.
      const { title, parts, sent } = JSON.parse(data.payload || "{}");
      if (typeof title !== "string" || !Array.isArray(parts) || !sent) return JSON.stringify({ ok: false, code: "bad_args" });
      keepSent(title, parts, sent);
      return JSON.stringify({ ok: true });
    });

    room.localParticipant.registerRpcMethod(
      "setPresentation",
      async (data: RpcInvocationData) => {
        const { mode } = JSON.parse(data.payload || "{}");
        const result = await window.eurus?.presentationSet(mode);
        return JSON.stringify(result ?? { ok: false, code: "unavailable" });
      },
    );

    room.localParticipant.registerRpcMethod(
      "restartApp",
      async () => {
        // Reply first, then relaunch on the next tick so the RPC completes.
        setTimeout(() => window.eurus?.appRelaunch(), 300);
        return JSON.stringify({ ok: true, code: "restarting" });
      },
    );

    room.localParticipant.registerRpcMethod(
      "confirmAction",
      async (data: RpcInvocationData) => {
        const { question } = JSON.parse(data.payload);
        const confirmed = await window.eurus?.showConfirm(question);
        return JSON.stringify({ confirmed: confirmed ?? false });
      },
    );

    room.localParticipant.registerRpcMethod(
      "showContent",
      async (data: RpcInvocationData) => {
        const parsed = JSON.parse(data.payload || "{}") as Record<string, unknown>;
        const typeRaw = (parsed.type || parsed.kind || parsed.contentType) as string | undefined;
        const type = typeRaw && CONTENT_TYPES.has(typeRaw as ContentWindowType)
          ? (typeRaw as ContentWindowType)
          : undefined;
        const title = ((parsed.title || parsed.name) as string | undefined) ?? typeRaw ?? "content";
        const content = (parsed.content || parsed.text || parsed.body) as string | undefined;
        const path = (parsed.path || parsed.filePath || parsed.file_path) as string | undefined;
        const oldText = (parsed.oldText || parsed.old_text) as string | undefined;
        const newText = (parsed.newText || parsed.new_text) as string | undefined;
        const mimeType = (parsed.mimeType || parsed.mime_type) as string | undefined;
        const paths = Array.isArray(parsed.paths) ? (parsed.paths as unknown[]).map(String) : undefined;

        if (!type) {
          return JSON.stringify({ success: false, windowId: null, error: "Missing content type" });
        }
        let windowId: string | null | undefined;
        try {
          windowId = await window.eurus?.contentShow({
            type,
            title,
            content,
            path,
            oldText,
            newText,
            mimeType,
            paths,
            source: { sourceType: 'livekit', sourceId: 'voice-agent' },
          });
        } catch (err) {
          const code = String((err as Error)?.message || err).split(': ').pop();
          return JSON.stringify({ success: false, windowId: null, error: code });
        }
        if (!windowId) {
          return JSON.stringify({ success: false, windowId: null, error: path ? `File not found: ${path}` : 'Failed to create content window' });
        }
        const d = await window.eurus?.contentGetData(windowId);
        // The file the window follows (inline text lands in a temp file): edit it to update the window.
        return JSON.stringify({ success: true, windowId, ...(d?.path ? { path: d.path } : {}) });
      },
    );

    room.localParticipant.registerRpcMethod(
      "closeContent",
      async (data: RpcInvocationData) => {
        const parsed = JSON.parse(data.payload || "{}") as Record<string, unknown>;
        const windowId = (parsed.windowId || parsed.window_id || parsed.id) as string | undefined;
        if (!windowId) {
          return JSON.stringify({ success: false, error: "Missing windowId" });
        }
        // App windows (agents, flows, settings) close by their fixed id.
        const app = (await window.eurus?.listAppWindows())?.find((w) => w.id === windowId);
        if (app) {
          const r = await window.eurus?.closeAppWindow(windowId);
          return JSON.stringify({ success: !!r?.ok, ...(r?.ok ? {} : { error: r?.code ?? "unavailable" }) });
        }
        window.eurus?.contentClose(windowId);
        return JSON.stringify({ success: true });
      },
    );

    room.localParticipant.registerRpcMethod(
      "updateContent",
      async (data: RpcInvocationData) => {
        // Title only: what a window shows changes by editing its file.
        const { windowId, title } = JSON.parse(data.payload);
        // A window the user closed: say so, so the caller can open a new one.
        if (windowId && !(await window.eurus?.listContentWindows())?.windows.some((w) => w.id === windowId)) {
          return JSON.stringify({ success: false, error: "not_found" });
        }
        if (title) window.eurus?.contentUpdate(windowId, { title });
        return JSON.stringify({ success: true });
      },
    );

    room.localParticipant.registerRpcMethod(
      "saveContentAs",
      async (data: RpcInvocationData) => {
        const { windowId, path } = JSON.parse(data.payload || "{}");
        if (!windowId || !path) return JSON.stringify({ success: false, error: "windowId and path required" });
        const r = await window.eurus?.contentSaveAs(windowId, String(path));
        return JSON.stringify(r?.success ? { success: true, path: r.filePath } : { success: false, error: r?.error ?? "unavailable" });
      },
    );

    // Window layer (eurus-agent/docs/windows.md): the snapshot, optionally one type only.
    room.localParticipant.registerRpcMethod(
      "listWindows",
      async (data: RpcInvocationData) => {
        const { type } = JSON.parse(data.payload || "{}") as { type?: string };
        const snapshot = await window.eurus?.windowsGet();
        if (!snapshot) return JSON.stringify({ ok: false, code: "unavailable" });
        const windows = type ? snapshot.windows.filter((w) => w.type === type) : snapshot.windows;
        return JSON.stringify({ ...snapshot, windows, ok: true });
      },
    );

    // General window actions by id; Eurus always sends `windowId` (it resolves the target).
    const windowAction = (action: string) => async (data: RpcInvocationData) => {
      const { windowId, ...args } = JSON.parse(data.payload || "{}") as Record<string, unknown>;
      if (typeof windowId !== "string") return JSON.stringify({ ok: false, code: "invalid_args" });
      const result = await window.eurus?.windowAction(windowId, action, args);
      return JSON.stringify(result ?? { ok: false, code: "unavailable" });
    };
    room.localParticipant.registerRpcMethod("closeWindow", windowAction("close"));
    room.localParticipant.registerRpcMethod("resizeWindow", windowAction("resize"));
    room.localParticipant.registerRpcMethod("moveWindow", windowAction("move"));

    // Eurus's MCP servers in the app settings (lib/mcpManage.ts).
    const mcpRpc = (fn: (a: Record<string, unknown>) => Promise<unknown>) => async (data: RpcInvocationData) => {
      try {
        return JSON.stringify(await fn(JSON.parse(data.payload || "{}")));
      } catch (err) {
        return JSON.stringify({ ok: false, code: "error", error: String((err as Error)?.message || err) });
      }
    };
    // OAuth connections (src-tauri/src/oauth.rs, ../agent/docs/oauth.md): Eurus asks for a current
    // access token when it uses a server, or asks the app to start signing in (the browser opens here).
    room.localParticipant.registerRpcMethod("oauthToken", mcpRpc(async ({ id, refresh }) =>
      window.eurus?.oauthToken(String(id ?? ""), refresh === true)));
    room.localParticipant.registerRpcMethod("oauthConnect", mcpRpc(async ({ id }) =>
      window.eurus?.oauthConnect(String(id ?? ""))));
    room.localParticipant.registerRpcMethod("mcpAdd", mcpRpc(mcpAdd));
    room.localParticipant.registerRpcMethod("mcpDisable", mcpRpc(mcpDisable));
    // `client_mcp(action, id)`: every action but add, which brings data of its own.
    const mcpActions: Record<string, (a: Record<string, unknown>) => Promise<unknown>> = {
      list: mcpList, test: mcpTest, enable: mcpEnable, disable: mcpDisable, remove: mcpRemove, connect: mcpConnect,
    };
    room.localParticipant.registerRpcMethod("mcpDo", mcpRpc(async ({ action, ...a }) => {
      const run = mcpActions[String(action)];
      return run ? run(a) : { ok: false, code: "invalid_args" };
    }));
    // `client_window(action, windowId)`: show opens an app window by name; the rest are the
    // window actions above (unpin/restore = pin/maximize off). Eurus resolves `windowId`.
    room.localParticipant.registerRpcMethod("windowDo", async (data: RpcInvocationData) => {
      const { action, windowId } = JSON.parse(data.payload || "{}") as { action?: string; windowId?: unknown };
      if (action === "show") {
        const r = await window.eurus?.showAppWindow(String(windowId ?? ""));
        return JSON.stringify(r ?? { ok: false, code: "unavailable" });
      }
      const as: Record<string, [string, Record<string, unknown>]> = {
        close: ["close", {}], focus: ["focus", {}], pin: ["pin", { on: true }], unpin: ["pin", { on: false }],
        maximize: ["maximize", { on: true }], restore: ["maximize", { on: false }],
      };
      const step = as[action ?? ""];
      if (!step || typeof windowId !== "string") return JSON.stringify({ ok: false, code: "invalid_args" });
      const result = await window.eurus?.windowAction(windowId, step[0], step[1]);
      return JSON.stringify(result ?? { ok: false, code: "unavailable" });
    });

    room.localParticipant.registerRpcMethod(
      "closePanel",
      async (data: RpcInvocationData) => {
        const parsed = JSON.parse(data.payload || "{}") as Record<string, unknown>;
        const sessionId = (parsed.sessionId || parsed.session_id || parsed.session || parsed.panelId) as string | undefined;
        if (!sessionId) {
          return acpReply({ success: false, error: "Missing sessionId" });
        }
        const sessions = await window.eurus?.listPanels();
        const exists = (sessions ?? []).some((s) => s.session === sessionId);
        if (!exists) {
          return acpReply({ success: false, error: "session_not_found", session: sessionId });
        }
        window.eurus?.closePanel(sessionId);
        return acpReply({ success: true });
      },
    );

    // Tool `acp.show`: put a code-agent session (owned by the core) on this screen.
    room.localParticipant.registerRpcMethod(
      "showAcp",
      async (data: RpcInvocationData) => {
        const { session } = JSON.parse(data.payload || "{}") as { session?: string };
        if (!session) return acpReply({ success: false, error: "Missing session" });
        const result = await window.eurus?.acpShow(session);
        return result?.ok ? acpReply({ success: true, session }) : acpReply({ success: false, error: "session_not_found", session });
      },
    );

    room.localParticipant.registerRpcMethod(
      "closeContentBySource",
      async (data: RpcInvocationData) => {
        const parsed = JSON.parse(data.payload || "{}") as Record<string, unknown>;
        const sourceId = (parsed.sourceId || parsed.source_id || parsed.sessionId || parsed.session_id) as string | undefined;
        if (!sourceId) {
          return JSON.stringify({ success: false, error: "Missing sourceId" });
        }
        const result = await window.eurus?.closeContentBySource(sourceId);
        return JSON.stringify({ success: true, closedCount: result?.closedCount ?? 0 });
      },
    );

    room.localParticipant.registerRpcMethod(
      "getEditorContext",
      async () => {
        const ctx = await window.eurus?.editorGetActiveContext();
        return JSON.stringify(ctx ?? null);
      },
    );

    // Eurus finished saying a proactive notice: Rust decides (focus) whether to notify.
    room.localParticipant.registerRpcMethod(
      "proactiveNotice",
      async (data: RpcInvocationData) => {
        try {
          window.eurus?.proactiveNotice(JSON.parse(data.payload || "{}"));
        } catch (err) {
          console.warn("[LiveKit] proactiveNotice payload parse failed:", err);
        }
        return JSON.stringify({ ok: true });
      },
    );

    // Eurus's own ACP brain (Python side) requests user approval for a tool
    // action. We surface the request to the UI and block on the user's
    // choice. Renderer is the source of truth — no panel involved.
    room.localParticipant.registerRpcMethod(
      "requestPermissionFromBrain",
      async (data: RpcInvocationData) => {
        try {
          const { requestId, question, options, toolCall, card } = JSON.parse(data.payload);
          if (!requestId) return JSON.stringify({ decision: "cancelled" });
          // Hand off to main's ConfirmationWindow queue. Main resolves once
          // the user picks an option (or cancels).
          const result = await window.eurus?.confirmationRequestFromBrain({
            requestId,
            question,
            toolCall,
            card,
            options: Array.isArray(options) ? options : [],
          });
          return JSON.stringify(result ?? { decision: "cancelled", optionId: null });
        } catch (err) {
          console.warn("[LiveKit] requestPermissionFromBrain failed:", err);
          return JSON.stringify({ decision: "cancelled" });
        }
      },
    );

    room.localParticipant.registerRpcMethod(
      "withdrawPermissionFromBrain",
      async (data: RpcInvocationData) => {
        const { requestId } = JSON.parse(data.payload || "{}");
        window.eurus?.confirmationRespond({ requestId, optionId: null });
        return JSON.stringify({ ok: true });
      },
    );

    // Informational notification about the brain's fs operations. Forwarded
    // to main as a diagnostic event for now; future iterations may surface
    // it in the conversation transcript.
    const onBrainEvent = (raw: string) => {
        try {
          const payload = JSON.parse(raw);
          if (typeof payload?.sentAt === "number") timing.current.push(["event", Date.now() - payload.sentAt]);
          window.eurus?.brainEvent?.(payload);
          const id = ++brainEventCounterRef.current;
          const evt: BrainEvent = {
            id,
            ts: Date.now(),
            kind: String(payload?.kind ?? "unknown"),
            toolCallId: payload?.toolCallId,
            messageId: payload?.messageId,
            title: payload?.title,
            toolKind: payload?.toolKind,
            status: payload?.status,
            path: payload?.path,
            locations: Array.isArray(payload?.locations) ? payload.locations : undefined,
            bytes: payload?.bytes,
            text: payload?.text,
            rawInput: payload?.rawInput,
            content: payload?.content,
          };
          setBrainEvents((prev) => {
            // Merge tool_call updates with same toolCallId so status transitions
            // update in place rather than producing multiple cards.
            if (evt.kind === "tool_call" && evt.toolCallId) {
              const idx = prev.findIndex(
                (e) => e.kind === "tool_call" && e.toolCallId === evt.toolCallId,
              );
              if (idx >= 0) {
                const next = prev.slice();
                const heldAt = prev[idx].heldAt ?? (evt.status === "needs_approval" ? evt.ts : undefined);
                next[idx] = { ...prev[idx], ...evt, id: prev[idx].id, heldAt, ts: heldAt ?? evt.ts };
                return next;
              }
              // Withdrawn by a reset: its card is already gone.
              if (evt.status === "cancelled") return prev;
            }
            // Merge thought chunks: same messageId → append text. If no
            // messageId, fold into the trailing thought (consecutive chunks
            // belong to the same stream).
            if (evt.kind === "thought") {
              let idx = -1;
              if (evt.messageId) {
                idx = prev.findIndex(
                  (e) => e.kind === "thought" && e.messageId === evt.messageId,
                );
              } else if (prev.length > 0 && prev[prev.length - 1].kind === "thought") {
                idx = prev.length - 1;
              }
              if (idx >= 0) {
                const next = prev.slice();
                next[idx] = {
                  ...prev[idx],
                  text: (prev[idx].text || "") + (evt.text || ""),
                  ts: evt.ts,
                };
                return next;
              }
            }
            return [...prev, evt];
          });
        } catch (err) {
          console.warn("[LiveKit] acpBrainEvent payload parse failed:", err);
        }
    };
    room.localParticipant.registerRpcMethod("acpBrainEvent", async (data: RpcInvocationData) => {
      onBrainEvent(data.payload);
      return JSON.stringify({ ok: true });
    });
    // Eurus' own tool calls with their full output (no RPC size limit), so the chat shows
    // the media they return. Contract: eurus-agent/docs/tool-events.md.
    try {
      room.registerTextStreamHandler("eurus/tool", async (reader) => onBrainEvent(await reader.readAll()));
    } catch (err) {
      console.warn("[LiveKit] eurus/tool handler:", err);
    }
  }, [room]);

  useEffect(() => {
    const onDisconnected = () => {
      if (connecting.current) return;
      setStatus(hungUp.current ? "disconnected" : "lost");
      setError(null);
    };
    const onReconnecting = () => setStatus("connecting");
    const onReconnected = () => setStatus("connected");
    const onMicChange = () => {
      if (room.state !== ConnectionState.Disconnected) micOpen.current = room.localParticipant.isMicrophoneEnabled;
    };

    room.on(RoomEvent.Disconnected, onDisconnected);
    room.on(RoomEvent.Reconnecting, onReconnecting);
    room.on(RoomEvent.Reconnected, onReconnected);
    room.on(RoomEvent.LocalTrackPublished, onMicChange);
    room.on(RoomEvent.TrackMuted, onMicChange);
    room.on(RoomEvent.TrackUnmuted, onMicChange);

    return () => {
      room.off(RoomEvent.Disconnected, onDisconnected);
      room.off(RoomEvent.Reconnecting, onReconnecting);
      room.off(RoomEvent.Reconnected, onReconnected);
      room.off(RoomEvent.LocalTrackPublished, onMicChange);
      room.off(RoomEvent.TrackMuted, onMicChange);
      room.off(RoomEvent.TrackUnmuted, onMicChange);
    };
  }, [room]);

  const leaveWithoutAgent = useCallback(() => {
    if (room.state === ConnectionState.Disconnected) return;
    attending.current = null;
    void room.disconnect();
  }, [room]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const watch = () => {
      clearTimeout(timer);
      if (room.state !== ConnectionState.Connected) return;
      const agent = findAttending();
      if (agent) attending.current = agent.identity;
      else timer = setTimeout(leaveWithoutAgent, attending.current ? AGENT_BACK_MS : AGENT_JOIN_MS);
    };
    const events = [RoomEvent.Connected, RoomEvent.Reconnected, RoomEvent.ParticipantConnected, RoomEvent.ParticipantDisconnected, RoomEvent.Disconnected] as const;
    events.forEach((event) => room.on(event, watch));
    return () => {
      clearTimeout(timer);
      events.forEach((event) => room.off(event, watch));
    };
  }, [room, findAttending, leaveWithoutAgent]);

  // Voice mode = LiveKit room is connected. Previously this gated on
  // remote-participant presence, but that meant `voiceAgentActive` flipped
  // false for any window where the agent dispatch hadn't completed yet —
  // so ACP tool permissions arriving mid-session showed buttons instead
  // of the voice loop. Now main learns about voice strictly from the
  // room's connect/disconnect lifecycle.
  useEffect(() => {
    const recompute = () => {
      const next = room.state === "connected";
      setVoiceActive((prev) => (prev === next ? prev : next));
    };
    recompute();
    room.on(RoomEvent.Connected, recompute);
    room.on(RoomEvent.Disconnected, recompute);
    room.on(RoomEvent.Reconnected, recompute);
    return () => {
      room.off(RoomEvent.Connected, recompute);
      room.off(RoomEvent.Disconnected, recompute);
      room.off(RoomEvent.Reconnected, recompute);
    };
  }, [room]);

  // Mirror voiceActive to main so it can broadcast to panel windows.
  useEffect(() => {
    window.eurus?.voiceSetActive(voiceActive);
  }, [voiceActive]);

  // The user clicked a desktop notification: tell Eurus which notice it was, and show the run of a
  // routine it comes from.
  useEffect(() => {
    const off = window.eurus?.onNoticeOpened((payload) => {
      if (payload?.routine) void openRun(payload.routine);
      const agent = getVoiceAgent();
      if (!agent) return;
      room.localParticipant
        .performRpc({
          destinationIdentity: agent.identity,
          method: "noticeOpened",
          payload: JSON.stringify(payload ?? {}),
        })
        .catch((err) => console.warn("[LiveKit] noticeOpened RPC failed:", err));
    });
    return () => { off?.(); };
  }, [room, getVoiceAgent]);

  // Notify voice agent via RPC (front → agent)
  const notifyAgent = useCallback(async (method: string, payload: object) => {
    const remoteParticipants = Array.from(room.remoteParticipants.values());
    const agent = remoteParticipants[0];
    if (!agent) return null;

    const started = performance.now();
    const response = await room.localParticipant.performRpc({
      destinationIdentity: agent.identity,
      method,
      payload: JSON.stringify(payload),
      // Summarising or loading a whole conversation waits on the model (Rust waits 60 s too).
      ...(["conversationCompact", "conversationResume", "routineSession"].includes(method) ? { responseTimeout: 60000 } : {}),
    });
    if (method !== "clientTiming") timing.current.push([`rpc:${method}`, performance.now() - started]);
    const parsed = response ? JSON.parse(response) : null;
    // A reply past LiveKit's 15 KiB cap comes gzipped (eurus-agent flow_rpc `_json_rpc`).
    if (parsed && typeof parsed.gz === "string") {
      const bytes = Uint8Array.from(atob(parsed.gz), (c) => c.charCodeAt(0));
      const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
      return JSON.parse(await new Response(stream).text());
    }
    return parsed;
  }, [room]);

  useEffect(() => {
    const id = setInterval(() => {
      const samples = timing.current.splice(0, 200);
      timing.current.length = 0;
      if (samples.length) notifyAgent("clientTiming", { samples }).catch(() => {});
    }, 30000);
    return () => clearInterval(id);
  }, [notifyAgent]);

  // viewer-focus (add-architecture-canvas D7): what the user points at, selects and changed in the
  // active design window, as `eurus.state.viewer`. Attributes only reach the server while
  // connected, so the last value is kept and published again on every (re)connect.
  const viewerRef = useRef<string>("");
  useEffect(() => {
    const publish = () => {
      if (room.state !== "connected") return;
      room.localParticipant
        .setAttributes({ "eurus.state.viewer": viewerRef.current })
        .catch((err) => console.warn("[LiveKit] viewer attribute failed:", err));
    };
    const off = window.eurus?.onViewerFocus((payload) => {
      viewerRef.current = payload ? JSON.stringify(payload) : "";
      publish();
    });
    room.on(RoomEvent.Connected, publish);
    room.on(RoomEvent.Reconnected, publish);
    return () => {
      off?.();
      room.off(RoomEvent.Connected, publish);
      room.off(RoomEvent.Reconnected, publish);
    };
  }, [room]);

  // The session Eurus is bridged to (`eurus.bridge`, set by Eurus): the multi-agent window shows it
  // first. No Eurus in the room means no bridge.
  useEffect(() => {
    const report = (attrs: Record<string, string>) => {
      if ("eurus.bridge" in attrs) window.eurus?.acpBridge(attrs["eurus.bridge"] || null);
      if ("eurus.flows" in attrs) window.eurus?.flowsState(attrs["eurus.flows"] || null);
      if ("eurus.settings" in attrs) window.eurus?.settingsState(attrs["eurus.settings"] || null);
    };
    const onChanged = (changed: Record<string, string>) => report(changed);
    const onJoined = (p: RemoteParticipant) => report(p.attributes);
    const onLeft = () => {
      window.eurus?.acpBridge(null);
      window.eurus?.flowsState(null);
    };
    room.on(RoomEvent.ParticipantAttributesChanged, onChanged);
    room.on(RoomEvent.ParticipantConnected, onJoined);
    room.on(RoomEvent.Disconnected, onLeft);
    room.remoteParticipants.forEach(onJoined);
    return () => {
      room.off(RoomEvent.ParticipantAttributesChanged, onChanged);
      room.off(RoomEvent.ParticipantConnected, onJoined);
      room.off(RoomEvent.Disconnected, onLeft);
    };
  }, [room]);

  // Open windows as `eurus.state.windows` (eurus-agent/docs/windows.md): published on every
  // snapshot, without batching, and again on (re)connect. Out-of-order writes are fine: Eurus
  // drops a snapshot whose revision is not newer.
  const windowsRef = useRef<string>("");
  useEffect(() => {
    const publish = () => {
      if (room.state !== "connected" || !windowsRef.current) return;
      room.localParticipant
        .setAttributes({ "eurus.state.windows": windowsRef.current })
        .catch((err) => console.warn("[LiveKit] windows attribute failed:", err));
    };
    const set = (snapshot: unknown) => {
      windowsRef.current = JSON.stringify(snapshot);
      publish();
    };
    window.eurus?.windowsGet().then(set).catch(() => {});
    const off = window.eurus?.onWindowsSnapshot(set);
    room.on(RoomEvent.Connected, publish);
    room.on(RoomEvent.Reconnected, publish);
    return () => {
      off?.();
      room.off(RoomEvent.Connected, publish);
      room.off(RoomEvent.Reconnected, publish);
    };
  }, [room]);

  // Where the user is, as `eurus.state.place` (eurus-agent/docs/live-state.md): the app in front and its
  // window title, published when it changes and again on (re)connect.
  const placeRef = useRef<string>("");
  useEffect(() => {
    const publish = () => {
      if (room.state !== "connected" || !placeRef.current) return;
      room.localParticipant
        .setAttributes({ "eurus.state.place": placeRef.current })
        .catch((err) => console.warn("[LiveKit] place attribute failed:", err));
    };
    const set = (place: { app: string; window?: string | null } | null) => {
      if (!place) return;
      placeRef.current = JSON.stringify(place);
      publish();
    };
    window.eurus?.placeGet().then(set).catch(() => {});
    const off = window.eurus?.onPlace(set);
    room.on(RoomEvent.Connected, publish);
    room.on(RoomEvent.Reconnected, publish);
    return () => {
      off?.();
      room.off(RoomEvent.Connected, publish);
      room.off(RoomEvent.Reconnected, publish);
    };
  }, [room]);

  // Shared tools (add-shared-client-tools, eurus-agent/docs/client-contexts.md): Eurus publishes
  // what every client offers as `eurus.shared_tools`; this client publishes what it uses as
  // `eurus.shared_enabled`, kept in localStorage and republished on every (re)connect. Settings
  // shows both through the orb (`shared:state`) and sends a new list back (`shared:set-enabled`).
  useEffect(() => {
    let state: SharedToolsState = { tools: null, enabled: readSharedEnabled() };
    const report = () => window.eurus?.sharedState(state);
    const publish = () => {
      if (room.state !== "connected") return;
      room.localParticipant
        .setAttributes({ "eurus.shared_enabled": JSON.stringify({ tools: state.enabled }) })
        .catch((err) => console.warn("[LiveKit] shared_enabled attribute failed:", err));
    };
    const read = (attrs: Record<string, string>) => {
      if (!("eurus.shared_tools" in attrs)) return;
      decodeAttribute(attrs["eurus.shared_tools"])
        .then((doc) => {
          const all = Array.isArray((doc as { tools?: unknown })?.tools) ? (doc as { tools: SharedTool[] }).tools : [];
          const mine = room.localParticipant.identity;
          state = { ...state, tools: all.filter((t) => t.ownerIdentity !== mine) };
          report();
        })
        .catch((err) => console.warn("[LiveKit] unreadable eurus.shared_tools:", err));
    };
    const onChanged = (changed: Record<string, string>) => read(changed);
    const onJoined = (p: RemoteParticipant) => read(p.attributes);
    const onLeft = () => { state = { ...state, tools: null }; report(); };
    const off = window.eurus?.onSharedSetEnabled((names) => {
      state = { ...state, enabled: names };
      localStorage.setItem(SHARED_ENABLED_KEY, JSON.stringify(names));
      publish();
      report();
    });
    report();
    room.on(RoomEvent.Connected, publish);
    room.on(RoomEvent.Reconnected, publish);
    room.on(RoomEvent.ParticipantAttributesChanged, onChanged);
    room.on(RoomEvent.ParticipantConnected, onJoined);
    room.on(RoomEvent.Disconnected, onLeft);
    room.remoteParticipants.forEach(onJoined);
    return () => {
      off?.();
      room.off(RoomEvent.Connected, publish);
      room.off(RoomEvent.Reconnected, publish);
      room.off(RoomEvent.ParticipantAttributesChanged, onChanged);
      room.off(RoomEvent.ParticipantConnected, onJoined);
      room.off(RoomEvent.Disconnected, onLeft);
    };
  }, [room]);

  // A connection changed (signed in, out or expired): Eurus connects or drops that server's tools.
  useEffect(() => window.eurus?.onOAuthStatus((st) => {
    if (st.status !== "pending") notifyAgent("oauthChanged", { id: st.id, status: st.status }).catch(() => null);
  }), [notifyAgent]);

  // `agent:rpc` from any window: Eurus RPC through this room, the answer goes back to main.
  useEffect(() => {
    const offRpc = window.eurus?.onAgentRpc((id, method, payload) => {
      notifyAgent(method, payload)
        .then((result) => window.eurus?.agentRpcResult(id, result))
        .catch((err) => {
          console.warn(`[LiveKit] ${method} failed:`, err);
          window.eurus?.agentRpcResult(id, { rpcError: String(err?.message ?? err) });
        });
    });
    return () => {
      offRpc?.();
    };
  }, [room, notifyAgent]);

  // Whether the room ended up connected. Two callers at once (StrictMode's double mount, the
  // launcher's `connect` during the startup call) share one attempt: the second used to see
  // "connecting", answer false and drop the call while the first turned the mic on, which left
  // the app dictating.
  const connect = useCallback(({ rejoin = false } = {}) => {
    hungUp.current = false;
    connecting.current ??= connectOnce(rejoin).finally(() => { connecting.current = null; });
    return connecting.current;
  }, [room]); // eslint-disable-line react-hooks/exhaustive-deps
  const enter = async (how?: "rejoin" | "resume") => {
    const details = await window.eurus?.livekitGetConnectionDetails(how);
    if (!details) throw new Error("No se pudo obtener detalles de conexión");
    if (!details.rejoined) attending.current = null;
    await room.connect(details.serverUrl, details.participantToken);
    return details;
  };
  const inRoom = () => room.state === ConnectionState.Connected;
  const connectOnce = async (rejoin: boolean) => {
    // The room, not `status`: a reconnect calls this right after disconnect, before re-render.
    if (room.state !== ConnectionState.Disconnected) {
      if (inRoom()) setStatus("connected");
      return inRoom();
    }
    setError(null);
    setStatus("connecting");
    try {
      // Only with the agent connected to LiveKit: a room created before never gets it.
      if (!(await window.eurus?.launcherEnsure())) throw new Error("El agente de voz no está listo");
      if (hungUp.current) return false;
      const details = await enter(!rejoin ? undefined : attending.current ? "rejoin" : "resume");
      // Back in the call that was open, unless its agent is gone: then a fresh room.
      if (details.rejoined && !findAttending()) {
        await room.disconnect();
        if (hungUp.current) return false;
        await enter("resume");
      }
      // Leaving without clearing it (a relaunch) keeps Eurus's session open for a moment
      // (../agent/docs/conversation-resume.md).
      await room.localParticipant.setAttributes({ [REJOIN]: "1" })
        .catch((err) => console.warn("[LiveKit] rejoin attribute failed:", err));
      // Connection is independent of mic — caller enables mic separately
      // via setMicEnabled(true) when entering hearing mode.
      if (!inRoom()) throw new Error("La sala se cerró al entrar");
      setStatus("connected");
      return true;
    } catch (err) {
      if (hungUp.current) return false;
      const msg = err instanceof Error ? err.message : "Error de conexión";
      console.warn("[LiveKit] connect error:", msg);
      setError(msg);
      setStatus("error");
      return false;
    }
  };

  const disconnect = useCallback(async () => {
    hungUp.current = true;
    // Hanging up is not a relaunch: Eurus ends its session.
    if (room.state === ConnectionState.Connected) {
      await room.localParticipant.setAttributes({ [REJOIN]: "" }).catch(() => {});
    }
    await room.disconnect();
    setStatus("disconnected");
    setError(null);
  }, [room]);

  const setMicEnabled = useCallback(async (enabled: boolean) => {
    // The room, not `status`: callers enable the mic right after connect, before re-render.
    if (room.state !== ConnectionState.Connected) return false;
    try {
      if (enabled) await room.localParticipant.setMicrophoneEnabled(true);
      else await closeMic(room);
      return true;
    } catch (err) {
      console.error("[LiveKit] setMicEnabled error:", err);
      return false;
    }
  }, [room]);

  // Tell the brain whether to synthesize audio output (TTS). When the user
  // is in text-only mode (mic off) we don't want the agent generating
  // speech — saves CPU/bandwidth and respects intent. Best-effort RPC.
  // Tell the voice agent to wipe its chat_ctx (best-effort RPC). The agent
   // process and LiveKit room stay alive — only the conversation history is
   // cleared. The renderer separately drops its local brainEvents/segments.
  const resetVoiceContext = useCallback(async (): Promise<boolean> => {
    if (status !== "connected") return false;
    const agent = getVoiceAgent();
    if (!agent) return false;
    try {
      const raw = await room.localParticipant.performRpc({
        destinationIdentity: agent.identity,
        method: "resetContext",
        payload: JSON.stringify({}),
        responseTimeout: 5000,
      });
      const parsed = raw ? JSON.parse(raw) : null;
      if (parsed?.ok) window.eurus?.transcriptSet([]); // new conversation: nothing to restore (restore-desktop-state)
      return !!parsed?.ok;
    } catch (err) {
      console.warn("[LiveKit] resetContext RPC failed:", err);
      return false;
    }
  }, [room, status, getVoiceAgent]);

  const clearBrainEvents = useCallback(() => {
    setBrainEvents([]);
    brainEventCounterRef.current = 0;
  }, []);

  const setOutputMode = useCallback(async (mode: "voice" | "text") => {
    if (status !== "connected") return;
    // Eurus registers the RPC only after loading its models, so an RPC sent on connect is lost;
    // the attribute stays on this participant and Eurus reads it when its session starts.
    await room.localParticipant
      .setAttributes({ "eurus.output_mode": mode })
      .catch((err) => console.warn("[LiveKit] output_mode attribute failed:", err));
    const agent = getVoiceAgent();
    if (!agent) return;
    try {
      await room.localParticipant.performRpc({
        destinationIdentity: agent.identity,
        method: "setOutputMode",
        payload: JSON.stringify({ mode }),
      });
    } catch (err) {
      console.warn("[LiveKit] setOutputMode RPC failed:", err);
    }
  }, [room, status, getVoiceAgent]);

  // While on, Eurus transcribes the mic but never answers: the input window writes it down.
  // Turning it off answers with the last dictated phrases (none if its STT can't tell them).
  const setDictation = useCallback(async (active: boolean): Promise<string[] | undefined> => {
    const agent = status === "connected" ? getVoiceAgent() : null;
    if (!agent) return;
    try {
      return JSON.parse(await room.localParticipant
        .performRpc({ destinationIdentity: agent.identity, method: "setDictation", payload: JSON.stringify({ active }) })).phrases;
    } catch (err) {
      console.warn("[LiveKit] setDictation RPC failed:", err);
    }
  }, [room, status, getVoiceAgent]);

  // Wake word (eurus-agent docs/wake-word.md): wake or put Eurus to sleep by hand. The state
  // itself arrives as the agent attribute `eurus.listening` (asleep | awake | off).
  const setAwake = useCallback(async (awake: boolean) => {
    const agent = status === "connected" ? getVoiceAgent() : null;
    if (!agent) return;
    await room.localParticipant
      .performRpc({ destinationIdentity: agent.identity, method: "setAwake", payload: JSON.stringify({ awake }) })
      .catch((err) => console.warn("[LiveKit] setAwake RPC failed:", err));
  }, [room, status, getVoiceAgent]);

  return {
    room,
    status,
    error,
    micOpen,
    connect,
    disconnect,
    leaveWithoutAgent,
    setMicEnabled,
    setOutputMode,
    setDictation,
    setAwake,
    voiceActive,
    getVoiceAgent,
    brainEvents,
    resetVoiceContext,
    clearBrainEvents,
  };
}

// WebKit plays Eurus' voice through the same audio unit that records the mic. Closing the mic while
// it plays keeps the unit and marks it muted, and macOS chimes on each of those changes (muting and
// unmuting). With the voice paused for a moment the unit closes whole: nothing changes, no chime.
// That pause would cut a reply being said: then the mic is only silenced (nothing is sent) and it
// closes when the reply ends, if still muted. Unmuting before that needs no new capture either.
const UNIT_CLOSE_MS = 150;
export const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const replying = (room: Room) =>
  Array.from(room.remoteParticipants.values())
    .some((p) => isSpeaking(p.attributes["lk.agent.state"], p.attributes));

async function quietly(room: Room, close: () => unknown) {
  const playing = Array.from(room.remoteParticipants.values())
    .flatMap((p) => Array.from(p.audioTrackPublications.values()))
    .flatMap((pub) => pub.track?.attachedElements ?? [])
    .filter((el) => !el.paused);
  playing.forEach((el) => el.pause());
  try {
    if (playing.length) await wait(UNIT_CLOSE_MS);
    await close();
    if (playing.length) await wait(UNIT_CLOSE_MS);
  } finally {
    playing.forEach((el) => el.play().catch((err) => console.warn("[LiveKit] voice not resumed:", err)));
  }
}

export async function closeMic(room: Room) {
  const mic = room.localParticipant.getTrackPublication(Track.Source.Microphone)?.audioTrack as LocalAudioTrack | undefined;
  const mute = () => room.localParticipant.setMicrophoneEnabled(false);
  if (mic?.isMuted) return; // closed, or closing when the reply ends
  if (!mic || !replying(room)) return quietly(room, mute);
  if (!mic.stopOnMute) return void (await mute()); // silenced again in the same reply: `finish` waits
  mic.stopOnMute = false;
  const finish = () => {
    if (mic.isMuted && replying(room)) return;
    room.off(RoomEvent.ParticipantAttributesChanged, finish);
    room.off(RoomEvent.ParticipantDisconnected, finish);
    room.off(RoomEvent.Disconnected, finish);
    mic.stopOnMute = true;
    if (mic.isMuted) void quietly(room, () => { if (mic.isMuted) mic.mediaStreamTrack.stop(); });
  };
  try {
    await mute();
  } finally {
    room.on(RoomEvent.ParticipantAttributesChanged, finish);
    room.on(RoomEvent.ParticipantDisconnected, finish);
    room.on(RoomEvent.Disconnected, finish);
    finish(); // the reply may have ended meanwhile
  }
}

const SHARED_ENABLED_KEY = "eurus.shared_enabled";

function readSharedEnabled(): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(SHARED_ENABLED_KEY) ?? "[]");
    return Array.isArray(value) ? value.map(String) : [];
  } catch {
    return [];
  }
}

// A JSON attribute, or the same JSON gzipped and base64-encoded when it was too long.
async function decodeAttribute(raw: string): Promise<unknown> {
  if (!raw) return null;
  if (raw.trimStart().startsWith("{")) return JSON.parse(raw);
  const bytes = Uint8Array.from(atob(raw), (c) => c.charCodeAt(0));
  const text = await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
  return JSON.parse(text);
}

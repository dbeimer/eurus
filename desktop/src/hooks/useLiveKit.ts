import { useRef, useState, useCallback, useEffect } from "react";
import { ConnectionState, Room, RoomEvent, RpcInvocationData, RemoteParticipant, Track } from "livekit-client";
import pkg from "../../package.json";
import { mcpAdd, mcpDisable, mcpEnable, mcpList, mcpRemove, mcpTest } from "../lib/mcpManage";
import { CONTENT_TYPES as ADVERTISED_CONTENT_TYPES, desktopClient, desktopContexts, desktopTools, desktopWindowTypes } from "../client-capabilities";
import type { ContentWindowType } from "../types/content";
import type { SharedTool, SharedToolsState } from "../types/capabilities";
import { longResponse, redeemChunk } from "../lib/rpcChunks";
import { registerTerminalClient } from "../lib/terminalClient";

const APP_VERSION: string = (pkg as { version: string }).version;
// Single source of truth: the same list the capabilities manifest advertises.
const CONTENT_TYPES: ReadonlySet<ContentWindowType> = new Set(ADVERTISED_CONTENT_TYPES);

export type LiveKitStatus =
  | "disconnected"
  | "connecting"
  | "connected"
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
      },
    });
  }
  const room = roomRef.current;

  const [status, setStatus] = useState<LiveKitStatus>("disconnected");
  const [error, setError] = useState<string | null>(null);
  const [voiceActive, setVoiceActive] = useState<boolean>(false);
  // Primary screen published as video so the agent can look at its last frame
  // on request (`look_at_screen`). Low fps: the agent never streams it.
  const [screenSharing, setScreenSharing] = useState<boolean>(false);
  // WKWebView has no getDisplayMedia: the backend captures the main display (~1 fps) and a
  // canvas turns the frames into the screen-share track the agent subscribes to.
  const screenRef = useRef<{ track: MediaStreamTrack; timer: number } | null>(null);
  const stopScreen = useCallback(async () => {
    const screen = screenRef.current;
    screenRef.current = null;
    setScreenSharing(false);
    if (!screen) return;
    window.clearInterval(screen.timer);
    screen.track.stop();
    if (room.state === "connected") await room.localParticipant.unpublishTrack(screen.track).catch(() => {});
  }, [room]);
  const setScreenShare = useCallback(async (active: boolean): Promise<{ ok: boolean; code: string }> => {
    if (!active) {
      await stopScreen();
      return { ok: true, code: "stopped" };
    }
    if (room.state !== "connected") return { ok: false, code: "unavailable" };
    if (screenRef.current) return { ok: true, code: "sharing" };
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d")!;
    const draw = async () => {
      const img = new Image();
      img.src = `data:image/jpeg;base64,${await window.eurus!.screenCapture()}`;
      await img.decode();
      canvas.width = img.width;
      canvas.height = img.height;
      ctx.drawImage(img, 0, 0);
    };
    try {
      await draw();
      const track = canvas.captureStream(1).getVideoTracks()[0];
      await room.localParticipant.publishTrack(track, { source: Track.Source.ScreenShare, name: "screen", simulcast: false });
      let busy = false;
      const timer = window.setInterval(async () => {
        if (busy) return;
        busy = true;
        await draw().catch(() => {}).finally(() => { busy = false; });
      }, 1000);
      screenRef.current = { track, timer };
      setScreenSharing(true);
      return { ok: true, code: "sharing" };
    } catch (err) {
      const message = err instanceof Error ? err.message : "";
      console.warn("[LiveKit] setScreenShare failed:", err);
      return { ok: false, code: message === "permission_denied" ? "permission_denied" : "unavailable" };
    }
  }, [room, stopScreen]);
  // Brain permission requests are forwarded directly to main, which enqueues
  // them in the global ConfirmationWindow. The RPC handler awaits main's
  // response and replies to the voice agent.
  const [brainEvents, setBrainEvents] = useState<BrainEvent[]>([]);
  const brainEventCounterRef = useRef(0);

  const getVoiceAgent = useCallback((): RemoteParticipant | null => {
    const remotes = Array.from(room.remoteParticipants.values());
    return remotes[0] ?? null;
  }, [room]);

  const rpcChunks = useRef(new Map<string, string[]>()); // pending long replies to the agent
  // Terminal windows watch Eurus's terminals through the orb (eurus-agent/docs/terminal.md).
  useEffect(() => registerTerminalClient(room), [room]);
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

    // Specs for Eurus: the same listing the Specs window shows, read in main through
    // the openspec CLI. A long artifact goes out as a chunk ticket (src/lib/rpcChunks.ts).
    room.localParticipant.registerRpcMethod(
      "listSpecs",
      async (data: RpcInvocationData) => {
        const { root, include_archived } = JSON.parse(data.payload || "{}");
        const text = await window.eurus?.specsListText({
          root: typeof root === "string" ? root : null,
          archived: !!include_archived,
        });
        return longResponse(text ?? "error unavailable: no desktop main process", rpcChunks.current);
      },
    );
    room.localParticipant.registerRpcMethod(
      "viewSpecs",
      async (data: RpcInvocationData) => {
        const payload = JSON.parse(data.payload || "{}");
        const view = await window.eurus?.specsView(payload);
        return longResponse(JSON.stringify(view ?? { ok: false, code: "unavailable" }), rpcChunks.current);
      },
    );
    room.localParticipant.registerRpcMethod(
      "rpcChunk",
      async (data: RpcInvocationData) => {
        const { id, index } = JSON.parse(data.payload || "{}");
        return redeemChunk(rpcChunks.current, id, index);
      },
    );

    // Show one of Eurus's terminals in a window (the shells live in the agent).
    room.localParticipant.registerRpcMethod("showTerminal", async (data: RpcInvocationData) => {
      const { id } = JSON.parse(data.payload || "{}");
      try {
        return JSON.stringify(await window.eurus!.terminalShow(String(id || "eurus")));
      } catch (e) {
        return JSON.stringify({ error: String((e as Error)?.message ?? e) });
      }
    });

    room.localParticipant.registerRpcMethod(
      "showWindow",
      async (data: RpcInvocationData) => {
        const { windowId } = JSON.parse(data.payload || "{}");
        const r = await window.eurus?.showAppWindow(String(windowId ?? ""));
        return JSON.stringify(r ?? { ok: false, code: "unavailable" });
      },
    );

    room.localParticipant.registerRpcMethod(
      "showSpecs",
      async (data: RpcInvocationData) => {
        const { root } = JSON.parse(data.payload || "{}");
        window.eurus?.openSpecsWindow(typeof root === "string" && root ? root : null);
        return JSON.stringify({ ok: true, code: "opened" });
      },
    );

    room.localParticipant.registerRpcMethod("showContext", async () => {
      window.eurus?.openContextWindow();
      return JSON.stringify({ ok: true, code: "opened" });
    });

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
    room.localParticipant.registerRpcMethod("canvasUndo", canvasOp("undo"));
    room.localParticipant.registerRpcMethod("canvasRedo", canvasOp("redo"));

    room.localParticipant.registerRpcMethod(
      "setPresentation",
      async (data: RpcInvocationData) => {
        const { mode } = JSON.parse(data.payload || "{}");
        const result = await window.eurus?.presentationSet(mode);
        return JSON.stringify(result ?? { ok: false, code: "unavailable" });
      },
    );

    room.localParticipant.registerRpcMethod(
      "setScreenShare",
      async (data: RpcInvocationData) => {
        const { active } = JSON.parse(data.payload || "{}");
        return JSON.stringify(await setScreenShare(active !== false));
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
        const page = Number(parsed.page) || undefined;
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
            page,
            paths,
            source: { sourceType: 'livekit', sourceId: 'voice-agent' },
          });
        } catch (err) {
          // PDF rejections: not_pdf | not_found | too_large (IPC wraps the message).
          const code = String((err as Error)?.message || err).split(': ').pop();
          return JSON.stringify({ success: false, windowId: null, error: code });
        }
        if (!windowId) {
          return JSON.stringify({ success: false, windowId: null, error: path ? `File not found: ${path}` : 'Failed to create content window' });
        }
        const d = await window.eurus?.contentGetData(windowId);
        if (type === 'pdf') {
          return JSON.stringify({ success: true, windowId, page: d?.page, resumed: !!d?.resumed });
        }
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
        // App windows (specs, settings, config-graph) close by their fixed id.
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
        // Title and PDF navigation only: what a window shows changes by editing its file.
        const { windowId, title, page, find, highlight } = JSON.parse(data.payload);
        // A window the user closed: say so, so the caller can open a new one.
        if (windowId && !(await window.eurus?.listContentWindows())?.windows.some((w) => w.id === windowId)) {
          return JSON.stringify({ success: false, error: "not_found" });
        }
        if (title) window.eurus?.contentUpdate(windowId, { title });
        if (page || find || highlight) {
          const r = await window.eurus?.contentPdfCommand(windowId, {
            ...(page ? { page: Number(page) } : {}),
            ...(find ? { find: String(find) } : {}),
            ...(highlight ? { highlight: String(highlight) } : {}),
          });
          return JSON.stringify({ ...r, success: !!r?.ok });
        }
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

    // Internal to the agent's reading tool: page text of an open PDF. Deliberately absent
    // from the capability manifest, so the LLM cannot call it and pull the text into context.
    room.localParticipant.registerRpcMethod(
      "readContentText",
      async (data: RpcInvocationData) => {
        const { path, page } = JSON.parse(data.payload || "{}");
        const list = await window.eurus?.listContentWindows();
        const win = (list?.windows ?? []).find((w) => w.type === "pdf" && w.path === path);
        if (!win) return JSON.stringify({ ok: false, code: "not_open" });
        const r = await window.eurus?.contentPdfCommand(win.id, {
          text: true,
          ...(page ? { page: Number(page) } : {}),
        });
        return JSON.stringify({ ...(r ?? { ok: false, code: "not_ready" }), windowId: win.id });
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
    room.localParticipant.registerRpcMethod("focusWindow", windowAction("focus"));
    room.localParticipant.registerRpcMethod("resizeWindow", windowAction("resize"));
    room.localParticipant.registerRpcMethod("moveWindow", windowAction("move"));
    room.localParticipant.registerRpcMethod("pinWindow", windowAction("pin"));

    // Eurus's MCP servers in the app settings (lib/mcpManage.ts).
    const mcpRpc = (fn: (a: Record<string, unknown>) => Promise<unknown>) => async (data: RpcInvocationData) => {
      try {
        return JSON.stringify(await fn(JSON.parse(data.payload || "{}")));
      } catch (err) {
        return JSON.stringify({ ok: false, code: "error", error: String((err as Error)?.message || err) });
      }
    };
    room.localParticipant.registerRpcMethod("mcpList", mcpRpc(mcpList));
    room.localParticipant.registerRpcMethod("mcpAdd", mcpRpc(mcpAdd));
    room.localParticipant.registerRpcMethod("mcpTest", mcpRpc(mcpTest));
    room.localParticipant.registerRpcMethod("mcpEnable", mcpRpc(mcpEnable));
    room.localParticipant.registerRpcMethod("mcpDisable", mcpRpc(mcpDisable));
    room.localParticipant.registerRpcMethod("mcpRemove", mcpRpc(mcpRemove));
    room.localParticipant.registerRpcMethod("maximizeWindow", windowAction("maximize"));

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
          const { requestId, question, options, toolCall } = JSON.parse(data.payload);
          if (!requestId) return JSON.stringify({ decision: "cancelled" });
          // Hand off to main's ConfirmationWindow queue. Main resolves once
          // the user picks an option (or cancels).
          const result = await window.eurus?.confirmationRequestFromBrain({
            requestId,
            question,
            toolCall,
            options: Array.isArray(options) ? options : [],
          });
          return JSON.stringify(result ?? { decision: "cancelled", optionId: null });
        } catch (err) {
          console.warn("[LiveKit] requestPermissionFromBrain failed:", err);
          return JSON.stringify({ decision: "cancelled" });
        }
      },
    );

    // Informational notification about the brain's fs operations. Forwarded
    // to main as a diagnostic event for now; future iterations may surface
    // it in the conversation transcript.
    const onBrainEvent = (raw: string) => {
        try {
          const payload = JSON.parse(raw);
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
                next[idx] = { ...prev[idx], ...evt, id: prev[idx].id };
                return next;
              }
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
      stopScreen();
      setStatus("disconnected");
      setError(null);
    };
    const onReconnecting = () => setStatus("connecting");
    const onReconnected = () => setStatus("connected");
    const onMediaError = (err: Error) => {
      setError(err.message);
      setStatus("error");
    };

    room.on(RoomEvent.Disconnected, onDisconnected);
    room.on(RoomEvent.Reconnecting, onReconnecting);
    room.on(RoomEvent.Reconnected, onReconnected);
    room.on(RoomEvent.MediaDevicesError, onMediaError);

    return () => {
      room.off(RoomEvent.Disconnected, onDisconnected);
      room.off(RoomEvent.Reconnecting, onReconnecting);
      room.off(RoomEvent.Reconnected, onReconnected);
      room.off(RoomEvent.MediaDevicesError, onMediaError);
    };
  }, [room, stopScreen]);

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

  // The user clicked a desktop notification: tell Eurus which notice it was.
  useEffect(() => {
    const off = window.eurus?.onNoticeOpened((payload) => {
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

    const response = await room.localParticipant.performRpc({
      destinationIdentity: agent.identity,
      method,
      payload: JSON.stringify(payload),
    });
    const parsed = response ? JSON.parse(response) : null;
    // A reply past LiveKit's 15 KiB cap comes gzipped (eurus-agent flow_rpc `_json_rpc`).
    if (parsed && typeof parsed.gz === "string") {
      const bytes = Uint8Array.from(atob(parsed.gz), (c) => c.charCodeAt(0));
      const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
      return JSON.parse(await new Response(stream).text());
    }
    return parsed;
  }, [room]);

  // Shared focus: what the specs window shows, as a participant attribute
  // Eurus reads whenever it needs it. Empty string clears it. Attributes only
  // reach the server while connected, so the last value is kept and published
  // again on every (re)connect.
  const specsFocusRef = useRef<string>("");
  useEffect(() => {
    const publish = () => {
      if (room.state !== "connected") return;
      room.localParticipant
        .setAttributes({ "eurus.state.specs": specsFocusRef.current })
        .catch((err) => console.warn("[LiveKit] specs focus attribute failed:", err));
    };
    const off = window.eurus?.onSpecsFocus((payload) => {
      specsFocusRef.current = payload ? JSON.stringify(payload) : "";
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

  // viewer-focus (add-architecture-canvas D7): what the user points at, selects and changed in the
  // active design window, as `eurus.state.viewer`. Same keep-and-republish as the specs focus.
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

  // Whether the room ended up connected. `quiet` (the startup attempt) leaves a failure as
  // "disconnected" with its reason: the app works without LiveKit, voice just waits.
  const connect = useCallback(async ({ quiet = false } = {}) => {
    // The room, not `status`: a reconnect calls this right after disconnect, before re-render.
    if (room.state !== ConnectionState.Disconnected) return room.state === ConnectionState.Connected;
    setError(null);
    setStatus("connecting");
    try {
      const details = await window.eurus?.livekitGetConnectionDetails();
      if (!details) throw new Error("No se pudo obtener detalles de conexión");
      await room.connect(details.serverUrl, details.participantToken);
      // Connection is independent of mic — caller enables mic separately
      // via setMicEnabled(true) when entering hearing mode.
      setStatus("connected");
      return true;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Error de conexión";
      console.warn("[LiveKit] connect error:", msg);
      setError(msg);
      setStatus(quiet ? "disconnected" : "error");
      return false;
    }
  }, [room]);

  const disconnect = useCallback(async () => {
    await room.disconnect();
    setStatus("disconnected");
    setError(null);
  }, [room]);

  const setMicEnabled = useCallback(async (enabled: boolean) => {
    // The room, not `status`: callers enable the mic right after connect, before re-render.
    if (room.state !== ConnectionState.Connected) return;
    try {
      await room.localParticipant.setMicrophoneEnabled(enabled);
    } catch (err) {
      console.error("[LiveKit] setMicEnabled error:", err);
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
  const setDictation = useCallback(async (active: boolean) => {
    const agent = status === "connected" ? getVoiceAgent() : null;
    if (!agent) return;
    await room.localParticipant
      .performRpc({ destinationIdentity: agent.identity, method: "setDictation", payload: JSON.stringify({ active }) })
      .catch((err) => console.warn("[LiveKit] setDictation RPC failed:", err));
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
    connect,
    disconnect,
    setMicEnabled,
    setOutputMode,
    setDictation,
    setAwake,
    screenSharing,
    setScreenShare,
    voiceActive,
    getVoiceAgent,
    brainEvents,
    resetVoiceContext,
    clearBrainEvents,
  };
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

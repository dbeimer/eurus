"""Eurus's code-agent tools (`acp_*`): sessions live in the core (docs/acp.md), so they work
whichever client the user speaks from, and in the console."""

from __future__ import annotations

import json

from livekit.agents import function_tool

from eurus.code_agents import client, ops
from eurus.tools.recall_tool import offload

RESPONSE_CAP = 1200
RUNNING: dict[object, tuple[str, dict]] = {}
TRACKER = None
_TRACKED = ("acp_send", "acp_create_session")
_TASK = {
    "type": "string",
    "description": "The task this work belongs to (ref, id or words of its title). Required "
    "for anything with some complexity or about a project: reuse an open task, or `task` add "
    "one first. 'none' when it is better as a loose session (trivial, exploratory, or the user "
    "wants it so). Error task_required lists the open tasks.",
}
_SESSION = {
    "type": "string",
    "description": "Session id from acp_session list. Omit to use the active session.",
}

# (name, operation, description, parameters, required)
SPECS: tuple[tuple[str, str, str, dict, list[str]], ...] = (
    (
        "acp_send",
        "sendToAcp",
        "Send an instruction to a code agent (ACP) session. Returns {turnId} at once and the "
        "result arrives later as a spoken notice; waitForResponse blocks up to 15 s, only for a "
        "short question. {queued: true, id}: it waits for the session's turn to end.",
        {
            "message": {"type": "string", "description": "Instruction or question for the agent."},
            "session": _SESSION,
            "task": _TASK,
            "reuse": {
                "type": "boolean",
                "description": "With a task that has no session yet: true only when this "
                "existing one already holds most of the context to solve it faster. A task with "
                "its session refuses any other (use_task_session names it).",
            },
            "purpose": {
                "type": "string",
                "enum": ["answer", "same_work", "code", "other"],
                "description": "answer: replies to what it asked; same_work: goes on with what "
                "it is doing; code: an order to write code; other. A code order to a session "
                "with conversation, unless it already writes the code of its task, returns "
                "needs_new_session: use code_start.",
            },
            "user_named": {
                "type": "boolean",
                "description": "Only when the user named this session in this turn.",
            },
            "waitForResponse": {
                "type": "boolean",
                "description": "Inline mode: block until the agent answers and return the reply. "
                "Only for short questions. Default false (event mode).",
            },
            "attachments": {
                "type": "boolean",
                "description": "Also hand the agent the files the user attached to their last "
                "typed message, as references (their paths, never the content: the agent reads "
                "them if it needs to); forces event mode.",
            },
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Paths of files or folders to reference in the message (absolute "
                "or ~/…), e.g. one the user names or one you found; sent as references, not "
                "content.",
            },
            "replaces": {
                "type": "string",
                "description": "id (q1, q2…) of a message still waiting for this session, from "
                "a previous queued result: the user corrects it. Put the complete text, already "
                "with the correction; nothing else is queued. Error already_sent (with turnId) "
                "if it went out, not_found if no such id.",
            },
            "interrupt": {
                "type": "boolean",
                "description": "true when the user corrects the agent and it must not wait: if "
                "the session is mid-turn, that turn is cancelled and everything queued, this "
                "message included, goes out in order when it ends. Combines with replaces. "
                "Returns interrupting: true (on its way, not sent yet); error cancel_failed: "
                "the message still waits. A free session gets it directly. Not with "
                "waitForResponse nor in replies of your own.",
            },
        },
        ["message"],
    ),
    (
        "acp_restart_host",
        "restartAcpHost",
        "Restart your ACP host, the process that runs the code agents: their agent processes "
        "start again and every open session is loaded back with its history, so they pick up "
        "new code, MCP servers, skills and settings. When the user asks to restart or refresh "
        "the code agents or their host. While a session is mid-turn it fails with busy and "
        "the ids; force stops those turns. Takes a few seconds. Returns {success, sessions}.",
        {
            "force": {
                "type": "boolean",
                "description": "Restart even if a session is mid-turn (its turn is lost).",
            }
        },
        [],
    ),
    (
        "acp_list_history",
        "listAcpHistory",
        "List the SAVED past conversations of the code agent (ACP session/list), not the open "
        "sessions (use acp_session list for those). Each entry has sessionId, cwd, title and "
        "updatedAt. A saved session must be restored with acp_load_session before anything can "
        "be sent to it. Errors: no_agent (no open session to ask), unsupported (agent keeps no "
        "history).",
        {
            "cwd": {
                "type": "string",
                "description": "Only sessions of this project directory. Omit for all.",
            },
            "session": {
                "type": "string",
                "description": "Open session whose agent to ask. Omit for the active one.",
            },
        },
        [],
    ),
    (
        "acp_read_last_turns",
        "readAcpLastTurns",
        "Last replies of a saved session, without opening it. To tell what the agent finished. "
        "To keep working in it, use acp_load_session. Returns {success, sessionId, cwd, title, "
        "updatedAt, turns: [{text, at}]}, newest first (turns[0] is the last reply). With only "
        "cwd it reads the most recent session of that folder, worktrees included. Errors: "
        "unsupported (that agent keeps no readable transcript), not_found, cwd_required, "
        "read_failed (with detail).",
        {
            "sessionId": {
                "type": "string",
                "description": "sessionId as returned by acp_list_history. Omit to read the "
                "most recent session of cwd.",
            },
            "cwd": {
                "type": "string",
                "description": "Project directory. Required when sessionId is omitted.",
            },
            "count": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
                "description": "How many replies, newest first. Default 2.",
            },
            "profile": {
                "type": "string",
                "description": "Agent profile whose transcript to read. Omit for the active "
                "session's or the default.",
            },
        },
        [],
    ),
    (
        "acp_load_session",
        "loadAcpSession",
        "Restore a saved conversation from acp_list_history into a session whose working "
        "directory matches (an existing idle one, or a new one). Returns {success, session, "
        "cwd}; send follow-up instructions to that session with acp_send. Errors: unsupported, "
        "session_not_found, cwd_mismatch, load_failed (with detail), no_agent.",
        {
            "sessionId": {
                "type": "string",
                "description": "sessionId as returned by acp_list_history.",
            },
            "cwd": {
                "type": "string",
                "description": "cwd of that session as returned by acp_list_history. Omit to "
                "look it up.",
            },
        },
        ["sessionId"],
    ),
    (
        "acp_create_session",
        "createAcpSession",
        "Open a new code agent (ACP) session in a directory, optionally with a profile and a "
        "first instruction. In a git repo it works in its own worktree and branch. Returns "
        "session, cwd, isolated and branch. With `task` it opens or returns the only session of "
        "that task, as `task` start does: existed=true (send with acp_send) or needs_model=true "
        "(propose one of `models` with its reason, then `task` start with the chosen `model`). "
        "warning model_unavailable: tell the user which model is in use instead.",
        {
            "task": _TASK,
            "cwd": {
                "type": "string",
                "description": "Absolute working directory for the agent. Omit for the default.",
            },
            "message": {
                "type": "string",
                "description": "First instruction to send once the session is ready.",
            },
            "profile": {
                "type": "string",
                "description": "Agent profile name (acp_session options lists them). Omit for the "
                "default profile.",
            },
            "isolate": {
                "type": "boolean",
                "description": "false to work directly in the original directory instead of a "
                "separate worktree (only when the user asks for it). Default true.",
            },
            "model": {
                "type": "string",
                "description": "Model to start with (e.g. fable[1m], sonnet, opus). Applied "
                "before the first message; use this instead of acp_set_option right after "
                "creating.",
            },
            "mode": {
                "type": "string",
                "description": "Permission mode to start with (default, acceptEdits, plan, "
                "auto). Applied before the first message.",
            },
        },
        [],
    ),
    (
        "acp_set_option",
        "setAcpOption",
        'Change one option of a live code agent session: "model" (e.g. fable[1m], sonnet, '
        'opus), "effort" (low, medium, high, xhigh, max), "agent" (a Claude Code agent such as '
        'senior-architect-orchestrator) or "mode" (default, acceptEdits, plan, auto). Values '
        "must come from acp_session options. Takes effect on the next message.",
        {
            "configId": {
                "type": "string",
                "enum": ["model", "effort", "agent", "mode"],
                "description": "Which option to change.",
            },
            "value": {
                "type": "string",
                "description": "New value, one of the ids listed by acp_session options.",
            },
            "session": {"type": "string", "description": "Session id. Omit for the active one."},
        },
        ["configId", "value"],
    ),
)
# `acp_session(action, session?)`: the actions on a session that need only its id.
SESSION_ACTIONS = {
    "list": "listAcpSessions",
    "cancel": "cancelAcp",
    "end": "endAcp",
    "options": "getAcpOptions",
}
SESSION_TOOL = {
    "name": "acp_session",
    "description": (
        "A code agent (ACP) session. list: the open sessions, each with session, title, cwd, "
        "profileName, connected, isActive, busy, state (needs_permission: waiting for the user "
        "to approve a tool; working: turn in progress; error: last turn or agent process "
        "failed; starting; idle), plan ({done, total} or null), stopReason, repo/branch when it "
        "works in its own worktree, and queued (messages waiting for its turn to end). cancel: "
        'stop the turn in progress; the session stays open with its context (send "continúa" '
        "with acp_send to resume) and any permission confirmation of that turn closes. Messages "
        "waiting for it are kept, not sent: queued in the answer says how many. To stop it and "
        "hand it a correction, use acp_send with interrupt instead. end: "
        "end it for good, its agent stops (also mid-turn); only when the user asks to close or "
        "end that session, closing its panel only hides it. options: its model, reasoning "
        "effort, Claude Code agent and permission mode with the available values, plus the "
        "agent profiles; read them before acp_set_option."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(SESSION_ACTIONS)},
            "session": {
                "type": "string",
                "description": "Session id from list. Omit for the active one (not for end).",
            },
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}
NAMES = (*(spec[0] for spec in SPECS), "acp_session")


def _tool(name: str, method: str, description: str, properties: dict, required: list[str]):
    async def invoke(raw_arguments: dict) -> str:
        tracker = TRACKER if name in _TRACKED else None
        if tracker and (refused := await tracker.gate(name, raw_arguments)):
            return json.dumps(refused, ensure_ascii=False)
        key = object()
        RUNNING[key] = (name, raw_arguments)
        try:
            result = await ops.call_checked(client.get(), method, raw_arguments)
        finally:
            del RUNNING[key]
        if tracker:
            await tracker.track(name, raw_arguments, result)
        if method == "readAcpLastTurns":
            for turn in result.get("turns") or []:  # one preview per reply, the rest in recall
                turn["text"] = offload(str(turn.get("text") or ""), limit=RESPONSE_CAP)
        return json.dumps(result, ensure_ascii=False)

    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return function_tool(
        invoke, raw_schema={"name": name, "description": description, "parameters": schema}
    )


def _session_tool():
    async def invoke(raw_arguments: dict) -> str:
        action = raw_arguments.get("action")
        method = SESSION_ACTIONS.get(action)
        if method is None:
            return json.dumps({"success": False, "error": "invalid_action"})
        session = raw_arguments.get("session")
        if action == "end" and not session:
            return json.dumps({"success": False, "error": "session_required"})
        args = {"session": session} if session and action != "list" else {}
        return json.dumps(await ops.call_checked(client.get(), method, args), ensure_ascii=False)

    return function_tool(invoke, raw_schema=SESSION_TOOL)


def acp_tools() -> list:
    return [_tool(*spec) for spec in SPECS] + [_session_tool()]

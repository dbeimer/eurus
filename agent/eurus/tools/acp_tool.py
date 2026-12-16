"""Eurus's code-agent tools (`acp_*`): sessions live in the core (docs/acp.md), so they work
whichever client the user speaks from, and in the console."""

from __future__ import annotations

import json

from livekit.agents import function_tool

from eurus.code_agents import client, ops
from eurus.tools.recall_tool import offload

RESPONSE_CAP = 1200
_SESSION = {
    "type": "string",
    "description": "Session id from acp_list_sessions. Omit to use the active session.",
}

# (name, operation, description, parameters, required)
SPECS: tuple[tuple[str, str, str, dict, list[str]], ...] = (
    (
        "acp_send",
        "sendToAcp",
        "Send an instruction to a code agent (ACP) session. Two modes. Event mode (default, "
        "waitForResponse false): returns {success, session, turnId} at once; confirm to the user "
        "that the agent is working, and the result reaches you later as a spoken notice "
        "correlated by turnId. Inline mode (waitForResponse true): blocks up to 15 s and returns "
        "the reply; ONLY for short questions the user needs answered now. "
        '{success: false, error: "busy"} means the session is mid-turn: tell the user and retry '
        "later; when it returns {queued: true, id}, the message waits for the turn to end.",
        {
            "message": {"type": "string", "description": "Instruction or question for the agent."},
            "session": _SESSION,
            "waitForResponse": {
                "type": "boolean",
                "description": "Inline mode: block until the agent answers and return the reply. "
                "Only for short questions. Default false (event mode).",
            },
            "attachments": {
                "type": "boolean",
                "description": "Also hand the agent the files the user attached to their last "
                "typed message; forces event mode.",
            },
            "replaces": {
                "type": "string",
                "description": "id (q1, q2…) of a message still waiting for this session, from "
                "a previous queued result: the user corrects it. Put the complete text, already "
                "with the correction; nothing else is queued. Error already_sent (with turnId) "
                "if it went out, not_found if no such id.",
            },
        },
        ["message"],
    ),
    (
        "acp_cancel",
        "cancelAcp",
        "Stop the turn in progress of a code agent (ACP) session. The session stays open with "
        'its context; send "continúa" with acp_send to resume. Closes any permission '
        "confirmation that turn had open. Returns {success}.",
        {"session": _SESSION},
        [],
    ),
    (
        "acp_end_session",
        "endAcp",
        "End a code agent (ACP) session for good: its agent stops (also mid-turn) and it leaves "
        "acp_list_sessions. Only when the user asks to close or end that session; closing its "
        "panel only hides it. Returns {success}.",
        {"session": {"type": "string", "description": "Session id from acp_list_sessions."}},
        ["session"],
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
        "acp_list_sessions",
        "listAcpSessions",
        "List the open code agent (ACP) sessions. Each entry has session, title, cwd, "
        "profileName, connected, isActive, busy, state (needs_permission: waiting for the user "
        "to approve a tool; working: turn in progress; error: last turn or agent process failed; "
        "starting; idle), plan ({done, total} or null), stopReason (how the last turn ended, or "
        "null), repo/branch when it works in its own worktree, and queued (messages waiting for "
        "its turn to end).",
        {},
        [],
    ),
    (
        "acp_list_history",
        "listAcpHistory",
        "List the SAVED past conversations of the code agent (ACP session/list), not the open "
        "sessions (use acp_list_sessions for those). Each entry has sessionId, cwd, title and "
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
        "Open a new code agent (ACP) session in the given working directory, optionally with a "
        'specific agent profile (e.g. "claude", "Hermes", "opencode") and a first instruction. '
        "Inside a git repo the agent works in its own git worktree and branch (returned as "
        "`branch`) so parallel sessions do not collide. Returns the new session id, the "
        "effective `cwd` and `isolated`.",
        {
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
                "description": "Agent profile name (acp_get_options lists them). Omit for the "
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
        "acp_get_options",
        "getAcpOptions",
        "Read the current options of a code agent session: available and selected model, "
        "reasoning effort, Claude Code agent (subagent persona) and permission mode, plus the "
        "configured agent profiles. Call before changing an option so you use valid values.",
        {"session": {"type": "string", "description": "Session id. Omit for the active one."}},
        [],
    ),
    (
        "acp_set_option",
        "setAcpOption",
        'Change one option of a live code agent session: "model" (e.g. fable[1m], sonnet, '
        'opus), "effort" (low, medium, high, xhigh, max), "agent" (a Claude Code agent such as '
        'senior-architect-orchestrator) or "mode" (default, acceptEdits, plan, auto). Values '
        "must come from acp_get_options. Takes effect on the next message.",
        {
            "configId": {
                "type": "string",
                "enum": ["model", "effort", "agent", "mode"],
                "description": "Which option to change.",
            },
            "value": {
                "type": "string",
                "description": "New value, one of the ids listed by acp_get_options.",
            },
            "session": {"type": "string", "description": "Session id. Omit for the active one."},
        },
        ["configId", "value"],
    ),
)
NAMES = tuple(spec[0] for spec in SPECS)


def _tool(name: str, method: str, description: str, properties: dict, required: list[str]):
    async def invoke(raw_arguments: dict) -> str:
        result = await ops.call_checked(client.get(), method, raw_arguments)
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


def acp_tools() -> list:
    return [_tool(*spec) for spec in SPECS]

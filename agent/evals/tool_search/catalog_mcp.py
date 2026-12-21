# ruff: noqa: E501  (data: one entry per line)
"""Synthetic MCP catalog: realistic tools of common public MCP servers, as distractors.

Not Eurus tools: they stand for what a user may connect. Each entry is (server, name,
description, {param: description}). Written in English, as MCP servers usually are."""

M = [
    (
        "github",
        "create_issue",
        "Create a new issue in a GitHub repository.",
        {"repo": "owner/name", "title": "Issue title", "body": "Issue body"},
    ),
    (
        "github",
        "list_pull_requests",
        "List pull requests of a GitHub repository, filtered by state.",
        {"repo": "owner/name", "state": "open, closed or all"},
    ),
    (
        "github",
        "get_pull_request_diff",
        "Get the diff of a pull request.",
        {"repo": "owner/name", "number": "PR number"},
    ),
    ("github", "search_code", "Search code across GitHub repositories.", {"query": "Search query"}),
    (
        "github",
        "create_pull_request",
        "Open a pull request from a branch.",
        {"repo": "owner/name", "head": "branch", "base": "target branch", "title": "title"},
    ),
    (
        "github",
        "list_workflow_runs",
        "List recent GitHub Actions workflow runs (CI) and their status.",
        {"repo": "owner/name"},
    ),
    (
        "gmail",
        "search_emails",
        "Search the user's Gmail messages with Gmail query syntax.",
        {"query": "e.g. from:ana is:unread"},
    ),
    ("gmail", "read_email", "Read the full content of an email by id.", {"id": "message id"}),
    (
        "gmail",
        "send_email",
        "Send an email message.",
        {"to": "recipients", "subject": "subject", "body": "body"},
    ),
    (
        "gmail",
        "create_draft",
        "Create an email draft without sending it.",
        {"to": "recipients", "subject": "subject", "body": "body"},
    ),
    (
        "gcal",
        "list_events",
        "List Google Calendar events in a time range.",
        {"start": "ISO start", "end": "ISO end"},
    ),
    (
        "gcal",
        "create_event",
        "Create a calendar event or meeting with attendees.",
        {"title": "title", "start": "ISO", "end": "ISO", "attendees": "emails"},
    ),
    ("gcal", "delete_event", "Delete a calendar event.", {"event_id": "id"}),
    (
        "gcal",
        "find_free_time",
        "Find free slots in the calendar for a meeting.",
        {"duration": "minutes", "range": "days"},
    ),
    (
        "notion",
        "search_pages",
        "Search pages and databases in the Notion workspace.",
        {"query": "text"},
    ),
    (
        "notion",
        "create_page",
        "Create a Notion page with markdown content.",
        {"parent": "page or database", "title": "title", "content": "markdown"},
    ),
    (
        "notion",
        "append_block",
        "Append content to an existing Notion page.",
        {"page_id": "id", "content": "markdown"},
    ),
    (
        "spotify",
        "play",
        "Start or resume playback on Spotify, optionally a track, album, artist or playlist.",
        {"query": "what to play"},
    ),
    ("spotify", "pause", "Pause Spotify playback.", {}),
    ("spotify", "next_track", "Skip to the next track.", {}),
    ("spotify", "set_volume", "Set the Spotify playback volume (0-100).", {"level": "0-100"}),
    ("spotify", "now_playing", "Get the currently playing track.", {}),
    (
        "homeassistant",
        "turn_on",
        "Turn on a Home Assistant entity: lights, switches, fans.",
        {"entity": "e.g. light.living_room", "brightness": "0-255"},
    ),
    ("homeassistant", "turn_off", "Turn off a Home Assistant entity.", {"entity": "entity id"}),
    (
        "homeassistant",
        "set_temperature",
        "Set the target temperature of a thermostat / climate entity.",
        {"entity": "climate id", "temperature": "degrees"},
    ),
    (
        "homeassistant",
        "get_state",
        "Read the state of a Home Assistant entity or sensor.",
        {"entity": "entity id"},
    ),
    (
        "weather",
        "get_forecast",
        "Weather forecast for a location: temperature, rain, wind for the next days.",
        {"location": "city", "days": "1-7"},
    ),
    (
        "todoist",
        "add_task",
        "Add a task to Todoist with optional due date and project.",
        {"content": "task", "due": "natural date", "project": "project"},
    ),
    (
        "todoist",
        "list_tasks",
        "List pending Todoist tasks, filtered by project or date.",
        {"filter": "e.g. today"},
    ),
    ("todoist", "complete_task", "Mark a Todoist task as done.", {"task_id": "id"}),
    (
        "slack",
        "post_message",
        "Post a message to a Slack channel or user.",
        {"channel": "channel", "text": "text"},
    ),
    (
        "slack",
        "read_channel",
        "Read the latest messages of a Slack channel.",
        {"channel": "channel", "limit": "n"},
    ),
    ("slack", "search_messages", "Search Slack messages.", {"query": "text"}),
    (
        "linear",
        "create_issue",
        "Create a Linear issue in a team.",
        {"team": "team", "title": "title", "description": "text"},
    ),
    ("linear", "list_my_issues", "List the Linear issues assigned to me.", {}),
    ("filesystem", "read_file", "Read a text file from the allowed directories.", {"path": "path"}),
    (
        "filesystem",
        "write_file",
        "Create or overwrite a file in the allowed directories.",
        {"path": "path", "content": "text"},
    ),
    (
        "filesystem",
        "search_files",
        "Find files by name pattern under a directory.",
        {"path": "dir", "pattern": "glob"},
    ),
    (
        "postgres",
        "query",
        "Run a read-only SQL query against the Postgres database.",
        {"sql": "SQL"},
    ),
    ("postgres", "list_tables", "List the tables of the database with their columns.", {}),
    ("browser", "navigate", "Open a URL in the automated browser.", {"url": "url"}),
    (
        "browser",
        "screenshot",
        "Take a screenshot of the current page in the automated browser.",
        {},
    ),
    ("browser", "click", "Click an element in the automated browser page.", {"selector": "css"}),
    ("youtube", "get_transcript", "Get the transcript of a YouTube video.", {"url": "video url"}),
    (
        "maps",
        "directions",
        "Route and travel time between two places (driving, walking, transit).",
        {"origin": "place", "destination": "place", "mode": "mode"},
    ),
    (
        "maps",
        "search_places",
        "Search nearby places: restaurants, pharmacies, shops.",
        {"query": "what", "near": "where"},
    ),
    (
        "translate",
        "translate_text",
        "Translate text between languages.",
        {"text": "text", "target": "language"},
    ),
    ("finance", "stock_quote", "Current price of a stock or crypto ticker.", {"symbol": "ticker"}),
    (
        "finance",
        "convert_currency",
        "Convert an amount between currencies at today's rate.",
        {"amount": "n", "from": "USD", "to": "PEN"},
    ),
    ("drive", "search_files", "Search Google Drive files by name or content.", {"query": "text"}),
    ("drive", "read_document", "Read the text of a Google Doc or Drive file.", {"file_id": "id"}),
    ("sentry", "list_issues", "List recent Sentry errors of a project.", {"project": "slug"}),
    ("docker", "list_containers", "List running Docker containers.", {}),
    ("docker", "container_logs", "Get logs of a Docker container.", {"container": "name"}),
    (
        "reminders",
        "create_reminder",
        "Create a reminder in Apple Reminders at a date and time.",
        {"text": "text", "when": "datetime"},
    ),
    ("notes", "create_note", "Create a note in Apple Notes.", {"title": "title", "body": "text"}),
    ("notes", "search_notes", "Search Apple Notes.", {"query": "text"}),
    ("contacts", "find_contact", "Find a contact's phone and email.", {"name": "name"}),
    (
        "whatsapp",
        "send_message",
        "Send a WhatsApp message to a contact.",
        {"to": "contact", "text": "text"},
    ),
]


def tools() -> list[dict]:
    out = []
    for server, name, desc, params in M:
        out.append(
            {
                "name": f"mcp_{server}_{name}",
                "description": desc,
                "parameters": {
                    "type": "object",
                    "properties": {
                        k: {"type": "string", "description": v} for k, v in params.items()
                    },
                },
                "context": None,
                "origin": "mcp",
            }
        )
    return out

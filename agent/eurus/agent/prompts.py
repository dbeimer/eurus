"""
System prompt builder con el patrón de 3 capas de Eurus:

    stable    → identity + guidance + skills index  (no cambia mid-session)
    volatile  → memory blocks                       (cambia al guardar en memoria)

Lo que no se carga (el archivo y las conversaciones pasadas) se busca: docs/memory.md.
"""

from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from eurus.adapters.observability.logging import logger
from eurus.agent.guidance import (
    CANVAS_GUIDANCE,
    CARDS_GUIDANCE,
    CLIENT_CONTEXTS_GUIDANCE,
    CLIENT_GUIDANCE,
    CODE_AGENTS_GUIDANCE,
    CODE_AGENTS_START_GUIDANCE,
    CONTEXT_VIEW_GUIDANCE,
    EXCLUDED_GUIDANCE,
    FLOWS_GUIDANCE,
    GUESTS_GUIDANCE,
    MAC_USE_GUIDANCE,
    MCP_MANAGE_GUIDANCE,
    MEMORY_GUIDANCE,
    MEMORY_SEARCH_GUIDANCE,
    NATIVE_TOOLS_GUIDANCE,
    NOTICES_GUIDANCE,
    PDF_GUIDANCE,
    PEEKABOO_GUIDANCE,
    PROJECT_RESUME_GUIDANCE,
    PROJECTS_GUIDANCE,
    READING_GUIDANCE,
    RECALL_GUIDANCE,
    RESET_GUIDANCE,
    RESUME_OFFER_GUIDANCE,
    REVIEW_GUIDANCE,
    ROUTINES_GUIDANCE,
    SCREEN_DELEGATE_PDF,
    SCREEN_GUIDANCE,
    SCREEN_SHARE_GUIDANCE,
    SETTINGS_GUIDANCE,
    SKILLS_GUIDANCE,
    SPECS_CODE_AGENTS_GUIDANCE,
    SPECS_GUIDANCE,
    TASKS_GUIDANCE,
    TERMINAL_GUIDANCE,
    TOOL_CONTEXTS_GUIDANCE,
    TOOL_SCRIPTS_GUIDANCE,
    TOOL_SEARCH_GUIDANCE,
    VOICE_GUIDANCE,
    WAKE_GUIDANCE,
    WEB_SEARCH_GUIDANCE,
    WINDOWS_GUIDANCE,
)
from eurus.config import paths
from eurus.config.paths import MEMORY_DIR, TRACES_DIR
from eurus.tools import projects_tool
from eurus.tools.memory_tool import (
    ENTRY_SEPARATOR,
    GLOBAL_MEMORY_CAP,
    USER_MEMORY_CAP,
    parse_entries,
)
from eurus.tools.skills_tool import build_skills_index

GENERAL_CAP = 2200  # general.md, like MEMORY.md
ACTIVE_PROJECT_CAP = 3000  # the active card, `Tareas` first (D6)

# Una línea por contexto del cliente en el prompt (client-context-protocol D5)
CLIENT_DESCRIPTION_CAP = 200
TRACES_KEEP = 20  # system prompt snapshots kept in storage/traces (debugging)

# Identity por defecto si no existe SOUL.md
_DEFAULT_IDENTITY = "# Eurus\n\nYou are Eurus, a voice AI assistant.\nBe warm, direct, and concise."


# The blocks of a local model's training prompt (storage/dataset/synthetic/usted.py): with
# `compact`, the prompt is only these, so a small model sees what it was trained on. No personal
# memory, windows, specs or skills index; the active card stays (the project tool needs it).
TRAINED_BLOCKS = frozenset(
    {
        "SOUL",
        "VOICE_GUIDANCE",
        "RECALL_GUIDANCE",
        "NOTICES_GUIDANCE",
        "RESET_GUIDANCE",
        "TOOL_CONTEXTS_GUIDANCE",
        "MEMORY_GUIDANCE",
        "TERMINAL_GUIDANCE",
        "WEB_SEARCH_GUIDANCE",
        "PROJECTS_GUIDANCE",
        "CODE_AGENTS_START_GUIDANCE",
        "PROJECTS_INDEX",
        "ACTIVE_PROJECT",
    }
)


class Block(NamedTuple):
    """One part of the prompt: `used`/`cap` (chars) only on the memory blocks."""

    name: str
    layer: str  # "stable" | "volatile"
    source: str
    text: str
    used: int | None = None
    cap: int | None = None


# ─── Lectura ──────────────────────────────────────────────────────────────────


def _read(filename: str) -> str:
    path = MEMORY_DIR / filename
    if path.exists():
        text = path.read_text(encoding="utf-8").strip()
        logger.debug("Memory file loaded | file={} chars={}", filename, len(text))
        return text
    logger.warning("Memory file missing | file={}", filename)
    return ""


# ─── Formato de bloque al estilo Eurus ───────────────────────────────────────


def _render_block(title: str, body: str, cap: int) -> str:
    """
    Renderiza un bloque de memoria con barras visuales y stats de uso.

        ═══════════════════════════════════════════════
        USER PROFILE (who the user is) [18% — 247/1375 chars]
        ═══════════════════════════════════════════════
        Name: Ana
        §
        Role: Developer
    """
    if not body.strip():
        return ""

    used = len(body)
    pct = int((used / cap) * 100) if cap else 0
    bar = "═" * 47
    return f"{bar}\n{title} [{pct}% — {used}/{cap} chars]\n{bar}\n{body}"


# ─── Tier ensemblers ──────────────────────────────────────────────────────────


def _build_stable_tier(
    available_tools: set[str],
    *,
    contexts: set[str] = frozenset(),
    excluded: set[str] = frozenset(),
    code_agents: bool = False,
    screen_share: bool = False,
    specs: bool = False,
    windows: bool = False,
    tool_scripts: bool = False,
    tool_search: bool = False,
    native_tools: bool = False,
    client: dict | None = None,
    client_contexts: list[tuple[str, str]] = (),
    projects_dir: Path | None = None,
    active_project: str | None = None,
    guests: dict | None = None,
) -> list["Block"]:
    """
    Stable tier: identity + guidance + skills index.
    Cambia con los contextos activos (`contexts`), las exclusiones vigentes y el cliente.
    """
    pdf, reading = "pdf" in contexts, "reading" in contexts
    parts: list[Block] = []

    def add(name: str, text: str, source: str = "guidance.py") -> None:
        parts.append(Block(name, "stable", source, text))

    # 1. Identity (SOUL.md o default)
    add("SOUL", _read("SOUL.md") or _DEFAULT_IDENTITY, "SOUL.md")

    # 2. Voice guidance (siempre, es lo que define el modo)
    add("VOICE_GUIDANCE", VOICE_GUIDANCE)
    recall, tool_contexts = RECALL_GUIDANCE, TOOL_CONTEXTS_GUIDANCE
    if native_tools:
        recall = recall.replace("(terminal, files, MCP, code agents)", "(code agents, documents)")
        tool_contexts = tool_contexts.replace("editing skills and flows", "editing flows")
        tool_contexts = tool_contexts.replace("(`skill_manage`,\n  `flow_manage`", "(`flow_manage`")
    add("RECALL_GUIDANCE", recall)
    add("NOTICES_GUIDANCE", NOTICES_GUIDANCE)
    add("RESET_GUIDANCE", RESET_GUIDANCE)
    add("TOOL_CONTEXTS_GUIDANCE", tool_contexts)
    if client_contexts:
        add("CARDS_GUIDANCE", CARDS_GUIDANCE)
        lines = []
        for name, description in client_contexts:
            line = f"- `{name}`: {' '.join(description.split())}"
            lines.append(line[:CLIENT_DESCRIPTION_CAP])
        add("CLIENT_CONTEXTS_GUIDANCE", CLIENT_CONTEXTS_GUIDANCE.format(lines="\n".join(lines)))
    if client:
        add("CLIENT", f"Client: {client['id']} ({client['form']}, {client['os']})", "manifest")
        if client["form"] in CLIENT_GUIDANCE:
            add("CLIENT_GUIDANCE", CLIENT_GUIDANCE[client["form"]])
    if guests and "hand_over" in available_tools:
        lines = [f"- `{name}`: {' '.join(g['description'].split())}" for name, g in guests.items()]
        add("GUESTS_GUIDANCE", GUESTS_GUIDANCE.format(lines="\n".join(lines)), "config.yaml")
    if windows:  # the client declared window types: the model lists them on demand
        add("WINDOWS_GUIDANCE", WINDOWS_GUIDANCE)
    if excluded:
        add(
            "EXCLUDED_GUIDANCE",
            EXCLUDED_GUIDANCE.format(names=", ".join(f"`{n}`" for n in sorted(excluded))),
        )

    # 3. Guidance condicional según tools disponibles y contextos activos
    if native_tools:
        add("NATIVE_TOOLS_GUIDANCE", NATIVE_TOOLS_GUIDANCE.format(skills=paths.SKILLS_DIR))
    elif tool_scripts:
        add("TOOL_SCRIPTS_GUIDANCE", TOOL_SCRIPTS_GUIDANCE)
    if tool_search:  # the tools a request needs arrive with it (docs/tool-search.md)
        add("TOOL_SEARCH_GUIDANCE", TOOL_SEARCH_GUIDANCE)
    for key, text in tool_guidance(available_tools, tool_search=tool_search).items():
        add(key, text)
    if "project" in available_tools or tool_search:  # with search, `project` may be found
        saved = _saved_project()
        if saved and not active_project:  # the conversation restarted with a card active (D7)
            add("PROJECT_RESUME_GUIDANCE", PROJECT_RESUME_GUIDANCE.format(name=saved), "storage")
    if "resume_last_conversation" in available_tools:
        add("RESUME_OFFER_GUIDANCE", RESUME_OFFER_GUIDANCE)
    if code_agents or "code" in contexts:
        add("CODE_AGENTS_START_GUIDANCE", CODE_AGENTS_START_GUIDANCE)
    if "code" in contexts:
        add("CODE_AGENTS_GUIDANCE", CODE_AGENTS_GUIDANCE)
    if "look_at_screen" in available_tools:
        screen = SCREEN_GUIDANCE + ("" if pdf else SCREEN_DELEGATE_PDF)
        add("SCREEN_GUIDANCE", screen + (SCREEN_SHARE_GUIDANCE if screen_share else ""))
    if any(t.startswith("mcp_mac_use_") for t in available_tools):  # the user's mac-use-mcp
        add("MAC_USE_GUIDANCE", MAC_USE_GUIDANCE)
    if any(t.startswith("mcp_peekaboo_") for t in available_tools):  # the user's Peekaboo MCP
        add("PEEKABOO_GUIDANCE", PEEKABOO_GUIDANCE)
    if pdf:
        add("PDF_GUIDANCE", PDF_GUIDANCE)
    if reading or pdf:
        add("READING_GUIDANCE", READING_GUIDANCE)
    if specs:  # a client with the Specs window; delegation only with a code-agent client too
        add("SPECS_GUIDANCE", SPECS_GUIDANCE + (SPECS_CODE_AGENTS_GUIDANCE if code_agents else ""))

    skills_index = "" if tool_search or native_tools else build_skills_index()
    if skills_index:
        add(
            "SKILLS_INDEX",
            f"<available_skills>\n{skills_index}\n</available_skills>",
            "skills/*/SKILL.md",
        )

    # 5. Project cards index (just after the skills index); with tool search, `project` `list`
    if "project" in available_tools and not tool_search:
        projects_index = projects_tool.build_projects_index(projects_dir)
        if projects_index:
            add(
                "PROJECTS_INDEX",
                f"<available_projects>\n{projects_index}\n</available_projects>",
                _rel(projects_tool._dir(projects_dir)),
            )

    return parts


# Guidance that follows one tool: in the system prompt while the tool is published; with tool
# search, a found tool brings its own in the per-request block (docs/tool-search.md).
GUIDANCE_BY_TOOL: dict[str, tuple[str, str]] = {
    "sleep": ("WAKE_GUIDANCE", WAKE_GUIDANCE),
    "memory": ("MEMORY_GUIDANCE", MEMORY_GUIDANCE),
    "memory_search": ("MEMORY_SEARCH_GUIDANCE", MEMORY_SEARCH_GUIDANCE),
    "skill_view": ("SKILLS_GUIDANCE", SKILLS_GUIDANCE),
    "settings": ("SETTINGS_GUIDANCE", SETTINGS_GUIDANCE),
    "routines": ("ROUTINES_GUIDANCE", ROUTINES_GUIDANCE),
    "terminal": ("TERMINAL_GUIDANCE", TERMINAL_GUIDANCE),
    "web_search": ("WEB_SEARCH_GUIDANCE", WEB_SEARCH_GUIDANCE),
    "client_mcp_add": ("MCP_MANAGE_GUIDANCE", MCP_MANAGE_GUIDANCE),
    "flow_run": ("FLOWS_GUIDANCE", FLOWS_GUIDANCE),
    "client_canvas_write": ("CANVAS_GUIDANCE", CANVAS_GUIDANCE),  # a design window is open
    "project": ("PROJECTS_GUIDANCE", PROJECTS_GUIDANCE),
    "task": ("TASKS_GUIDANCE", TASKS_GUIDANCE),
    "client_window": ("CONTEXT_VIEW_GUIDANCE", CONTEXT_VIEW_GUIDANCE),
    "goals_review": ("REVIEW_GUIDANCE", REVIEW_GUIDANCE),
}
PROJECTS_LIST_NOTE = (
    "\nThere is no `<available_projects>` index here: call `project` `list` to see the cards "
    "before naming or activating one."
)


def tool_guidance(tools, *, tool_search: bool = False) -> dict[str, str]:
    """The guidance of these tools, by block name, in `GUIDANCE_BY_TOOL` order."""
    out = {key: text for tool, (key, text) in GUIDANCE_BY_TOOL.items() if tool in tools}
    if tool_search and "PROJECTS_GUIDANCE" in out:
        out["PROJECTS_GUIDANCE"] += PROJECTS_LIST_NOTE
    return out


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(paths.PROJECT_DIR))
    except ValueError:
        return str(path)


def _saved_project() -> str:
    try:
        return paths.ACTIVE_PROJECT_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _build_volatile_tier(
    projects_dir: Path | None = None, active_project: str | None = None
) -> list["Block"]:
    """
    Volatile tier: bloques de memoria, enteros. Se leen en cada `rebuild()`, también tras
    guardar en memoria.

    Nota: no inyectamos timestamp: cambiaría el prompt en cada construcción.
    Para la hora actual, el agente usa la tool get_time().
    """
    parts: list[Block] = []

    user_raw = _read("USER.md")
    if user_raw:
        body = ENTRY_SEPARATOR.join(parse_entries(user_raw))
        block = _render_block("USER PROFILE (who the user is)", body, USER_MEMORY_CAP)
        if block:
            parts.append(Block("USER", "volatile", "USER.md", block, len(body), USER_MEMORY_CAP))

    memory_raw = _read("MEMORY.md")
    if memory_raw:
        body = ENTRY_SEPARATOR.join(parse_entries(memory_raw))
        block = _render_block("MEMORY (your personal notes)", body, GLOBAL_MEMORY_CAP)
        if block:
            parts.append(
                Block("MEMORY", "volatile", "MEMORY.md", block, len(body), GLOBAL_MEMORY_CAP)
            )

    folder = projects_tool._dir(projects_dir)
    general = projects_tool.render_sections(projects_tool.load_general(projects_dir))
    if general:
        if len(general) > GENERAL_CAP:  # cut at the end, with a notice
            notice = f"\n[… recortado a {GENERAL_CAP} chars]"
            general = general[: GENERAL_CAP - len(notice)].rstrip() + notice
        block = _render_block(
            "GENERAL (your goals and notes outside any project)", general, GENERAL_CAP
        )
        source = _rel(projects_tool.card_path(folder, projects_tool.GENERAL))
        parts.append(Block("GENERAL", "volatile", source, block, len(general), GENERAL_CAP))

    card = None
    if active_project:
        card = projects_tool.load_card(projects_tool.card_path(folder, active_project))
    if card is not None:
        body = projects_tool.render_active(card, ACTIVE_PROJECT_CAP)
        text = f"<active_project>\n{body}\n</active_project>"
        parts.append(
            Block(
                "ACTIVE_PROJECT", "volatile", _rel(card.path), text, len(body), ACTIVE_PROJECT_CAP
            )
        )

    return parts


# ─── Entry point ──────────────────────────────────────────────────────────────


def build_instructions(**kwargs) -> str:
    """The prompt text alone; `build_prompt` has the same arguments and also the blocks."""
    return build_prompt(**kwargs)[0]


def build_prompt(
    *,
    tts_provider: str | None = None,
    code_agents: bool = False,
    screen_share: bool = False,
    specs: bool = False,
    windows: bool = False,
    tool_scripts: bool = False,
    tool_search: bool = False,
    native_tools: bool = False,
    tool_names: set[str] | None = None,
    contexts: set[str] = frozenset(),
    excluded: set[str] = frozenset(),
    client: dict | None = None,
    client_contexts: list[tuple[str, str]] = (),
    projects_dir: Path | None = None,
    active_project: str | None = None,
    guests: dict | None = None,
    compact: bool = False,
) -> tuple[str, list[Block]]:
    """
    Construye el system prompt completo combinando stable + volatile; devuelve el texto y
    los bloques, cuyo texto unido por una línea en blanco es el prompt.
    `tool_names` son las herramientas publicadas, de las que depende la guía condicional;
    sin ellas se usan las propias de `EurusVoiceAgent`. `contexts` son los contextos activos
    (`code`, `pdf`, `reading`...) y `excluded` las herramientas que esos contextos excluyen.
    `client` es el bloque `client` del manifiesto (línea de identificación y guía por `form`)
    y `client_contexts` los pares (nombre, descripción) de los contextos que declara.
    `projects_dir` es la carpeta de fichas y `active_project` el nombre de la ficha cargada.
    `EurusVoiceAgent.rebuild()` la vuelve a llamar en cada cambio de cliente o contexto.
    """
    if tool_names is None:
        from livekit.agents.llm.tool_context import find_function_tools

        from eurus.agent.agent import EurusVoiceAgent  # lazy: agent imports this module

        tool_names = {t.id for t in find_function_tools(EurusVoiceAgent)}
    blocks = _build_stable_tier(
        tool_names,
        contexts=set(contexts),
        excluded=set(excluded),
        code_agents=code_agents,
        screen_share=screen_share,
        specs=specs,
        windows=windows,
        tool_scripts=tool_scripts,
        tool_search=tool_search,
        native_tools=native_tools,
        client=client,
        client_contexts=list(client_contexts),
        projects_dir=projects_dir,
        active_project=active_project,
        guests=guests,
    )
    stable_chars = sum(len(b.text) for b in blocks)
    blocks += _build_volatile_tier(projects_dir, active_project)
    if tts_provider == "elevenlabs":
        blocks.append(
            Block(
                "ELEVENLABS",
                "volatile",
                "prompts.py",
                """## ElevenLabs audio delivery
Use ElevenLabs v3 audio tags sparingly and only when the emotional intent clearly \
benefits. Put a short English cue in square brackets immediately before the words it \
affects, such as [warmly], [curiously], [softly], or [excited]. Keep the spoken content \
unchanged; tags guide delivery and must never be explained aloud. Prefer natural neutral \
delivery for ordinary answers. Never stack tags or add sound effects, laughter, sighs, or \
dramatic delivery unless the conversation clearly calls for them. Do not put tags in tool \
arguments, citations, or URLs.""",
            )
        )
    if compact:
        blocks = [b for b in blocks if b.name in TRAINED_BLOCKS]
    instructions = "\n\n".join(b.text for b in blocks)

    # Snapshot para debugging — útil para ver qué vio realmente el modelo
    TRACES_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    trace = TRACES_DIR / f"prompt_{ts}.txt"
    trace.write_text(instructions, encoding="utf-8")
    trace.chmod(0o600)
    # Nothing already stored is deleted until the user picks a cleanup period (`dataset.keep_days`
    # in Ajustes); from then on only the latest snapshots stay (the names sort by time).
    from eurus.agent import dataset

    if dataset.OPTIONS.get("keep_days"):
        for old in sorted(TRACES_DIR.glob("prompt_*.txt"))[:-TRACES_KEEP]:
            old.unlink(missing_ok=True)

    logger.debug(
        "Instructions built | stable_chars={} volatile_chars={} total={}",
        stable_chars,
        len(instructions) - stable_chars,
        len(instructions),
    )
    return instructions, blocks

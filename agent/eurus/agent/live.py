"""The live state: the one place Eurus asks how things are right now.

Each kind of thing that changes often (sessions, tasks, flows, windows, place) registers a reader in
`Agent.live`: a callable that returns short lines built from what is already in memory. The
`state` tool reads them all, or one `part`; its answer is a live list (`tool_search.LISTS`),
so an older one stays in the history as one line. Nothing here keeps a copy: a reader always
tells the present.
"""

from collections.abc import Callable, Mapping

from loguru import logger

from eurus.agent.windows import WindowState

Reader = Callable[[], list[str]]


def read(parts: Mapping[str, Reader], part: str = "") -> dict:
    """`{"ok": True, <part>: [lines]}` with only the parts that have something."""
    part = (part or "").strip().lower()
    if part and part not in parts:
        return {"ok": False, "code": "unknown_part", "parts": list(parts)}
    out: dict = {"ok": True}
    for name, reader in parts.items():
        if part in ("", name):
            try:
                lines = reader()
            except Exception as exc:  # one broken reader does not hide the others
                logger.warning("Live state | part={} not read | {!r}", name, exc)
                lines = ["unavailable"]
            if lines:
                out[name] = lines
    if len(out) == 1:
        out["nothing"] = f"nothing in {part}" if part else "nothing open or pending"
    return out


CHANGED = (
    "[Estado] Desde tu última lectura cambió: {}. Si lo que te piden depende de ello, llama "
    "`state`; si no, ignóralo."
)


def changed(parts: Mapping[str, Reader], seen: dict[str, int]) -> list[str]:
    """The parts that are not as `seen` has them; `seen` becomes the present. A part read for
    the first time is not a change, and neither is the focus moving to another window."""
    out = []
    for name, reader in parts.items():
        try:
            now = hash(tuple(line.removesuffix(", active") for line in reader()))
        except Exception:  # told by `read` when it is asked for
            continue
        if seen.get(name, now) != now:
            out.append(name)
        seen[name] = now
    return out


NOTICES = (
    "[Estado] {} aviso(s) esperan para el resumen. Cuando el momento encaje (se cerró un tema, "
    "el usuario pregunta qué hay o se despide), léelos con `state` parte `notices` y cuéntalos "
    "de una vez; en plena tarea, déjalos."
)
PLACE = "[Estado] Ahora: {}."


PLACE_OPTIONS = {"level": "app", "exclude": []}  # the `place` setting's defaults
PLACE_MAX = 120  # the whole place line


def _text(place: dict | None, key: str) -> str:
    return " ".join(str((place or {}).get(key) or "").split())


def private(place: dict | None, options: dict) -> bool:
    """Whether the app in front is one the user excluded (`place.exclude`, any case)."""
    app = _text(place, "app").casefold()
    return bool(app) and app in {str(name).strip().casefold() for name in options["exclude"]}


def place_lines(place: dict | None, options: dict | None = None) -> list[str]:
    """Where the user is, in one line: the app in front and its window title, as the client
    tells them (`eurus.state.place`), and whether looking at the content is allowed. Short
    enough to be told whole instead of asked for. Nothing with level `off`; a private app is
    told without its name or title, so the previous app is never believed to be still there."""
    options = options or PLACE_OPTIONS
    app = _text(place, "app")[:60]
    if not app or options["level"] == "off":
        return []
    if private(place, options):
        return ["the user is in a private app; looking allowed: no"]
    tail = f"; looking allowed: {'yes' if options['level'] == 'content' else 'no'}"
    line = f"the user has {app} in front"
    if title := _text(place, "window"):
        line += f", window «{title}»"
        room = PLACE_MAX - len(tail)
        if len(line) > room:
            line = line[: room - 2] + "…»"
    return [line + tail]


def look_refusal(place: dict | None, options: dict, shared: bool = False) -> str:
    """Why `look_at_screen` may not look now, or "". A screen the user shared themselves is
    allowed at any level, never over a private app."""
    if private(place, options):
        return "private app in front: you may not look at it; tell the user"
    if options["level"] != "content" and not shared:
        return (
            "looking is off (setting `place.level` is not `content`): tell the user, and ask "
            "them to share the screen or change the setting"
        )
    return ""


def window_lines(windows: WindowState) -> list[str]:
    """`«title» (type)`, the active one marked; every client's windows."""
    return [
        f"«{w.title}» ({w.type})" + (", active" if w.id == snapshot.active else "")
        for snapshot in windows.snapshots.values()
        for w in snapshot.windows
    ]

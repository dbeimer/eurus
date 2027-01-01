"""The short phrase that says what Eurus is doing (`eurus.tool`)."""

import re

VERBS = {"read": "Leyendo", "edit": "Editando", "delete": "Borrando", "move": "Moviendo"}
PHRASES = {
    "search": "Buscando",
    "execute": "Ejecutando un comando",
    "fetch": "Consultando la web",
    "think": "Organizando el trabajo",
}
SERVER = re.compile(r"^(mcp__.+?__|[\w-]+: )")  # `mcp__server__tool` or `server: tool`


def doing(kind: str, title: str, path: str) -> str:
    """`kind` is the ACP tool kind, `title` the call's title or the tool's name. Only the file's
    name, never its path or a command: it is a short label."""
    if verb := VERBS.get(kind):
        name = path.rstrip("/").rsplit("/", 1)[-1]
        return f"{verb} {name}" if name else verb
    if phrase := PHRASES.get(kind):
        return phrase
    name = SERVER.sub("", title.strip())
    if name and " " not in name:
        return f"Usando {name.replace('_', ' ')}"
    return "Usando una herramienta"

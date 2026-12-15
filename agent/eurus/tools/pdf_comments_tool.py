"""Comments and corrections on a PDF, kept in `<name>.comments.json` next to it.

Same format as the desktop client (eurus-tauri src-tauri/src/content.rs) and code agents use; see
docs/pdf.md. Pure functions: the caller passes the allowed roots. Errors are `FileError`,
safe to read back.
"""

import json
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from eurus.tools.files_tool import FileError, resolve_allowed, resolve_allowed_new
from eurus.tools.recall_tool import offload

LIST_LIMIT = 1200
ABOUT = (
    "Comentarios del visor de Eurus. Para aplicar una corrección: cambia el PDF "
    "(guarda antes <nombre>.orig.pdf si no existe), añade al hilo {author: 'agent', at, text} "
    "con lo que cambiaste y pon status: 'applied'. Si no pudiste, deja status: 'open' y explica "
    "por qué en el hilo."
)
KINDS = ("comment", "correction")
STATUSES = ("open", "applied", "resolved")
AUTHORS = ("user", "assistant", "agent")


def _pdf(path: str, roots: list[str]) -> Path:
    target = resolve_allowed(path, roots)
    if target.suffix.lower() != ".pdf":
        raise FileError("path is not a PDF")
    return target


def comments_path(pdf: Path) -> Path:
    return pdf.with_suffix(".comments.json")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _read(pdf: Path) -> dict[str, Any]:
    try:
        raw = comments_path(pdf).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"version": 1, "pdf": pdf.name, "about": ABOUT, "lastId": 0, "comments": []}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("comments"), list):
        raise FileError(f"{comments_path(pdf).name} is not valid; fix it by hand before writing")
    return data


def _mutate(pdf: Path, fn: Callable[[dict[str, Any]], str]) -> str:
    """Re-read, apply `fn`, write a temp file and rename it over the original."""
    # ponytail: no lock; two writers in the same instant can lose one change.
    data = _read(pdf)
    result = fn(data)
    data["about"] = ABOUT
    target = comments_path(pdf)
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        raise FileError(f"cannot write the comments file: {exc.strerror}") from exc
    return result


def _next_id(data: dict[str, Any]) -> str:
    """c1, c2… never reused after a delete (`lastId` keeps the count)."""
    numbers = [int(c["id"][1:]) for c in data["comments"] if str(c.get("id", ""))[1:].isdigit()]
    n = max([int(data.get("lastId") or 0), *numbers]) + 1
    data["lastId"] = n
    return f"c{n}"


def parse_anchor(anchor: str | dict[str, Any]) -> dict[str, Any]:
    """Validate an anchor as the editor context gives it (`selection.anchor`) or built by hand."""
    if isinstance(anchor, str):
        try:
            anchor = json.loads(anchor)
        except json.JSONDecodeError as exc:
            raise FileError("anchor must be a JSON object") from exc
    if not isinstance(anchor, dict):
        raise FileError("anchor must be a JSON object")
    kind = anchor.get("type")
    if kind == "text":
        quote = str(anchor.get("quote") or "").strip()
        if not quote:
            raise FileError("a text anchor needs a quote")
        out = {"type": "text", "quote": quote}
        for key in ("prefix", "suffix"):
            if anchor.get(key):
                out[key] = str(anchor[key])
        return out
    if kind == "image":
        index = anchor.get("index")
        if not isinstance(index, int) or index < 1:
            raise FileError("an image anchor needs an index from 1")
        return {"type": "image", "index": index}
    if kind == "region":
        out = {"type": "region"}
        rect = anchor.get("rect")
        if rect is not None:
            if not (isinstance(rect, list) and len(rect) == 4 and all(0 <= v <= 1 for v in rect)):
                raise FileError("rect must be [x0, y0, x1, y1] as page fractions")
            out["rect"] = rect
        if str(anchor.get("text") or "").strip():
            out["text"] = str(anchor["text"]).strip()
        if len(out) == 1:
            raise FileError("a region anchor needs a rect, a text or both")
        return out
    raise FileError("anchor type must be text, image or region")


def _find(data: dict[str, Any], comment_id: str) -> dict[str, Any]:
    for comment in data["comments"]:
        if comment.get("id") == comment_id:
            return comment
    raise FileError(f"no comment {comment_id}")


def _label(anchor: dict[str, Any]) -> str:
    if anchor.get("type") == "text":
        return f"“{anchor.get('quote', '')}”"
    if anchor.get("type") == "image":
        return f"image {anchor.get('index')}"
    return f"region “{anchor['text']}”" if anchor.get("text") else "region"


def add_comment(
    path: str,
    page: int,
    anchor: str | dict[str, Any],
    kind: str,
    text: str,
    proposal: str,
    author: str,
    roots: list[str],
) -> str:
    pdf = _pdf(path, roots)
    parsed = parse_anchor(anchor)
    text, proposal = (text or "").strip(), (proposal or "").strip()
    if kind not in KINDS:
        raise FileError("kind must be comment or correction")
    if page < 1:
        raise FileError("page must be 1 or higher")
    if not text and not (kind == "correction" and proposal):
        raise FileError("give the comment text (or a proposal for a correction)")

    def add(data: dict[str, Any]) -> str:
        comment = {"id": _next_id(data), "kind": kind, "status": "open", "page": page}
        comment["anchor"] = parsed
        if kind == "correction" and proposal:
            comment["proposal"] = proposal
        who = author if author in AUTHORS else "user"
        comment["thread"] = [{"author": who, "at": _now(), "text": text}] if text else []
        data["comments"].append(comment)
        return f"{kind} {comment['id']} saved on page {page} of {pdf.name}"

    return _mutate(pdf, add)


def list_comments(path: str, roots: list[str], status: str | None = None) -> str:
    pdf = _pdf(path, roots)
    comments = [c for c in _read(pdf)["comments"] if not status or c.get("status") == status]
    if not comments:
        return f"no {status + ' ' if status else ''}comments for {pdf.name}"
    lines = []
    for c in sorted(comments, key=lambda c: (c.get("page", 0), c.get("id", ""))):
        head = f"{c['id']} · p. {c.get('page')} · {c.get('kind')} · {c.get('status')}"
        head += f" · {_label(c.get('anchor', {}))}"
        if c.get("proposal"):
            head += f" → {c['proposal']}"
        lines.append(head)
        lines += [f"  {e.get('author')}: {e.get('text')}" for e in c.get("thread", [])]
    return offload("\n".join(lines), limit=LIST_LIMIT)


def reply(path: str, comment_id: str, text: str, author: str, roots: list[str]) -> str:
    pdf = _pdf(path, roots)
    text = (text or "").strip()
    if not text:
        raise FileError("give the reply text")

    def add_reply(data: dict[str, Any]) -> str:
        who = author if author in AUTHORS else "user"
        _find(data, comment_id).setdefault("thread", []).append(
            {"author": who, "at": _now(), "text": text}
        )
        return f"reply added to {comment_id}"

    return _mutate(pdf, add_reply)


def set_status(path: str, comment_id: str, status: str, roots: list[str]) -> str:
    pdf = _pdf(path, roots)
    if status not in STATUSES:
        raise FileError("status must be open, applied or resolved")

    def change(data: dict[str, Any]) -> str:
        _find(data, comment_id)["status"] = status
        return f"{comment_id} is now {status}"

    return _mutate(pdf, change)


def delete_comment(path: str, comment_id: str, roots: list[str]) -> str:
    pdf = _pdf(path, roots)

    def remove(data: dict[str, Any]) -> str:
        _find(data, comment_id)
        data["comments"] = [c for c in data["comments"] if c.get("id") != comment_id]
        return f"{comment_id} deleted"

    return _mutate(pdf, remove)


def export_comments(path: str, to: str, roots: list[str], overwrite: bool = False) -> str:
    """Write a readable Markdown report of the comments to a new file under the allowed roots."""
    pdf = _pdf(path, roots)
    target = resolve_allowed_new(to, roots)
    if target.suffix.lower() != ".md":
        raise FileError("destination must be a .md file")
    if target.exists() and not overwrite:
        raise FileError("destination already exists; ask before overwriting")
    comments = _read(pdf)["comments"]
    if not comments:
        raise FileError(f"no comments to export for {pdf.name}")
    out = [f"# Comentarios de {pdf.name}", "", f"Exportado: {datetime.now():%Y-%m-%d %H:%M}", ""]
    kinds = {"comment": "Comentario", "correction": "Corrección"}
    statuses = {"open": "abierto", "applied": "aplicado", "resolved": "resuelto"}
    authors = {"user": "Usuario", "assistant": "Asistente", "agent": "Agente"}
    for c in sorted(comments, key=lambda c: (c.get("page", 0), c.get("id", ""))):
        kind = kinds.get(c.get("kind"), c.get("kind"))
        out.append(f"## {c['id']} · p. {c.get('page')} · {kind} · {statuses.get(c.get('status'))}")
        out.append(f"> {_label(c.get('anchor', {}))}")
        if c.get("proposal"):
            out.append(f"\nPropuesta: {c['proposal']}")
        for entry in c.get("thread", []):
            who = authors.get(entry.get("author"), entry.get("author"))
            out.append(f"\n**{who}** ({entry.get('at', '')}): {entry.get('text', '')}")
        out.append("")
    try:
        target.write_text("\n".join(out), encoding="utf-8")
    except OSError as exc:
        raise FileError(f"cannot write the destination: {exc.strerror}") from exc
    return f"comments exported to {target}"

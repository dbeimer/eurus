"""Interactive cards: a question of kind `form` with several parts the user fills by voice or by
clicking. The ACP host keeps the only copy; whoever changes it sends operations, never the card.

Stdlib only; no transport. Contract: docs/acp.md, «Tarjetas con campos».
"""

from __future__ import annotations

import copy
import json
import logging
import unicodedata

log = logging.getLogger(__name__)

# Local files the desktop can draw, and play.
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
AUDIOS = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".aif", ".aiff")
CHOICES = ("one", "multi", "compare", "order")  # those with `options`
ROWS = ("list", "table")  # those whose value is rows: `{id, <column>: text}`
# Only shown: nothing to answer. A `checklist` is the one of a task, read from it.
SHOWS = ("note", "image", "audio", "progress", "checklist", "flashcards")
TYPES = (*CHOICES, *ROWS, *SHOWS, "text", "slider", "yesno", "match")
OPS = ("set", "add", "move", "remove", "select", "undo")
# Kept for linked cards: ignoring them could show something that had to stay hidden.
RESERVED = ("show", "options_by", "page", "next", "fill")
MAX_PARTS = MAX_OPTIONS = 12
MAX_ROWS = 50
MAX_COLUMNS = 6
MAX_BYTES = 12 * 1024
TEXT_CAP = 4000
CELL_CAP = 500
HISTORY = 20

# How the parts of a card are written, for Eurus and for the code agents: the only explanation.
PARTS_FORMAT = """\
{"type": "list", "label": "…", "rows": ["Pan", "Leche"]}
{"type": "table", "label": "…", "columns": ["Prueba", "Estado"], "rows": [["Login", "Bien"]]}
{"type": "note", "text": "…"}
{"type": "image", "label": "…", "path": "/full/path/a.png"} (several in a row are a carousel)
{"type": "audio", "label": "…", "path": "/full/path/a.mp3"}
{"type": "progress", "label": "…", "value": 3, "max": 8}
{"type": "checklist", "label": "…", "task": "project/id"}: the live criteria of that task
{"type": "flashcards", "cards": [{"front": "library", "back": "biblioteca"}]}
At most 12 parts, 50 rows and 6 columns."""


class CardError(Exception):
    """An operation that cannot be applied: `{error: code, …}`."""

    def __init__(self, code: str, **detail) -> None:
        super().__init__(code)
        self.answer = {"ok": False, "error": code, **detail}


# ── Reading a card ──────────────────────────────────────────────────────────


def _text(value, cap: int = 300) -> str:
    return value.strip()[:cap] if isinstance(value, str) else ""


def _key(value) -> str:
    """How two names are compared: without case, accents or extra spaces."""
    plain = unicodedata.normalize("NFKD", str(value))
    return " ".join("".join(c for c in plain if not unicodedata.combining(c)).casefold().split())


def _number(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _file(value, kinds: tuple) -> str:
    """The path of a local file of those kinds, or "". Never an address: showing one chosen by an
    agent would already ask for it."""
    path = _text(value, 1000)
    if path and not (path.startswith(("/", "~/")) and path.lower().endswith(kinds)):
        log.warning("Card file left out | path=%s", path)
        return ""
    return path


def _options(raw) -> dict[str, str]:
    """`{text: image}` of the options ("" without one); empty when they cannot be offered as they
    came."""
    found: dict[str, tuple[str, str]] = {}
    for item in raw if isinstance(raw, list) else []:
        label = path = ""
        if isinstance(item, dict):
            label = _text(item.get("label") or item.get("id"))
            path = _file(item.get("image"), IMAGES)
        label = label or _text(str(item) if _number(item) else item)
        if label:
            found.setdefault(_key(label), (label, path))
    return dict(found.values()) if len(found) <= MAX_OPTIONS else {}


def _free(wanted: str, taken: set[str]) -> str:
    """`wanted`, or with a number behind when somebody has it. Without dots: they separate."""
    base = wanted.replace(".", "-")
    name, n = base, 2
    while _key(name) in taken:
        name, n = f"{base}-{n}", n + 1
    taken.add(_key(name))
    return name


def _columns(raw) -> list[dict]:
    """`[{id, label, options?}]`; empty when they cannot be shown."""
    out, taken = [], {"id"}  # `id` is the row's own
    for item in raw if isinstance(raw, list) else []:
        item = item if isinstance(item, dict) else {"label": item}
        label = _text(item.get("label")) or _text(item.get("id"))
        if not label:
            return []
        column = {"id": _free(_text(item.get("id"), 60) or label, taken), "label": label}
        if options := _options(item.get("options")):
            column["options"] = list(options)
        out.append(column)
    return out if len(out) <= MAX_COLUMNS else []


def _facts(raw) -> dict[str, dict[str, str]]:
    """`{option: {fact: text}}` of the options to compare."""
    out = {}
    for item in raw:
        facts = item.get("facts") if isinstance(item, dict) else None
        if isinstance(facts, dict):
            label = _text(item.get("label") or item.get("id"))
            told = {_text(k): _text(str(v) if _number(v) else v) for k, v in facts.items()}
            out[label] = {k: v for k, v in told.items() if k and v}
    return out


def _shown(raw: dict) -> dict:
    """What a part that is only shown shows."""
    kind = raw["type"]
    if kind == "note":
        return {"text": _text(raw.get("text"), TEXT_CAP)}
    if kind == "checklist":
        return {"task": _text(raw.get("task"))}
    if kind == "flashcards":
        listed = raw.get("cards") if isinstance(raw.get("cards"), list) else []
        cards = [
            {"front": _text(c.get("front")), "back": _text(c.get("back"))}
            for c in listed[:50]
            if isinstance(c, dict)
        ]
        return {"cards": [c for c in cards if c["front"] and c["back"]]}
    if kind == "progress":
        done, total = raw.get("value"), raw.get("max")
        total = total if _number(total) and total > 0 else 100
        return {"value": min(max(done, 0), total) if _number(done) else 0, "max": total}
    path = raw.get("path") or raw.get("src")  # `src` is how HTML says it
    return {"path": _file(path, IMAGES if kind == "image" else AUDIOS)}


def _typed(raw: dict) -> dict | None:
    """What is particular to its type; None when the part has to be asked as free text."""
    kind = raw.get("type")
    if kind not in TYPES or any(k in raw for k in RESERVED):
        return None
    if kind in SHOWS:
        return _shown(raw)
    if kind in ROWS:
        columns = [{"id": "text", "label": ""}] if kind == "list" else _columns(raw.get("columns"))
        return {"columns": columns} if columns else None
    if kind in CHOICES:
        options = _options(raw.get("options"))
        if not options:
            return None
        images = {label: path for label, path in options.items() if path}
        out = {"options": list(options), **({"images": images} if images else {})}
        return {**out, "facts": _facts(raw["options"])} if kind == "compare" else out
    if kind == "match":  # each item is joined to one option; the value keeps the items' order
        items, options = list(_options(raw.get("items"))), list(_options(raw.get("options")))
        return {"items": items, "options": options} if items and options else None
    if kind == "slider":
        low, high, step = raw.get("min"), raw.get("max"), raw.get("step")
        if not (_number(low) and _number(high) and low < high):
            return None
        if not (_number(step) and 0 < step <= high - low):
            whole = isinstance(low, int) and isinstance(high, int)
            step = 1 if whole else (high - low) / 100
        return {"min": low, "max": high, "step": step}
    return {}


def written_rows(raw: dict):
    """The rows as written; those of a list may also come as `items`."""
    rows = raw.get("rows")
    return raw.get("items") if rows is None and raw.get("type") == "list" else rows


def _part(raw, taken: set[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    shown = raw.get("type") in SHOWS and not any(k in raw for k in RESERVED)
    label = _text(raw.get("label")) or ("" if shown else _text(raw.get("id")))
    if not label and not shown:
        return None
    pid = _free(_text(raw.get("id"), 60) or label or raw["type"], taken)
    out = {"id": pid, "type": "text", "label": label}
    typed = _typed(raw)
    if typed is None:
        log.warning("Card part asked as text | id=%s type=%s", pid, raw.get("type"))
        if listed := _options(raw.get("options")):  # what could be chosen is not lost with its type
            out["hint"] = ", ".join(listed)
    else:
        out |= {"type": raw["type"], **typed}
    if raw.get("span") in ("half", "third"):  # how much of a row it wants; whole without it
        out["span"] = raw["span"]
    if column := _text(raw.get("column"), 40):  # parts in a row with it stack in one column
        out["column"] = column
    if shown:
        return out
    if raw.get("optional") is True:
        out["optional"] = True
    value = raw.get("value")
    if out["type"] in ROWS:
        value = written_rows(raw) if value is None else value
    elif out["type"] == "order" and value is None:
        value = out["options"]  # what is shown from the start is already an answer
    if typed is not None and value is not None:
        try:
            out["value"] = _rows(out, value, taken) if out["type"] in ROWS else _coerce(out, value)
        except CardError:
            log.warning("Card part with an invalid value | id=%s", pid)
    return out


def _cell(part: dict, column: dict, value) -> str:
    text = str(value) if _number(value) else value
    if not isinstance(text, str) or len(text) > CELL_CAP:
        raise CardError("invalid", at=part["id"], need=f"text up to {CELL_CAP} characters")
    text = text.strip()
    if text and (options := column.get("options")):
        return _find_option({"id": f"{part['id']}.{column['id']}", "options": options}, text)
    return text


def _cells(part: dict, value) -> dict[str, str]:
    """The cells `value` gives, by column id: an object by column, a list in their order, or the
    text of the first one."""
    columns = part["columns"]
    if not isinstance(value, dict | list):
        value = [value]
    if isinstance(value, list):
        if not value or len(value) > len(columns):
            raise CardError("invalid", at=part["id"], need={"columns": [c["id"] for c in columns]})
        value = {c["id"]: v for c, v in zip(columns, value, strict=False)}
    return {
        (column := _find_column(part, name))["id"]: _cell(part, column, v)
        for name, v in value.items() if name != "id"
    }  # fmt: skip


def _new_row(part: dict, value, rid: str) -> dict:
    cells = _cells(part, value)
    if part["type"] == "list" and not cells.get("text"):
        raise CardError("invalid", at=part["id"], need="the text of the row")
    return {"id": rid, **{c["id"]: cells.get(c["id"], "") for c in part["columns"]}}


def _rows(part: dict, value, taken: set[str], keep: set[str] = frozenset()) -> list[dict]:
    """The rows of a list or a table. A row brings its id as `id`, or as one cell more than there
    are columns, in front; without one it gets `r1`, `r2`… `keep`: the ids it may already have."""
    if not isinstance(value, list) or len(value) > MAX_ROWS:
        raise CardError("invalid", at=part["id"], need=f"a list of up to {MAX_ROWS} rows")
    out, unnamed = [], []
    for item in value:
        rid = ""
        if isinstance(item, dict):
            rid = _text(item.get("id"), 60)
        elif isinstance(item, list) and len(item) == len(part["columns"]) + 1:
            rid, item = _text(str(item[0]), 60), item[1:]
        if rid and _key(rid) in keep:
            keep = keep - {_key(rid)}
        elif rid:
            rid = _free(rid, taken)
        row = _new_row(part, item, rid)
        out.append(row)
        if not rid:
            unnamed.append(row)
    n = 0
    for row in unnamed:  # the written ids first: a given one never takes theirs
        n += 1
        while _key(f"r{n}") in taken:
            n += 1
        row["id"] = _free(f"r{n}", taken)
    return out


def form(raw: dict) -> dict | None:
    """`{parts, send}` of a card, repaired where there is no doubt. None when nothing can be
    filled in it, or when it is too big to show whole."""
    listed = raw.get("parts") if isinstance(raw.get("parts"), list) else []
    if not listed or len(listed) > MAX_PARTS or any(k in raw for k in RESERVED):
        return None
    taken: set[str] = set()
    parts = [p for p in (_part(item, taken) for item in listed) if p]
    out = {"parts": parts, "send": _text(raw.get("send"), 60) or "Enviar"}
    if not parts or len(json.dumps(out, ensure_ascii=False).encode()) > MAX_BYTES:
        return None
    return out


def is_form(question: dict | None) -> bool:
    return bool(question) and (question.get("card") or {}).get("kind") == "form"


def start(card: dict) -> dict:
    """What the host adds to the question of a form."""
    values = {p["id"]: copy.deepcopy(p["value"]) for p in card["parts"]
              if "value" in p and p["type"] not in SHOWS}  # fmt: skip
    return {"rev": 0, "values": values, "selected": None, "history": [], "revs": {}}


# ── Pointing at a part ──────────────────────────────────────────────────────


def _only(found: list, wanted: str, name) -> object | None:
    if len(found) > 1:
        raise CardError("ambiguous", at=wanted, candidates=[name(f) for f in found])
    return found[0] if found else None


def _find_part(card: dict, wanted: str) -> dict | None:
    key = _key(wanted)
    exact = [p for p in card["parts"] if _key(p["id"]) == key]
    return _only(exact or [p for p in card["parts"] if key and _key(p["label"]) == key], wanted,
                 lambda p: p["id"])  # fmt: skip


def _find_option(part: dict, wanted) -> str:
    match = [o for o in part["options"] if _key(o) == _key(wanted)]
    if not match:
        raise CardError("invalid", at=part["id"], need={"options": part["options"]})
    return match[0]


def _find_column(part: dict, wanted) -> dict:
    for name in ("id", "label"):
        for column in part["columns"]:
            if _key(column[name]) == _key(wanted):
                return column
    raise CardError("invalid", at=part["id"], need={"columns": [c["id"] for c in part["columns"]]})


def _find_row(q: dict, parts: list[dict], wanted: str) -> tuple[dict, dict] | None:
    """The part and its row, by the row's id or by its first cell."""
    rows = [(p, r) for p in parts for r in q["values"].get(p["id"]) or []]
    exact = [x for x in rows if _key(x[1]["id"]) == _key(wanted)]
    return _only(
        exact or [x for x in rows if _key(x[1][x[0]["columns"][0]["id"]]) == _key(wanted)],
        wanted, lambda x: f"{x[0]['id']}.{x[1]['id']}",
    )  # fmt: skip


def _in_rows(q: dict, parts: list[dict], wanted: str) -> tuple[dict, tuple] | None:
    """`row` or `row.column` within those parts: `(part, (row id, column id or None))`."""
    if found := _find_row(q, parts, wanted):
        return found[0], (found[1]["id"], None)
    name, _, column = wanted.rpartition(".")
    if name and (found := _find_row(q, parts, name)):
        return found[0], (found[1]["id"], _find_column(found[0], column)["id"])
    return None


def _locate(q: dict, at) -> tuple[dict, str | tuple | None]:
    """The part and what is pointed at inside it: an option (`part.option` of a multiple choice or
    an order), a row or a cell (`part.row.column`; the part can be left out), or None."""
    card, wanted = q["card"], str(at or "").strip()
    if not wanted:
        raise CardError("not_found", at=wanted)
    if part := _find_part(card, wanted):
        return part, None
    name, _, rest = wanted.partition(".")  # ids have no dots
    part = _find_part(card, name) if rest else None
    if part and part["type"] in ("multi", "order"):
        return part, _find_option(part, rest)
    if part and part["type"] in ROWS:
        if found := _in_rows(q, [part], rest):
            return found
        rows = [f"{part['id']}.{r['id']}" for r in q["values"].get(part["id"]) or []]
        raise CardError("not_found", at=wanted, candidates=rows)
    if found := _in_rows(q, [p for p in card["parts"] if p["type"] in ROWS], wanted):
        return found
    raise CardError("not_found", at=wanted, candidates=[p["id"] for p in card["parts"]])


def _at(part: dict, key: str | tuple | None) -> str:
    inside = key if isinstance(key, tuple) else (key,)
    return ".".join([part["id"], *(k for k in inside if k is not None)])


def _coerce(part: dict, value):
    """`value` as this part keeps it."""
    kind = part["type"]
    if kind in SHOWS:
        raise CardError("invalid", at=part["id"], need="nothing: it is only shown")
    if kind in ("one", "compare"):
        return _find_option(part, value)
    if kind == "order":
        listed = [_find_option(part, v) for v in value] if isinstance(value, list) else []
        if sorted(listed) != sorted(part["options"]):
            raise CardError("invalid", at=part["id"], need="every option, once")
        return listed
    if kind == "match":
        if not isinstance(value, list) or len(value) != len(part["items"]):
            raise CardError("invalid", at=part["id"], need="one option or '' for each item")
        return [_find_option(part, v) if v else "" for v in value]
    if kind == "multi":
        if not isinstance(value, list):
            raise CardError("invalid", at=part["id"], need="list")
        chosen = {_find_option(part, v) for v in value}
        return [o for o in part["options"] if o in chosen]
    if kind == "yesno":
        if not isinstance(value, bool):
            raise CardError("invalid", at=part["id"], need="true or false")
        return value
    if kind == "slider":
        need = {k: part[k] for k in ("min", "max", "step")}
        if not _number(value) or not part["min"] <= value <= part["max"]:
            raise CardError("invalid", at=part["id"], need=need)
        steps = (value - part["min"]) / part["step"]
        if abs(steps - round(steps)) > 1e-6 and value != part["max"]:
            raise CardError("invalid", at=part["id"], need=need)
        return value
    if not isinstance(value, str) or len(value) > TEXT_CAP:
        raise CardError("invalid", at=part["id"], need=f"text up to {TEXT_CAP} characters")
    return value


# ── Changing it ─────────────────────────────────────────────────────────────


def _overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(f"{b}.") or b.startswith(f"{a}.")


def _row(q: dict, part: dict, rid: str) -> dict | None:
    return next((r for r in q["values"].get(part["id"]) or [] if r["id"] == rid), None)


def _get(q: dict, part: dict, key):
    value = q["values"].get(part["id"])
    if isinstance(key, tuple):
        row = _row(q, part, key[0])
        return row if key[1] is None or row is None else row[key[1]]
    return value if key is None else key in (value or [])


def _put(q: dict, part: dict, key, value) -> None:
    pid = part["id"]
    if isinstance(key, tuple | list):  # a list: it was saved and read again
        _row(q, part, key[0])[key[1]] = value
        return
    if key is not None:
        chosen = {*(q["values"].get(pid) or [])}
        chosen = chosen | {key} if value else chosen - {key}
        value = [o for o in part["options"] if o in chosen]
    if value is None:
        q["values"].pop(pid, None)
    else:
        q["values"][pid] = value


def _fresh(q: dict, at: str, rev: int | None, source: list[str]) -> None:
    """Refuses what was changed there, from elsewhere, after the version the sender saw."""
    for key, (changed, *who) in q["revs"].items():
        if rev is not None and changed > rev and who != source and _overlap(key, at):
            raise CardError("stale", at=at, value=q["values"].get(at.partition(".")[0]))


def _write(q: dict, part: dict, key, value, rev: int | None, source: list[str]) -> list[dict]:
    at = _at(part, key)
    _fresh(q, at, rev, source)
    before = _get(q, part, key)
    if before == value and type(before) is type(value):
        return []
    _put(q, part, key, value)
    return [{"at": at, "part": part["id"], "option": key, "before": before}]


def _taken(q: dict) -> set[str]:
    """The ids nothing new can have: what is in the card, and what came with it or was in it."""
    out = {_key(p["id"]) for p in q["card"]["parts"]} | {_key(x) for x in q.get("gone", [])}
    for part in q["card"]["parts"]:
        if part["type"] in ROWS:
            out |= {_key(r["id"]) for r in q["values"].get(part["id"]) or []}
    return out


def _set(q: dict, op: dict, rev: int | None, source: list[str]) -> list[dict]:
    part, key = _locate(q, op.get("at"))
    value = op.get("value")
    if isinstance(key, tuple):
        cells = _cells(part, value) if key[1] is None else {
            key[1]: _cell(part, _find_column(part, key[1]), "" if value is None else value)
        }  # fmt: skip
        if part["type"] == "list" and not cells.get("text"):
            raise CardError("invalid", at=_at(part, key), need="the text of the row")
        done = [_write(q, part, (key[0], c), text, rev, source) for c, text in cells.items()]
        return [change for changes in done for change in changes]
    if key is not None:
        if part["type"] != "multi" or not isinstance(value, bool):
            need = "true or false" if part["type"] == "multi" else "move"
            raise CardError("invalid", at=_at(part, key), need=need)
    elif part["type"] in ROWS:
        before = q["values"].get(part["id"]) or []
        value = _rows(part, value or [], _taken(q), {_key(r["id"]) for r in before})
        kept = {r["id"] for r in value}
        _forget(q, part, [r["id"] for r in before if r["id"] not in kept])
    elif value is not None or part["type"] in (*SHOWS, "order"):
        value = _coerce(part, value)  # null leaves the others unanswered
    return _write(q, part, key, value, rev, source)


def _forget(q: dict, part: dict, rows: list[str]) -> None:
    """Rows taken out: their ids are not given again, and nothing points at them."""
    q["gone"] = [*q.get("gone", []), *rows]
    if any(_overlap(q["selected"] or "", f"{part['id']}.{rid}") for rid in rows):
        q["selected"] = part["id"]


def _place(items: list, item, op: dict, find) -> None:
    """Puts `item` before or after another one, at the end without either. Never by position:
    the list may have changed since it was read."""
    where = next((k for k in ("before", "after") if op.get(k) not in (None, "")), None)
    if where is None:
        items.append(item)
        return
    items.insert(items.index(find(op[where])) + (where == "after"), item)


def _beside(q: dict, part: dict):
    """How `before` and `after` of an operation on `part` name another row."""

    def find(wanted) -> dict:
        if found := _find_row(q, [part], _inside(part, wanted)):
            return found[1]
        rows = [r["id"] for r in q["values"].get(part["id"]) or []]
        raise CardError("not_found", at=str(wanted), candidates=rows)

    return find


def _previous(rows: list[dict], row: dict) -> dict:
    """Where a row is: behind which one, and its place in case that one goes."""
    n = rows.index(row)
    return {"after": rows[n - 1]["id"] if n else None, "index": n}


def _add(q: dict, op: dict) -> list[dict]:
    part, key = _locate(q, op.get("at"))
    if part["type"] not in ROWS or key is not None:
        raise CardError("unsupported", at=str(op.get("at")), need="a list or a table")
    rows = q["values"].setdefault(part["id"], [])
    if len(rows) >= MAX_ROWS:
        raise CardError("invalid", at=part["id"], need=f"up to {MAX_ROWS} rows")
    value = op.get("value")
    row = _rows(part, [{} if value is None else value], _taken(q))[0]
    _place(rows, row, op, _beside(q, part))
    return [{"at": _at(part, (row["id"], None)), "part": part["id"], "did": "add"}]


def _move(q: dict, op: dict, rev: int | None, source: list[str]) -> list[dict]:
    part, key = _locate(q, op.get("at"))
    if part["type"] == "order" and key is not None:
        rest = [o for o in q["values"][part["id"]] if o != key]
        names = {**part, "options": rest}
        _place(rest, key, op, lambda x: _find_option(names, _inside(part, x)))
        return _write(q, part, None, rest, rev, source)
    if not isinstance(key, tuple) or key[1] is not None:
        raise CardError("unsupported", at=str(op.get("at")), need="a row or an ordered option")
    at = _at(part, key)
    _fresh(q, at, rev, source)
    rows, row = q["values"][part["id"]], _row(q, part, key[0])
    was = _previous(rows, row)
    rows.remove(row)
    _place(rows, row, op, _beside(q, part))
    if _previous(rows, row) == was:
        return []
    return [{"at": at, "part": part["id"], "did": "move", **was}]


def _remove(q: dict, op: dict, rev: int | None, source: list[str]) -> list[dict]:
    part, key = _locate(q, op.get("at"))
    if not isinstance(key, tuple) or key[1] is not None:
        raise CardError("unsupported", at=str(op.get("at")), need="a row")
    at = _at(part, key)
    _fresh(q, at, rev, source)
    rows, row = q["values"][part["id"]], _row(q, part, key[0])
    was = _previous(rows, row)
    rows.remove(row)
    _forget(q, part, [row["id"]])
    return [{"at": at, "part": part["id"], "did": "remove", "before": row, **was}]


def _inside(part: dict, wanted) -> str:
    name, _, rest = str(wanted).partition(".")
    return rest if rest and _key(name) == _key(part["id"]) else str(wanted)


def _back(q: dict, change: dict) -> bool:
    """Leaves one change as it was before; False when there is nothing left to put back."""
    part, did = _find_part(q["card"], change["part"]), change.get("did")
    if did is None:
        key = change["option"]
        if isinstance(key, tuple | list) and _row(q, part, key[0]) is None:
            return False
        _put(q, part, key, change["before"])
        return True
    rows = q["values"].setdefault(part["id"], [])
    row = _row(q, part, change["at"].rpartition(".")[2])
    if did == "remove":
        if row is not None or len(rows) >= MAX_ROWS:
            return False
        row = change["before"]
    elif row is None:
        return False
    else:
        rows.remove(row)
        if did == "add":
            _forget(q, part, [row["id"]])
            return True
    previous = next((i for i, r in enumerate(rows) if r["id"] == change["after"]), None)
    at = 0 if change["after"] is None else change["index"] if previous is None else previous + 1
    rows.insert(at, row)
    return True


def _undo(q: dict, by: str) -> list[dict]:
    """The last group of `by`, except what somebody else changed there afterwards."""
    history = q["history"]
    last = next((i for i in range(len(history) - 1, -1, -1) if history[i]["by"] == by), None)
    if last is None:
        raise CardError("nothing_to_undo")
    later = [c["at"] for g in history[last + 1 :] for c in g["changes"]]
    group = history.pop(last)
    done = []
    for change in reversed(group["changes"]):
        if not any(_overlap(change["at"], at) for at in later) and _back(q, change):
            done.append(change)
    if not done:
        raise CardError("nothing_to_undo")
    return done


def _since(q: dict, rev: int) -> list[dict]:
    out = []
    for at, (changed, by, _via) in q["revs"].items():
        if changed > rev:
            try:
                value = _get(q, *_locate(q, at))
            except CardError:  # a row that is no longer there
                value = None
            out.append({"at": at, "value": value, "by": by})
    return out


def apply(question: dict, ops, rev: int | None, by: str, via: str = "") -> tuple[dict, dict]:
    """`(question, answer)`: the question with every operation done, or as it was and the error.
    `rev` is the version the sender saw: only a later change of that same part, made from
    elsewhere (`by` and `via`), refuses it."""
    if not is_form(question):
        return question, {"ok": False, "error": "unsupported"}
    if not isinstance(ops, list) or not ops or len(ops) > MAX_ROWS:
        return question, {"ok": False, "error": "unsupported"}
    q = copy.deepcopy(question)
    source, new = [by, via], question["rev"] + 1
    group, touched = [], []
    try:
        for op in ops:
            name = op.get("op") if isinstance(op, dict) else None
            if name in ("set", "add", "move", "remove"):
                if name == "add":
                    changes = _add(q, op)
                else:
                    do = {"set": _set, "move": _move, "remove": _remove}[name]
                    changes = do(q, op, rev, source)
                group += changes
                touched += [c["at"] for c in changes]
            elif name == "select":
                part, key = _locate(q, op.get("at"))
                q["selected"] = _at(part, (key[0],) if isinstance(key, tuple) else None)
            elif name == "undo":
                touched += [c["at"] for c in _undo(q, by)]
            else:
                raise CardError("unsupported", op=str(name))
    except CardError as exc:
        return question, exc.answer
    seen = question["rev"] if rev is None else rev
    if not touched and q["selected"] == question["selected"]:
        return question, {"ok": True, "rev": question["rev"], "changed": _since(question, seen)}
    q["rev"] = new
    for at in touched:
        q["revs"].pop(at, None)
        q["revs"][at] = [new, *source]
    if group:
        q["history"] = [*q["history"], {"rev": new, "by": by, "changes": group}][-HISTORY:]
    return q, {"ok": True, "rev": new, "changed": _since(q, seen)}


# ── Sending it ──────────────────────────────────────────────────────────────


def of_task(card: dict, ref: str) -> dict:
    """The card with each `checklist` that names no task pointing at `ref`."""
    parts = [
        {**p, "task": ref} if p["type"] == "checklist" and not p["task"] else p
        for p in card["parts"]
    ]
    return {**card, "parts": parts}


def ticks(question: dict, ops: list) -> list[tuple[dict, int, bool]] | None:
    """`(part, number of the point, ticked)` of operations on the checklist of a task, which is
    not in the card: whoever keeps the tasks does them. Empty when none is; None when they come
    with others or ask for something else."""
    lists = {_key(p["id"]): p for p in question["card"]["parts"] if p["type"] == "checklist"}
    found, others = [], 0
    for op in ops if isinstance(ops, list) else []:
        name, _, number = str(op.get("at") or "").partition(".") if isinstance(op, dict) else ""
        part = lists.get(_key(name)) if number else None
        if part is None:
            others += 1
        elif op.get("op") != "set" or not number.isdigit() or type(op.get("value")) is not bool:
            return None
        else:
            found.append((part, int(number), op["value"]))
    return None if found and others else found


def missing(question: dict) -> list[str]:
    """The parts that have to be answered and are not."""
    values = question["values"]
    asked = [p for p in question["card"]["parts"] if p["type"] not in SHOWS]
    return [
        p["id"]
        for p in asked
        if not p.get("optional")
        and (
            values.get(p["id"]) in (None, "", [])
            or (p["type"] == "match" and "" in values[p["id"]])
        )
    ]


def answers(question: dict) -> list[dict]:
    """Every part with what was answered (null: nothing), as the agent gets it."""
    values = question["values"]
    return [
        {"id": p["id"], "label": p["label"], "value": values.get(p["id"])}
        for p in question["card"]["parts"]
        if p["type"] not in SHOWS
    ]


def _numbered(items) -> dict[str, object]:
    return {str(n): item for n, item in enumerate(items, 1)}


def described(question: dict, points: dict[str, list[dict]] | None = None) -> dict:
    """The card as a model needs it to change it: numbered as the user sees it, without the
    files. `points`: the ones of each `checklist` part, which live in its task."""
    parts, n = [], 0
    for part in question["card"]["parts"]:
        kind, value = part["type"], question["values"].get(part["id"])
        hidden = ("options", "images", "path", "columns" if kind == "list" else "")
        shown = {k: v for k, v in part.items() if k not in hidden}
        if kind in SHOWS:  # without a number on screen
            if kind == "checklist":
                shown["points"] = _numbered((points or {}).get(part["id"], []))
            parts.append(shown)
            continue
        n += 1
        if kind in ROWS or kind == "order":
            value = _numbered(value or [])
        elif options := part.get("options"):
            shown["options"] = _numbered(options)
        parts.append({"n": n, **shown, "value": value})
    return {"title": question["card"]["title"], "selected": question["selected"], "parts": parts}


def recent(question: dict, count: int = 3) -> list[dict]:
    """The last changes, oldest first, with what each part had before."""

    def told(change: dict) -> dict:
        did = {"did": change["did"]} if change.get("did") else {}
        return {"at": change["at"], **did, "before": change.get("before")}

    return [
        {"by": g["by"], "changes": [told(c) for c in g["changes"]]}
        for g in question["history"][-count:]
    ]

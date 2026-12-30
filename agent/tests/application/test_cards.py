"""Cards with fields: what is read, what each operation changes and who may undo it."""

import json

import pytest

from eurus.agent.guidance import CARDS_GUIDANCE
from eurus.application import cards
from eurus.application import questions as Q
from eurus.code_agents.host.acp import EURUS_INSTRUCTIONS

PARTS = [
    {"id": "que", "type": "multi", "label": "¿Qué incluimos?", "options": ["Escritorio", "iPhone"]},
    {"id": "canal", "type": "one", "label": "Canal", "options": ["Estable", "Beta"]},
    {"id": "usuarios", "type": "slider", "label": "Usuarios", "min": 0, "max": 100, "step": 10},
    {"id": "correo", "type": "yesno", "label": "¿Correo?"},
    {"id": "nota", "type": "text", "label": "Nota", "optional": True},
]


def question(parts=PARTS, **card):
    made = Q.card({"kind": "form", "title": "Publicar", "parts": parts, **card})
    return {"id": "q-1", "card": made, **(cards.start(made) if made["kind"] == "form" else {})}


def put(q, at, value, rev=None, by="user", via=""):
    return cards.apply(q, [{"op": "set", "at": at, "value": value}], rev, by, via)


@pytest.mark.parametrize(
    ("at", "value", "part", "kept"),
    [
        ("que", ["iphone", "Escritorio"], "que", ["Escritorio", "iPhone"]),
        ("que.iPhone", True, "que", ["iPhone"]),
        ("CANAL", "beta", "canal", "Beta"),
        ("usuarios", 30, "usuarios", 30),
        ("¿correo?", False, "correo", False),
        ("nota", "Va", "nota", "Va"),
    ],
)
def test_each_type_takes_its_value(at, value, part, kept):
    q, out = put(question(), at, value)
    assert out["ok"] and out["rev"] == q["rev"] == 1 and q["values"] == {part: kept}
    assert len(out["changed"]) == 1


@pytest.mark.parametrize(
    ("at", "value", "code"),
    [
        ("otro", 1, "not_found"),
        ("canal", "Alfa", "invalid"),
        ("que.Web", True, "invalid"),
        ("que.iPhone", "sí", "invalid"),
        ("que", "iPhone", "invalid"),
        ("usuarios", 35, "invalid"),
        ("usuarios", 200, "invalid"),
        ("usuarios", True, "invalid"),
        ("correo", "sí", "invalid"),
        ("nota", "x" * 4001, "invalid"),
    ],
)
def test_what_does_not_fit_changes_nothing(at, value, code):
    before = question()
    q, out = put(before, at, value)
    assert q is before and out["error"] == code


def test_all_or_nothing():
    ops = [{"op": "set", "at": "canal", "value": "Beta"}, {"op": "set", "at": "nada", "value": 1}]
    q, out = cards.apply(question(), ops, 0, "user")
    assert not out["ok"] and q["values"] == {} and q["rev"] == 0
    for ops in ([], None, [{"op": "remove", "at": "canal"}], ["set"]):
        assert cards.apply(question(), ops, 0, "user")[1]["error"] == "unsupported"


def test_an_old_version_only_fails_on_the_part_that_changed():
    q, _ = put(question(), "canal", "Beta", 0, "user", "screen")
    q, _ = put(q, "que.iPhone", True, 1, "user", "screen")
    assert put(q, "canal", "Estable", 0, "eurus")[1] == {
        "ok": False, "error": "stale", "at": "canal", "value": "Beta"}  # fmt: skip
    assert put(q, "que", [], 0, "eurus")[1]["error"] == "stale"  # its option changed
    assert put(q, "que.Escritorio", True, 0, "eurus")[1]["ok"]  # another option did not
    _, out = put(q, "usuarios", 10, 0, "eurus")
    assert [c["at"] for c in out["changed"]] == ["canal", "que.iPhone", "usuarios"]
    assert put(q, "canal", "Estable", 0, "user", "screen")[1]["ok"]  # quick clicks of one screen
    assert put(q, "canal", "Estable", 0, "user", "voice")[1]["error"] == "stale"


def test_undo_is_of_who_asks_and_spares_later_changes():
    undo = [{"op": "undo"}]
    q, _ = put(question(), "canal", "Beta")
    q, _ = put(q, "canal", "Estable")
    q, _ = put(q, "usuarios", 50, by="eurus")
    q, _ = cards.apply(q, undo, None, "user")
    assert q["values"] == {"canal": "Beta", "usuarios": 50}
    q, _ = cards.apply(q, undo, None, "user")
    assert q["values"] == {"usuarios": 50}
    assert cards.apply(q, undo, None, "user")[1]["error"] == "nothing_to_undo"
    q, _ = put(q, "usuarios", 60)
    assert cards.apply(q, undo, None, "eurus")[1]["error"] == "nothing_to_undo"  # the user's now


def test_a_group_is_undone_whole_and_the_history_has_a_cap():
    ops = [{"op": "set", "at": at, "value": v} for at, v in (("canal", "Beta"), ("correo", True))]
    q, _ = cards.apply(question(), ops, 0, "user")
    assert cards.apply(q, [{"op": "undo"}], 1, "user")[0]["values"] == {}
    for n in range(30):
        q, _ = put(q, "nota", str(n))
    assert len(q["history"]) == cards.HISTORY


def test_same_value_is_not_a_change_and_select_points():
    q, _ = put(question(), "canal", "Beta")
    assert put(q, "canal", "Beta")[1] == {"ok": True, "rev": 1, "changed": []}
    q, out = cards.apply(q, [{"op": "select", "at": "nota"}], 1, "user")
    assert q["selected"] == "nota" and out["rev"] == 2 and not out["changed"]


def test_two_equal_labels_are_ambiguous_but_their_ids_are_not():
    named = {"a": "N", "b": "n"}
    q = question([{"id": i, "type": "text", "label": label} for i, label in named.items()])
    assert put(q, "b", "x")[1]["ok"]
    assert put(q, "n", "x")[1] == {
        "ok": False, "error": "ambiguous", "at": "n", "candidates": ["a", "b"]}  # fmt: skip


def test_a_badly_written_card_is_repaired_or_asked_as_text():
    parts = question([
        {"type": "slider", "label": "Nivel", "min": 0, "max": 5},
        {"id": "x", "type": "fecha", "label": "Día"},
        {"id": "x", "type": "one", "label": "Sin opciones"},
        {"id": "z", "type": "one", "label": "Zona", "options": ["A"], "show": {"x": 1}},
        {"id": "v", "type": "one", "label": "V", "options": ["A"], "value": "B"},
        {"type": "text"},
        7,
    ])["card"]["parts"]  # fmt: skip
    assert parts[0] == {"id": "Nivel", "type": "slider", "label": "Nivel", "min": 0, "max": 5,
                        "step": 1}  # fmt: skip
    assert [(p["id"], p["type"]) for p in parts[1:]] == [
        ("x", "text"), ("x-2", "text"), ("z", "text"), ("v", "one")]  # fmt: skip
    assert parts[3]["hint"] == "A" and "value" not in parts[4]


@pytest.mark.parametrize(
    "parts", [None, [], [7], PARTS * 3, [{"type": "one", "label": "a" * 300, "id": str(i),
              "options": ["é" * 290 + str(n) for n in range(12)]} for i in range(12)]]
)  # fmt: skip
def test_without_usable_parts_it_is_a_plain_question(parts):
    made = Q.card({"kind": "form", "title": "Publicar", "parts": parts})
    assert made["kind"] == "input" and made["title"] == "Publicar"


def test_what_is_missing_and_what_the_agent_gets():
    q = question([*PARTS[:1], {**PARTS[1], "value": "Beta"}, *PARTS[2:]])
    assert q["values"] == {"canal": "Beta"}
    assert cards.missing(q) == ["que", "usuarios", "correo"]
    said = Q.reply_message(q["card"], "send", "", "user", form=q)
    line = next(x for x in said.splitlines() if x.startswith("Tarjeta enviada: "))
    got = json.loads(line.removeprefix("Tarjeta enviada: "))
    assert got[1] == {"id": "canal", "label": "Canal", "value": "Beta"} and got[4]["value"] is None
    assert "no envió" in Q.reply_message(q["card"], None, "déjalo", "user", form=q)


def test_the_models_view_is_numbered_as_the_screen():
    q, _ = put(question(), "canal", "Beta")
    shown = cards.described(q)["parts"][1]
    assert shown["n"] == 2 and shown["options"] == {"1": "Estable", "2": "Beta"}
    assert shown["value"] == "Beta"
    assert cards.recent(q) == [{"by": "user", "changes": [{"at": "canal", "before": None}]}]


def test_options_can_have_a_local_image_and_are_still_chosen_by_name():
    options = [
        {"label": "Clara", "image": "/tmp/clara.PNG"},
        {"label": "Oscura", "image": "https://example.com/oscura.png"},
        {"label": "Doble", "image": "/tmp/doble.txt"},
        "Ninguna",
    ]
    q = question([{"id": "diseño", "type": "one", "label": "Diseño", "options": options}])
    part = q["card"]["parts"][0]
    assert part["options"] == ["Clara", "Oscura", "Doble", "Ninguna"]
    assert part["images"] == {"Clara": "/tmp/clara.PNG"}  # never an address, nor another file
    q, out = put(q, "diseño", "clara")
    assert out["ok"] and cards.answers(q)[0]["value"] == "Clara"
    assert "/tmp/" not in json.dumps(cards.described(q))


def test_options_without_images_stay_as_they_were():
    assert "images" not in question()["card"]["parts"][0]


# ── Rows, order, comparison and parts that are only shown ───────────────────

LIST = {"id": "compra", "type": "list", "label": "Compra", "rows": ["Pan", "Leche", "Café"]}
TABLE = {
    "id": "trabajo", "type": "table", "label": "Trabajo",
    "columns": ["Tarea", {"id": "estado", "label": "Estado", "options": ["Pendiente", "Hecho"]}],
    "rows": [["login", "Arreglar el login", "hecho"], ["Pasar las pruebas", "Pendiente"]],
}  # fmt: skip
ORDER = {"id": "prio", "type": "order", "label": "Prioridad", "options": ["Voz", "App", "Web"]}
COMPARE = {
    "id": "plan", "type": "compare", "label": "Plan",
    "options": [{"label": "A", "facts": {"Precio": 10, "Soporte": "Sí"}}, {"label": "B"}],
}  # fmt: skip
SHOWN = [
    {"type": "note", "text": "Lee esto"},
    {"type": "image", "label": "Boceto", "path": "/tmp/a.png"},
    {"type": "audio", "label": "Toma", "path": "/tmp/a.mp3"},
    {"id": "progress", "type": "progress", "label": "Fase", "value": 3, "max": 8},
    {"id": "checklist", "type": "checklist", "label": "Criterios"},
    {"type": "flashcards", "cards": [{"front": "library", "back": "biblioteca"}]},
]
UNDO = {"op": "undo"}


def do(q, *ops, rev=None, by="user"):
    return cards.apply(q, list(ops), rev, by)


def texts(q, part="compra"):
    return [r["text"] for r in q["values"][part]]


def test_rows_get_an_id_that_lasts():
    q = question([LIST, TABLE])
    assert [r["id"] for r in q["values"]["compra"]] == ["r1", "r2", "r3"]
    assert q["values"]["trabajo"] == [
        {"id": "login", "Tarea": "Arreglar el login", "estado": "Hecho"},
        {"id": "r4", "Tarea": "Pasar las pruebas", "estado": "Pendiente"},
    ]
    q, _ = do(q, {"op": "remove", "at": "r3"}, {"op": "move", "at": "r2", "before": "r1"})
    q, out = do(q, {"op": "add", "at": "compra", "value": "Té", "after": "leche"})
    assert [(r["id"], r["text"]) for r in q["values"]["compra"]] == [
        ("r2", "Leche"), ("r5", "Té"), ("r1", "Pan")]  # fmt: skip
    assert out["changed"][-1] == {
        "at": "compra.r5", "value": {"id": "r5", "text": "Té"}, "by": "user"}  # fmt: skip
    q, _ = do(q, {"op": "remove", "at": "r5"})
    q, _ = do(q, {"op": "add", "at": "compra", "value": "Sal"})
    assert q["values"]["compra"][-1]["id"] == "r6"  # neither r3 nor r5: ids are not reused


@pytest.mark.parametrize(
    "op",
    [
        {"op": "add", "at": "compra", "value": "Té"},
        {"op": "add", "at": "compra", "value": "Té", "before": "r1"},
        {"op": "set", "at": "compra.r2", "value": "Avena"},
        {"op": "set", "at": "trabajo.login.estado", "value": "pendiente"},
        {"op": "set", "at": "login", "value": {"tarea": "Otra", "estado": "Pendiente"}},
        {"op": "move", "at": "compra.r1", "after": "compra.r3"},
        {"op": "move", "at": "compra.r3", "before": "Pan"},
        {"op": "remove", "at": "Leche"},
        {"op": "set", "at": "compra", "value": []},
        {"op": "set", "at": "compra", "value": [{"id": "r3", "text": "Café"}, "Nuevo"]},
        {"op": "move", "at": "prio.web", "before": "voz"},
        {"op": "set", "at": "prio", "value": ["Web", "App", "Voz"]},
        {"op": "set", "at": "plan", "value": "b"},
    ],
)
def test_every_change_is_undone(op):
    before = question([LIST, TABLE, ORDER, COMPARE])
    q, out = do(before, op)
    assert out["ok"] and out["changed"] and q["values"] != before["values"]
    q = json.loads(json.dumps(q))  # it was saved and read again
    assert do(q, UNDO)[0]["values"] == before["values"]


def test_several_rows_go_at_once_and_come_back_with_one_undo():
    before = question([LIST])
    q, out = do(before, *({"op": "remove", "at": f"compra.r{n}"} for n in (1, 3, 2)))
    assert out["ok"] and q["values"]["compra"] == [] and cards.missing(q) == ["compra"]
    assert [c["value"] for c in out["changed"]] == [None] * 3
    assert do(q, UNDO)[0]["values"] == before["values"]


def test_undo_of_a_row_spares_what_others_did():
    q = question([LIST])
    q, _ = do(q, {"op": "remove", "at": "r1"})
    q, _ = do(q, {"op": "add", "at": "compra", "value": "Té"}, by="eurus")
    q, _ = do(q, UNDO)
    assert texts(q) == ["Pan", "Leche", "Café", "Té"]
    q, _ = do(q, {"op": "move", "at": "r1", "after": "r3"})
    q, _ = do(q, {"op": "remove", "at": "r1"}, by="eurus")
    assert do(q, UNDO)[1]["error"] == "nothing_to_undo"


def test_an_old_version_only_fails_on_the_row_that_changed():
    q, _ = do(question([LIST]), {"op": "set", "at": "r1", "value": "Pan de molde"}, rev=0)
    assert do(q, {"op": "remove", "at": "r1"}, rev=0, by="eurus")[1]["error"] == "stale"
    assert do(q, {"op": "remove", "at": "r2"}, rev=0, by="eurus")[1]["ok"]


@pytest.mark.parametrize(
    ("op", "code"),
    [
        ({"op": "add", "at": "compra"}, "invalid"),
        ({"op": "add", "at": "compra", "value": ["a", "b", "c"]}, "invalid"),
        ({"op": "add", "at": "prio", "value": "x"}, "unsupported"),
        ({"op": "remove", "at": "compra"}, "unsupported"),
        ({"op": "remove", "at": "compra.r9"}, "not_found"),
        ({"op": "move", "at": "compra.r1", "before": "r9"}, "not_found"),
        ({"op": "move", "at": "plan", "before": "B"}, "unsupported"),
        ({"op": "set", "at": "compra.r1", "value": ""}, "invalid"),
        ({"op": "set", "at": "trabajo.login.estado", "value": "Casi"}, "invalid"),
        ({"op": "set", "at": "trabajo.login.fecha", "value": "x"}, "invalid"),
        ({"op": "set", "at": "prio", "value": ["Voz"]}, "invalid"),
        ({"op": "set", "at": "note", "value": "x"}, "invalid"),
        ({"op": "remove", "at": "progress"}, "unsupported"),
    ],
)
def test_what_does_not_fit_a_new_part_changes_nothing(op, code):
    before = question([LIST, TABLE, ORDER, COMPARE, *SHOWN])
    q, out = do(before, {"op": "remove", "at": "r2"}, op)
    assert q is before and out["error"] == code


def test_a_row_named_by_a_repeated_text_is_ambiguous():
    q = question([{**LIST, "rows": ["Pan", "pan"]}])
    out = do(q, {"op": "remove", "at": "pan"})[1]
    assert out["error"] == "ambiguous" and out["candidates"] == ["compra.r1", "compra.r2"]


def test_a_full_list_takes_no_more_rows():
    q = question([{**LIST, "rows": [str(n) for n in range(cards.MAX_ROWS)]}])
    assert do(q, {"op": "add", "at": "compra", "value": "x"})[1]["error"] == "invalid"


def test_a_row_taken_out_is_no_longer_selected():
    q, _ = do(question([LIST]), {"op": "select", "at": "leche"})
    assert q["selected"] == "compra.r2"
    assert do(q, {"op": "remove", "at": "r2"})[0]["selected"] == "compra"


def test_what_is_only_shown_is_not_asked_nor_answered():
    q = question([*SHOWN, {**ORDER, "optional": False}])
    assert [p["type"] for p in q["card"]["parts"][:-1]] == list(cards.SHOWS)
    assert q["values"] == {"prio": ["Voz", "App", "Web"]}  # its first order is an answer
    assert cards.missing(q) == [] and [a["id"] for a in cards.answers(q)] == ["prio"]
    assert cards.missing(question(SHOWN)) == []  # with nothing to fill in, it can be sent
    shown = cards.described(q, {"checklist": [{"text": "Va", "by_user": True}]})
    assert "/tmp/" not in json.dumps(shown)
    assert shown["parts"][4]["points"]["1"]["text"] == "Va"
    assert shown["parts"][6]["n"] == 1  # the number on screen counts only what is answered


def test_badly_written_new_parts():
    parts = question([
        {"type": "table", "label": "Sin columnas", "rows": [["a"]]},
        {"type": "list", "label": "Vacía", "rows": "a"},
        {"type": "image", "path": "https://example.com/a.png"},
        {"type": "progress", "value": 30, "max": 8},
        {"type": "video", "label": "Vídeo"},
        {"type": "compare", "label": "Nada"},
    ])["card"]["parts"]  # fmt: skip
    assert [p["type"] for p in parts] == ["text", "list", "image", "progress", "text", "text"]
    assert "value" not in parts[1] and parts[2]["path"] == "" and parts[3]["value"] == 8


def test_the_rows_of_a_list_can_come_as_items():
    items = {"type": "list", "label": "Agenda", "items": ["Desayuno", "Cita"]}
    assert question([items])["values"]["Agenda"] == [
        {"id": "r1", "text": "Desayuno"}, {"id": "r2", "text": "Cita"}
    ]  # fmt: skip
    info = json.dumps({"kind": "info", "title": "Jueves", "parts": [items]})
    assert Q.told(info) == "Jueves\nAgenda\n- Desayuno\n- Cita"


def test_eurus_and_the_code_agents_read_the_same_format():
    for told in (CARDS_GUIDANCE, EURUS_INSTRUCTIONS):
        assert told.count(cards.PARTS_FORMAT) == 1
    for kind in (*cards.ROWS, *cards.SHOWS):
        assert f'"type": "{kind}"' in cards.PARTS_FORMAT


def test_a_comparison_keeps_its_facts():
    part = question([COMPARE])["card"]["parts"][0]
    assert part["options"] == ["A", "B"] and part["facts"]["A"] == {"Precio": "10", "Soporte": "Sí"}


def test_a_checklist_points_at_the_task_of_its_session():
    card = question(SHOWN)["card"]
    assert cards.of_task(card, "eurus/voz")["parts"][4]["task"] == "eurus/voz"
    own = question([{"type": "checklist", "task": "otro/x"}])["card"]
    assert cards.of_task(own, "eurus/voz")["parts"][0]["task"] == "otro/x"


def test_ticks_of_a_checklist_are_told_apart():
    q = question([*SHOWN, LIST])
    tick = {"op": "set", "at": "Checklist.2", "value": True}
    assert [(n, on) for _, n, on in cards.ticks(q, [tick])] == [(2, True)]
    assert cards.ticks(q, [tick, {"op": "remove", "at": "r1"}]) is None
    assert cards.ticks(q, [{"op": "remove", "at": "checklist.2"}]) is None
    assert cards.ticks(q, [{"op": "remove", "at": "r1"}]) == []


def test_an_info_card_asks_nothing_and_is_told_in_words():
    info = json.dumps(
        {"kind": "info", "title": "Pruebas", "parts": [{"type": "table", "rows": [["Login", 1]]}]}
    )
    ask = json.dumps({"kind": "input", "title": "¿Sigo?"})
    shown, asked = f"```eurus-card\n{info}\n```", f"```eurus-card\n{ask}\n```"
    assert Q.parse(f"Hecho.\n{shown}") == (None, "Hecho.\nPruebas\n- Login – 1")
    card, text = Q.parse(f"{asked}\n{shown}")
    assert card["title"] == "¿Sigo?" and text == "Pruebas\n- Login – 1"


def test_pairs_are_missing_until_every_item_is_joined():
    pairs = {"id": "p", "type": "match", "label": "Une", "items": ["dog", "house"]}
    q = question([{**pairs, "options": ["casa", "perro"], "value": ["perro", ""]}])
    assert q["values"] == {"p": ["perro", ""]} and cards.missing(q) == ["p"]
    q = question([{**pairs, "options": ["casa", "perro"], "value": ["perro", "casa"]}])
    assert cards.missing(q) == []

import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from eurus.application import tasks as T

CARD = """---
name: demo
---
## Contexto
- no es una tarea

## Tareas
- [ ] Arreglar el login · tipo: analizar · id: login · sesion: acp-1
- [x] Marcada
- Llamar al contador
1. Escribir guion · parte dos
   con su continuación
2. Grabar · para: mañana
- Llamar al contador
- Otro · id: login

Texto suelto
## Materiales
- tampoco
"""


def test_lines_ids_and_continuations():
    found = T.read_tasks(CARD)
    assert [t.id for t in found] == [
        "login", "marcada", "llamar-al-contador", "escribir-guion-parte-dos", "grabar",
        "llamar-al-contador-2", "otro",
    ]  # fmt: skip
    first, checked, numbered = found[0], found[1], found[3]
    assert (first.title, first.meta["tipo"], first.meta["sesion"]) == (
        "Arreglar el login", "analizar", "acp-1",
    )  # fmt: skip
    assert checked.done and not first.done
    assert numbered.title == "Escribir guion · parte dos"
    assert numbered.text.endswith("con su continuación")


def test_unreadable_date_and_due_hours():
    assert T.due(T.read_tasks(CARD)[4].meta["para"]) is None
    assert T.due("2026-12-23") == datetime(2026, 12, 23, 9, 0)
    assert T.due("2026-12-23 17:30") == datetime(2026, 12, 23, 17, 30)
    assert T.due("2026-13-01") is None and T.due(None) is None


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_changing_one_task_leaves_the_rest_byte_for_byte(eol):
    card = CARD.replace("\n", eol)
    numbered = T.read_tasks(card)[3]
    changed = T.Task(numbered.title, {"id": numbered.id}, numbered.marker, numbered.more)
    out = T.replace_task(card, numbered, changed)
    assert out == card.replace("parte dos" + eol, "parte dos · id: escribir-guion-parte-dos" + eol)
    removed = T.replace_task(card, numbered, None)
    assert removed == card.replace(
        f"1. Escribir guion · parte dos{eol}   con su continuación{eol}", ""
    )
    added = T.add_task(card, T.Task("Nueva", {"id": "nueva"}))
    assert added == card.replace(
        f"Texto suelto{eol}", f"Texto suelto{eol}- [ ] Nueva · id: nueva{eol}"
    )


def test_a_card_without_the_section_gets_it():
    out = T.add_task("## Contexto\nx\n", T.Task("Nueva", {"id": "nueva"}))
    assert out == "## Contexto\nx\n\n## Tareas\n- [ ] Nueva · id: nueva\n"
    assert T.add_task("", T.Task("N")) == "## Tareas\n- [ ] N\n"


@pytest.mark.parametrize(
    ("coding", "approved", "proposal", "question", "stage"),
    [
        (True, True, False, None, "codigo"),
        (False, True, False, None, "cierre"),
        (False, True, True, None, "analisis"),
        (False, False, False, "review", "revision"),
        (False, False, False, "choice", "analisis"),
    ],
)
def test_the_stage_is_computed(coding, approved, proposal, question, stage):
    got = T.stage(coding=coding, approved=approved, proposal=proposal, question=question)
    assert got == stage


def test_handoff_needs_order_objective_validation_and_one_context_file():
    data = {"order": "arregla", "objective": "o", "validation": "pytest", "files": ["a.py"]}
    assert T.handoff_problems(data) == []
    assert T.handoff_problems({"order": "x", "context_file": ["a", "b"]}) == [
        "objective", "validation", "context_file: one file at most",
    ]  # fmt: skip
    message = T.handoff_message({**data, "context_file": "/x/contexto.md"})
    assert "- a.py" in message and "/x/contexto.md" in message and "eurus-result" in message


@pytest.mark.parametrize("title, same", [
    ("Arreglar login", True),
    ("Arreglar el LOGIN con Google", True),
    ("Arreglar el menú", False),
    ("Login Apple", False),
    ("Login", False),
])  # fmt: skip
def test_similar_titles(title, same):
    assert bool(T.similar(title, [T.Task("Arreglar el login")])) is same


def test_similar_titles_tell_numbers_apart():
    tasks = [T.Task("Guion del vídeo 3"), T.Task("Comprar")]
    assert T.similar("Guion vídeo 4", tasks) == []
    assert T.similar("comprar", tasks) == [tasks[1]]
    assert T.similar("", tasks) == []


def test_result_block_or_unvalidated():
    body = json.dumps({"changed": "a.py", "validated": "pytest ok"})
    got = T.result(f"Listo\n```eurus-result\n{body}\n```")
    assert got["changed"] == "a.py" and not got["unvalidated"]
    assert T.result("hecho sin bloque")["unvalidated"]
    assert T.result("hecho sin bloque")["changed"] == "hecho sin bloque"


def test_review_by_parts_resumes_and_reopens_only_what_changed():
    doc = "# Plan\n## Uno\na\n## Dos\nb\n## Uno\nc\n"
    documents = {"plan.md": T.parts(doc)}
    assert list(documents["plan.md"]) == [T.START, "Uno", "Dos", "Uno #2"]
    accepted: dict = {}
    assert T.accept(accepted, documents, "plan.md", T.START)
    assert T.accept(accepted, documents, "plan.md", "Uno")
    assert not T.accept(accepted, documents, "plan.md", "Nada")
    accepted = json.loads(json.dumps(accepted))  # kept across restarts
    assert T.pending_parts(documents, accepted) == [("plan.md", "Dos"), ("plan.md", "Uno #2")]
    for _, title in T.pending_parts(documents, accepted):
        T.accept(accepted, documents, "plan.md", title)
    assert T.pending_parts(documents, accepted) == []
    changed = {"plan.md": T.parts(doc.replace("\nb\n", "\nB\n") + "## Tres\nd\n")}
    assert T.pending_parts(changed, accepted) == [("plan.md", "Dos"), ("plan.md", "Tres")]
    for other in (doc.replace("# Plan\n", "# Plan\n\nOtra cosa\n"), "sin secciones"):
        assert T.pending_parts({"plan.md": T.parts(other)}, accepted) == [("plan.md", T.START)]


def test_a_spec_is_reviewed_by_requirement():
    spec = "## ADDED Requirements\n\n"
    spec += "### Requirement: A\nx\n#### Scenario: s\ny\n### Requirement: B\nz\n"
    assert list(T.parts(spec, spec=True)) == [T.START, "Requirement: A", "Requirement: B"]


def test_the_examples_of_the_docs_are_read():
    doc = (Path(__file__).parents[2] / "docs" / "tasks.md").read_text()
    lines, checklist, *_ = re.findall(r"```markdown\n(.*?)```", doc, re.S)
    tasks = T.read_tasks(lines)
    assert [t.id for t in tasks] == ["login-google", "llamar-al-contador", "guion-del-video-3"]
    assert tasks[0].meta["sesion"] == "acp-1" and T.due(tasks[2].meta["para"])
    points = T.checklist(checklist)
    assert len(points) == 3 and T.commands_in(checklist) == ["pytest tests/test_login.py"]

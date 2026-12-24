import subprocess
import sys
from datetime import date

import pytest

from eurus.adapters.task_file import TaskError, TaskFiles

CARD = "---\nname: demo\n---\n## Contexto\ntexto  \n\n## Tareas\n- Llamar al contador\n"


@pytest.fixture
def files(tmp_path):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "PROJECT.md").write_text(CARD, encoding="utf-8")
    return TaskFiles(tmp_path)


def test_external_edits_survive_and_completing_moves_the_line(files):
    task = files.add("demo", "Arreglar el login", tipo="analizar")
    card = files.card("demo")
    card.write_text(card.read_text() + "- [ ] Escrita en el editor\n", encoding="utf-8")
    done = files.complete("demo", task.id, today=date(2026, 12, 23))
    assert card.read_text() == CARD + "- [ ] Escrita en el editor\n"
    assert done.line() in files.done_file("demo").read_text()
    assert "hecha: 2026-12-23" in done.line()
    with pytest.raises(TaskError, match="already_done"):
        files.complete("demo", task.id)
    assert files.done_file("demo").read_text().count("arreglar-el-login") == 1
    back = files.reopen("demo", task.id)
    assert back.id == task.id and back.meta["tipo"] == "analizar"
    assert task.id not in files.done_file("demo").read_text()
    assert task.id in [t.id for t in files.read("demo")[0]]


def test_ids_stay_unique_with_done_tasks_and_survive_a_rename(files):
    first = files.add("demo", "Login Google")
    files.complete("demo", first.id)
    second = files.add("demo", "Login Google")
    assert second.id == "login-google-2"
    renamed = files.update("demo", second.id, title="Otro nombre", sesion="acp-9")
    assert renamed.id == "login-google-2" and renamed.meta["sesion"] == "acp-9"
    assert "sesion" not in files.update("demo", second.id, sesion="").meta


def test_a_hand_written_line_gets_its_id_only_when_acted_on(files):
    [task] = files.read("demo")[0]
    assert files.card("demo").read_text() == CARD
    files.update("demo", task.id, para="2026-12-30")
    assert "id: llamar-al-contador · para: 2026-12-30" in files.card("demo").read_text()


def test_general_and_unknown(files):
    task = files.add("general", "Comprar")
    assert files.folder("general", task.id) == files.root / "general" / "tareas" / "comprar"
    assert files.projects() == ["general", "demo"]
    for bad in (("demo", "nada"), ("../x", "a")):
        with pytest.raises(TaskError, match="unknown_task"):
            files.complete(*bad)
    with pytest.raises(TaskError, match="unknown_project"):
        files.add("otro", "x")


def test_two_processes_add_at_once(files):
    script = (
        "import sys; from eurus.adapters.task_file import TaskFiles\n"
        "f = TaskFiles(sys.argv[1])\n"
        "for i in range(25): f.add('demo', f'{sys.argv[2]} {i}')\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", script, str(files.root), name])
        for name in ("uno", "dos")
    ]
    assert [p.wait() for p in procs] == [0, 0]
    assert len(files.read("demo")[0]) == 51

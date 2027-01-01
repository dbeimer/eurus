import json
from datetime import date, datetime

import pytest

from eurus.adapters.review_file import Diary, Records, moment_js
from eurus.application import reviews as R

DAY = date(2026, 12, 29)
NIGHT = datetime(2026, 12, 29, 22, 0)


def card(root, name, tasks="", goals="", state="activo"):
    (root / name).mkdir(parents=True, exist_ok=True)
    (root / name / "PROJECT.md").write_text(
        f"---\nname: {name}\ntipo: proyecto\nestado: {state}\ndescription: d\n---\n"
        f"## Metas\n{goals}\n## Tareas\n{tasks}\n",
        encoding="utf-8",
    )


@pytest.fixture
def root(tmp_path):
    card(tmp_path, "app", goals="Llegar a 10 clientes", tasks=(
        "- [ ] Login · id: login\n- [ ] Pagos · id: pagos · para: 2026-12-30\n"
        "- [ ] Correo · id: correo · para: 2026-12-28\n- [ ] Lejos · id: lejos · para: 2027-02-01"
    ))  # fmt: skip
    card(tmp_path, "viejo", tasks="- [ ] Nada · id: nada", state="pausado")
    (tmp_path / "app/hechas.md").write_text(
        "- [x] Portada · id: portada · hecha: 2026-12-29\n"
        "- [ ] Dejada · id: dejada · descartada: 2026-12-29\n"
        "- [x] Antigua · id: antigua · hecha: 2026-12-20\n",
        encoding="utf-8",
    )
    (tmp_path / "app/tareas/login").mkdir(parents=True)
    (tmp_path / "app/tareas/login/avance.md").write_text(
        "\n## 2026-12-28 10:00 · acp-1\n\nAyer\n"
        "\n## 2026-12-29 11:00 · acp-1\n\n**Listo** el botón.\nMás\n",
        encoding="utf-8",
    )
    return tmp_path


def test_the_records_say_what_moved_what_waits_and_what_comes(root):
    facts = Records(root).facts(R.DAY, DAY, NIGHT, set())
    assert facts.done == {"app/portada": "Portada (app)"}
    assert facts.worked == ["Login (app): **Listo** el botón."]
    assert facts.pending == ["Login (app)", "Correo (app)"]
    assert facts.ahead == ["Pagos (app) · 2026-12-30"]
    assert Records(root).goals() == {"app": "Llegar a 10 clientes"}


def test_after_midnight_it_is_still_that_day_and_nothing_is_told_twice(root):
    late = datetime(2026, 12, 30, 2, 0)
    with (root / "app/hechas.md").open("a") as file:
        file.write("- [x] De noche · id: noche · hecha: 2026-12-30\n")
    records = Records(root)
    refs = list(records.facts(R.DAY, R.day_of(late), late, set()).done)
    assert refs == ["app/portada", "app/noche"]
    next_night = datetime(2026, 12, 30, 22, 0)
    assert records.facts(R.DAY, date(2026, 12, 30), next_night, set(refs)).done == {}


def test_the_week_gathers_its_days(root):
    facts = Records(root).facts(R.WEEK, DAY, NIGHT, set())
    assert list(facts.done.values()) == ["Portada (app)"]
    assert facts.pending == ["Login (app)", "Pagos (app)", "Correo (app)"]


def vault(tmp_path, options=None, periodic=None):
    (tmp_path / ".obsidian/plugins/periodic-notes").mkdir(parents=True)
    if options is not None:
        (tmp_path / ".obsidian/daily-notes.json").write_text(json.dumps(options))
    if periodic is not None:
        path = tmp_path / ".obsidian/plugins/periodic-notes/data.json"
        path.write_text(json.dumps(periodic))
    return Diary(tmp_path / "Eurus/proyectos")


def test_the_note_is_the_one_obsidian_opens(tmp_path):
    assert Diary(tmp_path).path(R.DAY, DAY) == tmp_path / "diario/2026-12-29.md"
    diary = vault(tmp_path, {"folder": "Diario", "format": "YYYY/MM-MMMM/DD dddd"})
    assert diary.path(R.DAY, DAY) == tmp_path / "Diario/2026/12-diciembre/29 martes.md"
    assert diary.path(R.WEEK, DAY) == tmp_path / "Diario/2026-W53.md"
    english = tmp_path / "Diario/2026/12-December/28 Monday.md"
    english.parent.mkdir(parents=True)
    english.touch()
    assert diary.path(R.DAY, DAY) == tmp_path / "Diario/2026/12-December/29 Tuesday.md"


def test_periodic_notes_wins_when_it_is_on(tmp_path):
    weekly = {"enabled": True, "folder": "Semanas", "format": "gggg-[S]ww"}
    diary = vault(tmp_path, {"folder": "Diario"}, {"daily": {"enabled": False}, "weekly": weekly})
    assert diary.path(R.DAY, DAY) == tmp_path / "Diario/2026-12-29.md"
    assert diary.path(R.WEEK, DAY) == tmp_path / "Semanas/2026-S53.md"


def test_a_note_that_does_not_exist_starts_with_the_users_template(tmp_path):
    diary = vault(tmp_path, {"template": "Plantillas/Diaria"})
    (tmp_path / "Plantillas").mkdir()
    template = tmp_path / "Plantillas/Diaria.md"
    template.write_text("# {{title}}\n{{date:DD/MM/YYYY}}\n")
    assert diary.read(R.DAY, DAY) == "# 2026-12-29\n29/12/2026\n"
    assert diary.read(R.WEEK, DAY) == ""
    template.write_text("<% tp.file.title %>")
    assert diary.read(R.DAY, DAY) == ""


def test_a_linked_note_stays_linked(tmp_path):
    diary = Diary(tmp_path)
    real, link = tmp_path / "real.md", diary.path(R.DAY, DAY)
    real.write_text("antes")
    link.parent.mkdir()
    link.symlink_to(real)
    diary.write(R.DAY, DAY, "después")
    assert link.is_symlink() and real.read_text() == "después"


def test_weeks_follow_the_iso_year():
    assert (
        moment_js("GGGG-[W]WW", date(2027, 1, 1)) == "2026-W53" == R.key(R.WEEK, date(2027, 1, 1))
    )

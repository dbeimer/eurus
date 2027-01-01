from datetime import date, datetime

from eurus.application import reviews as R

FACTS = R.Facts(done={"app/x": "Portada (app)"}, pending=["Login (app)"])
FIRST = R.render(R.DAY, FACTS, {})
ANSWER = ("¿Cuál es tu plan para mañana?", "Terminar el login")
SECOND = R.render(R.DAY, FACTS, dict([ANSWER]))
ADDED = R.render_answer(*ANSWER)


def test_the_users_note_is_kept_and_the_section_goes_at_its_end():
    note = R.place("# Martes\nIdea suelta", R.DAY, "", FIRST)
    assert note.startswith("# Martes\nIdea suelta\n\n## Cierre del día\n\n### Avanzaste\n- Portada")
    again = R.place(note + "\nescrito después\n", R.DAY, FIRST, SECOND, ADDED)
    assert again.count("## Cierre del día") == 1
    assert again.endswith("Terminar el login\n\nescrito después\n")


def test_a_section_the_user_edited_only_gains_the_new_answer():
    edited = FIRST.replace("- Login (app)", "- Login, ya casi") + "\n## Otra\ntexto\n"
    assert R.place(edited, R.DAY, FIRST, FIRST) == edited
    note = R.place(edited, R.DAY, FIRST, SECOND, ADDED)
    assert "- Login, ya casi" in note and "- Login (app)" not in note
    assert note.index("Terminar el login") < note.index("## Otra")
    assert note.endswith("## Otra\ntexto\n")


def test_a_section_the_user_wrote_before_is_not_touched():
    own = "## Cierre del día\nlo mío\n"
    assert R.place(own, R.DAY, "", FIRST).startswith(own)


def test_windows_line_endings_stay():
    note = R.place("a\r\nb\r\n", R.DAY, "", FIRST)
    assert "\n" not in note.replace("\r\n", "")
    assert "\n" not in R.place(note, R.DAY, FIRST, SECOND, ADDED).replace("\r\n", "")


def test_an_answer_does_not_split_the_section():
    note = R.render(R.DAY, FACTS, {"¿Qué?": "## Otra cosa\nfin"})
    assert note.count("\n## ") == 0


def test_the_hour_after_midnight_belongs_to_the_day_before():
    day = date(2026, 12, 28)
    assert R.day_of(datetime(2026, 12, 29, 2, 13)) == day
    assert R.slot(day, "00:30") == datetime(2026, 12, 29, 0, 30)
    assert R.slot(day, "21:30") == datetime(2026, 12, 28, 21, 30)

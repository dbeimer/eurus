import json
from datetime import datetime, timedelta

import pytest

from eurus.application.approvals import fits
from eurus.application.routines import (
    DONE_KEPT,
    EXAMPLE,
    MAX_INSTRUCTION,
    MAX_ROUTINES,
    InvalidRoutine,
    RoutineStore,
    grants_from,
    parse,
)

MONDAY = datetime(2026, 12, 28, 10, 0)


def raw(**changes):
    return {"name": "PRs", "instruction": "Revisa mis PRs", "servers": ["github"], **changes}


@pytest.fixture
def store(tmp_path):
    return RoutineStore(tmp_path / "storage/routines.json")


def names(claimed):
    return [routine.name for routine, _ in claimed]


def test_without_a_file_there_is_an_example_switched_off(store):
    assert store.routines() == [EXAMPLE] and not EXAMPLE.enabled
    assert store.claim_due(MONDAY, starting=True) == []
    assert not store.path.exists()


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"name": " "}, "name"),
        ({"instruction": "x" * (MAX_INSTRUCTION + 1)}, "instruction"),
        ({"servers": []}, "servers"),
        ({"on_start": False}, "at"),
        ({"at": ["9:00"]}, "at"),
        ({"at": ["24:00"]}, "at"),
        ({"at": ["09:00"], "days": [7]}, "days"),
        ({"enabled": "yes", "on_start": True}, "enabled"),
        ({"on_start": True, "level": "full", "project": "demo"}, "level"),
        ({"on_start": True, "level": "auto"}, "level"),  # nowhere of its own to work
    ],
)
def test_a_routine_that_does_not_hold_names_its_field(changes, field):
    with pytest.raises(InvalidRoutine, match=field):
        parse(raw(**changes))


def test_with_a_project_the_servers_are_optional(store):
    store.save(raw(servers=[], project="demo", on_start=True), MONDAY)
    assert store.routines()[-1].project == "demo"
    before = parse(raw(on_start=True))  # the ones saved before
    assert (before.project, before.level) == ("", "read")


def test_the_start_routine_runs_once_per_start_not_on_every_reconnection(store):
    routine = store.save(raw(on_start=True), MONDAY)
    assert names(store.claim_due(MONDAY, starting=False)) == []
    assert names(store.claim_due(MONDAY, starting=True)) == ["PRs"]
    store.update(routine.id, checked=MONDAY.isoformat())
    assert names(store.claim_due(MONDAY + timedelta(minutes=30), starting=True)) == []
    assert names(store.claim_due(MONDAY + timedelta(hours=8), starting=True)) == ["PRs"]


def test_what_the_user_never_heard_is_checked_again_at_the_next_start(store):
    store.save(raw(on_start=True), MONDAY)
    assert names(store.claim_due(MONDAY, starting=True)) == ["PRs"]
    assert names(store.claim_due(MONDAY + timedelta(minutes=2), starting=True)) == []
    assert names(store.claim_due(MONDAY + timedelta(minutes=10), starting=True)) == ["PRs"]


def test_a_time_runs_once_and_only_on_its_days(store):
    store.save(raw(at=["11:00", "17:00"], days=[0]), MONDAY)
    assert names(store.claim_due(MONDAY.replace(hour=10, minute=59), starting=False)) == []
    assert names(store.claim_due(MONDAY.replace(hour=11), starting=False)) == ["PRs"]
    assert names(store.claim_due(MONDAY.replace(hour=12), starting=False)) == []
    assert names(store.claim_due(MONDAY.replace(hour=17, minute=3), starting=False)) == ["PRs"]
    assert names(store.claim_due(MONDAY + timedelta(days=1, hours=8), starting=True)) == []


def test_a_time_missed_while_closed_joins_the_next_start(store):
    store.save(raw(at=["11:00"]), MONDAY)
    assert names(store.claim_due(MONDAY.replace(hour=20), starting=True)) == ["PRs"]


def test_a_time_already_past_when_saved_waits_for_the_next_one(store):
    routine = store.save(raw(at=["09:00"]), MONDAY)
    assert names(store.claim_due(MONDAY, starting=True)) == []
    assert routine.next_slot(MONDAY) == datetime(2026, 12, 29, 9, 0)
    assert routine.last_slot(MONDAY) == datetime(2026, 12, 28, 9, 0)


def test_two_sessions_never_get_the_same_run(store):
    store.save(raw(on_start=True), MONDAY)
    other = RoutineStore(store.path)
    assert names(store.claim_due(MONDAY, starting=True)) == ["PRs"]
    assert names(other.claim_due(MONDAY, starting=True)) == []


def test_saving_edits_in_place_a_late_run_does_not_revive_a_deleted_one_and_there_is_a_limit(store):
    routine = store.save(raw(on_start=True), MONDAY)
    store.update(routine.id, status="quiet")
    store.save(raw(id=routine.id, name="Otra", on_start=True, enabled=False), MONDAY)
    assert [r.name for r in store.routines()] == ["GitHub", "Otra"]
    assert store.run(routine.id).status == "quiet"
    assert store.claim_due(MONDAY, starting=True) == []
    store.delete(routine.id)
    store.update(routine.id, status="told")
    assert store.run(routine.id).status == ""
    for n in range(MAX_ROUTINES - 1):
        store.save(raw(name=str(n), on_start=True), MONDAY)
    with pytest.raises(InvalidRoutine, match="limit"):
        store.save(raw(on_start=True), MONDAY)


def test_what_the_model_deduces_is_held_to_what_the_text_says():
    text = "Envía el resumen a Ana@x.pe y crea un issue en acme/web"
    asked = [
        {"tool": "send", "fixed": {"to": "ana@x.pe", "cc": "jefe@x.pe"}, "free": ["body", "bcc"]},
        {"tool": "issue", "fixed": {"owner": "acme", "repo": "web", "method": "create"}},
        {"tool": "inventada", "fixed": {}, "free": []},
    ]
    send, issue = grants_from(json.dumps(asked), text, {"send", "issue"})
    assert send == {"tool": "send", "fixed": {"to": "ana@x.pe"}, "free": ["body"]}
    assert issue["fixed"] == {"owner": "acme", "repo": "web", "method": "create"}
    assert not fits(issue, {"owner": "acme", "repo": "web", "method": "delete"})
    only_verb = {"fixed": {"method": "create"}, "free": ["title"]}
    assert not fits(only_verb, {"method": "create", "title": "x"})
    for unreadable in ("", "no", "{}", '["send"]', '[{"tool": "send", "fixed": "ana"}]'):
        with pytest.raises(ValueError):
            grants_from(unreadable, text, {"send"})


def test_an_action_counts_as_checked_and_only_the_last_ones_are_kept(store):
    routine = store.save(raw(on_start=True), MONDAY)
    store.claim_due(MONDAY, starting=True)
    for n in range(DONE_KEPT + 5):
        store.note(routine.id, {"id": str(n), "at": MONDAY.isoformat(), "what": "x", "state": "a"})
    store.note(routine.id, {"id": "24", "at": MONDAY.isoformat(), "what": "x", "state": "done"})
    run = store.run(routine.id)
    assert len(run.done) == DONE_KEPT and run.done[-1]["state"] == "done"
    assert run.pending == run.checked == MONDAY.isoformat()
    assert store.claim_due(MONDAY + timedelta(minutes=30), starting=True) == []

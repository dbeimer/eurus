import asyncio

import pytest

from eurus.application import mailbox
from eurus.application.mailbox import Drop, Entry, Keep, Mailbox, Merge, Owner, Replace


class Obsoleting(Owner):
    def merge(self, old, new):
        return Merge(new, obsolete=True)


class Checking(Owner):
    def __init__(self, result=None, error=None, delay=0):
        self.result, self.error, self.delay = result, error, delay

    async def check(self, entry):
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.result


def make(owner=None):
    events = []

    async def notify(entry, stage, reason):
        events.append((entry.key, stage, reason))

    box = Mailbox(lambda source: owner or Owner(), notify)
    box.events = events
    return box


@pytest.mark.asyncio
async def test_duplicate_key_is_rejected_and_nothing_changes():
    box = make()
    assert await box.post(Entry("a", "x", "k1", "uno"))
    assert not await box.post(Entry("a", "x", "k1", "dos"))
    assert [e.text for e in box.entries] == ["uno"]


@pytest.mark.asyncio
async def test_subject_and_origin_default_and_unrelated_entries_never_merge():
    box = make()
    first = Entry("a", "x", "k1", "uno")
    assert (first.subject, first.origin) == ("a", "k1")
    await box.post(first)
    await box.post(Entry("a", "x", "k2", "dos", subject="s"))  # same subject-less source
    await box.post(Entry("a", "x", "k3", "tres", subject="s", origin=("s", 2)))
    await box.post(Entry("a", "x", "k4", "cuatro", subject="s", origin=("s", 3)))
    assert [e.text for e in box.entries] == ["uno", "dos", "tres", "cuatro"]


@pytest.mark.asyncio
async def test_same_origin_accumulates_in_order_keeping_the_oldest_arrival():
    box = make()
    await box.post(Entry("a", "x", "k1", "A", origin=("s", 1), received_at=10.0))
    await box.post(Entry("a", "x", "k2", "B", origin=("s", 1), received_at=20.0))
    [merged] = box.entries
    assert merged.text == "A\nB" and merged.received_at == 10.0 and merged.merges == 1
    assert ("k1", "dropped", "merged") in box.events


@pytest.mark.asyncio
async def test_obsolete_old_entry_leaves_only_the_new_one():
    box = make(Obsoleting())
    await box.post(Entry("a", "x", "k1", "A", origin="o", received_at=10.0))
    await box.post(Entry("a", "x", "k2", "B", origin="o"))
    [kept] = box.entries
    assert kept.text == "B" and kept.received_at == 10.0
    assert ("k1", "dropped", "superseded") in box.events


@pytest.mark.asyncio
async def test_limit_per_source_counts_after_merging():
    box = make()
    for i in range(mailbox.LIMIT + 2):
        await box.post(Entry("a", "x", f"k{i}"))
    assert len(box.entries) == mailbox.LIMIT
    assert ("k0", "dropped", "limit") in box.events


@pytest.mark.asyncio
async def test_hold_keeps_a_burst_until_the_first_arrival_plus_hold():
    box = make()
    await box.post(Entry("a", "x", "k1", "A", origin="o", hold=2.0, received_at=100.0))
    await box.post(Entry("a", "x", "k2", "B", origin="o", hold=2.0, received_at=101.0))
    assert box.ready(now=101.5) == []
    [ready] = box.ready(now=102.0)
    assert ready.text == "A\nB"


@pytest.mark.asyncio
async def test_without_hold_the_entry_is_ready_on_arrival():
    box = make()
    await box.post(Entry("a", "x", "k1"))
    assert len(box.ready()) == 1


@pytest.mark.asyncio
async def test_expired_entry_is_dropped_with_reason_and_never_ready():
    box = make()
    await box.post(Entry("a", "x", "k1", expires=20.0, received_at=0.0))
    await box.post(Entry("a", "x", "k2"))  # never expires
    await box.sweep(now=21.0)
    assert [e.key for e in box.entries] == ["k2"]
    assert ("k1", "dropped", "expired") in box.events


@pytest.mark.asyncio
async def test_check_drops_replaces_keeps_and_survives_errors_and_timeouts(monkeypatch):
    monkeypatch.setattr(mailbox, "CHECK_TIMEOUT", 0.05)
    entry = Entry("a", "x", "k1", "viejo")
    for owner, outcome in [
        (Checking(Keep()), "kept"),
        (Checking(error=RuntimeError("boom")), "kept"),
        (Checking(Keep(), delay=1), "kept"),
        (Checking(Drop()), "gone"),
        (Checking(Replace(Entry("a", "x", "k1", "nuevo"))), "nuevo"),
    ]:
        box = make(owner)
        await box.post(entry)
        got = await box.verify(entry)
        if outcome == "kept":
            assert got is entry and box.entries == [entry]
        elif outcome == "gone":
            assert got is None and box.entries == [] and ("k1", "dropped", "check") in box.events
        else:
            assert got.text == "nuevo" and box.entries == [got]
        box.entries.clear()
        entry.stage = "received"


@pytest.mark.asyncio
async def test_defaults_per_source_and_kind_apply_unless_the_entry_overrides():
    box = make()
    box.defaults = {"a": {"hold": 2.0, "kinds": {"k": {"expires": 20.0}}}}
    await box.post(Entry("a", "x", "k1"))
    await box.post(Entry("a", "k", "k2", hold=0.5))
    await box.post(Entry("b", "x", "k3"))
    assert [(e.hold, e.expires) for e in box.entries] == [(2.0, None), (0.5, 20.0), (0, None)]

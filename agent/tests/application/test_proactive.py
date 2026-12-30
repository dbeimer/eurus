import asyncio
from unittest.mock import AsyncMock

import pytest

from eurus.application import proactive
from eurus.application.proactive import Entry, ProactiveQueue, Source


class Handle:
    def __init__(self, interrupted=False):
        self.interrupted = interrupted

    async def wait_for_playout(self):
        pass


class Voice:
    def __init__(self):
        self.safe, self.woken = True, 0

    def is_safe(self):
        return self.safe

    def speech(self):
        return None

    def wake(self):
        self.woken += 1


class Recorder(Source):
    def __init__(self, log, interrupted=False):
        self.log, self.interrupted = log, interrupted

    async def deliver(self, batch):
        self.log.append([e.key for e in batch])
        return Handle(self.interrupted), False

    async def ask(self, entry):
        self.log.append(("ask", entry.key))
        return True


class BridgeFirst(Recorder):
    """A source that moves its own `direct` entries ahead, as ACP does with the bridge."""

    async def prepare(self, batch):
        direct = [e for e in batch if e.kind == "direct"]
        return direct or batch


@pytest.fixture(autouse=True)
def no_grace(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 0)


def make(log, **sources):
    queue = ProactiveQueue(Voice(), AsyncMock(), Recorder(log))
    queue.sources.update(sources)
    return queue


async def settle(queue):
    for _ in range(20):
        await asyncio.sleep(0)
        if queue.task is not None and not queue.task.done():
            await queue.task


@pytest.mark.asyncio
async def test_sources_speak_separately_in_arrival_order_and_events_carry_source_and_kind():
    log = []
    queue = make(log)
    queue.voice.safe = False
    await queue.post(Entry("a", "x", "a1"))
    await queue.post(Entry("b", "y", "b1"))
    await queue.post(Entry("a", "x", "a2"))
    assert not await queue.post(Entry("a", "x", "a1"))  # duplicate key
    queue.voice.safe = True
    queue.on_listening()
    await settle(queue)
    assert log == [["a1", "a2"], ["b1"]] and queue.entries == []
    first = queue.emit.call_args_list[0].args
    assert first == (
        "NOTICE",
        {"stage": "received", "source": "a", "kind": "x", "key": "a1", "text": ""},
    )


@pytest.mark.asyncio
async def test_open_question_goes_first_and_blocks_reports_until_resolved():
    log = []
    queue = make(log)
    queue.voice.safe = False
    await queue.post(Entry("a", "x", "r1"))
    await queue.post(Entry("q", "permission", "p1", priority="question"))
    queue.voice.safe = True
    queue.on_listening()
    await settle(queue)
    assert log == [("ask", "p1")]
    queue.on_listening()
    await settle(queue)
    assert log == [("ask", "p1")]  # the report waits for the answer
    queue.resolve("q", "p1")
    await settle(queue)
    assert log == [("ask", "p1"), ["r1"]]


@pytest.mark.asyncio
async def test_prepare_lets_a_source_move_its_entries_first_without_the_queue_knowing():
    log = []
    queue = make(log, acp=BridgeFirst(log))
    queue.voice.safe = False
    await queue.post(Entry("acp", "task", "t1"))
    await queue.post(Entry("acp", "direct", "d1"))
    queue.voice.safe = True
    queue.on_listening()
    await settle(queue)
    assert log == [["d1"], ["t1"]]


@pytest.mark.asyncio
async def test_user_speaking_in_the_grace_cancels_the_delivery(monkeypatch):
    monkeypatch.setattr(proactive, "GRACE", 1)
    log = []
    queue = make(log)
    await queue.post(Entry("a", "x", "a1"))
    await asyncio.sleep(0)
    queue.on_user_speaking()
    await queue.task
    assert log == [] and queue.entries[0].stage == "received"


@pytest.mark.asyncio
async def test_interrupted_without_a_user_turn_retries_then_drops():
    log = []
    queue = ProactiveQueue(Voice(), AsyncMock(), Recorder(log, interrupted=True))
    await queue.post(Entry("a", "x", "a1"))
    for _ in range(proactive.RETRIES + 1):
        await settle(queue)
        queue.on_listening()
    await settle(queue)
    assert len(log) == proactive.RETRIES + 1 and queue.entries == []
    assert queue.emit.call_args.args[1]["stage"] == "dropped"


@pytest.mark.asyncio
async def test_a_user_turn_during_playout_drops_the_entry():
    log = []

    class Turns(Recorder):
        async def deliver(self, batch):
            queue.on_user_turn()
            return await super().deliver(batch)

    queue = ProactiveQueue(Voice(), AsyncMock(), Turns(log))
    await queue.post(Entry("a", "x", "a1"))
    await settle(queue)
    assert queue.entries == [] and queue.emit.call_args.args[1]["stage"] == "dropped"


@pytest.mark.asyncio
async def test_clear_by_source_keeps_the_others():
    queue = make([])
    queue.voice.safe = False
    await queue.post(Entry("acp", "task", "t1"))
    await queue.post(Entry("specs", "task_done", "s1"))
    await queue.clear(source="acp")
    assert [e.key for e in queue.entries] == ["s1"]
    await queue.clear()
    assert queue.entries == []


@pytest.mark.asyncio
async def test_on_spoken_called_once_per_batch_and_not_when_interrupted():
    calls = []

    async def on_spoken(batch):
        calls.append([e.key for e in batch])

    log = []
    queue = ProactiveQueue(Voice(), AsyncMock(), Recorder(log), on_spoken)
    await queue.post(Entry("x", "k", "a", "uno"))
    await queue.post(Entry("x", "k", "b", "dos"))
    await settle(queue)
    assert calls == [["a", "b"]]

    calls.clear()
    queue = ProactiveQueue(Voice(), AsyncMock(), Recorder(log, interrupted=True), on_spoken)
    await queue.post(Entry("x", "k", "c", "tres"))
    await settle(queue)
    assert calls == []


def reasons(queue):
    return [
        c.args[1].get("reason")
        for c in queue.emit.call_args_list
        if c.args[1]["stage"] == "dropped"
    ]


@pytest.mark.asyncio
async def test_dropped_notices_carry_the_reason():
    queue = make([])
    queue.voice.safe = False
    for i in range(proactive.LIMIT + 1):
        await queue.post(Entry("a", "x", f"a{i}"))
    await queue.drop(queue.entries[0])
    await queue.clear()
    assert reasons(queue) == ["limit", "user"] + ["cleared"] * (proactive.LIMIT - 1)


@pytest.mark.asyncio
async def test_check_runs_right_before_deliver_and_drops_what_no_longer_holds():
    from eurus.application.mailbox import Drop, Keep

    log = []

    class Checked(Recorder):
        async def check(self, entry):
            return Drop() if entry.key == "gone" else Keep()

    queue = ProactiveQueue(Voice(), AsyncMock(), Checked(log))
    queue.voice.safe = False
    await queue.post(Entry("a", "x", "gone"))
    await queue.post(Entry("a", "x", "stays"))
    queue.voice.safe = True
    queue.on_listening()
    await settle(queue)
    assert log == [["stays"]] and reasons(queue) == ["check"]


@pytest.mark.asyncio
async def test_held_entry_leaves_by_itself_after_its_hold():
    log = []
    queue = make(log)
    await queue.post(Entry("a", "x", "a1", hold=0.05))
    await settle(queue)
    assert log == []
    await asyncio.sleep(0.1)
    await settle(queue)
    assert log == [["a1"]]


# -- the message in progress -------------------------------------------------------------------


class Live:
    """A handle whose playout ends when the test says so, or when it is interrupted."""

    def __init__(self):
        self.interrupted = False
        self.ended = asyncio.Event()

    def interrupt(self):
        self.interrupted = True
        self.ended.set()

    async def wait_for_playout(self):
        await self.ended.wait()


class Talker(Source):
    """Speaks batches with controllable handles; rules for the tests."""

    def __init__(self, contradicts=False, cuttable=True):
        self.log, self.handles = [], []
        self.rule, self.can_cut = contradicts, cuttable

    def contradicts(self, playing, new):
        return self.rule

    def cuttable(self):
        return self.can_cut

    async def deliver(self, batch):
        self.log.append([e.key for e in batch])
        handle = Live()
        self.handles.append(handle)
        return handle, False


async def until_playing(queue, n=1):
    for _ in range(50):
        await asyncio.sleep(0)
        if queue.playing and len(queue.source("a").handles) >= n:
            return
    raise AssertionError("never started playing")


def talker_queue(**rules):
    source = Talker(**rules)
    queue = ProactiveQueue(Voice(), AsyncMock(), source)
    return queue, source


@pytest.mark.asyncio
async def test_playing_is_set_before_deliver_so_a_same_origin_entry_is_in_progress():
    seen = []

    class Slow(Talker):
        async def deliver(self, batch):
            await queue.post(Entry("a", "x", "a2", origin="o"))  # arrives while it is prepared
            seen.append(list(queue.playing))
            return await super().deliver(batch)

    queue = ProactiveQueue(Voice(), AsyncMock(), Slow())
    await queue.post(Entry("a", "x", "a1", origin="o"))
    await until_playing(queue)
    assert [e.key for e in seen[0]] == ["a1"]
    follow = queue.find("a", "a2")
    assert follow.continues and not follow.cut  # it did not merge into what is playing


@pytest.mark.asyncio
async def test_same_origin_without_contradiction_continues_with_no_grace(monkeypatch):
    queue, source = talker_queue()
    await queue.post(Entry("a", "x", "a1", origin="o"))
    await until_playing(queue)
    monkeypatch.setattr(proactive, "GRACE", 5)  # would hold anything else for 5 s
    await queue.post(Entry("a", "x", "a2", origin="o"))
    source.handles[0].ended.set()
    await asyncio.wait_for(until_playing(queue, 2), 1)
    assert source.log == [["a1"], ["a2"]]


@pytest.mark.asyncio
async def test_a_continuation_waits_if_the_user_speaks():
    queue, source = talker_queue()
    await queue.post(Entry("a", "x", "a1", origin="o"))
    await until_playing(queue)
    await queue.post(Entry("a", "x", "a2", origin="o"))
    queue.voice.safe = False  # the user started talking
    source.handles[0].ended.set()
    await settle(queue)
    assert source.log == [["a1"]] and queue.find("a", "a2").stage == "received"


@pytest.mark.asyncio
async def test_a_contradiction_cuts_our_own_audio_without_moved_on_or_attempts(monkeypatch):
    queue, source = talker_queue(contradicts=True)
    first = Entry("a", "x", "a1", "inicio", origin="o")
    await queue.post(first)
    await until_playing(queue)
    monkeypatch.setattr(proactive, "GRACE", 5)
    news = Entry("a", "x", "a2", "fin", origin="o")
    await queue.post(news)
    assert queue.handle.interrupted is True and news.cut
    await asyncio.wait_for(until_playing(queue, 2), 1)  # delivered at once, no 5 s grace
    assert source.log == [["a1"], ["a2"]]
    assert first.attempts == 0 and first not in queue.entries
    assert ("a1", "dropped", "merged") in [
        (c.args[1]["key"], c.args[1]["stage"], c.args[1].get("reason"))
        for c in queue.emit.call_args_list
    ]
    assert news.text == "inicio\nfin"  # what is still valid moved into the new one


@pytest.mark.asyncio
async def test_an_obsolete_entry_is_superseded_by_the_cut():
    from eurus.application.mailbox import Merge

    class Obsolete(Talker):
        def merge(self, old, new):
            return Merge(new, obsolete=True)

    queue = ProactiveQueue(Voice(), AsyncMock(), Obsolete(contradicts=True))
    await queue.post(Entry("a", "x", "a1", "inicio", origin="o"))
    await until_playing(queue)
    news = Entry("a", "x", "a2", "fin", origin="o")
    await queue.post(news)
    await until_playing(queue, 2)
    assert news.text == "fin"
    assert [c.args[1].get("reason") for c in queue.emit.call_args_list][-3:].count("superseded")


@pytest.mark.asyncio
async def test_no_cut_during_a_tool_step_the_new_entry_continues():
    queue, source = talker_queue(contradicts=True, cuttable=False)
    await queue.post(Entry("a", "x", "a1", origin="o"))
    await until_playing(queue)
    news = Entry("a", "x", "a2", origin="o")
    await queue.post(news)
    assert queue.handle.interrupted is False and news.continues and not news.cut


@pytest.mark.asyncio
async def test_a_cut_requested_while_deliver_prepares_is_applied_to_the_handle():
    class Slow(Talker):
        async def deliver(self, batch):
            await queue.post(Entry("a", "x", "a2", "fin", origin="o"))
            return await super().deliver(batch)

    queue = ProactiveQueue(Voice(), AsyncMock(), Slow(contradicts=True))
    await queue.post(Entry("a", "x", "a1", "inicio", origin="o"))
    await asyncio.wait_for(until_playing(queue, 2), 1)
    assert queue.source("a").handles[0].interrupted


@pytest.mark.asyncio
async def test_other_origin_or_no_playing_never_touches_what_sounds_and_waits_merged():
    queue, source = talker_queue(contradicts=True)
    await queue.post(Entry("a", "x", "a1", origin="o"))
    await until_playing(queue)
    other = Entry("a", "x", "b1", "uno", origin="p", subject="s")
    again = Entry("a", "x", "b2", "dos", origin="p", subject="s")
    await queue.post(other)
    await queue.post(again)  # merges with the one that waits, not with what plays
    assert queue.handle.interrupted is False
    assert not other.continues and not other.cut and not again.continues
    assert [e.text for e in queue.entries if e.key == "b2"] == ["uno\ndos"]
    source.handles[0].ended.set()
    await asyncio.wait_for(until_playing(queue, 2), 1)
    source.handles[1].ended.set()
    await settle(queue)
    assert source.log == [["a1"], ["b2"]]  # said after, as one notice


@pytest.mark.asyncio
async def test_nothing_playing_means_a_reply_to_the_user_is_never_cut():
    queue, source = talker_queue(contradicts=True)
    queue.voice.safe = False  # Eurus is answering the user: the queue plays nothing
    await queue.post(Entry("a", "x", "a1", origin="o"))
    await queue.post(Entry("a", "x", "a2", origin="o"))
    assert queue.handle is None and len(queue.entries) == 1


# -- focus and format --------------------------------------------------------------------------


class Named(Source):
    def __init__(self, open_=()):
        self.open = set(open_)

    def topic(self, entry):
        return "arregla el login"

    def name(self, entry):
        return "eurus-agent · claude"

    def bridged(self):
        return {"bridged"} if True else set()

    def open_subjects(self):
        return self.open


def test_line_formats_by_focus_and_presentation_and_reset():
    queue = ProactiveQueue(Voice(), AsyncMock(), Named(open_={"s1", "s2"}))
    entry = Entry("n", "task", "k", "corregido, los tests pasan", subject="s1")
    first = queue.line(entry)
    assert first == (
        "[notification] sobre «arregla el login» (eurus-agent · claude): corregido, los tests pasan"
    )
    queue.presented.add("s1")  # already named, not in focus
    assert queue.line(entry) == (
        "[notification] sobre «arregla el login»: corregido, los tests pasan"
    )
    queue.touch("s1")  # the user just addressed it: in focus
    assert queue.line(entry) == "[notification] corregido, los tests pasan"
    queue.focus = ("s1", queue.focus[1] - queue.focus_window - 1)  # focus expired
    assert queue.line(entry).startswith("[notification] sobre «arregla el login»:")
    bridged = Entry("n", "task", "k2", "hola", subject="bridged")
    assert queue.line(bridged) == "[notification] hola"
    queue.sources["n"] = Named(open_={"only"})
    assert queue.line(Entry("n", "task", "k3", "ok", subject="only")) == "[notification] ok"


@pytest.mark.asyncio
async def test_delivery_marks_subjects_presented_and_reset_context_forgets():
    queue, source = talker_queue()
    queue.touch("s0")
    await queue.post(Entry("a", "x", "a1", subject="s1"))
    await until_playing(queue)
    assert {"s0", "s1"} <= queue.presented
    await queue.clear()
    assert queue.focus is None and queue.presented == set()


@pytest.mark.asyncio
async def test_a_question_of_eurus_holds_the_queue_until_the_user_speaks_or_the_wait_ends():
    log = []
    queue = make(log)
    queue.answer_wait = 0.05
    queue.on_reply("Listo. ¿Lo publico?\n```eurus-card\n{}\n```")
    await queue.post(Entry("a", "x", "a1"))
    await settle(queue)
    assert log == []  # Eurus asked: nothing is said yet
    await asyncio.sleep(0.08)  # the wait ran out unanswered: said, with the reminder
    await settle(queue)
    assert log == [["a1"]]
    queue.on_reply("¿Y esto?")
    entry = Entry("a", "x", "a2")
    await queue.post(entry)
    await settle(queue)
    queue.on_user_turn()  # they answered: the wait is over
    queue.on_reply("Hecho.")
    queue.on_listening()
    await settle(queue)
    assert log == [["a1"], ["a2"]] and not entry.overdue


@pytest.mark.asyncio
async def test_a_digest_is_never_spoken_and_leaves_when_the_brain_takes_it():
    log = []
    queue = make(log)
    queue.mailbox.defaults = {"a": {"kinds": {"progress": {"priority": "digest"}}}}
    await queue.post(Entry("a", "progress", "d1", "va por la mitad"))
    await queue.post(Entry("a", "x", "a1"))
    await settle(queue)
    assert log == [["a1"]]
    assert queue.digest_lines() == ["va por la mitad"]
    await queue.take_digest()
    assert queue.entries == [] and queue.digest_lines() == []


@pytest.mark.asyncio
async def test_an_urgent_one_passes_the_wait_is_only_announced_and_stays_for_the_summary():
    log = []
    queue = make(log)
    queue.on_reply("¿Seguimos?")
    await queue.post(Entry("a", "x", "a1"))
    urgent = Entry("a", "x", "u1", "se cayó el servidor", priority="urgent")
    await queue.post(urgent)
    await settle(queue)
    assert log == [["u1"]]  # alone and first; the report still waits for the answer
    assert urgent.priority == "digest" and queue.digest_lines() == ["se cayó el servidor"]

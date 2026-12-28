"""An agent outside Eurus (Claude Code in a terminal) borrows the call: its text is spoken while
it writes it, and what the user answers goes back to it as text (docs/external-voice.md).

It rides on what the code-agent sessions already use: the proactive queue decides when it may
speak and an `AcpOutbox` keeps what the user says while the agent works. Nothing of it reaches
Eurus' model, history or wake state."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable

from loguru import logger

from eurus.adapters.livekit.acp_outbox import AcpOutbox, compose
from eurus.adapters.livekit.proactive import queue_for
from eurus.adapters.livekit.speech_stream import Speakable, SpeechStream, say_unwritten, unwritten
from eurus.application.bridge import addressed_to_assistant
from eurus.application.proactive import Entry, Source

SOURCE = "external"
ATTRIBUTE = "eurus.external"  # the agent's name while it holds the voice, "" without one
STATE_ATTRIBUTE = "eurus.external.state"  # listening | speaking | working, "" without one
LEASE = 90.0  # seconds without news from the agent's MCP server (it renews every 30)
MAX_WAIT = 8.0  # one `listen` poll: under LiveKit's RPC timeout
TAIL = 15.0  # seconds the phrase cut by the end of voice mode may take to arrive
POLL_GAP = 2.0  # between two polls it still counts as listening
TERMINAL_ONLY = ("AskUserQuestion", "ExitPlanMode")  # more than a yes or a no
FALLBACK_PENDING = "Hay algo pendiente de aprobar en la terminal."  # the model wrote nothing


class Approval:
    """A permission the agent is waiting for; its terminal shows it too."""

    def __init__(self, id: str, what: str) -> None:
        self.id, self.what = id, what
        self.asked: Entry | None = None  # the question, once it is written
        self.sounded = False  # nobody approves what they have not been asked
        self.words: list[str] = []
        self.verdict = asyncio.get_running_loop().create_future()
        self.task: asyncio.Task | None = None  # writing the question, or reading the answer
        self.expiry: asyncio.TimerHandle | None = None


class ExternalVoice(Source):
    quiet = True

    def __init__(self, runtime, voice, publish, judge=None) -> None:
        self.judge = judge  # VoiceJudge: whether some words cut the running command
        self.runtime, self.voice, self.publish = runtime, voice, publish
        self.queue = queue_for(runtime)
        self.queue.sources[SOURCE] = self
        self.queue.held = lambda source: source != SOURCE and self.listening
        self.blocked: Callable[[], str | None] = lambda: None  # why the user cannot be heard
        self.holder: str | None = None
        self._lease: asyncio.TimerHandle | None = None
        self._tail_until = 0.0
        self._reset()

    def _reset(self) -> None:
        self.turns = 0
        self.outbox = AcpOutbox(_silent, lambda payload, _: payload, lambda: self.turns)
        self.arrived = asyncio.Event()
        self.spoke = asyncio.Event()
        self.listen_until = 0.0
        self.stream: SpeechStream | None = None
        self.speakable = Speakable()
        self.approval: Approval | None = None
        self.last = ""  # the user's last words: the language to talk to them in
        self.cut = False  # the user interrupted: the rest of that answer is not spoken
        self.seq = getattr(self, "seq", 0)
        self.name, self.sounding, self.shown = "", False, ""

    def _show(self) -> None:
        """What the client's label says: whether it is the user's turn to talk."""
        state = "speaking" if self.sounding else "listening" if self.listening else "working"
        if self.holder is not None and state != self.shown:
            self.shown = state
            self._publishing = asyncio.create_task(self.publish(self.name, state))

    # -- who holds the voice ----------------------------------------------------------------------

    async def open(self, client: str, name: str) -> str:
        if self.holder not in (None, client):
            return "busy"
        if getattr(self.runtime.session, "stt", None) is None:
            return "unsupported"  # realtime: no turn hook to borrow
        if self.runtime.state.interaction_mode != "voice":
            return "text_mode"
        if self.holder is None:
            self.holder, self.name = client, name
            logger.info("Voz externa | abierta | {}", name)
            self._show()
            if self.judge is not None:  # an ACP brain takes seconds to open: not on the first use
                self._warming = asyncio.create_task(self.judge.warm())
        self.renew()
        return "open"

    def renew(self) -> None:
        if self._lease is not None:
            self._lease.cancel()
        loop = asyncio.get_running_loop()
        self._lease = loop.call_later(LEASE, lambda: loop.create_task(self.close()))

    async def close(self) -> None:
        if self._lease is not None:
            self._lease.cancel()
            self._lease = None
        if self.holder is None:
            return
        self.holder = None
        if self.runtime.session.user_state == "speaking":  # it was for the agent, not for Eurus
            self._tail_until = time.monotonic() + TAIL
        self._end_approval()
        self._forget_speech()
        self._reset()
        logger.info("Voz externa | cerrada")
        await self.publish("", "")
        self.queue.poke()
        if self.judge is not None:
            self._warming = asyncio.create_task(self.judge.close())

    # -- speaking ------------------------------------------------------------------------------

    @property
    def unwritten(self) -> bool:
        """The speech this task plays is the agent's: heard, never in Eurus' transcript."""
        return unwritten.get()

    def _say(self, text):
        return say_unwritten(self.runtime.session, text)

    async def say(self, text: str, final: bool = True) -> str:
        """More text of the message in progress; `final` ends it."""
        self._end_approval()  # it goes on: answered in its terminal
        self.speakable.new_line()
        spoken = self.speakable.feed(text)
        if final:
            self.speakable = Speakable()
        if self.cut or self.outbox.pending(self.holder):  # the user spoke after this was thought
            return "interrupted"
        if spoken:
            if self.stream is None or self.stream.closed:
                self.stream = SpeechStream()
                self.stream.push(spoken)
                self.seq += 1
                # `continues`: no grace, the user is waiting for this answer.
                entry = Entry(
                    SOURCE, "speech", f"s{self.seq}", spoken, data=self.stream, continues=True
                )
                await self.queue.post(entry)
            else:
                self.stream.push(spoken)
        if final and self.stream is not None:
            self.stream.close()
        return "speaking"

    async def deliver(self, batch: list[Entry]):
        async def read():
            for entry in batch:
                async for chunk in entry.data.read():
                    yield chunk

        try:
            handle = self._say(read())
        except RuntimeError as exc:  # the session is closing
            logger.warning("Voz externa | no se dijo | {}", exc)
            return None
        self.sounding = True
        self._show()
        # Answering over the question is not cutting what the agent says.
        asked = self.approval is not None and self.approval.asked in batch
        if asked:
            self.approval.sounded = True
        handle.add_done_callback(lambda handle: self._played(handle, asked))
        return handle, True  # what the user cut is never read again

    def _played(self, handle, asked: bool) -> None:
        self.sounding = False
        self._show()
        if handle.interrupted and self.holder is not None and not asked:
            self.cut = True
            self._forget_speech()

    def _forget_speech(self) -> None:
        if self.stream is not None:
            self.stream.close()
        question = self.approval and self.approval.asked
        for entry in [e for e in self.queue.entries if e.source == SOURCE and not e.playing]:
            if entry is not question:
                self.queue.mailbox.remove(entry)

    # -- listening ---------------------------------------------------------------------------------

    @property
    def listening(self) -> bool:
        return self.holder is not None and time.monotonic() < self.listen_until

    def takes(self, text: str) -> bool:
        """The same rule as the bridge: everything goes to the agent but a turn that starts by
        naming Eurus, or the answer to something Eurus itself just asked."""
        if self.holder is None and time.monotonic() >= self._tail_until:
            return False
        asked = (*self.voice.pending.values(), *self.voice.questions.open.waiting())
        if self.holder is not None and not self.listening and any(q.asked for q in asked):
            return False
        cfg = self.voice.cfg
        return (
            addressed_to_assistant(text, cfg["name"], cfg["aliases"], cfg["fuzzy_threshold"])
            is None
        )

    async def heard(self, text: str) -> None:
        if self.holder is None:  # voice mode ended mid-phrase: nobody gets it
            self._tail_until = 0.0
            return
        self.turns += 1
        self.last = text
        if self.approval is not None and self.approval.sounded:
            self._answered(self.approval, text)
            return
        working = not self.listening
        await self.outbox.add(self.holder, text)
        if working:
            self.spoke.set()
        self.arrived.set()

    async def take(self) -> dict:
        """What the user said while the agent works, for it to decide between two steps."""
        entries = await self.outbox.due(self.holder)
        if not entries:
            return {"ok": True, "code": "silence"}
        text = compose([e.text for e in entries])
        await self.outbox.delivered(entries, text, None)
        self.spoke.clear()
        return {"ok": True, "code": "heard", "text": text}

    async def watch(self, wait: float) -> dict:
        """`said`, at once, with what the user says while the agent works: whoever can hold its
        command judges whether to cut it. The words still reach the agent (`take`, `listen`)."""
        try:
            await asyncio.wait_for(self.spoke.wait(), min(max(wait, 0.0), MAX_WAIT))
        except TimeoutError:
            return {"ok": True, "code": "open"}
        text = "\n".join(e.text for e in self.outbox.pending(self.holder))
        self.spoke.clear()
        return {"ok": True, "code": "said", "text": text}

    async def listen(self, wait: float) -> dict:
        """What the user said (all that waited, as one message), or `silence` after `wait`."""
        reason = self.blocked()
        if reason is not None:
            return {"ok": False, "code": reason}
        wait = min(max(wait, 0.0), MAX_WAIT)
        self._end_approval()
        if self.stream is not None:
            self.stream.close()
        holder = self.holder
        self.cut = False  # it asks again: what it says from here on is a new answer
        self._listen_for(wait + POLL_GAP)
        entries = await self.outbox.due(holder)
        if not entries:
            self.arrived.clear()
            try:
                await asyncio.wait_for(self.arrived.wait(), wait)
            except TimeoutError:
                return {"ok": True, "code": "silence", "speaking": self._speaking()}
            if self.holder != holder:
                return {"ok": False, "code": "closed"}
            entries = await self.outbox.due(holder)
        # ponytail: a poll the client gave up on loses its text; ask for an ack if it happens.
        text = compose([e.text for e in entries])
        await self.outbox.delivered(entries, text, None)
        self.cut = False  # also for a cut that came while it listened
        self.spoke.clear()
        self._listen_for(0)
        return {"ok": True, "code": "heard", "text": text}

    # -- permissions -------------------------------------------------------------------------------

    async def permission(self, id: str, tool: str, what: str, wait: float) -> dict:
        """One poll of the agent's hook while its terminal shows the same permission: `asking`,
        `allow`, `deny` with the user's words, or `terminal` when only the terminal can answer."""
        asking = {"ok": True, "code": "asking"}
        wait = min(max(wait, 0.0), MAX_WAIT)
        now = self.approval
        if now is not None and now.id != id:  # one at a time; it is polled again
            await asyncio.sleep(wait)
            return asking
        if now is None:
            now = self.approval = Approval(id, f"Tool: {tool}\n{what}")
            if self.stream is not None:
                self.stream.close()  # what it was saying ends here
            told = tool in TERMINAL_ONLY or self.blocked() is not None
            now.task = asyncio.create_task(self._ask(now, told))
        if now.expiry is not None:
            now.expiry.cancel()
        # The polls stop when it is answered in the terminal.
        loop = asyncio.get_running_loop()
        now.expiry = loop.call_later(wait + POLL_GAP, self._end_approval, now)
        if now.asked is not None:
            self._listen_for(wait + POLL_GAP)
        try:
            verdict = await asyncio.wait_for(asyncio.shield(now.verdict), wait)
        except TimeoutError:
            return asking
        self._end_approval(now)
        return {"ok": True, **verdict}

    async def _ask(self, now: Approval, told: bool) -> None:
        text = ""
        if self.judge is not None:
            kind, last = "TELL" if told else "ASK", self.last or "(none yet)"
            text = await self.judge.ask(f"{kind}\n{now.what}\nUser's last words: {last}")
        if self.approval is not now:
            return
        told = told or not text
        text = text or FALLBACK_PENDING
        stream = SpeechStream(text)
        stream.close()
        self.seq += 1
        entry = Entry(SOURCE, "speech", f"s{self.seq}", text, data=stream, continues=True)
        if told:
            now.verdict.set_result({"code": "terminal"})
        else:
            now.asked = entry
            self._listen_for(MAX_WAIT)
        logger.info("Voz externa | permiso {}", "avisado" if told else "preguntado")
        await self.queue.post(entry)

    def _answered(self, now: Approval, text: str) -> None:
        """A new phrase cancels the reading of the one before: all are read, the last one rules."""
        now.words.append(text)
        now.task.cancel()
        now.task = asyncio.create_task(self._read_answer(now))

    async def _read_answer(self, now: Approval) -> None:
        said = "\n".join(now.words)
        verdict = await self.judge.ask(f"REPLY\n{now.what}\nUser says:\n{said}")
        if self.approval is not now or now.verdict.done():
            return
        logger.info("Voz externa | permiso | {}", verdict[:20] or "sin veredicto")
        if verdict.startswith("YES"):
            now.verdict.set_result({"code": "allow"})
        elif verdict.startswith("NO"):
            now.verdict.set_result({"code": "deny", "text": said})
        elif verdict:  # not about it: the agent reads it later, the permission stays
            now.words.clear()
            await self.outbox.add(self.holder, said)

    def _end_approval(self, now: Approval | None = None) -> None:
        """Answered, here or in the terminal: it is not asked any more."""
        if self.approval is None or now not in (None, self.approval):
            return
        now, self.approval = self.approval, None
        now.expiry and now.expiry.cancel()
        if now.task is not asyncio.current_task():
            now.task.cancel()
        if now.asked is not None:
            if now.asked in self.queue.entries and not now.asked.playing:
                self.queue.mailbox.remove(now.asked)
            self._listen_for(0)

    def _listen_for(self, seconds: float) -> None:
        """Eurus' notices wait meanwhile; they go once it stops listening."""
        self.listen_until = time.monotonic() + seconds
        self._show()
        asyncio.get_running_loop().call_later(seconds + 0.05, self._listen_over)

    def _listen_over(self) -> None:
        if not self.listening:
            self._show()
            self.queue.poke()

    def _speaking(self) -> bool:
        """Someone still talks, so the silence has not started."""
        return self.runtime.session.user_state == "speaking" or any(
            e.source == SOURCE for e in self.queue.entries
        )


async def _silent(kind: str, payload: dict) -> None:
    """Its queue is not an event of Eurus' conversation."""


def register(participant, runtime, voice, judge=None) -> ExternalVoice:
    async def publish(name: str, state: str) -> None:
        try:
            await participant.set_attributes({ATTRIBUTE: name, STATE_ATTRIBUTE: state})
        except Exception as exc:
            logger.warning("Attribute {} not published | {}", ATTRIBUTE, exc)

    external = ExternalVoice(runtime, voice, publish, judge)
    runtime.agent.external = external

    async def rpc(data) -> str:
        p = json.loads(data.payload or "{}")
        op, client = p.get("op"), str(p.get("client") or "")
        if op == "open" and client:
            code = await external.open(client, str(p.get("name") or "un agente"))
            return json.dumps({"ok": code == "open", "code": code})
        if external.holder is None or external.holder != client:
            return json.dumps({"ok": False, "code": "closed"})
        external.renew()
        if op == "listen":
            return json.dumps(await external.listen(float(p.get("wait") or 0)), ensure_ascii=False)
        if op == "watch":
            return json.dumps(await external.watch(float(p.get("wait") or 0)), ensure_ascii=False)
        if op == "judge":
            said, command = str(p.get("text") or ""), str(p.get("command") or "")
            if external.judge is None:
                return json.dumps({"ok": True, "code": "keep"})
            if not said:  # the command ended: nothing left to decide
                external.judge.cancel()
                return json.dumps({"ok": True, "code": "keep"})
            cut = await external.judge.cuts(said, command)
            return json.dumps({"ok": True, "code": "cut" if cut else "keep"})
        if op == "permission":
            id, tool, what = (str(p.get(k) or "") for k in ("id", "tool", "input"))
            answer = await external.permission(id, tool, what[:2000], float(p.get("wait") or 0))
            return json.dumps(answer, ensure_ascii=False)
        if op == "take":
            return json.dumps(await external.take(), ensure_ascii=False)
        code = "unknown_op"
        if op == "renew":
            code = "open"
        elif op == "say":
            code = await external.say(str(p.get("text") or ""), p.get("final") is not False)
        elif op == "close":
            await external.close()
            code = "closed"
        return json.dumps({"ok": code not in ("unknown_op", "interrupted"), "code": code})

    participant.register_rpc_method("externalVoice", rpc)
    return external

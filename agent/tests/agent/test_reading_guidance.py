from types import SimpleNamespace

import pytest
from livekit.agents import StopResponse
from livekit.agents.llm import ToolContext

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.prompts import build_instructions
from eurus.tools.reading_tool import Reader, Source

OPTS = {"max_file_mb": 5, "lead_seconds": 1, "resume_delay_seconds": 1, "auto_resume": True}
SECRET = "zafiro"


class StubReader(Reader):
    """A Reader whose playback is switched off: the tool surface without audio."""

    def __init__(self):
        voice = SimpleNamespace(read_audio=None)
        output = SimpleNamespace(audio=object(), audio_enabled=True)
        super().__init__(SimpleNamespace(tts=voice, output=output), OPTS)
        self.started = []

    async def _run(self):
        pass

    async def start(self, source, offset=0):
        self.started.append(source)
        self.source, self.offset, self.state = source, offset, "reading"
        return self.status()


def _agent(tmp_path, reader=None):
    files = {"roots": [str(tmp_path)], "max_file_mb": 20, "max_image_side": 100}
    return EurusVoiceAgent(files=files, reader=reader)


def test_guidance_and_tool_exist_only_with_a_reader(tmp_path):
    prompt = build_instructions(contexts={"reading"})
    for rule in (
        "never read a document",
        "wait for a yes",
        "client_content_show",
        "never by fixed",
        "`pause`",
        "`continue`",
        "`stop`",
        "resumes by itself",
        "in your own words",
        "code agent",
    ):
        assert rule in prompt, rule
    assert "## Reading aloud" not in build_instructions()
    assert "## Reading aloud" in build_instructions(contexts={"pdf"})  # a PDF is read aloud too
    # Realtime or a cloud synthesizer: bootstrap builds no reader and the tool is absent.
    assert "reading" not in ToolContext(_agent(tmp_path).base_tools).function_tools
    agent = _agent(tmp_path, StubReader())
    assert "reading" in ToolContext(agent.base_tools).function_tools  # a candidate...
    assert "reading" not in ToolContext(agent.tools).function_tools  # ...behind its context


@pytest.mark.asyncio
async def test_no_tool_result_carries_document_text(tmp_path):
    file = tmp_path / "libro.md"
    file.write_text(f"Érase una vez un {SECRET}. Fin.", encoding="utf-8")
    reader = StubReader()
    agent = _agent(tmp_path, reader)
    results = [await agent._reading("start", str(file), None)]
    assert reader.started[0].text.count(SECRET) == 1 and "libro.md" in results[0]
    for action in ("status", "pause", "continue", "status", "stop", "continue", "status"):
        results.append(await agent._reading(action, None, None))
    assert all(SECRET not in result for result in results)
    assert results[2].startswith("paused:") and results[-1] == "idle: no reading"


@pytest.mark.asyncio
async def test_start_rejections_are_legible_and_open_nothing(tmp_path):
    reader = StubReader()
    agent = _agent(tmp_path, reader)
    assert "path is required" in await agent._reading("start", None, None)
    assert "outside" in await agent._reading("start", "/etc/hosts", None)
    pdf = tmp_path / "informe.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert "viewer" in await agent._reading("start", str(pdf), None)  # no client with viewer
    opened = []

    async def pdf_source(path, page):
        opened.append((path, page))
        return Source("informe.pdf", "Texto.")

    agent.pdf_source = pdf_source
    assert "informe.pdf" in await agent._reading("start", str(pdf), 3)
    assert opened == [(str(pdf), 3)]
    assert "outside" in await agent._reading("start", "/etc/fuera.pdf", None)
    assert len(reader.started) == 1


@pytest.mark.asyncio
async def test_turns_never_carry_the_reading_state(tmp_path):
    reader = StubReader()
    agent = _agent(tmp_path, reader)

    async def turn():
        message = SimpleNamespace(content=["¿qué hora es?"], text_content="¿qué hora es?")
        await agent.on_user_turn_completed(None, message)
        return message.content

    assert await turn() == ["¿qué hora es?"]  # idle
    await reader.start(Source("libro.md", f"Un {SECRET}. " * 50), offset=140)
    reader.state = "interrupted"
    assert await turn() == ["¿qué hora es?"]  # `reading status` when the model needs it
    reader.state = "done"
    assert await turn() == ["¿qué hora es?"]

    # A turn routed to a code agent skips the model.
    reader.state = "paused"
    agent.acp = SimpleNamespace(route_turn=lambda text: _none())
    with pytest.raises(StopResponse):
        await turn()


async def _none():
    return None

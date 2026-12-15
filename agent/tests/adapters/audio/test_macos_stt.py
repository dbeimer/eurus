import asyncio
import json
import os
import stat
import sys
from array import array

import pytest
from livekit import rtc
from livekit.agents import APIConnectionError, stt

from eurus.adapters.audio import macos_stt
from eurus.adapters.audio.macos_stt import MacosSTT

FAKE = """#!{python}
import json, os, struct, sys
open(os.environ["FAKE_ARGV"], "w").write(json.dumps(sys.argv[1:]))
if os.environ.get("FAKE_MODE") == "boot-fail":
    sys.stderr.write("Sin permiso de micrófono: actívalo\\n"); sys.stderr.flush(); sys.exit(1)
sys.stderr.write("Escuchando…\\n"); sys.stderr.flush()
inp, out = sys.stdin.buffer, sys.stdout
while True:
    head = inp.read(4)
    if len(head) < 4:
        break
    (n,) = struct.unpack("<I", head)
    data = inp.read(n)
    with open(os.environ["FAKE_LOG"], "a") as log:
        log.write(f"{{n}}\\n")
    if n:
        out.write(json.dumps({{"text": " hola", "final": False}}) + "\\n")
    elif os.environ.get("FAKE_MODE") != "no-final":
        out.write(json.dumps({{"text": " hola mundo", "final": True}}) + "\\n")
    out.flush()
"""


@pytest.fixture
def helper(tmp_path, monkeypatch):
    binary = tmp_path / "stt-helper"
    binary.write_text(FAKE.format(python=sys.executable))
    binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("FAKE_ARGV", str(tmp_path / "argv.json"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log.txt"))
    memory = tmp_path / "VOCABULARY.md"
    monkeypatch.setattr(
        "eurus.adapters.audio.mlx_whisper.MEMORY_DIR", tmp_path
    )  # VOCABULARY.md lives here
    return {
        "binary": str(binary),
        "argv": lambda: json.loads((tmp_path / "argv.json").read_text()),
        "log": lambda: (tmp_path / "log.txt").read_text().split(),
        "vocab": memory,
    }


def frame(rate=16000, channels=1):
    samples = array("h", [1000, 3000] if channels == 2 else [2000]) * (rate // 10)
    return rtc.AudioFrame(samples.tobytes(), rate, channels, rate // 10)


@pytest.mark.asyncio
async def test_vocabulary_is_merged_without_duplicates(helper):
    helper["vocab"].write_text("# V\n- Acme\n- Next.js\n")
    engine = MacosSTT(binary_path=helper["binary"], vocabulary=["Next.js", "Eurus"])
    await engine.load()
    argv = helper["argv"]()
    assert argv[:3] == ["--stdin", "--locale", "es-MX"]
    assert argv[argv.index("--vocab") + 1] == "Next.js\nEurus\nAcme"
    await engine.aclose()


@pytest.mark.asyncio
async def test_transcriber_ignores_vocabulary_with_warning(helper, monkeypatch):
    warnings = []
    monkeypatch.setattr(macos_stt.logger, "warning", lambda *a: warnings.append(a))
    engine = MacosSTT(binary_path=helper["binary"], model="transcriber", vocabulary=["Eurus"])
    await engine.load()
    assert "--vocab" not in helper["argv"]()
    assert len(warnings) == 1
    await engine.aclose()


@pytest.mark.asyncio
async def test_partials_final_flush_and_stereo_48k_become_mono_16k(helper):
    engine = MacosSTT(binary_path=helper["binary"])
    await engine.load()
    async with engine.stream() as stream:
        stream.push_frame(frame(48000, 2))
        first = await asyncio.wait_for(anext(stream), 5)
        assert first.type == stt.SpeechEventType.INTERIM_TRANSCRIPT
        assert first.alternatives[0].text == "hola"
        stream.flush()
        events = [await asyncio.wait_for(anext(stream), 5) for _ in range(3)]
        kinds = [e.type for e in events]
        assert stt.SpeechEventType.FINAL_TRANSCRIPT in kinds
        assert kinds[-1] == stt.SpeechEventType.END_OF_SPEECH
        final = next(e for e in events if e.type == stt.SpeechEventType.FINAL_TRANSCRIPT)
        assert final.alternatives[0].text == "hola mundo"
        stream.end_input()
    sizes = [int(n) for n in helper["log"]()]
    assert 0 in sizes  # flush sent a zero-length frame
    audio = sum(sizes) // 2  # samples of 100 ms at 16 kHz mono (resampler tail may add some)
    assert 1500 <= audio <= 1700
    await engine.aclose()


@pytest.mark.asyncio
async def test_missing_final_falls_back_to_last_partial(helper, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "no-final")
    monkeypatch.setattr(macos_stt, "FINAL_WAIT", 0.2)
    engine = MacosSTT(binary_path=helper["binary"])
    await engine.load()
    async with engine.stream() as stream:
        stream.push_frame(frame())
        await asyncio.wait_for(anext(stream), 5)
        stream.flush()
        final = await asyncio.wait_for(anext(stream), 5)
        assert final.type == stt.SpeechEventType.FINAL_TRANSCRIPT
        assert final.alternatives[0].text == "hola"
    await engine.aclose()


@pytest.mark.asyncio
async def test_pending_audio_is_bounded(helper):
    engine = MacosSTT(binary_path=helper["binary"])
    await engine.load()
    stream = engine.stream()
    with pytest.raises(APIConnectionError, match="5 segundos"):
        for _ in range(60):
            stream.push_frame(frame())
    await stream.aclose()
    await engine.aclose()


@pytest.mark.asyncio
async def test_missing_binary_is_actionable(tmp_path):
    engine = MacosSTT(binary_path=str(tmp_path / "nope"))
    with pytest.raises(RuntimeError, match="build.sh"):
        await engine.load()


@pytest.mark.asyncio
async def test_permission_error_comes_from_helper_stderr(helper, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "boot-fail")
    engine = MacosSTT(binary_path=helper["binary"])
    with pytest.raises(RuntimeError, match="Sin permiso de micrófono"):
        await engine.load()
    assert engine._process is None


@pytest.mark.asyncio
async def test_close_kills_the_process(helper):
    engine = MacosSTT(binary_path=helper["binary"])
    await engine.load()
    process = engine._process
    await engine.aclose()
    assert process.returncode is not None
    with pytest.raises(RuntimeError):
        engine.stream()
    assert os.path.exists(helper["binary"])


@pytest.mark.asyncio
async def test_flush_without_new_speech_sends_no_close(helper):
    engine = MacosSTT(binary_path=helper["binary"])
    await engine.load()
    async with engine.stream() as stream:
        stream.flush()
        stream.end_input()
    with pytest.raises(FileNotFoundError):  # the helper never got a frame, not even a close
        helper["log"]()
    await engine.aclose()


@pytest.mark.asyncio
async def test_dead_helper_is_restarted_by_the_next_stream(helper):
    engine = MacosSTT(binary_path=helper["binary"])
    await engine.load()
    first = engine._process
    first.kill()
    await first.wait()
    async with engine.stream() as stream:
        stream.push_frame(frame())
        event = await asyncio.wait_for(anext(stream), 5)
        assert event.type == stt.SpeechEventType.INTERIM_TRANSCRIPT
    assert engine._process is not first and engine._process.returncode is None
    await engine.aclose()


@pytest.mark.asyncio
async def test_results_left_by_a_previous_stream_are_dropped(helper):
    engine = MacosSTT(binary_path=helper["binary"])
    await engine.load()
    engine._results.put_nowait(("viejo", True))
    async with engine.stream() as stream:
        stream.push_frame(frame())
        event = await asyncio.wait_for(anext(stream), 5)
        assert event.alternatives[0].text == "hola"
    await engine.aclose()

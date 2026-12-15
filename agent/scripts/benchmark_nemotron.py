"""Replay synthetic Spanish through the configured pipeline; never opens audio devices."""

import argparse
import asyncio
import json
import os
import re
import resource
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
import ptts
from livekit import rtc
from livekit.agents import Agent
from livekit.agents.utils import http_context
from livekit.agents.voice import io
from loguru import logger

from eurus.adapters.livekit.factory import create_session
from eurus.adapters.livekit.session import SessionRuntime
from eurus.config.settings import load_settings

PHRASES = [
    "Hola, ¿cómo estás?",
    "Quiero organizar mi agenda para mañana.",
    "Por favor, recuérdame comprar pan y leche.",
    "¿Cuál es la capital de Argentina?",
    "Necesito cancelar la reunión de esta tarde.",
    "María y José viajarán a Lima el próximo viernes.",
    "El presupuesto es de quince dólares.",
    "La dirección es avenida Arequipa, número veinte.",
    "Primero revisa los mensajes. Después prepara un resumen.",
    "No borres el archivo, solamente cambia su nombre.",
    "¿Puedes explicarlo con un ejemplo sencillo?",
    "Tengo tres tareas pendientes y dos llamadas.",
    "El informe incluye los resultados de noviembre.",
    "Me gustaría practicar mi pronunciación en español.",
    "Busca una receta de arroz con verduras.",
    "Espera un momento. Todavía no he terminado.",
    "La contraseña de prueba contiene letras y números.",
    "Guarda el documento en la carpeta del proyecto.",
    "Aunque llueva, saldremos temprano para llegar a tiempo.",
    "Necesito comparar las opciones, revisar sus ventajas y decidir cuál funciona mejor.",
]


def word_errors(reference, hypothesis):
    ref, hyp = (re.findall(r"\w+", s.lower()) for s in (reference, hypothesis))
    row = list(range(len(hyp) + 1))
    for i, word in enumerate(ref, 1):
        new = [i]
        for j, other in enumerate(hyp, 1):
            new.append(min(new[-1] + 1, row[j] + 1, row[j - 1] + (word != other)))
        row = new
    return row[-1], len(ref)


class AudioInput(io.AudioInput):
    def __init__(self):
        super().__init__(label="synthetic benchmark")
        self.frames = asyncio.Queue()

    async def __anext__(self):
        return await self.frames.get()


class AudioOutput(io.AudioOutput):
    def __init__(self):
        super().__init__(
            label="benchmark sink", capabilities=io.AudioOutputCapabilities(pause=False)
        )
        self.first_audio = None
        self.finished = asyncio.Event()
        self.duration = 0

    async def capture_frame(self, frame):
        await super().capture_frame(frame)
        if self.first_audio is None and any(abs(s) > 128 for s in frame.data):
            self.first_audio = time.perf_counter()
        self.duration += frame.duration

    def flush(self):
        super().flush()
        self.on_playback_finished(playback_position=self.duration, interrupted=False)
        self.duration = 0
        self.finished.set()

    def clear_buffer(self):
        super().flush()
        self.on_playback_finished(playback_position=self.duration, interrupted=True)
        self.duration = 0
        self.finished.set()


def prepare_audio(directory, count):
    directory.mkdir(parents=True, exist_ok=True)
    engine = None
    for index, text in enumerate(PHRASES[:count]):
        path = directory / f"{index:02}.wav"
        if path.exists():
            continue
        if engine is None:
            engine = ptts.TTS(
                "hf://gradium/phonon-40m-multilingual", lang="es", device="cpu", quant="q8"
            )
        with engine.stream(text, voice="default") as audio:
            pcm = np.concatenate(list(audio))
        # Trim generated tail silence; append identical VAD silence during replay.
        active = np.flatnonzero(np.abs(pcm) > 0.004)
        assert len(active), "synthetic sample is silent"
        pcm = pcm[: active[-1] + 1]
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, engine.sample_rate, 0, "NONE", "not compressed"))
            output.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())
        print(f"prepared {index + 1}/{count}", flush=True)


async def inference_rtf(engine, pcm, rate):
    started = time.perf_counter()
    if engine.capabilities.streaming:
        async with engine.stream() as stream:

            async def feed():
                for offset in range(0, len(pcm), rate // 10 * 2):
                    block = pcm[offset : offset + rate // 10 * 2]
                    stream.push_frame(rtc.AudioFrame(block, rate, 1, len(block) // 2))
                    await asyncio.sleep(0)
                stream.end_input()

            task = asyncio.create_task(feed())
            try:
                async for _ in stream:
                    pass
                await task
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    else:
        await engine.recognize(rtc.AudioFrame(pcm, rate, 1, len(pcm) // 2))
    return (time.perf_counter() - started) / (len(pcm) / (rate * 2))


def memory_snapshot():
    processes = subprocess.check_output(["ps", "-axo", "pid=,rss=,command="], text=True)
    rss = 0
    for line in processes.splitlines():
        pid, size, command = line.strip().split(maxsplit=2)
        if int(pid) == os.getpid() or "nemo-speech-metal/bin/nemo-speech serve" in command:
            rss += int(size) * 1024
    return rss


async def evaluate(args):
    config = load_settings(environment=True).data
    config["pipeline"]["stt_provider"] = args.provider
    config["pipeline"]["nemotron"] = {"base_url": args.base_url}
    results = []
    target = args.directory / f"{args.provider}.json"
    async with http_context.open():
        started = time.perf_counter()
        session = await create_session(config, "pipeline")
        load_seconds = time.perf_counter() - started
        source, sink = AudioInput(), AudioOutput()
        session.input.audio, session.output.audio = source, sink
        runtime = SessionRuntime(session)
        current = {}

        def transcript(event):
            current.setdefault(
                "first_partial" if not event.is_final else "first_final", time.perf_counter()
            )
            if event.is_final:
                current["text"] = (current.get("text", "") + " " + event.transcript).strip()

        session.on("user_input_transcribed", transcript)
        try:
            await runtime.start(
                Agent(instructions="Responde a cada turno únicamente con: Entendido.")
            )
            for repetition in range(args.repetitions + 1):
                for index in range(args.limit if repetition else 1):
                    with wave.open(str(args.directory / f"{index:02}.wav")) as audio:
                        rate = audio.getframerate()
                        pcm = audio.readframes(audio.getnframes())
                    current.clear()
                    sink.finished.clear()
                    sink.first_audio = None
                    start = time.perf_counter()
                    block_size = rate // 50 * 2
                    # Pace against a fixed clock so per-frame scheduling does not accumulate.
                    for offset in range(0, len(pcm) + rate * 2, block_size):
                        block = (
                            pcm[offset : offset + block_size]
                            if offset < len(pcm)
                            else b"\0" * block_size
                        )
                        await source.frames.put(rtc.AudioFrame(block, rate, 1, len(block) // 2))
                        await asyncio.sleep(
                            max(0, start + (offset + len(block)) / (rate * 2) - time.perf_counter())
                        )
                    speech_end = start + len(pcm) / (rate * 2)
                    await asyncio.wait_for(sink.finished.wait(), 60)
                    if sink.first_audio is None or "first_final" not in current:
                        raise RuntimeError("turn completed without final transcript/audio")
                    record = {
                        "index": index,
                        "repetition": repetition,
                        "speech_seconds": len(pcm) / (rate * 2),
                        "text": current["text"],
                        "stt_seconds": current["first_final"] - speech_end,
                        "audio_seconds": sink.first_audio - speech_end,
                        "partial_seconds": current.get("first_partial", 0) - start
                        if "first_partial" in current
                        else None,
                        "word_errors": word_errors(PHRASES[index], current["text"]),
                        "python_peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                        "combined_rss_bytes": memory_snapshot(),
                        "rtf": await inference_rtf(session.stt, pcm, rate),
                    }
                    if repetition:
                        results.append(record)
                    target.write_text(
                        json.dumps(
                            {
                                "provider": args.provider,
                                "load_seconds": load_seconds,
                                "llm": config["pipeline"]["llm_model"],
                                "results": results,
                            },
                            ensure_ascii=False,
                            indent=2,
                        )
                        + "\n"
                    )
                    print(
                        f"{args.provider} {repetition}:{index + 1} "
                        f"stt={record['stt_seconds']:.3f}s audio={record['audio_seconds']:.3f}s",
                        flush=True,
                    )
                    await asyncio.sleep(0.1)
        finally:
            await runtime.aclose()
    print(subprocess.check_output(["memory_pressure", "-Q"], text=True), flush=True)


if __name__ == "__main__":
    assert word_errors("hola mundo", "hola") == (1, 2)
    assert word_errors("Hola, mundo.", "hola mundo") == (0, 2)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=["prepare", "mlx_whisper", "nemotron"])
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--directory", type=Path, default=Path("/private/tmp/eurus-stt-benchmark"))
    parser.add_argument("--limit", type=int, default=20, choices=range(1, 21))
    parser.add_argument("--repetitions", type=int, default=3, choices=range(1, 4))
    args = parser.parse_args()
    logger.remove()
    if args.provider == "prepare":
        prepare_audio(args.directory, args.limit)
    else:
        asyncio.run(evaluate(args))

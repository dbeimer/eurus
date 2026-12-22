"""¿Cuál suena antes: Phonon con ptts (CPU), con mlx en proceso (GPU) o con mlx-audio servidor?

uv run --group mlx-tts python scripts/benchmark_tts.py [--runs 3] [--rate 25]
    [--providers phonon phonon_mlx mlx_audio]

- phonon: tu PhononTTS con ptts en CPU, dentro del agente.
- phonon_mlx: el mismo PhononTTS con `runtime: mlx` (mlx-audio como librería, en la GPU).
- mlx_audio: el plugin OpenAI de LiveKit contra `mlx_audio.server --port 8000`, que hay que
  arrancar antes en otra terminal (ver docs/mlx-audio-tts.md).

Dos formas de medir, las dos con streaming:
- frase: la frase completa entra de una vez (`synthesize`); tiempo al primer audio y total.
- llm: las palabras llegan como de un LLM, a `rate` palabras por segundo, y el motor se usa
  como en una sesión de Eurus: Phonon con su propio stream; mlx-audio detrás del
  StreamAdapter de LiveKit, que corta por frases (igual que AgentSession). El tiempo al primer
  audio cuenta desde la primera palabra.

La primera síntesis de cada motor es calentamiento y no cuenta. Opciones: `pipeline.phonon` y
`pipeline.mlx_audio` de config.yaml (mlx-audio usa sus valores por defecto si falta).
Resultado: storage/tts-bench/results/compare.md y un WAV por frase y motor en
storage/tts-bench/audio/ para escucharlos.
"""

import argparse
import asyncio
import platform
import statistics
import time
import wave
from pathlib import Path

import yaml
from livekit.agents import tokenize, tts

from eurus.config.paths import project_path

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = ("phonon", "phonon_mlx", "mlx_audio")
AUDIO = ROOT / "storage/tts-bench/audio"
RESULT = ROOT / "storage/tts-bench/results/compare.md"
PHRASES = {
    "corta": "Listo, ya lo abrí.",
    "media": "Tienes dos reuniones esta tarde: con Luis a las tres y la revisión de Forjandi a las "
    "cinco.",
    "larga": "Revisé los tres repositorios y solo uno tiene la prueba rota. Falla porque el "
    "servidor de prueba no arranca a tiempo; si quieres, subo el tiempo de espera y lo vuelvo "
    "a correr para confirmar.",
}


async def build(name: str, pipeline: dict) -> tts.TTS:
    if name in ("phonon", "phonon_mlx"):
        from eurus.adapters.audio.phonon import PhononTTS

        options = dict(pipeline.get("phonon", {}))
        options.pop("streaming_interval", None)
        if name == "phonon_mlx":
            options |= {"runtime": "mlx", "model": "spanish", "language": "es"}
        else:
            options["runtime"] = "ptts"
        engine = PhononTTS(**options)
    else:
        from eurus.adapters.audio.mlx_audio import MlxAudioTTS

        engine = MlxAudioTTS(**pipeline.get("mlx_audio", {}))
    await engine.load()
    return engine


async def whole(engine: tts.TTS, text: str) -> tuple[float, float, list]:
    start, first, frames = time.perf_counter(), None, []
    async for event in engine.synthesize(text):
        first = first or time.perf_counter()
        frames.append(event.frame)
    return (first or time.perf_counter()) - start, time.perf_counter() - start, frames


async def like_llm(engine: tts.TTS, text: str, rate: float) -> tuple[float, float, list]:
    if not engine.capabilities.streaming:  # what AgentSession does with a non-streaming TTS
        engine = tts.StreamAdapter(
            tts=engine, sentence_tokenizer=tokenize.blingfire.SentenceTokenizer(retain_format=True)
        )
    stream = engine.stream()

    async def feed():
        for word in text.split():
            stream.push_text(word + " ")
            await asyncio.sleep(1 / rate)
        stream.end_input()

    start, first, frames = time.perf_counter(), None, []
    feeder = asyncio.create_task(feed())
    try:
        async for event in stream:
            first = first or time.perf_counter()
            frames.append(event.frame)
    finally:
        await feeder
        await stream.aclose()
    return (first or time.perf_counter()) - start, time.perf_counter() - start, frames


def seconds(frames: list) -> float:
    return sum(f.samples_per_channel / f.sample_rate for f in frames)


def save(path: Path, frames: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(frames[0].sample_rate if frames else 24000)
        out.writeframes(b"".join(bytes(f.data) for f in frames))


def ms(values: list[float]) -> str:
    return f"{statistics.median(values) * 1000:.0f}"


async def main(runs: int, rate: float, providers: list[str]) -> None:
    config = yaml.safe_load(project_path("eurus/config/config.yaml").read_text())
    pipeline = config.get("pipeline", {})
    rows = []
    for name in providers:
        started = time.perf_counter()
        engine = await build(name, pipeline)
        load = time.perf_counter() - started
        try:
            await whole(engine, "Hola, esto es calentamiento.")
            for label, text in PHRASES.items():
                for mode in ("frase", "llm"):
                    firsts, totals, audio = [], [], 0.0
                    for run in range(runs):
                        if mode == "frase":
                            first, total, frames = await whole(engine, text)
                        else:
                            first, total, frames = await like_llm(engine, text, rate)
                        firsts.append(first)
                        totals.append(total)
                        audio = seconds(frames)
                        if run == 0:
                            save(AUDIO / name / f"{label}-{mode}.wav", frames)
                    rows.append((name, label, mode, ms(firsts), ms(totals), audio))
                    print(
                        f"{name:9} {label:5} {mode:5} primer audio {ms(firsts)} ms, "
                        f"total {ms(totals)} ms, audio {audio:.1f} s"
                    )
        finally:
            await engine.aclose()
        print(f"{name}: carga {load:.1f} s")
        rows.append((name, "carga", "", f"{load * 1000:.0f}", "", 0.0))

    RESULT.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Phonon: ptts, mlx en proceso y mlx-audio servidor",
        "",
        f"Equipo: {platform.machine()}, macOS {platform.mac_ver()[0] or '?'}.",
        "",
        f"Mediana de {runs} corridas; llm a {rate:g} palabras/s. Tiempos en ms.",
        "",
        "| motor | frase | modo | primer audio | total | audio (s) |",
        "|---|---|---|---|---|---|",
        *(f"| {n} | {p} | {m} | {f} | {t} | {a:.1f} |" for n, p, m, f, t, a in rows),
    ]
    RESULT.write_text("\n".join(lines) + "\n")
    print(f"\nResultado: {RESULT}\nAudios: {AUDIO}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--rate", type=float, default=25.0, help="palabras por segundo (modo llm)")
    parser.add_argument(
        "--providers",
        nargs="+",
        choices=PROVIDERS,
        default=list(PROVIDERS),
    )
    args = parser.parse_args()
    asyncio.run(main(args.runs, args.rate, args.providers))

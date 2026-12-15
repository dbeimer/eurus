"""WhisperLiveKit (MLX) con el mismo audio que benchmark_whisper_interim.py.

No es dependencia de Eurus: se ejecuta con un entorno aparte, fuera del proyecto.

    uv venv /tmp/wlk-bench/.venv --python 3.12
    uv pip install --python /tmp/wlk-bench/.venv/bin/python "whisperlivekit[mlx-whisper]"
    /tmp/wlk-bench/.venv/bin/python scripts/benchmark_whisperlivekit.py [--policy simulstreaming]

Audio en tiempo real a trozos de 0.1 s. Mide el primer texto parcial (desde el inicio del
audio) y el texto final (desde el cierre de la frase, es decir, el fin del audio).
Primero corre benchmark_whisper_interim.py: genera los WAV en storage/stt-bench/audio/lengths.
Resultado: storage/stt-bench/results/whisperlivekit.md.
"""

import argparse
import asyncio
import statistics
import time
import wave
from pathlib import Path

from whisperlivekit import TestHarness

ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "storage/stt-bench/audio/lengths"
RESULT = ROOT / "storage/stt-bench/results/whisperlivekit.md"
GROUPS = ("corta", "mediana", "larga")


def pcm(path: Path) -> bytes:
    with wave.open(str(path)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
        return w.readframes(w.getnframes())


async def measure(options: dict, data: bytes) -> dict:
    first = None
    async with TestHarness(**options) as h:

        def seen(state):
            nonlocal first
            if first is None and state.text.strip():
                first = time.perf_counter()

        h.on_update(seen)
        start = time.perf_counter()
        await h.feed_pcm(data, speed=1.0, chunk_duration=0.1)
        closed = time.perf_counter()
        state = await h.finish(timeout=120)
        done = time.perf_counter()
    return {
        "final": done - closed,
        "first": (first - start) if first else float("nan"),
        "text": state.text,
    }


async def main(policy: str, runs: int) -> None:
    options = {"model_size": "small", "lan": "es", "backend": "mlx-whisper",
               "backend_policy": policy}
    clips = sorted(AUDIO.glob("*.wav"))
    await measure(options, pcm(clips[0]))  # load the model and pay Metal compilation
    rows = []
    for path in clips:
        group = path.stem.split("_")[0]
        data = pcm(path)
        seconds = len(data) / 32000
        for _ in range(runs):
            r = await measure(options, data)
            rows.append((group, seconds, r))
            print(f"{group:7} {seconds:5.1f}s | final {r['final']:.2f}s | "
                  f"primer parcial {r['first']:.2f}s | {r['text'][:60]!r}", flush=True)
    lines = [
        f"WhisperLiveKit `small`, MLX, política {policy}, {runs} pasada(s).",
        "",
        "| Longitud | Frases | Audio medio | Final tras el cierre | Primer parcial |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for group in GROUPS:
        g = [r for r in rows if r[0] == group]
        if not g:
            continue
        lines.append(
            f"| {group} | {len(g)} | {statistics.mean(r[1] for r in g):.1f} s "
            f"| {statistics.mean(r[2]['final'] for r in g):.2f} s "
            f"| {statistics.mean(r[2]['first'] for r in g):.2f} s |"
        )
    RESULT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--policy", default="simulstreaming")
    parser.add_argument("--runs", type=int, default=2)
    args = parser.parse_args()
    asyncio.run(main(args.policy, args.runs))

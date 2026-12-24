"""¿Retrasan los parciales el texto final de Whisper MLX? Mismo audio, dos formas.

uv run python scripts/benchmark_whisper_interim.py [--interval 1.0] [--runs 1]

- actual: la frase se cierra y entonces se transcribe entera (lo que hace Eurus hoy).
- parciales: mientras la frase suena en tiempo real, cada `interval` s de audio nuevo se
  transcribe lo acumulado si Whisper está libre; al cerrar, la transcripción final espera
  al parcial en curso (mismo candado que en Eurus) y luego transcribe la frase entera.

El cierre de la frase es el fin del audio: el silencio del VAD (min_silence_duration) es igual
en ambas formas y queda fuera. Audio: voz sintética de macOS, cacheada en
storage/stt-bench/audio/lengths. Resultado: storage/stt-bench/results/interim.md.
No toca el núcleo de voz: usa MlxWhisperSTT directamente con las opciones de config.yaml.
"""

import argparse
import asyncio
import statistics
import subprocess
import time
import wave
from pathlib import Path

import yaml
from livekit import rtc

from eurus.adapters.audio.mlx_whisper import MlxWhisperSTT
from eurus.config.paths import project_path

ROOT = Path(__file__).resolve().parents[1]
AUDIO = ROOT / "storage/stt-bench/audio/lengths"
RESULT = ROOT / "storage/stt-bench/results/interim.md"
VOICE = "Paulina (Enhanced)"
CHUNK = 0.1  # seconds per pushed frame, like a microphone feeding the VAD

PHRASES = {
    "corta": [
        "Eurus, ¿qué hora es en Lima?",
        "Abre una sesión en Acme.",
        "Mándale a Claude que corra los tests.",
    ],
    "mediana": [
        "Activa la ficha de TaskHub y dime qué tareas quedan pendientes para esta semana, "
        "sobre todo las que tienen que ver con el módulo de pagos y la integración con el banco.",
        "Necesito que revises por qué falla el login en Billify cuando el usuario entra desde "
        "el iPhone, porque en el navegador de escritorio funciona bien y no veo errores en el log.",
    ],
    "larga": [
        "Te cuento lo que pasó esta mañana con el despliegue. Subimos la nueva versión de "
        "Billify a producción a las nueve y todo parecía estar bien, pero a los veinte minutos "
        "empezaron a llegar quejas de clientes que no podían descargar sus facturas en PDF. "
        "Revisé los registros y vi que el servicio de generación de documentos se quedaba sin "
        "memoria cuando había más de cincuenta peticiones a la vez. "
        "Lo que quiero ahora es que abras una sesión en el repositorio, busques dónde se crea el "
        "PDF y me propongas una forma de hacerlo por partes, sin cargar todo el documento en "
        "memoria. También quiero que añadas una prueba que simule muchas descargas a la vez, para "
        "que no nos vuelva a pasar. Cuando termines, prepárame un resumen corto con los cambios "
        "y los riesgos, porque se lo tengo que explicar al cliente esta tarde.",
        "Quiero planificar la semana con calma. El lunes tengo la reunión con el equipo de "
        "TaskHub para revisar el tablero de citas, y antes de eso necesito tener listo el informe "
        "de rendimiento de noviembre con los tiempos de respuesta del servidor. El martes y el "
        "miércoles los quiero dedicar a Acme: hay que terminar la migración de la base de "
        "datos y probar que los clientes antiguos siguen pudiendo entrar. "
        "El jueves me gustaría avanzar con Eurus, sobre todo con la transcripción en streaming, "
        "y medir si los textos parciales ayudan de verdad o solo consumen la tarjeta gráfica. "
        "El viernes lo dejo libre para imprevistos y para escribir la documentación de todo lo "
        "que hayamos cambiado. Recuérdame también llamar al contador antes del jueves.",
    ],
}


def clip(group: str, i: int, text: str) -> Path:
    out = AUDIO / f"{group}_{i}.wav"
    if not out.exists():
        AUDIO.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["say", "-v", VOICE, "-o", out, "--data-format=LEI16@16000", text], check=True
        )
    return out


def frames(path: Path) -> list[rtc.AudioFrame]:
    with wave.open(str(path)) as w:
        rate, data = w.getframerate(), w.readframes(w.getnframes())
    step = int(rate * CHUNK) * 2
    return [
        rtc.AudioFrame(
            data=data[i : i + step],
            sample_rate=rate,
            num_channels=1,
            samples_per_channel=len(data[i : i + step]) // 2,
        )
        for i in range(0, len(data), step)
    ]


async def final(whisper: MlxWhisperSTT, buffer) -> tuple[float, str]:
    start = time.perf_counter()
    event = await whisper.recognize(buffer=buffer)
    return time.perf_counter() - start, event.alternatives[0].text


async def current(whisper, audio) -> dict:
    # Feeding in real time changes nothing here: Whisper only starts when the phrase closes.
    latency, text = await final(whisper, audio)
    return {"final": latency, "text": text}


async def with_interims(whisper, audio, interval: float) -> dict:
    heard, running, times = [], None, []
    since = 0.0

    async def interim(snapshot):
        start = time.perf_counter()
        await whisper.recognize(buffer=snapshot)
        times.append(time.perf_counter() - start)

    for frame in audio:  # the microphone, in real time
        heard.append(frame)
        since += CHUNK
        if since >= interval and (running is None or running.done()):
            running, since = asyncio.create_task(interim(list(heard))), 0.0
        await asyncio.sleep(CHUNK)
    busy = running is not None and not running.done()
    latency, text = await final(whisper, heard)  # waits on the lock if an interim is running
    if running is not None:
        await running
    return {
        "final": latency,
        "text": text,
        "interims": len(times),
        "busy": busy,
        "interim_s": statistics.mean(times) if times else 0.0,
    }


async def main(interval: float, runs: int) -> None:
    config = yaml.safe_load(project_path("eurus/config/config.yaml").read_text())
    whisper = MlxWhisperSTT(**config["pipeline"]["mlx_whisper"])
    await whisper.load()
    rows = []
    for group, texts in PHRASES.items():
        for i, text in enumerate(texts):
            audio = frames(clip(group, i, text))
            seconds = len(audio) * CHUNK
            for _ in range(runs):
                a = await current(whisper, audio)
                b = await with_interims(whisper, audio, interval)
                rows.append((group, seconds, a, b))
                print(
                    f"{group:7} {seconds:5.1f}s | actual {a['final']:.2f}s | "
                    f"parciales {b['final']:.2f}s ({b['interims']} parciales de "
                    f"{b['interim_s']:.2f}s, ocupado al cerrar: {b['busy']})",
                    flush=True,
                )
    lines = [
        f"Whisper `{whisper.model}`, parcial cada {interval} s si está libre, {runs} pasada(s).",
        "",
        "| Longitud | Frases | Audio medio | Final actual | Final con parciales | Diferencia "
        "| Parciales por frase | Ocupado al cerrar |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for group in PHRASES:
        g = [r for r in rows if r[0] == group]
        sec = statistics.mean(r[1] for r in g)
        a = statistics.mean(r[2]["final"] for r in g)
        b = statistics.mean(r[3]["final"] for r in g)
        n = statistics.mean(r[3]["interims"] for r in g)
        busy = sum(r[3]["busy"] for r in g)
        lines.append(
            f"| {group} | {len(g)} | {sec:.1f} s | {a:.2f} s | {b:.2f} s | {b - a:+.2f} s "
            f"| {n:.0f} | {busy}/{len(g)} |"
        )
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    await whisper.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()
    asyncio.run(main(args.interval, args.runs))

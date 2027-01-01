"""Línea base de la voz a partir de los logs que Eurus ya escribe: solo cifras, ningún texto.

uv run python scripts/baseline.py [carpeta_de_logs] [--llm acp] [--since 2026-12-27] [--json]

Lee `eurus*.log` (loguru serializado) y resume por turno:
- escuchar: `eou` (fin de la voz → turno cerrado) y `stt` (fin de la voz → texto final)
- pensar:   `ttft` (petición → primer texto del cerebro)
- hablar:   `ttfb` (texto → primer audio)
- total:    `e2e` (fin de la voz → primer audio)
- tokens y caché por llamada al modelo: `LLM call` (modelo directo) y `ACP usage` (cerebro ACP)

Da n, p50 y p90 del total y el p50 de cada día: si los días no coinciden, una sola cifra engaña.
Los mensajes `user |` y `assistant |` no se leen.

Con `--brain` lee además lo que Claude Code anota de cada llamada del cerebro ACP en
`~/.claude/projects/*--eurus-llm` (solo el uso, nunca los mensajes): tokens de la primera
llamada de cada sesión (`first_tokens`), de todas (`call_tokens`) y qué parte venía de la caché
en las siguientes (`reused_pct`).
"""

import argparse
import json
import re
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

LOGS = Path(__file__).resolve().parents[1] / "eurus/storage/logs"
BRAIN = Path.home() / ".claude/projects"
NUM = r"(-|[\d.]+)"
TURN = re.compile(
    rf"Turn latency \| speech=\S+ eou_ms={NUM} stt_ms={NUM} eot_ms={NUM} ttft_ms={NUM} "
    rf"ttfb_ms={NUM} cached_tokens=(\S+) stt=(\S+) llm=(\S+) tts=(\S+)"
)
REPLY = re.compile(rf"Reply latency \| e2e_ms={NUM}")
CALL = re.compile(r"LLM call \| prompt_tokens=(\d+) cached=(\d+)")
USAGE = re.compile(
    r"ACP usage \| turn=\S+ input=(\d+) output=(\d+) cache_read=(\d+) cache_write=(\d+)"
)
PROMPT = re.compile(r"Instructions built \| stable_chars=(\d+) volatile_chars=(\d+)")
DATA = re.compile(rf"Data latency \| kind=(\S+) ms={NUM}")
WANTED = (
    "Turn latency",
    "Reply latency",
    "LLM call",
    "ACP usage",
    "Instructions built",
    "Data latency",
)


def records(folder: Path):
    for path in sorted(folder.glob("eurus*.log")):
        with path.open(errors="replace") as lines:
            for line in lines:
                if not any(w in line for w in WANTED):  # skip the json parse of the rest
                    continue
                try:
                    record = json.loads(line)["record"]
                except (ValueError, KeyError):
                    continue
                yield record["time"]["timestamp"], record["message"]


def collect(folder: Path, llm: str | None = None, since: str | None = None) -> dict:
    """`{metric: {day: [values]}}`. `e2e` has no provider on its line: it takes the one of the
    last turn line before it."""
    out: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    current = None
    for stamp, message in records(folder):
        day = datetime.fromtimestamp(stamp).strftime("%Y-%m-%d")
        if since and day < since:
            continue
        if m := TURN.search(message):
            current = m[8]
            if llm and current != llm:
                continue
            for key, value in zip(("eou", "stt", "eot", "ttft", "ttfb"), m.groups()):
                if value != "-":
                    out[f"{key}_ms"][day].append(float(value))
        elif (m := REPLY.search(message)) and m[1] != "-":
            if not llm or current == llm:
                out["e2e_ms"][day].append(float(m[1]))
        elif m := CALL.search(message):
            if not llm or llm != "acp":
                add_tokens(out, day, int(m[1]), int(m[2]))
        elif m := USAGE.search(message):
            if not llm or llm == "acp":
                read, write = int(m[3]), int(m[4])
                add_tokens(out, day, int(m[1]) + read + write, read)
                out["output_tokens"][day].append(int(m[2]))
        elif m := PROMPT.search(message):
            out["prompt_chars"][day].append(int(m[1]) + int(m[2]))
        elif (m := DATA.search(message)) and m[2] != "-":
            # one metric per channel: pushed events, and each RPC the screen asked for
            out[f"data_{m[1].replace(':', '_')}_ms"][day].append(float(m[2]))
    return out


def brain(folder: Path, since: str | None = None) -> dict:
    """The same shape as `collect`, from the usage of each model call in the transcripts."""
    out: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for path in sorted(folder.glob("*--eurus-llm/*.jsonl")):
        seen: set[str] = set()
        with path.open(errors="replace") as lines:
            for line in lines:
                if '"usage"' not in line:
                    continue
                try:
                    row = json.loads(line)
                    message, day = row["message"], row["timestamp"][:10]  # UTC
                    use = message["usage"]
                except (ValueError, KeyError, TypeError):
                    continue
                read = use.get("cache_read_input_tokens", 0)
                total = (
                    read + use.get("input_tokens", 0) + use.get("cache_creation_input_tokens", 0)
                )
                if not total or message.get("id") in seen or (since and day < since):
                    continue  # one message is written once per block, with the same usage
                out["call_tokens"][day].append(total)
                if seen:
                    out["reused_pct"][day].append(100 * read / total)
                else:
                    out["first_tokens"][day].append(total)
                seen.add(message.get("id"))
    return out


def add_tokens(out: dict, day: str, prompt: int, cached: int) -> None:
    out["prompt_tokens"][day].append(prompt)
    out["cached_pct"][day].append(100 * cached / prompt if prompt else 0)


def summary(values: list[float]) -> dict:
    values = sorted(values)
    p90 = values[min(len(values) - 1, round(0.9 * (len(values) - 1)))]
    return {"n": len(values), "p50": round(statistics.median(values)), "p90": round(p90)}


def report(data: dict) -> dict:
    return {
        metric: {
            "all": summary([v for values in days.values() for v in values]),
            "days": {day: summary(values) for day, values in sorted(days.items())},
        }
        for metric, days in data.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", nargs="?", type=Path, default=LOGS)
    parser.add_argument("--llm", help="solo los turnos de este proveedor (acp, anthropic…)")
    parser.add_argument("--since", help="desde este día, AAAA-MM-DD")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--brain", nargs="?", type=Path, const=BRAIN, help="transcripts del cerebro"
    )
    args = parser.parse_args()
    data = collect(args.folder, args.llm, args.since)
    result = report(data | brain(args.brain, args.since) if args.brain else data)
    if args.json:
        print(json.dumps(result, indent=2))
        return
    order = ("eou_ms", "stt_ms", "eot_ms", "ttft_ms", "ttfb_ms", "e2e_ms",
             "prompt_tokens", "cached_pct", "output_tokens", "prompt_chars",
             "first_tokens", "call_tokens", "reused_pct")  # fmt: skip
    print(f"{'métrica':<14}{'n':>6}{'p50':>8}{'p90':>8}   p50 por día (n)")
    for metric in (*order, *sorted(m for m in result if m.startswith("data_"))):
        if metric not in result:
            continue
        row = result[metric]
        days = "  ".join(f"{d[5:]}:{s['p50']}({s['n']})" for d, s in row["days"].items())
        total = row["all"]
        print(f"{metric:<14}{total['n']:>6}{total['p50']:>8}{total['p90']:>8}   {days}")


if __name__ == "__main__":
    main()

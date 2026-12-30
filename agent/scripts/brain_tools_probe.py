"""¿Cuánto carga el cerebro ACP (Claude Code) con todas las tools o solo con las directas?

uv run python scripts/brain_tools_probe.py [--runs 2] [--only directas] [--ask "…"]

Arranca un host ACP aparte (otra carpeta y otro socket: no toca el de Eurus), le abre un
cerebro con las tools reales que Eurus le publicó la última vez y manda dos turnos de texto: un
saludo y una petición que necesita una tool no directa. Sin audio, modelos locales ni LiveKit.
Gasta de la suscripción: cada sesión nueva escribe su contexto en caché.

Mide, de lo que Claude Code anota en su transcript: tokens del saludo, tools cargadas y
diferidas, y la espera hasta el primer texto y hasta la llamada a la tool. Las tools no se
ejecutan: devuelven un texto fijo.
"""

import argparse
import asyncio
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml
from livekit.agents import llm

from eurus.adapters.livekit import acp_llm
from eurus.code_agents.client import CoreClient
from eurus.config.settings import tool_search_options

ROOT = Path(__file__).resolve().parents[1]
REAL_HOME = Path.home()
CLAUDE = REAL_HOME / ".claude/projects"
PREFIX = "mcp__eurus-llm__"


def last_tools() -> list[dict]:
    """The bridge's tools in the newest request shape of Eurus's own brain."""
    files = sorted(CLAUDE.glob("*--eurus-llm/*.jsonl"), key=os.path.getmtime, reverse=True)
    for path in files:
        shapes = [json.loads(x) for x in path.open(errors="replace") if '"api-request-shape"' in x]
        sent = shapes[-1]["shape"]["tools"] if shapes else []
        tools = [t for t in sent if t["name"].startswith(PREFIX)]
        if tools:
            return tools
    raise SystemExit("no hay transcript del cerebro con tools: usa Eurus con el cerebro ACP antes")


def fake(tool: dict):
    async def run(raw_arguments: dict) -> str:
        return "Hecho. Sin resultados."

    schema = {
        "name": tool["name"][len(PREFIX) :],
        "description": tool.get("description", ""),
        "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
    }
    return llm.function_tool(run, raw_schema=schema)


async def chat(provider, ctx, tools) -> tuple[str, list, float]:
    start, first = time.monotonic(), None
    text, calls = "", []
    async with provider.chat(chat_ctx=ctx, tools=tools) as stream:
        async for chunk in stream:
            if chunk.delta and (chunk.delta.content or chunk.delta.tool_calls):
                first = first or time.monotonic() - start
                text += chunk.delta.content or ""
                calls += chunk.delta.tool_calls or []
    return text, calls, first or time.monotonic() - start


async def run(home: Path, tools: list, core: set[str] | None, ask: str) -> dict:
    sock = home / ".eurus/acp.sock"
    for _ in range(200):
        if sock.exists():
            break
        await asyncio.sleep(0.1)
    client = CoreClient(sock, [str(home / "no-bin")])
    provider = acp_llm.AcpLLM(
        client=client, mark_path=home / "mark.json", skills_dir=home / "skills", timeout=120
    )
    if core is not None:
        provider.eager_tools = lambda names: names & core
    ctx = llm.ChatContext()
    ctx.add_message(role="system", content="Eres Eurus, un asistente de voz. Responde breve.")
    ctx.add_message(role="user", content="Hola, ¿cómo estás?")
    out = {}
    try:
        text, _, out["hola_s"] = await chat(provider, ctx, tools)
        ctx.add_message(role="assistant", content=text)
        ctx.add_message(role="user", content=ask)
        _, calls, out["tool_s"] = await chat(provider, ctx, tools)
        out["called"] = [c.name for c in calls]
    finally:
        await provider.end()  # the agent's process goes with its session, before the host
        await provider.aclose()
    return out


def usage(home: Path) -> dict:
    """First model call of the session and its request shape, from Claude Code's transcript."""
    out, seen = {}, set()
    for path in CLAUDE.glob(f"*{home.name}*/*.jsonl"):
        for line in path.open(errors="replace"):
            row = json.loads(line)
            if row.get("type") == "api-request-shape" and "tools" not in out:
                out["tools"] = len(row["shape"]["tools"])  # sent whole in the first request
            attachment = row.get("attachment") or {}
            if attachment.get("type") == "deferred_tools_delta":
                out["deferred"] = out.get("deferred", 0) + len(attachment.get("addedNames") or [])
            message = row.get("message")
            if row.get("type") != "assistant" or not isinstance(message, dict):
                continue
            use = message.get("usage") or {}
            total = sum(
                use.get(k, 0)
                for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            )
            if total and message.get("id") not in seen:
                seen.add(message.get("id"))
                out.setdefault("hola_tokens", total)
                out["last_tokens"] = total
        shutil.rmtree(path.parent, ignore_errors=True)  # the probe's own transcript
    out["calls"] = len(seen)
    return out


def once(tools: list, core: set[str] | None, ask: str, env: dict) -> dict:
    home = Path(tempfile.mkdtemp(dir="/tmp", prefix="eurus-probe-"))
    settings = home / "Library/Application Support/eurus"
    settings.mkdir(parents=True)
    profile = {
        "id": "claude",
        "name": "Claude Code",
        "command": shutil.which("claude-agent-acp") or "claude-agent-acp",
        "args": [],
        "env": {"HOME": str(REAL_HOME), **env},  # its login; the host keeps the temporary one
    }
    (settings / "acp-settings.json").write_text(
        json.dumps({"profiles": [profile], "activeProfileId": "claude", "keep": 1})
    )
    env = {**os.environ, "HOME": str(home), "EURUS_ACP_SHELL_PATH": "0"}
    host = subprocess.Popen(
        [sys.executable, "-m", "eurus.code_agents.host"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        out = asyncio.run(run(home, tools, core, ask))
    finally:
        host.kill()
        host.wait()
    time.sleep(1)  # the transcript's last lines
    out |= usage(home)
    shutil.rmtree(home, ignore_errors=True)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--ask", default="¿Qué eventos tengo mañana en el calendario?")
    parser.add_argument("--only", choices=("todas", "directas"))
    parser.add_argument("--env", action="append", default=[], help="VAR=valor para el agente")
    parser.add_argument("--config", type=Path, default=ROOT / "storage/config.overrides.yaml")
    args = parser.parse_args()
    shapes = last_tools()
    tools = [fake(t) for t in shapes]
    overrides = yaml.safe_load(args.config.read_text()) if args.config.is_file() else {}
    core = set(tool_search_options((overrides or {}).get("tool_search") or {})["core"])
    direct = core & {t["name"][len(PREFIX) :] for t in shapes}
    print(f"tools del puente: {len(tools)} | directas entre ellas: {len(direct)}")
    for label, keep in (("todas", None), ("directas", core)):
        if args.only and args.only != label:
            continue
        rows = []
        for _ in range(args.runs):
            rows.append(once(tools, keep, args.ask, dict(e.split("=", 1) for e in args.env)))
            print(label, json.dumps(rows[-1], ensure_ascii=False), flush=True)
        for key in ("hola_tokens", "hola_s", "tool_s"):
            values = [r[key] for r in rows if key in r]
            if values:
                print(f"  {label} {key}: mediana {statistics.median(values):.1f}")


if __name__ == "__main__":
    main()

"""First-run setup from the desktop app: `python -m eurus.config.setup get` prints the pipeline's
current choices and which keys are set; `set` reads `{"values": {path: value}, "keys": {NAME:
value}}` on stdin, validates, and writes the values to `storage/config.overrides.yaml` and the
keys to `.env`; `serve` answers JSON lines for the voice step (`voices`, `say`: a WAV of the text
in a voice, engine kept loaded between lines). Keys never go on argv or stdout."""

import asyncio
import base64
import json
import os
import shutil
import sys
import urllib.request

import yaml
from dotenv import dotenv_values, set_key

from eurus.config.overrides import load_overrides, lookup, merge, set_override, write_overrides
from eurus.config.paths import CONFIG_PATH, PROJECT_DIR
from eurus.config.settings import (
    LLM_PROVIDERS,
    STT_PROVIDERS,
    TTS_PROVIDERS,
    TURN_DETECTION_MODES,
    ConfigurationError,
    _UniqueLoader,
    settings_from_dict,
)

PATHS = (
    "voice.mode",
    "pipeline.turn_detection",
    "pipeline.wake_word.enabled",
    "pipeline.stt_provider",
    "pipeline.llm_provider",
    "pipeline.llm_model",
    "pipeline.acp.profile",
    "pipeline.tts_provider",
    "pipeline.phonon.voice",
    "pipeline.phonon.voice_path",
    "pipeline.macos_tts.voice",
    "pipeline.elevenlabs.voice_id",
    "pipeline.tts_voice",
)
# Where each speech engine keeps its voice.
VOICE_PATHS = {
    "phonon": "pipeline.phonon.voice",
    "macos_tts": "pipeline.macos_tts.voice",
    "elevenlabs": "pipeline.elevenlabs.voice_id",
    "openai": "pipeline.tts_voice",
}
OPENAI_VOICES = (
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "fable",
    "nova",
    "onyx",
    "sage",
    "shimmer",
)
KEYS = (
    "EURUS_ANTHROPIC_API_KEY",
    "EURUS_OPENAI_API_KEY",
    "EURUS_OPENROUTER_API_KEY",
    "EURUS_ELEVENLABS_API_KEY",
    "HF_TOKEN",
)


def _base() -> dict:
    return yaml.load(CONFIG_PATH.read_text(encoding="utf-8"), Loader=_UniqueLoader) or {}


def get(env_path=None) -> dict:
    data = merge(_base(), load_overrides())
    env = dotenv_values(env_path or PROJECT_DIR / ".env")
    return {
        "values": {p: lookup(data, p) for p in PATHS},
        "keys": {k: bool(env.get(k)) for k in KEYS},
        "voicePaths": VOICE_PATHS,
        "choices": {
            "pipeline.turn_detection": list(TURN_DETECTION_MODES),
            "pipeline.stt_provider": list(STT_PROVIDERS),
            "pipeline.llm_provider": list(LLM_PROVIDERS),
            "pipeline.tts_provider": list(TTS_PROVIDERS),
        },
    }


def put(values: dict, keys: dict, overrides_path=None, env_path=None) -> None:
    base = _base()
    overrides = load_overrides(overrides_path)
    values = {**values, **_phonon_path(values)}
    for path, value in values.items():
        if path not in PATHS:
            raise ConfigurationError(f"setup: {path} no se configura aquí")
        # Same as config.yaml: no override, so later edits of config.yaml still count.
        overrides = set_override(overrides, path, None if lookup(base, path) == value else value)
    settings_from_dict(merge(base, overrides), resolve_mcp_env=False)  # raises if invalid
    write_overrides(overrides, overrides_path)
    env_path = env_path or PROJECT_DIR / ".env"
    if keys and not env_path.exists() and (example := env_path.with_name(".env.example")).exists():
        shutil.copy(example, env_path)
    for name, value in keys.items():
        if name not in KEYS:
            raise ConfigurationError(f"setup: {name} no es una clave conocida")
        if value:
            env_path.touch()
            set_key(env_path, name, value, quote_mode="never")


def _phonon_path(values: dict) -> dict:
    """A Phonon voice other than the checkpoint's is a file in the voices folder."""
    if "pipeline.phonon.voice" not in values:
        return {}
    name = values["pipeline.phonon.voice"]
    from eurus.config.remote import VOICE_DIR

    return {
        "pipeline.phonon.voice_path": None
        if name in (None, "default")
        else f"{VOICE_DIR}/{name}.safetensors"
    }


def voices(provider: str, keys: dict) -> list[dict]:
    """`{id, name, note}` per voice the engine offers here."""
    if provider == "phonon":
        from eurus.config.remote import phonon_voices

        return [{"id": "default", "name": "La del modelo", "note": "Phonon"}] + [
            {"id": n, "name": n, "note": "voz propia"} for n in phonon_voices()
        ]
    if provider == "macos_tts":
        import AVFoundation

        quality = {1: "compacta", 2: "mejorada", 3: "premium"}
        best: dict[str, tuple] = {}
        for v in AVFoundation.AVSpeechSynthesisVoice.speechVoices():
            name, lang, q = str(v.name()), str(v.language()), int(v.quality())
            if lang.startswith("es") and ".eloquence." not in str(v.identifier()):
                if name not in best or q > best[name][1]:
                    best[name] = (lang, q)
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][1], kv[0]))
        return [
            {"id": n, "name": n, "note": f"{lang} · {quality.get(q, q)}"} for n, (lang, q) in ranked
        ]
    if provider == "openai":
        return [{"id": v, "name": v.capitalize(), "note": "OpenAI"} for v in OPENAI_VOICES]
    if provider == "elevenlabs":
        key = keys.get("EURUS_ELEVENLABS_API_KEY") or os.getenv("EURUS_ELEVENLABS_API_KEY")
        if not key:
            raise ConfigurationError("escribe la clave de ElevenLabs para ver sus voces")
        req = urllib.request.Request(
            "https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": key}
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
        return [
            {"id": v["voice_id"], "name": v["name"], "note": v.get("category", "")}
            for v in data.get("voices", [])
        ]
    raise ConfigurationError(f"setup: motor de voz desconocido: {provider}")


class VoiceServer:
    """One loaded engine at a time (a local model is big): a new provider or voice replaces it."""

    def __init__(self):
        self.key = None
        self.engine = None
        self.speaker = None

    async def say(self, provider: str, voice: str | None, text: str, send) -> None:
        """Sends each frame as it is synthesized: the window starts playing at the first one."""
        from livekit.agents import tts

        from eurus.adapters.livekit.factory import close_components, load_tts

        if (provider, voice) != self.key:
            await self.close()
            data = merge(_base(), load_overrides())
            data.setdefault("pipeline", {})["tts_provider"] = provider
            # No voice yet: the configured one. `None` in `chosen` drops a stale voice file.
            chosen = {VOICE_PATHS[provider]: voice, **_phonon_path({VOICE_PATHS[provider]: voice})}
            for path, value in chosen.items() if voice else ():
                data = set_override(data, path, value)
            self.engine, self.key = await load_tts(data), (provider, voice)
            self._close = close_components
            # Text in as a stream where the engine takes it; otherwise sentence by sentence.
            self.speaker = (
                self.engine
                if self.engine.capabilities.streaming
                else tts.StreamAdapter(tts=self.engine)
            )
        stream = self.speaker.stream()
        try:
            stream.push_text(text)
            stream.end_input()
            async for event in stream:
                f = event.frame
                send(
                    {
                        "pcm": base64.b64encode(bytes(f.data)).decode(),
                        "rate": f.sample_rate,
                        "channels": f.num_channels,
                    }
                )
        finally:
            await stream.aclose()

    async def close(self):
        if self.engine is not None:
            await self._close([self.engine])
        self.engine = self.key = None


async def serve() -> None:
    from livekit.agents.utils import http_context

    # Only our replies on stdout: anything an engine prints goes to stderr.
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    server = VoiceServer()
    speaking: asyncio.Task | None = None

    def send(req_id, reply: dict) -> None:
        out.write(json.dumps({"id": req_id, **reply}) + "\n")
        out.flush()

    async def handle(req: dict) -> None:
        req_id = req.get("id")
        try:
            if req.get("op") == "voices":
                found = await asyncio.to_thread(voices, req["provider"], req.get("keys") or {})
                return send(req_id, {"ok": True, "voices": found})
            await server.say(
                req["provider"],
                req.get("voice"),
                req["text"],
                lambda chunk: send(req_id, {"say": True, **chunk}),
            )
            send(req_id, {"say": True, "done": True})
        except asyncio.CancelledError:
            send(req_id, {"say": True, "done": True, "cancelled": True})
        except Exception as exc:  # the window shows it; the next line may work
            send(
                req_id,
                {
                    "say": req.get("op") == "say",
                    "ok": False,
                    "error": str(exc) or type(exc).__name__,
                },
            )

    async with http_context.open():
        try:
            while line := await reader.readline():
                req = json.loads(line)
                for name, value in (req.get("keys") or {}).items():
                    if name in KEYS and value:
                        os.environ[name] = value
                # One line at a time: a new one (or hush) cuts the one being said.
                if req.get("op") in ("say", "hush") and speaking and not speaking.done():
                    speaking.cancel()
                    await asyncio.gather(speaking, return_exceptions=True)
                if req.get("op") == "hush":
                    continue
                task = asyncio.create_task(handle(req))
                if req.get("op") == "say":
                    speaking = task
        finally:
            if speaking:
                speaking.cancel()
            await server.close()


def main() -> int:
    try:
        if sys.argv[1:] == ["get"]:
            print(json.dumps(get()))
        elif sys.argv[1:] == ["serve"]:
            from dotenv import load_dotenv

            load_dotenv(PROJECT_DIR / ".env")
            asyncio.run(serve())
        elif sys.argv[1:] == ["set"]:
            payload = json.load(sys.stdin)
            put(payload.get("values", {}), payload.get("keys", {}))
            print(json.dumps({"ok": True}))
        else:
            print("uso: python -m eurus.config.setup get|set|serve", file=sys.stderr)
            return 2
    except ConfigurationError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

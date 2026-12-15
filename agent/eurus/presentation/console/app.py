"""Composition root for the optional terminal presentation."""

import argparse
import asyncio
import contextlib
import sys
import time

from rich.console import Console
from rich.live import Live
from rich.text import Text

from eurus.config.paths import CONSOLE_LOG_PATH
from eurus.config.settings import load_settings
from eurus.presentation.console.demo import DemoInteractionController, demo_session
from eurus.presentation.console.formatting import plain
from eurus.presentation.console.input import handle_key
from eurus.presentation.console.logs import configure_console_logging
from eurus.presentation.console.terminal import keyboard
from eurus.presentation.console.view import ConsoleView


async def voice_session(
    view: ConsoleView, stopped: asyncio.Event, args: argparse.Namespace, controls: dict
) -> None:
    from eurus.adapters.audio.local import LocalAudio
    from eurus.bootstrap.local import open_runtime
    from eurus.presentation.console.transcription import ConsoleTextOutput

    def audio_factory(session):
        audio = LocalAudio(session)
        session.output.transcription = ConsoleTextOutput(view.model, session.output.transcription)
        return audio

    settings = load_settings(engine=getattr(args, "mode", None))
    try:
        async with open_runtime(
            settings, state=view.model, audio_factory=audio_factory, stopped=stopped
        ) as runtime:
            if not isinstance(runtime.session.output.transcription, ConsoleTextOutput):
                runtime.session.output.transcription = ConsoleTextOutput(
                    view.model, runtime.session.output.transcription
                )
            await runtime.start(runtime.agent)
            runtime.audio.start(args.input_device, args.output_device)
            controls.update(
                session=runtime.session, audio=runtime.audio, interaction=runtime.interaction
            )
            runtime.session.generate_reply(instructions="Greet the user warmly in one sentence.")
            await stopped.wait()
    finally:
        controls.clear()


async def run(args: argparse.Namespace) -> None:
    view = ConsoleView(demo=args.demo)
    stopped = asyncio.Event()
    keys: asyncio.Queue[str] = asyncio.Queue()
    background: set[asyncio.Task] = set()

    def spawn(coro):
        task = asyncio.create_task(coro)
        background.add(task)
        task.add_done_callback(background.discard)

    controls: dict = {"spawn": spawn}
    console = Console()
    next_log_poll = 0.0

    async def run_session():
        if args.demo:
            interaction = DemoInteractionController(view.model)
            controls["interaction"] = interaction
            try:
                interaction.demo_task = asyncio.create_task(demo_session(view.model, stopped))
                await stopped.wait()
            finally:
                await interaction.aclose()
            return
        from livekit.agents.utils import http_context

        async with http_context.open():
            await voice_session(view, stopped, args, controls)

    task = asyncio.create_task(run_session())
    try:
        with keyboard(keys), Live(console=console, screen=True, auto_refresh=False) as live:
            while not stopped.is_set():
                frame_started = time.monotonic()
                if task.done():
                    task.result()
                    break
                while not keys.empty():
                    handle_key(keys.get_nowait(), view, stopped, controls)
                if "audio" in controls:
                    view.input_level, view.output_level = controls["audio"].levels.snapshot()
                if view.show_logs and time.monotonic() >= next_log_poll:
                    await asyncio.to_thread(view.logs.tail.poll)
                    next_log_poll = time.monotonic() + 0.25
                live.update(view.render(console.size.width, console.size.height), refresh=True)
                await asyncio.sleep(max(0.0, 1 / 25 - (time.monotonic() - frame_started)))
    finally:
        stopped.set()
        for pending in background:
            pending.cancel()
        if background:
            await asyncio.gather(*background, return_exceptions=True)
        if not task.done():
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    if view.model.error:
        raise RuntimeError(view.model.error)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="eurus console_v2", description="Consola de voz animada de Eurus"
    )
    parser.add_argument("--demo", action="store_true", help="Vista de prueba sin audio ni conexión")
    parser.add_argument("--list-devices", action="store_true", help="Mostrar dispositivos de audio")
    parser.add_argument("--input-device", help="Nombre del micrófono")
    parser.add_argument("--output-device", help="Nombre del altavoz")
    parser.add_argument("--mode", choices=["realtime", "pipeline"], help="Motor de voz")
    args = parser.parse_args(argv)
    if args.list_devices:
        import sounddevice as sd

        print(sd.query_devices())
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("console_v2 necesita una terminal interactiva.")

    from loguru import logger

    if not args.demo:
        try:
            load_settings(engine=args.mode, environment=True).validate_credentials()
        except ValueError as exc:
            parser.error(str(exc))
    log_path = CONSOLE_LOG_PATH
    handler = configure_console_logging(log_path)
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        logger.exception("console_v2 failed")
        Console().print(Text(f"No se pudo completar la sesión: {plain(exc)}", style="red"))
        raise SystemExit(1) from exc
    finally:
        handler.close()

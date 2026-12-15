import asyncio
from io import StringIO
from unittest.mock import Mock

import pytest
from rich.console import Console

from eurus.presentation.console.demo import DemoInteractionController
from eurus.presentation.console.input import KeyDecoder, handle_key
from eurus.presentation.console.view import ConsoleView


def test_decoder_split_unicode_escape_sequences_and_bracketed_paste():
    decoder = KeyDecoder()
    assert decoder.feed(b"\xc3") == []
    assert decoder.feed(b"\xb1") == ["ñ"]
    assert decoder.feed(b"\x1b[") == []
    assert decoder.feed(b"A") == ["UP"]
    assert decoder.feed(b"\x1b[20") == []
    assert decoder.feed(b"0~q\nm\ti\x03") == ["q", " ", "m", " ", "i"]
    assert decoder.feed(b"\x1b[201~\r") == ["\r"]
    assert decoder.feed(b"\x1b") == []
    assert decoder.flush_escape() == ["\x1b"]


@pytest.mark.asyncio
async def test_demo_keyboard_switch_submit_logs_and_exit():
    view = ConsoleView(demo=True)
    view.model.state = "listening"
    stopped = asyncio.Event()
    controller = DemoInteractionController(view.model)
    controls = {"interaction": controller, "spawn": Mock()}
    handle_key("\t", view, stopped, controls)
    await controller.task
    assert view.model.interaction_mode == "text"
    for key in "q m i c l j k ñ":
        handle_key(key, view, stopped, controls)
    assert view.draft == "q m i c l j k ñ"
    assert not stopped.is_set()
    handle_key("\x7f", view, stopped, controls)
    assert view.draft.endswith(" ")
    handle_key("\x0c", view, stopped, controls)
    assert view.show_logs
    handle_key("\x1b", view, stopped, controls)
    assert not view.show_logs
    handle_key("\x18", view, stopped, controls)
    controls["spawn"].call_args.args[0].close()
    handle_key("\r", view, stopped, controls)
    await controller.reply_task
    assert list(view.model.messages)[0][1] == "q m i c l j k"
    assert "Demo" in list(view.model.messages)[1][1]
    view.draft = "unsent"
    handle_key("\t", view, stopped, controls)
    await controller.task
    assert view.model.interaction_mode == "voice"
    assert view.draft == "unsent"
    handle_key("m", view, stopped, controls)
    assert view.model.muted
    handle_key("\x03", view, stopped, controls)
    assert stopped.is_set()
    await controller.aclose()


@pytest.mark.parametrize("width,height", [(45, 18), (70, 25), (110, 30)])
def test_text_composer_renders_literal_tail_and_controls(width, height, monkeypatch):
    view = ConsoleView()
    view.model.interaction_mode = "text"
    view.model.state = "listening"
    view.draft = "x" * 100 + "[red]hola[/red]"
    monkeypatch.setattr(
        "eurus.presentation.console.view.render_particles",
        Mock(
            side_effect=AssertionError("Text mode must not render the voice visualization"),
        ),
    )
    output = StringIO()
    Console(file=output, width=width, height=height).print(view.render(width, height))
    rendered = output.getvalue()
    assert "TEXTO" in rendered
    compact = "".join(c for c in rendered if not c.isspace() and c not in "│╭╮╰╯─")
    assert "[red]hola[/red]" in compact
    assert "MIC" not in rendered
    assert "Audio suspendido" not in rendered
    assert "Actividad" not in rendered
    assert "Enter" in rendered
    assert "Ctrl+C" in rendered


@pytest.mark.asyncio
async def test_keyboard_restores_terminal_after_exception(monkeypatch):
    import os
    import termios

    from eurus.presentation.console.terminal import keyboard

    master, slave = os.openpty()
    stream = os.fdopen(slave, "r")
    previous = termios.tcgetattr(slave)
    monkeypatch.setattr("sys.stdin", stream)
    monkeypatch.setattr("sys.stdout", StringIO())
    queue = asyncio.Queue()
    try:
        with pytest.raises(RuntimeError, match="exit"):
            with keyboard(queue):
                assert termios.tcgetattr(slave) != previous
                os.write(master, "ñ\t".encode())
                assert await asyncio.wait_for(queue.get(), 1) == "ñ"
                assert await asyncio.wait_for(queue.get(), 1) == "\t"
                raise RuntimeError("exit")
        restored = termios.tcgetattr(slave)
        # macOS sets PENDIN itself when restoring canonical input after a read.
        restored[3] &= ~getattr(termios, "PENDIN", 0)
        previous[3] &= ~getattr(termios, "PENDIN", 0)
        assert restored == previous
    finally:
        stream.close()
        os.close(master)


def test_minimum_size_keeps_conversation_visible_with_composer():
    view = ConsoleView()
    view.model.interaction_mode = "text"
    view.model.message("assistant", "Respuesta visible")
    output = StringIO()
    Console(file=output, width=45, height=18).print(view.render(45, 18))
    assert "Respuesta visible" in output.getvalue()


def test_text_history_scrolls_without_changing_draft():
    view = ConsoleView()
    view.model.interaction_mode = "text"
    view.model.state = "speaking"
    view.draft = "Conservar borrador"
    view.model.message("assistant", "\n".join(f"line {i}" for i in range(60)))
    output = StringIO()
    Console(file=output, width=110, height=30).print(view.render(110, 30))
    assert "Escribiendo…" in output.getvalue()
    assert "Hablando" not in output.getvalue()
    assert view.history_lines > 0
    for key in KeyDecoder().feed(b"\x1b[5~"):
        handle_key(key, view, asyncio.Event(), {})
    assert view.offset == 5
    assert view.draft == "Conservar borrador"
    for key in KeyDecoder().feed(b"\x1b[6~"):
        handle_key(key, view, asyncio.Event(), {})
    assert view.offset == 0
    assert view.draft == "Conservar borrador"


@pytest.mark.asyncio
async def test_console_resets_display_state_without_controller_owning_view():
    view = ConsoleView(demo=True)
    view.model.interaction_mode = "text"
    view.model.message("assistant", "\n".join(f"line {i}" for i in range(60)))
    output = StringIO()
    Console(file=output, width=110, height=30).print(view.render(110, 30))
    view.offset = 5
    view.show_logs = True
    view.input_level = view.output_level = 1.0
    controller = DemoInteractionController(view.model)
    try:
        handle_key("\x0e", view, asyncio.Event(), {"interaction": controller})
        await controller.task
        assert not view.show_logs
        Console(file=output, width=110, height=30).print(view.render(110, 30))
        assert view.offset == view.history_lines == 0
        assert view.input_level == view.output_level == 0.0
        assert not view.model.messages
        assert controller.state is view.model
    finally:
        await controller.aclose()

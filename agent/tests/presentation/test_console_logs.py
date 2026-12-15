import subprocess
import sys
from io import StringIO

from rich.console import Console

from eurus.presentation.console.logs import LogTail, LogView
from eurus.presentation.console.view import ConsoleView


def screen(view, width=100, height=20):
    output = StringIO()
    Console(file=output, width=width, height=height).print(view.render(width, height, "Escuchando"))
    return output.getvalue()


def test_tail_reads_complete_utf8_lines_and_inherits_traceback_severity(tmp_path):
    path = tmp_path / "console.log"
    tail = LogTail(path)
    tail.poll()
    path.write_bytes(b"ERROR:root:fallo\nTraceback:\nvoz incompleta \xc3")
    tail.poll()
    assert list(tail.entries) == [(40, "ERROR:root:fallo"), (40, "Traceback:")]
    with path.open("ab") as stream:
        stream.write(b"\xb1\n")
    tail.poll()
    assert tail.entries[-1] == (40, "voz incompleta ñ")
    tail.poll()
    assert len(tail.entries) == 3


def test_tail_recovers_after_rotation_and_truncation(tmp_path):
    path = tmp_path / "console.log"
    path.write_text("INFO:root:original\n")
    tail = LogTail(path)
    tail.poll()
    path.rename(tmp_path / "old.log")
    path.write_text("WARNING:root:rotado\n")
    tail.poll()
    assert tail.entries[-1] == (30, "WARNING:root:rotado")
    path.write_text("INFO:x\n")
    tail.poll()
    assert tail.entries[-1] == (20, "INFO:x")


def test_tail_is_bounded_and_removes_terminal_control_characters(tmp_path):
    path = tmp_path / "console.log"
    path.write_text("INFO:root:line\n" * 1500 + "INFO:root:\x1b[2Jliteral\n")
    tail = LogTail(path)
    tail.poll()
    assert len(tail.entries) == 1000
    assert "\x1b" not in tail.entries[-1][1]


def test_pause_keeps_visible_lines_stable_until_follow_resumes(tmp_path):
    path = tmp_path / "console.log"
    path.write_text("INFO:root:original\n")
    view = LogView(path)
    view.tail.poll()
    view.handle_key(" ")
    with path.open("a") as stream:
        stream.write("ERROR:root:nuevo\n")
    view.tail.poll()
    paused = screen(view)
    assert "original" in paused and "nuevo" not in paused
    assert "+1 líneas" in paused
    view.handle_key(" ")
    assert "nuevo" in screen(view)


def test_filters_support_both_loguru_and_standard_logging(tmp_path):
    path = tmp_path / "console.log"
    path.write_text(
        "2026-11-06 | DEBUG    | source - detalle\n"
        "2026-11-06 | INFO     | source - normal\n"
        "WARNING:root:advertencia\n"
        "ERROR:root:[red]literal[/red]\n"
    )
    view = LogView(path)
    view.tail.poll()
    view.handle_key("f")
    assert "detalle" not in screen(view)
    assert "normal" in screen(view)
    view.handle_key("f")
    assert "normal" not in screen(view)
    assert "advertencia" in screen(view)
    view.handle_key("f")
    assert "advertencia" not in screen(view)
    assert "[red]literal[/red]" in screen(view)


def test_log_screen_does_not_replace_conversation_or_its_history(tmp_path):
    view = ConsoleView()
    view.model.message("user", "conversación conservada")
    view.logs = LogView(tmp_path / "console.log")
    view.show_logs = True
    view.model.message("assistant", "respuesta mientras lees logs")
    output = StringIO()
    console = Console(file=output, width=100, height=25)
    console.print(view.render(100, 25))
    assert "EURUS / LOGS" in output.getvalue()
    assert "conversación conservada" not in output.getvalue()
    view.show_logs = False
    output.seek(0)
    output.truncate()
    console.print(view.render(100, 25))
    assert "conversación conservada" in output.getvalue()
    assert "respuesta mientras lees logs" in output.getvalue()


def test_reopening_logs_resumes_live_and_clears_the_old_filter(tmp_path):
    view = LogView(tmp_path / "console.log")
    view.handle_key(" ")
    view.handle_key("f")
    view.offset = 12
    view.open()
    assert view.following
    assert view.filter_index == 0
    assert view.offset == 0


def test_tail_catches_up_to_a_large_burst_in_one_poll(tmp_path):
    path = tmp_path / "console.log"
    path.write_text("INFO:root:inicio\n")
    tail = LogTail(path)
    tail.poll()
    with path.open("a") as stream:
        stream.write("DEBUG:livekit.agents:" + "x" * 200 + "\n")
        stream.write("DEBUG:livekit.agents:ráfaga\n" * 8000)
        stream.write("INFO:root:ULTIMA_LINEA\n")
    tail.poll()
    assert tail.entries[-1][1] == "INFO:root:ULTIMA_LINEA"
    assert len(tail.entries) == 1000


def test_logging_captures_sdk_debug_trace_and_structured_fields(tmp_path):
    path = tmp_path / "console.log"
    code = """
import logging, sys, warnings
from pathlib import Path
from loguru import logger
from eurus.presentation.console.logs import configure_console_logging
handler = configure_console_logging(Path(sys.argv[1]))
logger.debug('EURUS_DEBUG_MARKER')
sdk = logging.getLogger('livekit.agents')
sdk.debug('SDK_DEBUG_MARKER', extra={'function': 'get_time', 'arguments': {'zone': 'Lima'}})
sdk.log(5, 'SDK_TRACE_MARKER')
warnings.warn('WARNING_MARKER')
handler.flush()
handler.close()
"""
    subprocess.run([sys.executable, "-c", code, str(path)], check=True)
    content = path.read_text()
    assert "EURUS_DEBUG_MARKER" in content
    assert "SDK_DEBUG_MARKER" in content
    assert '"function": "get_time"' in content
    assert '"zone": "Lima"' in content
    assert "SDK_TRACE_MARKER" in content
    assert "WARNING_MARKER" in content

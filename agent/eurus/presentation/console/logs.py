"""Bounded file tail and a separate log screen; neither owns the voice session."""

import json
import logging
import re
from collections import deque
from logging.handlers import WatchedFileHandler
from pathlib import Path

from rich.console import Console, Group
from rich.layout import Layout
from rich.panel import Panel
from rich.text import Text

LEVELS = {
    "TRACE": 5,
    "DEBUG": 10,
    "INFO": 20,
    "SUCCESS": 20,
    "DEV": 23,
    "WARNING": 30,
    "WARN": 30,
    "ERROR": 40,
    "CRITICAL": 50,
    "FATAL": 50,
}
LEVEL_PATTERN = re.compile(
    r"(?:\|\s*|^)(TRACE|DEBUG|INFO|SUCCESS|DEV|WARNING|WARN|ERROR|CRITICAL|FATAL)(?=\s*\||:)"
)
FILTERS = (("Todos", 0), ("INFO+", 20), ("WARNING+", 30), ("ERROR+", 40))


class ConsoleLogFormatter(logging.Formatter):
    """Keep SDK structured fields that the standard logging format drops."""

    _standard = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        fields = {key: value for key, value in record.__dict__.items() if key not in self._standard}
        return message + (
            " | " + json.dumps(fields, ensure_ascii=False, default=str) if fields else ""
        )


def configure_console_logging(path: Path) -> WatchedFileHandler:
    from loguru import logger

    path.parent.mkdir(parents=True, exist_ok=True)
    logger.remove()
    logger.add(path, level="TRACE", rotation="10 MB", retention="7 days")
    handler = WatchedFileHandler(path, encoding="utf-8")
    handler.setFormatter(
        ConsoleLogFormatter("%(asctime)s | %(levelname)-8s | %(name)s - %(message)s")
    )
    # LiveKit also uses TRACE (5) and DEV (23), below and between stock levels.
    logging.addLevelName(5, "TRACE")
    logging.addLevelName(23, "DEV")
    logging.basicConfig(handlers=[handler], level=5, force=True)
    for name in ("livekit", "livekit.agents", "livekit.plugins.openai"):
        logging.getLogger(name).setLevel(5)
    logging.captureWarnings(True)
    return handler


class LogTail:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: deque[tuple[int, str]] = deque(maxlen=1000)
        self.total = 0
        self.error = ""
        self._identity = None
        self._position = 0
        self._pending = b""
        self._level = 20

    def poll(self) -> None:
        try:
            with self.path.open("rb") as stream:
                import os

                stat = os.fstat(stream.fileno())
                identity = (stat.st_dev, stat.st_ino)
                if identity != self._identity or stat.st_size < self._position:
                    self._identity = identity
                    self._position = max(0, stat.st_size - 128 * 1024)
                    self._pending = b""
                    self._level = 20
                    stream.seek(self._position)
                    if self._position:
                        stream.readline(64 * 1024)
                        self._position = stream.tell()
                stream.seek(self._position)
                # Drain a burst up to the captured EOF in one poll, within a bound.
                chunk = stream.read(min(1024 * 1024, max(0, stat.st_size - self._position)))
                self._position = stream.tell()
            self.error = ""
        except FileNotFoundError:
            return
        except OSError:
            self.error = "No se puede leer el archivo de logs. Se reintentará."
            return
        lines = (self._pending + chunk).split(b"\n")
        self._pending = lines.pop()[-64 * 1024 :]
        for raw in lines:
            line = raw.decode("utf-8", errors="replace")
            match = LEVEL_PATTERN.search(line)
            if match:
                self._level = LEVELS[match.group(1)]
            text = "".join(c for c in line.expandtabs(4) if c.isprintable())
            if len(text) > 16000:
                text = text[:16000] + " … [línea abreviada; completa en archivo]"
            self.entries.append((self._level, text))
            self.total += 1


class LogView:
    def __init__(self, path: Path) -> None:
        self.tail = LogTail(path)
        self.following = True
        self.offset = 0
        self.history_lines = 0
        self.filter_index = 0
        self._frozen: tuple[tuple[int, str], ...] = ()
        self._paused_at = 0
        self._wrap_key = None
        self._wrapped: list[Text] = []

    def pause(self) -> None:
        if self.following:
            self._frozen = tuple(self.tail.entries)
            self._paused_at = self.tail.total
            self.following = False

    def handle_key(self, key: str) -> bool:
        if key == " ":
            if self.following:
                self.pause()
            else:
                self.following = True
                self.offset = 0
                self._frozen = ()
        elif key == "k":
            self.pause()
            self.offset = min(self.history_lines, self.offset + 3)
        elif key == "j":
            self.offset = max(0, self.offset - 3)
        elif key == "f":
            self.filter_index = (self.filter_index + 1) % len(FILTERS)
            self.offset = 0
        else:
            return False
        return True

    def open(self) -> None:
        # Opening logs should always show the newest entries, without a stale filter.
        self.following = True
        self.filter_index = 0
        self.offset = 0
        self._frozen = ()

    def render(self, width: int, height: int, status: str) -> Layout:
        label, threshold = FILTERS[self.filter_index]
        mode = (
            "EN VIVO"
            if self.following
            else f"PAUSADO · +{self.tail.total - self._paused_at} líneas"
        )
        heading = Text(f"EURUS / LOGS   {mode}   {label}", style="bold white")
        heading.append(f"\n{status} · La conversación sigue activa", style="dim")
        wrap_key = (
            self.tail.total if self.following else self._paused_at,
            self.following,
            self.filter_index,
            width,
        )
        if wrap_key != self._wrap_key:
            entries = tuple(self.tail.entries) if self.following else self._frozen
            self._wrapped = []
            console = Console()
            for level, line in entries:
                if level < threshold:
                    continue
                style = (
                    "red"
                    if level >= 40
                    else "yellow"
                    if level >= 30
                    else "dim"
                    if level < 20
                    else "white"
                )
                self._wrapped.extend(Text(line, style=style).wrap(console, max(1, width - 4)))
            self._wrap_key = wrap_key
        wrapped = self._wrapped
        available = max(1, height - 8)
        self.history_lines = max(0, len(wrapped) - available)
        self.offset = min(self.offset, self.history_lines)
        end = len(wrapped) - self.offset
        content = (
            Group(*wrapped[max(0, end - available) : end])
            if wrapped
            else Text(
                "Sin entradas para este filtro. Los nuevos logs aparecerán aquí.", style="dim"
            )
        )
        footer = self.tail.error or (
            "Esc/l volver · espacio seguir/pausar · k/j mover · f filtrar · q salir"
            if width >= 75
            else "Esc volver · espacio pausa · k/j · f"
        )
        root = Layout()
        root.split_column(
            Layout(heading, size=3),
            Layout(Panel(content, title="console_v2.log", border_style="bright_black")),
            Layout(Panel(Text(footer, style="dim"), border_style="bright_black"), size=3),
        )
        return root

"""Voice/text rendering and console-local display state only."""

import time

from rich.align import Align
from rich.console import Console, Group
from rich.layout import Layout
from rich.panel import Panel
from rich.text import Text

from eurus.application.state import ConversationState
from eurus.config.paths import CONSOLE_LOG_PATH
from eurus.presentation.console.feedback import activity_text, feedback
from eurus.presentation.console.formatting import plain
from eurus.presentation.console.logs import LogView
from eurus.presentation.console.particles import render_particles

STATES = {
    "connecting": ("Conectando", "yellow"),
    "initializing": ("Preparando", "yellow"),
    "idle": ("En espera", "cyan"),
    "listening": ("Escuchando", "cyan"),
    "thinking": ("Pensando", "yellow"),
    "speaking": ("Hablando", "green"),
    "closed": ("Sesión finalizada", "white"),
    "error": ("Error de sesión", "red"),
}


class ConsoleView:
    def __init__(self, model: ConversationState | None = None, *, demo: bool = False) -> None:
        self.model = model if model is not None else ConversationState()
        self.draft = ""
        self.preparing_notice = ""
        self.demo = demo
        self.started = time.monotonic()
        self.offset = self.history_lines = 0
        self.input_level = self.output_level = 0.0
        self.show_logs = False
        self.context_shown = 0.0  # eased toward model.context_used
        self.logs = LogView(CONSOLE_LOG_PATH)
        self._seen_revision = self.model.revision
        self._conversation_id = self.model.conversation_id

    def sync_conversation(self) -> None:
        if self._conversation_id != self.model.conversation_id:
            self.draft = ""
            self.input_level = self.output_level = 0.0
            self._conversation_id = self.model.conversation_id

    @property
    def notice(self) -> str:
        return self.preparing_notice or feedback(self.model.result)

    def _mic_label(self) -> str:
        if self.model.muted:
            return "MIC apagado"
        if not self.model.mic_open:
            return "MIC en espera · m para hablar"
        return "MIC activo"

    def _text_state_label(self) -> str:
        if self.model.resetting:
            return "Nueva conversación…"
        if self.model.transitioning:
            return "Cambiando de modo…"
        return {
            "listening": "Listo para escribir",
            "speaking": "Escribiendo…",
            "thinking": "Pensando…",
            "idle": "Listo para escribir",
        }.get(self.model.state, STATES.get(self.model.state, (self.model.state, "white"))[0])

    def _render_text(self, width: int, height: int) -> Layout:
        """Give reading and composing the space occupied by voice visualization."""
        root = Layout()
        header = Text("EURUS", style="bold cyan")
        header.append("  TEXTO", style="cyan")
        header.append(f" · {self._text_state_label()}", style="white")
        if self.demo:
            header.append(" · DEMO", style="yellow")
        if width < 45 or height < 14:
            root.update(Group(header, Text("Amplía la terminal (45 × 14 mínimo).")))
            return root

        terminal = Console(width=width)
        composer = (
            Text("› " + plain(self.draft, len(self.draft)) + "▏", style="white")
            if self.draft
            else Text("Escribe tu mensaje…", style="white")
        )
        draft_rows = list(composer.wrap(terminal, width - 4))[-3:]
        controls = (
            "Enter enviar · PgUp/PgDn historial · Ctrl+N nueva conversación\n"
            "Tab voz · Ctrl+X parar · Ctrl+L logs · Ctrl+C salir"
            if width >= 80
            else "Enter enviar · Ctrl+N nueva conversación\n"
            "PgUp/PgDn historial · Ctrl+L logs\n"
            "Tab voz · Ctrl+X parar · Ctrl+C salir"
        )
        hints = Text(controls, style="cyan").wrap(terminal, width)
        feedback = Text(plain(self.model.error or self.notice), style="yellow").wrap(
            terminal, width
        )
        feedback_rows = list(feedback)[:2] if self.model.error or self.notice else []
        footer_height = len(draft_rows) + 2 + len(hints) + len(feedback_rows)
        root.split_column(
            Layout(header, size=2),
            Layout(name="body"),
            Layout(name="footer", size=footer_height),
        )
        conversation = []
        messages = list(self.model.messages)
        if self.model.assistant_partial:
            messages.append(("assistant", self.model.assistant_partial))
        for role, body in messages:
            message = Text(
                "TÚ\n" if role == "user" else "EURUS\n",
                style=("bold cyan" if role == "user" else "bold green"),
            )
            message.append(plain(body, 4000), style="white")
            conversation.append(message)
        content = (
            Text("\n\n").join(conversation)
            if conversation
            else Text(
                "Escribe un mensaje para comenzar.\nLa conversación aparecerá aquí.", style="white"
            )
        )
        rows = content.wrap(terminal, width - 6)
        available = max(1, height - 2 - footer_height - 2)
        self.history_lines = max(0, len(rows) - available)
        self.offset = min(self.offset, self.history_lines)
        end = len(rows) - self.offset
        root["body"].update(
            Panel(
                Group(*rows[max(0, end - available) : end]),
                title="Conversación · historial" if self.offset else "Conversación",
                border_style="bright_black",
                padding=(0, 2),
            )
        )
        root["footer"].update(
            Group(
                Panel(Group(*draft_rows), title="Mensaje", border_style="cyan"),
                Group(*hints),
                Group(*feedback_rows),
            )
        )
        return root

    def render(self, width: int = 100, height: int = 30) -> Layout:
        if self._seen_revision != self.model.revision:
            self.offset = self.history_lines = 0
            self._seen_revision = self.model.revision
        self.sync_conversation()
        if self.show_logs:
            if self.model.interaction_mode == "text":
                status = f"TEXTO · {self._text_state_label()} · Ctrl+L volver"
            else:
                label = STATES.get(self.model.state, (self.model.state, "white"))[0]
                status = f"VOZ · Ctrl+L volver · {label} · {self._mic_label()}"
            return self.logs.render(width, height, status)
        if self.model.interaction_mode == "text":
            return self._render_text(width, height)
        now = time.monotonic()
        elapsed = int(now - self.started)
        label, _ = STATES.get(self.model.state, (self.model.state, "white"))
        header = Text("EURUS", style="bold cyan")
        header.append("   VOZ / CONSOLE V2", style="cyan")
        if self.model.transitioning:
            label = "Nueva conversación…" if self.model.resetting else "Cambiando de modo…"
        if self.demo:
            header.append("   DEMO · sin conexión", style="yellow")
        status = Text(f"● {label}", style="white")
        status.append(f"    {elapsed // 60:02}:{elapsed % 60:02}", style="dim")
        status.append(f"    {self._mic_label()}", style="dim")
        if self.model.bridge:  # the user talks to a code agent; only their name reaches Eurus
            project = self.model.bridge_label or self.model.bridge
            status.append(f"    [puente: {project}]", style="magenta")
        root = Layout()
        minimum_height = 14 if width >= 100 else 18
        if height < minimum_height or width < 45:
            root.update(
                Panel(
                    Group(
                        header,
                        status,
                        Text(
                            f"Amplía la terminal (45 × {minimum_height} mínimo)."
                            "\nTab voz/texto · Ctrl+C salir"
                        ),
                    )
                )
            )
            return root
        # Use actual extra terminal cells, rather than scaling up chunky pixels.
        # Keep room for the conversation, stacked activity, and status text.
        desired_rows = min(17, max(3, height // 2 - 2))
        height_budget = max(3, height - (17 if width < 100 else 14))
        width_budget = max(3, (width - 31) // 2)
        particle_rows = min(desired_rows, height_budget, width_budget)
        header_height = particle_rows + 2
        self.context_shown += (self.model.context_used - self.context_shown) * 0.08
        particles = render_particles(
            now=now,
            rows=particle_rows,
            state=self.model.state,
            muted=self.model.muted,
            input_level=self.input_level,
            output_level=self.output_level,
            context=self.context_shown,
        )
        identity = Layout()
        identity.split_row(
            Layout(Align.center(particles, vertical="middle"), size=particle_rows * 2 + 7),
            Layout(Align(Group(header, Text(""), status), vertical="middle")),
        )
        hints = "Tab texto · m mic · i parar · l logs · q salir\n"
        hints += "Ctrl+N / c nueva conversación · k/j historial"
        terminal = Console(width=width)
        footer_lines = list(Text(hints, style="cyan").wrap(terminal, max(1, width - 4)))
        if self.model.error or self.notice:
            footer_lines.extend(
                Text(plain(self.model.error or self.notice), style="yellow").wrap(
                    terminal, max(1, width - 4)
                )[:2]
            )
        footer_height = len(footer_lines) + 2
        root.split_column(
            Layout(identity, size=header_height),
            Layout(name="body"),
            Layout(name="footer", size=footer_height),
        )
        conversation: list[Text] = []
        messages = list(self.model.messages)
        if self.model.assistant_partial:
            messages.append(("assistant", self.model.assistant_partial))
        for role, body in messages:
            line = Text(
                "TÚ\n" if role == "user" else "EURUS\n",
                style="bold cyan" if role == "user" else "bold green",
            )
            line.append(plain(body, 4000) + "\n", style="white")
            conversation.append(line)
        if not conversation:
            conversation.append(
                Text(
                    "Habla cuando aparezca «Escuchando».\nTab para escribir.",
                    style="dim",
                )
            )
        if self.model.partial:
            conversation.append(Text(f"TÚ · {plain(self.model.partial)}", style="dim italic"))
        chat_width = (width * 2 // 3 if width >= 100 else width) - 6
        chat_height = height - header_height - footer_height
        show_activity = width >= 100 or (height >= 24 and chat_height >= 12)
        if width < 100 and show_activity:
            chat_height -= 5
        available_lines = max(1, chat_height - 4)
        wrapped = Text("\n").join(conversation).wrap(Console(), chat_width)
        self.history_lines = max(0, len(wrapped) - available_lines)
        self.offset = min(self.offset, self.history_lines)
        end = len(wrapped) - self.offset
        chat = Panel(
            Group(*wrapped[max(0, end - available_lines) : end]),
            title="Conversación · historial" if self.offset else "Conversación",
            border_style="cyan",
            padding=(1, 2),
        )
        activity = Panel(
            Group(
                *(
                    Text(plain(activity_text(item)), style="dim")
                    for item in list(self.model.activity)[-(6 if width >= 100 else 2) :]
                )
            )
            if self.model.activity
            else Text("Las herramientas aparecerán aquí.", style="dim"),
            title="Actividad",
            border_style="bright_black",
        )
        if width >= 100:
            root["body"].split_row(Layout(chat, ratio=2), Layout(activity, ratio=1))
        elif show_activity:
            root["body"].split_column(Layout(chat), Layout(activity, size=5))
        else:
            root["body"].update(chat)
        root["footer"].update(Panel(Group(*footer_lines), border_style="cyan"))
        return root

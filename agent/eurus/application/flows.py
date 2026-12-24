"""Flujos de etapas: modelo, validación, plantillas, veredicto del juez y transiciones.

Capa pura, solo stdlib: valida el frontmatter ya leído (``adapters/flow_file.py`` lee y
escribe el YAML del ``FLOW.md``). El motor vive en ``adapters/livekit/flow_rpc.py``; aquí solo
se decide qué hacer tras cada turno.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Literal

RUNNERS = ("acp", "llm", "shell", "judge", "eurus")
SESSIONS = ("current", "new", "shared")
DEFAULT_MAX_TURNS = 20
DEFAULT_MAX_STEPS = 12
OUTPUT_LIMIT = 4000
# What the judge reads of an output: a report puts its first criteria at the top, so a long
# one keeps its head and its tail (a tail alone hid criterion 1 and looped the run forever).
JUDGE_OUTPUT_LIMIT = 24000
CHECK_OUTPUT_LIMIT = 3000
JUDGE_FAILURE_LIMIT = 3
DECISIONS, DECISION_LIMIT = 5, 600  # user decisions the judge reads, and chars of each
# A loop (run d19958: 16 turns of the same answer to the same message): an output this similar
# to the stage's previous one, or the same message sent this many times in a row, pauses it.
SAME_OUTPUT, SAME_MESSAGE = 0.85, 3
MAX_QUESTIONS = 3  # doubts a stage may send to Eurus before it needs the user

# Lower case only: on a case-insensitive disk `Goal` would be the protected `goal` folder.
_ID = re.compile(r"[a-z0-9_-]+")
# ponytail: solo estos prefijos son variables; el resto de llaves (`${HOME}`, JSON) es literal.
_VAR = re.compile(r"\{((?:inputs|stages|run)\.[A-Za-z0-9_.-]+|feedback)\}")


@dataclass
class Input:
    required: bool = False
    list: bool = False


@dataclass
class Stage:
    id: str
    run: str
    prompt: str = ""
    command: str = ""
    agent: str | None = None
    session: str = "shared"
    provider: str | None = None
    model: str | None = None
    tools: list[str] = field(default_factory=list)
    max_steps: int = DEFAULT_MAX_STEPS
    criteria: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    max_turns: int = DEFAULT_MAX_TURNS
    next: str | None = None
    on_fail: str | None = None
    # Where a doubt («Estado: tengo una duda») goes: "user" (pause) or an `eurus` stage.
    on_question: str | None = None
    ui: dict[str, float] | None = None
    # A work block (`acp`, `llm`) is three descriptive texts: `input` (what it receives),
    # `prompt` (what to do) and `output` (what it must deliver; the judge checks the output
    # against it).
    input: str = ""
    output: str = ""


@dataclass
class Flow:
    name: str
    description: str
    start: str
    stages: dict[str, Stage]
    inputs: dict[str, Input] = field(default_factory=dict)
    max_turns: int = DEFAULT_MAX_TURNS
    judge: dict[str, str] | None = None
    guide: str = ""
    cwd: str = ""  # the folder its runs work in (`~` allowed); empty: the active panel's


# ─── Lectura y validación ────────────────────────────────────────────────────


def split_frontmatter(text: str) -> tuple[str, str] | None:
    if not text.startswith("---"):
        return None
    parts = text.split("\n---", 1)
    if len(parts) < 2:
        return None
    head, rest = parts
    return head[3:], rest.split("\n", 1)[1] if "\n" in rest else ""


def from_data(
    data: Any, guide: str = "", tools: set[str] | None = None
) -> tuple[Flow | None, list[str]]:
    """Valida el frontmatter ya leído. Devuelve el flujo y los errores ``campo: problema``."""
    if not isinstance(data, dict):
        return None, ["frontmatter: debe ser un mapa YAML"]

    errors: list[str] = []
    for key in ("name", "description", "start"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            errors.append(f"{key}: obligatorio")

    inputs: dict[str, Input] = {}
    raw_inputs = data.get("inputs") or {}
    if not isinstance(raw_inputs, dict):
        errors.append("inputs: debe ser un mapa")
        raw_inputs = {}
    for name, spec in raw_inputs.items():
        spec = spec or {}
        if not isinstance(spec, dict):
            errors.append(f"inputs.{name}: debe ser un mapa")
            continue
        inputs[str(name)] = Input(bool(spec.get("required")), bool(spec.get("list")))

    stages: dict[str, Stage] = {}
    raw_stages = data.get("stages")
    if not isinstance(raw_stages, list) or not raw_stages:
        errors.append("stages: debe ser una lista con al menos una etapa")
        raw_stages = []
    for i, raw in enumerate(raw_stages):
        stage = _stage(raw, f"stages[{i}]", errors)
        if stage is None:
            continue
        if stage.id in stages:
            errors.append(f"stages.{stage.id}.id: repetido")
            continue
        stages[stage.id] = stage

    judge = data.get("judge")
    if judge is not None and not (
        isinstance(judge, dict) and judge.get("provider") and judge.get("model")
    ):
        errors.append("judge: necesita provider y model")
        judge = None
    elif judge is not None and judge["provider"] == "acp":
        errors.append("judge.provider: acp solo sirve como cerebro de voz (pipeline.llm_provider)")
        judge = None

    cwd = data.get("cwd") or ""
    if not isinstance(cwd, str):
        errors.append("cwd: debe ser una ruta")
        cwd = ""

    max_turns = data.get("max_turns", DEFAULT_MAX_TURNS)
    if not _positive(max_turns):
        errors.append("max_turns: debe ser un entero positivo")
        max_turns = DEFAULT_MAX_TURNS

    if errors:
        return None, errors
    flow = Flow(
        name=data["name"].strip(),
        description=data["description"].strip(),
        start=data["start"],
        stages=stages,
        inputs=inputs,
        max_turns=max_turns,
        judge=judge,
        guide=guide.strip(),
        cwd=cwd.strip(),
    )
    errors = validate(flow, tools)
    return (None, errors) if errors else (flow, [])


def _positive(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _strings(value: Any) -> list[str] | None:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    return None


def _stage(raw: Any, where: str, errors: list[str]) -> Stage | None:
    if not isinstance(raw, dict):
        errors.append(f"{where}: debe ser un mapa")
        return None
    sid = raw.get("id")
    if not isinstance(sid, str) or not _ID.fullmatch(sid):
        errors.append(f"{where}.id: obligatorio (minúsculas, números, '-' o '_')")
        return None
    where = f"stages.{sid}"
    kwargs: dict[str, Any] = {"id": sid, "run": raw.get("run")}
    for key in (
        "input",
        "prompt",
        "output",
        "command",
        "agent",
        "provider",
        "model",
        "next",
        "on_fail",
        "on_question",
    ):
        value = raw.get(key)
        if value is not None and not isinstance(value, str):
            errors.append(f"{where}.{key}: debe ser texto")
        elif value is not None:
            kwargs[key] = value
    for key in ("tools", "criteria", "checks"):
        values = _strings(raw.get(key))
        if values is None:
            errors.append(f"{where}.{key}: debe ser texto o lista de textos")
        else:
            kwargs[key] = values
    for key in ("max_turns", "max_steps"):
        if key in raw:
            if _positive(raw[key]):
                kwargs[key] = raw[key]
            else:
                errors.append(f"{where}.{key}: debe ser un entero positivo")
    if "session" in raw:
        kwargs["session"] = raw["session"]
    ui = raw.get("ui")
    if ui is not None:
        if isinstance(ui, dict) and all(isinstance(ui.get(k), int | float) for k in "xy"):
            kwargs["ui"] = {"x": ui["x"], "y": ui["y"]}
        else:
            errors.append(f"{where}.ui: debe ser {{x, y}} numéricos")
    return Stage(**kwargs)


_REQUIRED = {
    "acp": ("input", "prompt", "output"),
    "llm": ("input", "prompt", "output", "provider", "model"),
    "shell": ("command",),
    "judge": ("criteria",),
    "eurus": ("prompt",),
}


def validate(flow: Flow, tools: set[str] | None = None) -> list[str]:
    """Reglas entre campos. ``tools`` es el conjunto de tools conocidas; None no las comprueba."""
    errors: list[str] = []
    if flow.start not in flow.stages:
        errors.append(f"start: etapa inexistente '{flow.start}'")
    for stage in flow.stages.values():
        where = f"stages.{stage.id}"
        if stage.run not in RUNNERS:
            errors.append(f"{where}.run: debe ser {', '.join(RUNNERS)} (no '{stage.run}')")
            continue
        for key in _REQUIRED[stage.run]:
            if not getattr(stage, key):
                errors.append(f"{where}.{key}: obligatorio en etapas {stage.run}")
        if stage.run == "llm" and stage.provider == "acp":
            errors.append(f"{where}.provider: acp solo sirve como cerebro de voz")
        if stage.run == "acp" and stage.session not in SESSIONS:
            errors.append(f"{where}.session: debe ser {', '.join(SESSIONS)}")
        for key in ("next", "on_fail"):
            target = getattr(stage, key)
            if target is not None and target not in flow.stages:
                errors.append(f"{where}.{key}: etapa inexistente '{target}'")
        ask = stage.on_question
        if ask not in (None, "user") and getattr(flow.stages.get(ask), "run", None) != "eurus":
            errors.append(f"{where}.on_question: debe ser 'user' o una etapa eurus (no '{ask}')")
        if tools is not None:
            for name in stage.tools:
                # ponytail: a client's tools exist only once it connects; checked when offered
                if name not in tools and not name.startswith("client_"):
                    errors.append(f"{where}.tools: tool desconocida '{name}'")
        texts = {"prompt": [stage.prompt], "command": [stage.command]}
        texts |= {"input": [stage.input], "output": [stage.output]}
        texts |= {"criteria": stage.criteria, "checks": stage.checks}
        for key, values in texts.items():
            for text in values:
                for var in _VAR.findall(text):
                    if not _known(var, flow):
                        errors.append(f"{where}.{key}: variable desconocida '{{{var}}}'")
    return errors


def commands(flow: Flow) -> list[str]:
    """What a flow runs on the user's machine: shell commands, checks and the terminal tool.
    These are read to the user and confirmed before saving."""
    out: list[str] = []
    for stage in flow.stages.values():
        if stage.run == "shell":
            out.append(f"{stage.id}: {stage.command}")
        out += [f"{stage.id} check: {c}" for c in stage.checks]
        if "terminal" in stage.tools:
            out.append(f"{stage.id}: tool terminal")
    return out


def _known(var: str, flow: Flow) -> bool:
    parts = var.split(".")
    match parts:
        case ["feedback"] | ["run", "cwd"]:
            return True
        case ["inputs", name]:
            return name in flow.inputs
        case ["stages", sid, "output"]:
            return sid in flow.stages
    return False


# ─── Ejecuciones ─────────────────────────────────────────────────────────────

Status = Literal["running", "paused", "done", "cancelled"]


@dataclass
class Criterion:
    text: str
    met: bool = False
    reason: str = ""


@dataclass
class StageState:
    id: str
    turns: int = 0
    output: str = ""
    criteria: list[Criterion] = field(default_factory=list)
    # The judge's check of the output against the output instructions: (met, reason).
    output_check: tuple[bool, str] | None = None
    previous: str = ""  # the output before this one: a repeat of it is a loop
    questions: int = 0  # doubts sent to Eurus, and the last one (a repeat is a loop)
    last_question: str = ""


@dataclass
class Run:
    id: str
    flow: Flow
    inputs: dict[str, Any]
    cwd: str
    session: str | None = None
    status: Status = "running"
    stage: str = ""
    turns: int = 0
    feedback: str = ""
    reason: str = ""
    judge_failures: int = 0
    stages: dict[str, StageState] = field(default_factory=dict)
    trail: list[str] = field(default_factory=list)  # stages entered, in order (the window)
    added: dict[str, list[str]] = field(default_factory=dict)  # criteria added to a judge stage
    decisions: list[str] = field(default_factory=list)  # what the user said on each resume
    judged: str = ""  # the judge's last reason, already told criterion by criterion
    sent: dict[str, str] = field(default_factory=dict)  # criterion → last reason the agent got
    asker: str = ""  # the stage whose doubt the `eurus` stage is answering
    last_sent: str = ""  # last message sent to a stage, and how many times in a row
    repeats: int = 0

    @property
    def current(self) -> StageState:
        return self.stages[self.stage]


def missing_inputs(flow: Flow, inputs: dict[str, Any]) -> list[str]:
    return [n for n, spec in flow.inputs.items() if spec.required and not inputs.get(n)]


def new_run(
    flow: Flow,
    inputs: dict[str, Any],
    cwd: str,
    run_id: str,
    session: str | None = None,
    start: str | None = None,
) -> Run:
    run = Run(id=run_id, flow=flow, inputs=dict(inputs), cwd=cwd, session=session)
    enter(run, start or flow.start)
    return run


def enter(run: Run, stage_id: str, feedback: str = "") -> None:
    """Entra en una etapa: turnos de etapa a 0 y criterios pendientes."""
    run.stage = stage_id
    run.feedback = feedback
    run.trail.append(stage_id)
    previous = run.stages.get(stage_id)
    state = StageState(stage_id, output=previous.output if previous else "")
    stage = run.flow.stages[stage_id]
    texts = expand_criteria(stage, run) + run.added.get(stage_id, [])
    state.criteria = [Criterion(t) for t in texts]
    if stage.run == "judge" and previous:  # verified once with evidence: it stays met
        before = {c.text: c for c in previous.criteria if c.met}
        state.criteria = [before.get(c.text, c) for c in state.criteria]
    run.stages[stage_id] = state


def _value(var: str, run: Run) -> Any:
    parts = var.split(".")
    match parts:
        case ["feedback"]:
            return run.feedback
        case ["run", "cwd"]:
            return run.cwd
        case ["inputs", name] if name in run.flow.inputs:
            return run.inputs.get(name, "")
        case ["stages", sid, "output"] if sid in run.flow.stages:
            state = run.stages.get(sid)
            return state.output[-OUTPUT_LIMIT:] if state else ""
    return None


def render(template: str, run: Run) -> str:
    def sub(match: re.Match[str]) -> str:
        value = _value(match.group(1), run)
        if value is None:
            return match.group(0)
        if isinstance(value, list):
            return "".join(f"\n- {item}" for item in value)
        return str(value)

    return _VAR.sub(sub, template)


def stage_message(stage: Stage, run: Run) -> str:
    """What a stage is sent when it starts: its command or prompt, plus its declared output."""
    if stage.run not in ("acp", "llm"):
        return render(stage.command or stage.prompt, run)
    parts = []
    if stage.input:
        parts.append(f"Entrada (lo que recibes):\n{render(stage.input, run).strip()}")
    parts.append(render(stage.prompt, run).strip())
    if stage.output:
        parts.append(f"Salida (lo que debes entregar):\n{render(stage.output, run).strip()}")
    state = run.stages.get(stage.id)
    criteria = [c.text for c in state.criteria] if state else expand_criteria(stage, run)
    if criteria:
        parts.append("Antes de dar la etapa por lista, cumple:" + render_list(criteria))
    parts.append(status_rule(stage))
    return "\n\n".join(parts)


def render_list(items: list[str]) -> str:
    return "".join(f"\n- {item}" for item in items)


# ─── Estado del agente ───────────────────────────────────────────────────────
# No hidden judge: an `acp` or `llm` stage's agent ends each turn with a visible status line, and
# that line alone moves the flow. Only a `judge` stage, drawn on the canvas, calls a judge.

_STATUS_LINE = re.compile(
    r"estado\W{0,6}(listo|no aprobada|aprobada|tengo una duda|necesito al usuario"
    r"|escalo al usuario|sigo)\b",
    re.IGNORECASE,
)
STATUS_TAIL = 400  # the status line is the last one: only the end of the output is read
CONTINUE = "Continúa con lo que falta."  # «Estado: sigo»: progress the agent declares
STATUS_MISSING = (
    "Tu turno no terminó con la línea de estado. Termina con «Estado: listo», "
    "«Estado: tengo una duda» o «Estado: sigo»."
)


def status_rule(stage: Stage) -> str:
    options = [
        "«Estado: listo» si la etapa está terminada",
        "«Estado: tengo una duda» con tu pregunta si te falta una decisión que el spec o la "
        "tarea no cubren",
        "«Estado: sigo» si aún te queda trabajo",
    ]
    if stage.on_fail:
        options.insert(1, "«Estado: no aprobada» si lo revisado no pasa")
    return (
        "Termina cada turno con una última línea: "
        + "; ".join(options)
        + ". Lo que viene después de tu etapa lo lleva el flujo: si tu parte está hecha, "
        "«Estado: listo», sin preguntar por la etapa siguiente ni empezarla."
    )


def status_verdict(output: str) -> Verdict:
    """What the agent's last `Estado:` line says, as an unjudged verdict."""
    found = _STATUS_LINE.findall(output[-STATUS_TAIL:])
    match found[-1].lower() if found else "":
        case "listo" | "aprobada":
            return Verdict("done", judged=False)
        case "tengo una duda" | "necesito al usuario" | "escalo al usuario":
            return Verdict("question", clip(without_status(output), 600), judged=False)
        case "no aprobada":
            return Verdict("blocked", output.strip(), judged=False)
        case "sigo":
            return Verdict("continue", CONTINUE, judged=False)
    return Verdict("continue", STATUS_MISSING, judged=False)


def without_status(output: str) -> str:
    """The output without its status line: the next stage gets the deliverable, not the line."""
    lines = output.rstrip().splitlines()
    if lines and _STATUS_LINE.search(lines[-1]):
        lines.pop()
    return "\n".join(lines).rstrip()


_SOURCE = re.compile(r"\{stages\.([A-Za-z0-9_-]+)\.output\}")


def _declared_source(stage: Stage) -> str | None:
    """A `judge` stage whose input names `{stages.<id>.output}` judges that stage."""
    match = _SOURCE.search(stage.input)
    return match.group(1) if match else None


def judged_stage(run: Run, stage: Stage) -> str | None:
    """The stage a `judge` stage evaluates: the one named in its `input`
    (`{stages.<id>.output}`), else the one before it in the run."""
    return _declared_source(stage) or (run.trail[-2] if len(run.trail) > 1 else None)


def expand_criteria(stage: Stage, run: Run) -> list[str]:
    """Un criterio por elemento; una variable de lista sola se expande en varios."""
    out: list[str] = []
    for text in stage.criteria:
        match = _VAR.fullmatch(text.strip())
        value = _value(match.group(1), run) if match else None
        if isinstance(value, list):
            out.extend(str(v) for v in value if str(v).strip())
        else:
            rendered = render(text, run).strip()
            if rendered:
                out.append(rendered)
    return out


# ─── Juez ────────────────────────────────────────────────────────────────────

# Adaptado de JUDGE_SYSTEM_PROMPT de Hermes (hermes_cli/goals.py), sin `wait` y con criterios.
JUDGE_SYSTEM_PROMPT = (
    "You are a strict judge evaluating whether an autonomous agent has achieved the current "
    "stage of a workflow. You receive the goal, the numbered criteria of the stage and the "
    "agent's most recent output. Decide one of three verdicts.\n\n"
    "DONE: every criterion has concrete evidence in the output. The deliverable must exist.\n"
    "Evidence is what the output shows, not what the agent claims: a file path with its "
    'content or an excerpt, command output, test results, cited URLs. "Done", "I created '
    'the file" or "it has sources" without showing them is NOT evidence: mark that criterion '
    "unmet and say in its reason exactly which evidence is missing (path, content, sources, "
    "command output). Criteria marked as verified earlier stay met; judge only the rest.\n"
    "Files the agent cites (absolute or relative to the working folder) may follow the output, "
    "read from disk by the workflow: that content is real evidence, the agent need not paste "
    "it; a file reported NOT FOUND does not exist.\n"
    "User decisions, when given, take precedence over the goal and the criteria: judge a "
    "criterion a decision changes as the user decided, never against it.\n"
    "A criterion only the user can check by hand (manual testing in the real app) is met once "
    "the agent did the rest and lists the manual steps; its reason then says "
    '"prueba manual del usuario: <steps>". Pending manual testing alone is never BLOCKED.\n'
    "BLOCKED: the stage cannot be completed as stated, or the next step needs user input. "
    "Quote any error text verbatim in the reason.\n"
    "CONTINUE: not done and there is a concrete next step. Default when in doubt.\n\n"
    "When the stage has output instructions, also judge whether the output delivers what they "
    "ask (form and content), with the same standard of evidence; DONE requires it.\n\n"
    "Reply ONLY with a single JSON object on one line:\n"
    '{"verdict": "done|continue|blocked", "reason": "<one sentence>", '
    '"criteria": [{"met": false, "reason": "<what is missing>"}, {"met": true, "reason": ""}, '
    '...], "output": {"met": false, "reason": "<what is missing>"}}\n'
    "with one entry in criteria per numbered criterion, in order; omit output when there are "
    "no output instructions. Reasons only for what is unmet, at most 20 words each, naming "
    "only the missing evidence without restating the criterion: leave met ones empty (the "
    "agent only acts on what is missing). Write reasons in Spanish."
)


@dataclass
class Verdict:
    verdict: Literal["done", "continue", "blocked", "question"]  # question: a status line
    reason: str = ""
    criteria: list[tuple[bool, str]] | None = None
    failed: bool = False
    output: tuple[bool, str] | None = None  # the output against its output instructions
    judged: bool = True  # False when no judge was called (shell exit, a later judge stage)


def parse_verdict(raw: str, n: int) -> Verdict:
    """Lee la respuesta del juez, fail-open: lo ilegible es ``continue`` con ``failed``."""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1]
    data: Any = None
    # The first JSON object in the text: prose before it or after it (even with braces) is ignored.
    start = text.find("{")
    if start >= 0:
        try:
            data = json.JSONDecoder().raw_decode(text[start:])[0]
        except ValueError:
            pass
    if not isinstance(data, dict):
        return Verdict("continue", "respuesta del juez ilegible", failed=True)
    reason = str(data.get("reason") or "").strip()
    verdict = data.get("verdict")
    if isinstance(verdict, str):
        verdict = verdict.strip().lower()
    else:  # forma antigua de Hermes: {"done": bool}
        verdict = "done" if data.get("done") is True else "continue"
    if verdict not in ("done", "continue", "blocked"):
        verdict = "continue"
    criteria = None
    items = data.get("criteria")
    if isinstance(items, list) and len(items) == n:
        parsed = []
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("met"), bool):
                parsed.append((item["met"], str(item.get("reason") or "").strip()))
            elif isinstance(item, bool):
                parsed.append((item, ""))
        criteria = parsed if len(parsed) == n else None
    output = None
    item = data.get("output")
    if isinstance(item, dict) and isinstance(item.get("met"), bool):
        output = (item["met"], str(item.get("reason") or "").strip())
    return Verdict(verdict, reason, criteria, output=output)


def output_source(run: Run) -> Stage | None:
    """The stage whose output instructions the judge checks now: the one a `judge` stage
    evaluates, or the current stage itself. None if it declares no output instructions."""
    stage = run.flow.stages[run.stage]
    if stage.run == "judge":
        stage = run.flow.stages.get(judged_stage(run, stage) or "")
    elif _judge_after(run) is not None:  # the `judge` stage after it checks the output
        return None
    return stage if stage is not None and stage.output else None


def judge_prompt(run: Run, output: str) -> str:
    stage = run.flow.stages[run.stage]
    objective = render(stage.prompt, run) if stage.prompt else run.flow.description
    lines = [f"Goal:\n{objective.strip()}", ""]
    source = output_source(run)
    if source is not None:
        lines += [
            "Output instructions of the stage (judge the output against them):",
            render(source.output, run).strip(),
            "",
        ]
    lines += ["Criteria:"]
    lines += [
        f"{i}. {c.text}"
        + (
            (f" (verified earlier: {c.reason})" if c.reason else " (verified earlier)")
            if c.met
            else ""
        )
        for i, c in enumerate(run.current.criteria, 1)
    ] or ["(none)"]
    if run.decisions:
        # ponytail: the last few, clipped; a long resume chat would crowd out the output
        lines += ["", "User decisions (they take precedence):"]
        lines += [f"- {clip(d, DECISION_LIMIT)}" for d in run.decisions[-DECISIONS:]]
    lines += ["", "Agent output:", clip(output, JUDGE_OUTPUT_LIMIT)]
    return "\n".join(lines)


def clip(text: str, limit: int) -> str:
    """``text`` within ``limit`` chars: head and tail, with the cut marked in the middle."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n[… {len(text) - 2 * half} caracteres omitidos …]\n{text[-half:]}"


def unrunnable(code: int, output: str) -> bool:
    """The shell could not run the check at all: not found (127) or not shell syntax."""
    return code == 127 or (code == 2 and "syntax error" in output and "sh:" in output)


def check_feedback(command: str, code: int, output: str) -> str:
    return (
        f"La comprobación `{command}` salió con código {code}:\n"
        f"{output[-CHECK_OUTPUT_LIMIT:]}\n"
        "Arregla la causa y vuelve a correrla antes de dar la etapa por terminada."
    )


# ─── Transiciones ────────────────────────────────────────────────────────────


@dataclass
class Outcome:
    """Resultado de un turno: salida y, o bien comprobación fallida, o bien veredicto."""

    output: str = ""
    check_failure: str | None = None
    verdict: Verdict | None = None


@dataclass
class Action:
    kind: Literal["send_continuation", "start_stage", "finish", "pause", "ignore"]
    message: str = ""
    stage: str | None = None


def step(run: Run, outcome: Outcome) -> Action:
    """Aplica un turno terminado a la ejecución y dice qué hacer después."""
    if run.status != "running":
        return Action("ignore")
    state = run.current
    stage = run.flow.stages[run.stage]
    state.turns += 1
    run.turns += 1
    state.previous, state.output = state.output, without_status(outcome.output)

    if outcome.check_failure is not None:
        decision, run.feedback = "continue", outcome.check_failure
    else:
        verdict = outcome.verdict or Verdict("continue", failed=True)
        if verdict.failed:
            run.judge_failures += 1
            if run.judge_failures >= JUDGE_FAILURE_LIMIT:
                return _pause(run, "el juez no responde")
        else:
            if verdict.judged:  # a synthetic verdict says nothing about the judge
                run.judge_failures = 0
            if verdict.criteria is not None and len(verdict.criteria) == len(state.criteria):
                for criterion, (met, reason) in zip(state.criteria, verdict.criteria, strict=True):
                    if not criterion.met:  # verified once with evidence: it stays met
                        criterion.met, criterion.reason = met, reason
            elif not verdict.judged and verdict.verdict == "done":  # the agent's own checklist
                for criterion in state.criteria:
                    criterion.met = True
            if verdict.judged and output_source(run) is not None:
                state.output_check = verdict.output or (
                    False,
                    "",
                )  # omitted: unmet, nothing to tell
        decision = verdict.verdict
        if decision == "done" and any(not c.met for c in state.criteria):
            decision = "continue"
        if decision == "done" and state.output_check is not None and not state.output_check[0]:
            decision = "continue"
        run.feedback = verdict.reason
        if verdict.judged:
            run.judged = verdict.reason
        if decision == "question":
            return _question(run, stage, run.feedback)
        if stage.run == "eurus":  # anything but escalating is its answer
            return _answer(run, state.output)

    if stage.run == "judge":  # its output: the verdict per criterion and on the output
        lines = [
            f"{'✓' if c.met else '✗'} {c.text}" + (f": {c.reason}" if c.reason else "")
            for c in state.criteria
        ]
        if state.output_check is not None:
            met, why = state.output_check
            mark = "✓" if met else "✗"
            lines.append(f"{mark} Salida según sus instrucciones" + (f": {why}" if why else ""))
        state.output = "\n".join(lines)
    if stage.run == "judge" and decision != "done":
        return _judged(run, stage, decision)
    if decision == "done":
        if stage.next is None:
            run.status = "done"
            run.reason = ""
            return Action("finish", summary(run))
        return _start(run, stage.next, "")
    if decision == "blocked":
        return _fail(run, stage, run.feedback or "la etapa se bloqueó")
    if run.turns >= run.flow.max_turns:
        return _budget(run)
    if state.turns >= stage.max_turns:
        return _fail(run, stage, f"la etapa {stage.id} agotó sus {stage.max_turns} turnos")
    unjudged = outcome.check_failure is None and outcome.verdict and not outcome.verdict.judged
    message = run.feedback if unjudged else continuation(run)
    loop = _loop(run, state, message)
    if loop:
        return _pause(run, f"etapa {stage.id}: {loop}")
    return Action("send_continuation", message, run.stage)


def _question(run: Run, stage: Stage, question: str) -> Action:
    """A doubt: to the `eurus` stage the stage names, else (or from Eurus itself) to the user."""
    if stage.run == "eurus":
        return _pause(
            run, f"Eurus pasa al usuario la duda de {run.asker or 'la etapa'}:\n{question}"
        )
    target = stage.on_question
    if target in (None, "user"):
        return _pause(run, f"etapa {stage.id}: el agente necesita al usuario.\n{question}")
    state = run.current
    if state.last_question and _similar(state.last_question, question):
        return _pause(run, f"etapa {stage.id}: repite la misma duda.\n{question}")
    if state.questions >= MAX_QUESTIONS:
        return _pause(run, f"etapa {stage.id}: ya hizo {MAX_QUESTIONS} dudas a Eurus.\n{question}")
    if run.turns >= run.flow.max_turns:
        return _budget(run)
    state.questions, state.last_question = state.questions + 1, question
    run.asker = stage.id
    enter(run, target, question)
    return Action("start_stage", ask_message(run, stage, question), target)


def ask_message(run: Run, stage: Stage, question: str) -> str:
    """What the `eurus` stage gets: the doubt with what the run already knows (each stage's
    last output and the decisions taken), so it can answer without anyone repeating it."""
    lines = [f"Duda de la etapa «{stage.id}» del flujo {run.flow.name} ({run.id}):"]
    lines += [question, ""]
    inputs = [f"- {k}: {clip(str(v), 600)}" for k, v in run.inputs.items() if v]
    if inputs:
        lines += ["Entradas del flujo:", *inputs, ""]
    outputs = [
        f"--- {sid} ---\n{clip(st.output, 1500)}"
        for sid, st in run.stages.items()
        if st.output and run.flow.stages[sid].run != "eurus"
    ]
    if outputs:
        lines += ["Última salida de cada etapa:", *outputs, ""]
    if run.decisions:
        lines += ["Decisiones ya tomadas:", *[f"- {d}" for d in run.decisions[-DECISIONS:]], ""]
    lines.append(
        "Termina con «Estado: listo» si respondes o decides (tu respuesta va tal cual a la "
        "etapa), o «Estado: escalo al usuario» si debe decidirlo el usuario."
    )
    return "\n".join(lines)


# How the answer of an `eurus` stage reaches the stage that asked.
EURUS_ANSWER = "Respuesta de Eurus a tu duda:"
# The turn that carries the answer to a paused session's question (the ACP host names it).
ANSWER_TURN = "flow-answer-"


def _answer(run: Run, answer: str) -> Action:
    """Eurus answered: back to the stage that asked, in its same session, with only that."""
    asker = run.asker or (run.trail[-2] if len(run.trail) > 1 else run.flow.start)
    run.decisions.append(f"Eurus decidió ({asker}): {clip(answer, DECISION_LIMIT)}")
    run.stage, run.asker, run.feedback = asker, "", answer
    run.trail.append(asker)
    return Action("start_stage", f"{EURUS_ANSWER}\n{answer}", asker)


def _similar(a: str, b: str) -> bool:
    return SequenceMatcher(None, a, b).ratio() >= SAME_OUTPUT


def _loop(run: Run, state: StageState, message: str) -> str:
    """Why the stage is going round in circles, or "": it answers what it answered last time, or
    gets the same message again and again. Only the user can break it."""
    if state.previous.strip() and state.output.strip():
        if _similar(state.previous, state.output):
            return "el agente repite la misma respuesta que en su turno anterior"
    if message == CONTINUE:  # the agent says it is moving on: only a repeated answer is a loop
        run.last_sent, run.repeats = "", 0
        return ""
    run.repeats = run.repeats + 1 if message == run.last_sent else 1
    run.last_sent = message
    if run.repeats >= SAME_MESSAGE:
        return f"el agente recibió {run.repeats} veces seguidas el mismo mensaje sin avanzar"
    return ""


def _judged(run: Run, stage: Stage, decision: str) -> Action:
    """A `judge` stage with criteria still unmet: back to `on_fail` with what is missing, criterion
    by criterion (only that text: the agent's session already has the objective). Blocked (the
    agent needs the user), no `on_fail` or the stage's rounds used up: pause."""
    if decision == "blocked" or stage.on_fail is None:
        return _pause(run, f"etapa {stage.id}: {run.feedback or 'criterios sin cumplir'}")
    if run.current.turns >= stage.max_turns:
        return _pause(run, f"la etapa {stage.id} agotó sus {stage.max_turns} evaluaciones")
    if run.turns >= run.flow.max_turns:
        return _budget(run)
    source = run.stages.get(judged_stage(run, stage) or "")
    if source is not None:
        loop = _loop(run, source, continuation_preview(run))
        if loop:
            return _pause(run, f"etapa {stage.id}: {loop}")
    return _back(run, stage.on_fail)


def _fail(run: Run, stage: Stage, reason: str) -> Action:
    if stage.on_fail is None:
        return _pause(run, f"etapa {stage.id} bloqueada: {reason}")
    if stage.on_fail in run.stages:  # it ran: its session holds its instructions, only news go
        if run.turns >= run.flow.max_turns:
            return _budget(run)
        enter(run, stage.on_fail, reason)
        return Action("start_stage", reason, stage.on_fail)
    return _start(run, stage.on_fail, reason)


def _start(run: Run, stage_id: str, feedback: str) -> Action:
    if run.turns >= run.flow.max_turns:
        return _budget(run)
    enter(run, stage_id, feedback)
    return Action("start_stage", stage_message(run.flow.stages[stage_id], run), stage_id)


def _budget(run: Run) -> Action:
    return _pause(run, f"presupuesto agotado: {run.turns} turnos, en la etapa {run.stage}")


def _pause(run: Run, reason: str) -> Action:
    run.status = "paused"
    run.reason = reason
    return Action("pause", reason, run.stage)


def resume(run: Run, message: str = "") -> Action:
    """Reanuda una ejecución en pausa: turnos de etapa a 0 y continuación con ``message``."""
    if run.status != "paused":
        return Action("ignore")
    run.status, run.reason, run.judge_failures = "running", "", 0
    run.current.turns = 0
    run.last_sent, run.repeats = "", 0  # the user stepped in: a fresh count
    run.feedback = message
    if message.strip():
        run.decisions.append(message.strip())
    stage = run.flow.stages[run.stage]
    if stage.run == "judge" and stage.on_fail:  # what the user resolved goes to the agent
        return _back(run, stage.on_fail)
    return Action("send_continuation", continuation(run), run.stage)


def goto(run: Run, stage_id: str, note: str = "", output: str = "") -> Action:
    """The user (through Eurus) sends the run straight to ``stage_id``. ``output`` (the agent's
    last answer, e.g. a stage closed by talking to the user directly) becomes the current
    stage's output, so ``{stages.<id>.output}`` reaches the next one. A stage that never ran
    gets its own message; one that ran has it in its session: only the note goes."""
    if run.status not in ("running", "paused") or stage_id not in run.flow.stages:
        return Action("ignore")
    if output.strip():
        run.current.output = without_status(output)
    run.status, run.reason, run.judge_failures = "running", "", 0
    run.last_sent, run.repeats, run.asker = "", 0, ""
    if note.strip():
        run.decisions.append(note.strip())
    fresh = stage_id not in run.stages
    enter(run, stage_id, note.strip())
    if fresh:
        message = f"{stage_message(run.flow.stages[stage_id], run)}\n\n{note}".strip()
    else:
        message = note.strip() or CONTINUE
    return Action("start_stage", message, stage_id)


def _back(run: Run, stage_id: str) -> Action:
    """From a judge stage back to `stage_id` with what is missing. A stage that already ran
    has the objective in its session, so only that goes; one that never ran also gets its own
    message (input, prompt, output): a continuation alone would mean nothing to it."""
    feedback = continuation(run)
    fresh = stage_id not in run.stages
    enter(run, stage_id, feedback)
    if fresh:
        feedback = f"{stage_message(run.flow.stages[stage_id], run)}\n\n{feedback}".strip()
    return Action("start_stage", feedback, stage_id)


def continuation(run: Run) -> str:
    """Only what is new: each pending criterion with why. The agent's session already holds
    the objective, the criteria and the output it must deliver, so none of that is repeated
    (it cost ~2k chars a round); a reason it already got last round is only referred to, and
    the judge's summary, which restates those lines, is left out. A check failure or the
    user's word goes whole, as does a criterion added during the run (never seen)."""
    added = set(run.added.get(run.stage, []))
    lines = []
    judge = run.flow.stages[run.stage].run == "judge"
    # A work stage's criteria are its own checklist, already in its message: only a judge's
    # reasons are news.
    pending = [c for c in run.current.criteria if not c.met and (judge or c.reason)]
    for c in pending:
        name = c.text if c.text in added else _short(c.text)
        why = c.reason or "sin evidencia"
        if run.sent.get(c.text) == why:
            why = "igual que en el mensaje anterior"
        else:
            run.sent[c.text] = why
        lines.append(f"- {name}: {why}")
    check = run.current.output_check
    if check is not None and not check[0] and check[1]:
        lines.append(f"- Salida: {check[1]}")
    told = pending and all(c.reason for c in pending)  # each line says what is missing
    if run.feedback and not (told and run.feedback == run.judged):
        lines.insert(0, run.feedback)
    return "\n".join(lines) or "Continúa con lo que falta."


def continuation_preview(run: Run) -> str:
    """The continuation without marking its reasons as sent (to compare it with the last)."""
    sent = dict(run.sent)
    try:
        return continuation(run)
    finally:
        run.sent = sent


def _short(text: str, limit: int = 60) -> str:
    """A criterion the agent already has, named by its opening words."""
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


# ─── Nota y resumen ──────────────────────────────────────────────────────────

_STATUS = {
    "running": "en curso",
    "paused": "en pausa",
    "done": "terminado",
    "cancelled": "cancelado",
}


def _judge_after(run: Run) -> str | None:
    """The `judge` stage that verifies a stage without criteria (goal's work → judge)."""
    nxt = run.flow.stages[run.stage].next
    if run.current.criteria or nxt is None or run.flow.stages[nxt].run != "judge":
        return None
    return nxt


def add_criterion(run: Run, text: str) -> None:
    """A new criterion for what the run pursues: the current stage, or its judge stage."""
    judge = _judge_after(run)
    if judge is None:
        run.current.criteria.append(Criterion(text))
        return
    run.added.setdefault(judge, []).append(text)
    if judge in run.stages:
        run.stages[judge].criteria.append(Criterion(text))


def pursued(run: Run) -> list[Criterion]:
    """The criteria the run is working toward: the current stage's, or, for a stage without
    criteria followed by a `judge` stage (goal's work → judge), that judge's (as last judged)."""
    nxt = _judge_after(run)
    if nxt is None:
        return run.current.criteria
    if nxt in run.stages:
        return run.stages[nxt].criteria
    texts = expand_criteria(run.flow.stages[nxt], run) + run.added.get(nxt, [])
    return [Criterion(t) for t in texts]


def note(run: Run) -> str:
    """Una línea para el turno del usuario."""
    stage = run.flow.stages[run.stage]
    order = list(run.flow.stages)
    criteria = pursued(run)
    met = sum(c.met for c in criteria)
    parts = [
        f"flujo {run.flow.name} ({run.id})",
        f"sesión {run.session or '-'}",
        _STATUS[run.status],
        f"etapa {order.index(run.stage) + 1}/{len(order)} {run.stage}",
        f"criterios {met}/{len(criteria)}",
        f"turnos {run.current.turns}/{stage.max_turns}",
    ]
    if run.status == "paused" and run.reason:
        parts.append(f"motivo: {run.reason}")
    return " · ".join(parts).replace("\n", " ")


def summary(run: Run) -> str:
    """Detalle para consultar una ejecución: etapa, estado, turnos y cada criterio."""
    lines = [
        f"Flujo {run.flow.name} ({run.id}): {_STATUS[run.status]}, etapa {run.stage}, "
        f"{run.turns}/{run.flow.max_turns} turnos en total.",
    ]
    if run.reason:
        lines.append(f"Motivo: {run.reason}")
    for c in pursued(run):
        mark = "cumplido" if c.met else "pendiente"
        lines.append(f"- [{mark}] {c.text}" + (f": {c.reason}" if c.reason else ""))
    return "\n".join(lines)

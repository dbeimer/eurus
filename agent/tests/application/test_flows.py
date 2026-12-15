import uuid

import pytest

from eurus.adapters.flow_file import parse
from eurus.application.flows import (
    Outcome,
    Verdict,
    new_run,
    note,
    parse_verdict,
    render,
    stage_message,
    step,
)
from eurus.config.paths import FLOWS_DIR

GOAL = """---
name: goal
description: Meta con criterios
inputs:
  objective: {required: true}
  criteria: {required: true, list: true}
max_turns: 20
start: work
stages:
  - id: work
    run: acp
    input: i
    output: o
    session: current
    prompt: |
      [Meta] {inputs.objective}
      Criterios: {inputs.criteria}
      {feedback}
    criteria: "{inputs.criteria}"
---
Propón de 1 a 8 criterios.
"""


def flow_md(stages: str, *, max_turns: int = 40, start: str = "build", extra: str = "") -> str:
    return (
        "---\nname: f\ndescription: d\ninputs:\n  topic: {required: true}\n"
        f"max_turns: {max_turns}\nstart: {start}\n{extra}stages:\n{stages}---\n"
    )


FACTORY = flow_md(
    """  - id: build
    run: acp
    input: i
    output: o
    prompt: "Construye {inputs.topic}. {feedback}"
    criteria: [compila]
    max_turns: 3
    next: review
  - id: review
    run: llm
    input: i
    output: o
    provider: anthropic
    model: m
    prompt: "Revisa {stages.build.output}"
    criteria: [revisado]
    on_fail: build
"""
)


def load(text: str, tools=None):
    flow, errors = parse(text, tools)
    assert errors == []
    return flow


def run_of(text: str = FACTORY, **inputs):
    return new_run(load(text), inputs or {"topic": "x"}, cwd="/repo", run_id="r1", session="s1")


def turn() -> str:
    """A fresh agent output: the same text twice in a row is a loop."""
    return f"salida {uuid.uuid4().hex}"


def ok(*met: bool, verdict: str = "done", text: str = "") -> Outcome:
    output = (verdict == "done", "salida")  # the output against its instructions
    return Outcome(
        text or turn(), verdict=Verdict(verdict, "motivo", [(m, "por") for m in met], output=output)
    )


# ─── Validación ──────────────────────────────────────────────────────────────


def test_goal_is_valid_and_keeps_guide():
    flow = load(GOAL)
    assert flow.start == "work" and flow.inputs["criteria"].list
    assert flow.guide == "Propón de 1 a 8 criterios."


@pytest.mark.parametrize(
    ("stages", "kwargs", "expected"),
    [
        ("  - {id: build, run: robot, prompt: p}\n", {}, "stages.build.run"),
        (
            "  - {id: build, run: acp, input: i, output: o, prompt: p}\n"
            "  - {id: build, run: acp, input: i, output: o, prompt: q}\n",
            {},
            "stages.build.id: repetido",
        ),
        (
            "  - {id: build, run: acp, input: i, output: o, prompt: p}\n",
            {"start": "nada"},
            "start: etapa inexistente",
        ),
        (
            "  - {id: build, run: acp, input: i, output: o, prompt: p, next: nada}\n",
            {},
            "stages.build.next",
        ),
        (
            "  - {id: build, run: acp, input: i, output: o, prompt: p, on_fail: nada}\n",
            {},
            "stages.build.on_fail",
        ),
        (
            "  - {id: build, run: acp, input: i, output: o, prompt: '{stages.deploy.output}'}\n",
            {},
            "variable desconocida '{stages.deploy.output}'",
        ),
        (
            "  - {id: build, run: acp, input: i, output: o, prompt: '{inputs.nada}'}\n",
            {},
            "variable desconocida",
        ),
        ("  - {id: build, run: shell, command: 'echo {run.nada}'}\n", {}, "variable desconocida"),
        (
            "  - {id: build, run: acp, input: i, output: o}\n",
            {},
            "stages.build.prompt: obligatorio",
        ),
        (
            "  - {id: build, run: llm, input: i, output: o, prompt: p}\n",
            {},
            "stages.build.provider: obligatorio",
        ),
        (
            "  - {id: build, run: llm, input: i, output: o, prompt: p, provider: a}\n",
            {},
            "stages.build.model",
        ),
        ("  - {id: build, run: shell}\n", {}, "stages.build.command: obligatorio"),
        (
            "  - {id: build, run: acp, input: i, output: o, prompt: p, session: otra}\n",
            {},
            "stages.build.session",
        ),
    ],
)
def test_invalid_flows(stages, kwargs, expected):
    flow, errors = parse(flow_md(stages, **kwargs))
    assert flow is None
    assert any(expected in e for e in errors), errors


def test_unknown_tool_is_invalid_only_when_tools_are_known():
    text = flow_md(
        "  - {id: build, run: llm, input: i, output: o, prompt: p, provider: a, model: m, "
        "tools: [nada]}\n"
    )
    assert parse(text)[1] == []
    assert any("tool desconocida 'nada'" in e for e in parse(text, {"web_search"})[1])


def test_missing_top_level_fields():
    flow, errors = parse("---\nstages: []\n---\n")
    assert flow is None
    assert {"name: obligatorio", "description: obligatorio", "start: obligatorio"} <= set(errors)


def test_shell_braces_that_are_not_variables_stay_literal():
    run = run_of(flow_md("  - {id: build, run: shell, command: 'echo ${HOME} {inputs.topic}'}\n"))
    assert render(run.flow.stages["build"].command, run) == "echo ${HOME} x"


# ─── render ──────────────────────────────────────────────────────────────────


def test_render_goal_prompt_and_criteria():
    run = run_of(GOAL, objective="tests verdes", criteria=["auth pasa", "lint limpio"])
    text = render(run.flow.stages["work"].prompt, run)
    assert "[Meta] tests verdes" in text
    assert "\n- auth pasa\n- lint limpio" in text
    assert [c.text for c in run.current.criteria] == ["auth pasa", "lint limpio"]


def test_render_stage_output_and_feedback():
    run = run_of()
    step(run, ok(True, text="salida"))
    assert run.stage == "review"
    assert render("{stages.build.output}|{feedback}|{run.cwd}", run) == "salida||/repo"
    run.feedback = "falta algo"
    assert render("{feedback}", run) == "falta algo"


# ─── step ────────────────────────────────────────────────────────────────────


def test_failed_check_sends_continuation_with_its_output_without_judge():
    run = run_of()
    action = step(run, Outcome("salida", check_failure="pytest salió con 1"))
    assert action.kind == "send_continuation"
    # The stage's criteria are its own checklist, already sent: only the failure is news.
    assert action.message == "pytest salió con 1"
    assert run.current.turns == 1 and run.judge_failures == 0


def test_done_goes_to_next_then_finishes():
    run = run_of()
    action = step(run, ok(True, text="salida"))
    assert (action.kind, action.stage) == ("start_stage", "review")
    assert action.message.startswith(
        "Entrada (lo que recibes):\ni\n\nRevisa salida\n\nSalida (lo que debes entregar):\no\n\n"
        "Antes de dar la etapa por lista, cumple:\n- revisado\n\n"
        "Termina cada turno con una última línea: «Estado: listo»"
    )
    assert "«Estado: no aprobada»" in action.message  # review has on_fail
    assert step(run, ok(True)).kind == "finish"
    assert run.status == "done"


def test_done_with_pending_criteria_continues():
    run = run_of(GOAL, objective="o", criteria=["a", "b"])
    action = step(run, ok(True, False))
    assert action.kind == "send_continuation"
    assert "- b" in action.message and "- a" not in action.message


def test_continuation_names_missing_evidence_per_criterion():
    run = run_of(GOAL, objective="o", criteria=["archivo en el Escritorio", "fuentes citadas"])
    verdict = Verdict("done", "dice que terminó", [(False, "no muestra la ruta"), (True, "URLs")])
    action = step(run, Outcome("Listo, ya está.", verdict=verdict))
    assert action.kind == "send_continuation"
    assert "- archivo en el Escritorio: no muestra la ruta" in action.message
    # Only what is new: the met criterion, the standing rules and the judge's summary (which
    # restates the lines) are not repeated.
    assert action.message == "- archivo en el Escritorio: no muestra la ruta"


def test_continuation_refers_to_a_reason_the_agent_already_got():
    """Run adfaf3: the same long reason went to the agent round after round."""
    run = run_of(GOAL, objective="o", criteria=["a", "b"])
    step(
        run, Outcome(turn(), verdict=Verdict("continue", "r", [(False, "sin ruta"), (False, "y")]))
    )
    action = step(
        run, Outcome(turn(), verdict=Verdict("continue", "r", [(False, "sin ruta"), (False, "z")]))
    )
    assert action.message == "- a: igual que en el mensaje anterior\n- b: z"


def test_judge_summary_goes_when_a_criterion_has_no_reason():
    run = run_of(GOAL, objective="o", criteria=["a"])
    action = step(run, Outcome("x", verdict=Verdict("continue", "falta el informe", [(False, "")])))
    assert action.message == "falta el informe"  # a reasonless work criterion is no news


def test_resume_decision_reaches_agent_and_judge_above_the_criteria():
    """Run adfaf3: the user decided to keep a change, the judge kept failing the criterion
    against it and the run paused three times."""
    from eurus.application.flows import judge_prompt, resume

    run = run_of(GOAL, objective="o", criteria=["no tocar sesiones compartidas"])
    step(run, Outcome("x", verdict=Verdict("blocked", "decide", [(False, "rama compartida")])))
    assert run.status == "paused"
    action = resume(run, "Mantener la rama de sesión compartida")
    assert action.message.startswith("Mantener la rama de sesión compartida\n")
    assert run.decisions == ["Mantener la rama de sesión compartida"]
    prompt = judge_prompt(run, "hecho")
    assert "User decisions (they take precedence):\n- Mantener la rama" in prompt
    assert prompt.index("User decisions") < prompt.index("Agent output:")


def test_continuation_names_a_long_criterion_by_its_opening_words():
    long = "Un análisis de viabilidad técnica con al menos dos opciones de implementación y más"
    run = run_of(GOAL, objective="o", criteria=[long])
    action = step(run, Outcome("x", verdict=Verdict("continue", "", [(False, "falta")])))
    assert action.message == "- Un análisis de viabilidad técnica con al menos dos opciones…: falta"


def test_met_criterion_stays_met_and_judge_sees_it():
    from eurus.application.flows import judge_prompt

    run = run_of(GOAL, objective="o", criteria=["a", "b"])
    step(run, Outcome("x", verdict=Verdict("continue", "", [(True, "visto a"), (False, "")])))
    step(run, Outcome("y", verdict=Verdict("continue", "", [(False, "no repite a"), (False, "")])))
    assert [c.met for c in run.current.criteria] == [True, False]
    assert "1. a (verified earlier: visto a)" in judge_prompt(run, "z")


@pytest.mark.parametrize(("on_fail", "expected"), [(True, "start_stage"), (False, "pause")])
def test_blocked_with_and_without_on_fail(on_fail, expected):
    run = run_of()
    step(run, ok(True))
    if not on_fail:
        run.flow.stages["review"].on_fail = None
    action = step(run, ok(False, verdict="blocked"))
    assert action.kind == expected
    if on_fail:
        assert run.stage == "build" and run.feedback == "motivo"
        assert "motivo" in action.message
        assert not any(c.met for c in run.current.criteria)
    else:
        assert run.status == "paused" and "review" in run.reason


def test_stage_budget_goes_to_on_fail_or_pauses():
    run = run_of()
    for _ in range(2):
        assert step(run, ok(False, verdict="continue")).kind == "send_continuation"
    action = step(run, ok(False, verdict="continue"))
    assert action.kind == "pause" and "agotó sus 3 turnos" in run.reason


def test_flow_budget_pauses():
    run = run_of(
        flow_md("  - {id: build, run: acp, input: i, output: o, prompt: p}\n", max_turns=2)
    )
    step(run, ok(verdict="continue"))
    action = step(run, ok(verdict="continue"))
    assert action.kind == "pause" and "2 turnos" in run.reason
    assert step(run, ok()).kind == "ignore"


def test_next_cycle_is_cut_by_flow_budget():
    text = flow_md(
        "  - {id: build, run: acp, input: i, output: o, prompt: p, next: review}\n"
        "  - {id: review, run: acp, input: i, output: o, prompt: q, next: build}\n",
        max_turns=3,
    )
    run = run_of(text)
    kinds = [step(run, ok()).kind for _ in range(3)]
    assert kinds == ["start_stage", "start_stage", "pause"]
    assert run.turns == 3


def test_unreadable_judge_keeps_criteria_and_pauses_after_three():
    run = run_of(GOAL, objective="o", criteria=["a", "b"])
    step(run, ok(True, False, verdict="continue"))

    def bad():
        return Outcome(turn(), verdict=parse_verdict("no es json", 2))

    assert step(run, bad()).kind == "send_continuation"
    assert [c.met for c in run.current.criteria] == [True, False]
    assert step(run, bad()).kind == "send_continuation"
    action = step(run, bad())
    assert action.kind == "pause" and run.reason == "el juez no responde"


def test_good_judge_resets_failure_count():
    run = run_of(GOAL, objective="o", criteria=["a"])

    def bad():
        return Outcome(turn(), verdict=parse_verdict("", 1))

    step(run, bad())
    step(run, bad())
    step(run, ok(False, verdict="continue"))
    assert step(run, bad()).kind == "send_continuation"


# ─── parse_verdict ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "verdict", "criteria", "failed"),
    [
        (
            '{"verdict": "done", "reason": "r", "criteria": [{"met": true, "reason": "ok"}]}',
            "done",
            [(True, "ok")],
            False,
        ),
        ('```json\n{"verdict": "BLOCKED", "reason": "r"}\n```', "blocked", None, False),
        (
            'Veredicto: {"verdict": "continue", "reason": "r", "criteria": []}',
            "continue",
            None,
            False,
        ),
        ('{"done": true, "reason": "r"}', "done", None, False),
        ('{"verdict": "wait", "reason": "r"}', "continue", None, False),
        ("nada", "continue", None, True),
    ],
)
def test_parse_verdict(raw, verdict, criteria, failed):
    v = parse_verdict(raw, 1)
    assert (v.verdict, v.criteria, v.failed) == (verdict, criteria, failed)


# ─── note ────────────────────────────────────────────────────────────────────


def test_note_fits_in_one_line():
    run = run_of(GOAL, objective="o", criteria=["a", "b", "c"])
    step(run, ok(True, True, False, verdict="continue"))
    line = note(run)
    assert "\n" not in line
    assert "criterios 2/3" in line and "turnos 1/20" in line and "etapa 1/1" in line


def test_bundled_goal_flow_is_valid_and_renders_objective_and_criteria():
    flow = load((FLOWS_DIR / "goal/FLOW.md").read_text())
    assert flow.stages["work"].run == "acp" and set(flow.inputs) == {"objective", "criteria"}
    assert "1 a 8 criterios" in flow.guide
    run = new_run(flow, {"objective": "tests verdes", "criteria": ["auth", "lint"]}, "/r", "r")
    message = stage_message(flow.stages["work"], run)
    assert "La meta: tests verdes" in message and "\n- auth\n- lint" in message
    assert message.index("Entrada") < message.index("[Meta]") < message.index("Salida")


def test_work_block_needs_input_instructions_and_output():
    _, errors = parse(flow_md("  - {id: build, run: acp, prompt: p}\n"))
    assert "stages.build.input: obligatorio en etapas acp" in errors
    assert "stages.build.output: obligatorio en etapas acp" in errors
    _, errors = parse(flow_md("  - {id: build, run: llm, provider: a, model: m, input: i}\n"))
    assert {
        "stages.build.prompt: obligatorio en etapas llm",
        "stages.build.output: obligatorio en etapas llm",
    } <= set(errors)
    _, errors = parse(
        flow_md("  - {id: build, run: acp, input: '{inputs.nada}', prompt: p, output: o}\n")
    )
    assert "stages.build.input: variable desconocida '{inputs.nada}'" in errors


def test_parse_verdict_takes_the_first_object_around_prose():
    raw = 'Veredicto:\n{"verdict": "done", "reason": "ok", "criteria": [{"met": true}]}\nNota: {x}'
    v = parse_verdict(raw, 1)
    assert not v.failed and v.verdict == "done" and v.criteria == [(True, "")]


def test_judge_prompt_marks_met_criterion_without_a_reason():
    from eurus.application.flows import judge_prompt

    run = run_of(GOAL, objective="o", criteria=["a", "b"])
    step(run, Outcome("x", verdict=Verdict("continue", "", [(True, ""), (False, "falta b")])))
    assert "1. a (verified earlier)\n2. b" in judge_prompt(run, "z")


# ─── Estado del agente y bucles ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "verdict"),
    [
        ("hecho\nEstado: listo", "done"),
        ("hecho\n**Estado:** listo", "done"),
        ("Aprobada.\nEstado: aprobada", "done"),
        ("falta 3.2\nEstado: no aprobada", "blocked"),
        ("¿A o B?\nESTADO: necesito al usuario", "question"),
        ("¿A o B?\nEstado: tengo una duda", "question"),
        ("Que lo decida él.\nEstado: escalo al usuario", "question"),
        ("avancé\nEstado: sigo", "continue"),
        ("sin línea", "continue"),
    ],
)
def test_status_line_decides_the_turn(text, verdict):
    from eurus.application.flows import status_verdict

    got = status_verdict(text)
    assert got.verdict == verdict and not got.judged


def test_status_line_is_not_part_of_the_delivered_output():
    run = run_of()
    step(
        run,
        Outcome("spec en openspec/x\nEstado: listo", verdict=status_verdict_of("Estado: listo")),
    )
    assert run.stages["build"].output == "spec en openspec/x"


def test_question_pauses_even_with_on_fail():
    """review asks the user: that is a pause, not a rejection back to build."""
    run = run_of()
    step(run, ok(True))
    action = step(
        run,
        Outcome(
            "¿3.2 entra?\nEstado: necesito al usuario",
            verdict=status_verdict_of("¿3.2 entra?\nEstado: necesito al usuario"),
        ),
    )
    assert action.kind == "pause" and run.stage == "review" and "¿3.2 entra?" in run.reason


def status_verdict_of(text: str) -> Verdict:
    from eurus.application.flows import status_verdict

    return status_verdict(text)


def test_rejection_goes_back_with_only_what_failed_to_a_stage_that_ran():
    run = run_of()
    step(run, ok(True))
    text = "No aprobada: falta 3.2\nEstado: no aprobada"
    action = step(run, Outcome(text, verdict=status_verdict_of(text)))
    assert (action.kind, action.stage) == ("start_stage", "build")
    assert action.message == text  # build's session has its prompt: not sent again


def test_same_answer_twice_is_a_loop():
    run = run_of()
    answer = "No puedo arreglar la comprobación: es una frase, no un comando."
    assert step(run, Outcome(answer, check_failure="sh: syntax error")).kind == "send_continuation"
    action = step(run, Outcome(answer + " ", check_failure="sh: syntax error"))
    assert action.kind == "pause" and "repite la misma respuesta" in run.reason


def test_same_message_three_times_is_a_loop_even_if_the_answers_vary():
    """Run d19958: the same check failure, answers worded differently each time."""
    run = run_of(FACTORY.replace("max_turns: 3", "max_turns: 8"))
    answers = ["Busqué el comando en la guía.", "La frase no está en el repo.", "Sigo sin poder."]
    kinds = [step(run, Outcome(a, check_failure="código 2")).kind for a in answers]
    assert kinds == ["send_continuation", "send_continuation", "pause"]
    assert "3 veces seguidas el mismo mensaje" in run.reason


def test_declared_progress_is_not_a_loop():
    run = run_of(FACTORY.replace("max_turns: 3", "max_turns: 8"))
    for text in ["Modelo hecho.", "Guardado en disco listo.", "Lectura al arrancar."]:
        text += "\nEstado: sigo"
        assert step(run, Outcome(text, verdict=status_verdict_of(text))).kind == "send_continuation"


# ─── Dudas a Eurus (on_question) ─────────────────────────────────────────────

ASKING = flow_md(
    """  - id: build
    run: acp
    input: i
    output: o
    prompt: p
    on_question: eurus
    max_turns: 8
  - id: eurus
    run: eurus
    prompt: Responde las dudas de build.
"""
)


def doubt(text: str) -> Outcome:
    out = f"{text}\nEstado: tengo una duda"
    return Outcome(out, verdict=status_verdict_of(out))


def test_a_doubt_goes_to_eurus_and_its_answer_back_to_the_stage_alone():
    run = run_of(ASKING)
    action = step(run, doubt("¿El historial guarda 50 o 100 mensajes?"))
    assert (action.kind, action.stage) == ("start_stage", "eurus")
    assert action.message.startswith("Duda de la etapa «build»")
    assert "¿El historial guarda 50 o 100 mensajes?" in action.message
    assert "«Estado: escalo al usuario»" in action.message

    answer = "50, como dice el spec.\nEstado: listo"
    action = step(run, Outcome(answer, verdict=status_verdict_of(answer)))
    assert (action.kind, action.stage) == ("start_stage", "build")
    assert action.message == "Respuesta de Eurus a tu duda:\n50, como dice el spec."
    assert run.decisions == ["Eurus decidió (build): 50, como dice el spec."]
    assert run.trail == ["build", "eurus", "build"] and run.current.turns == 1  # its turns kept


def test_eurus_escalates_to_the_user():
    run = run_of(ASKING)
    step(run, doubt("¿Borramos los datos viejos?"))
    out = "Es una decisión de producto.\nEstado: escalo al usuario"
    action = step(run, Outcome(out, verdict=status_verdict_of(out)))
    assert action.kind == "pause" and "Eurus pasa al usuario la duda de build" in run.reason


def test_the_same_doubt_again_pauses_instead_of_asking_eurus():
    run = run_of(ASKING)
    step(run, doubt("¿Uso SQLite o JSON para guardar?"))
    step(run, Outcome("JSON.\nEstado: listo", verdict=status_verdict_of("Estado: listo")))
    action = step(run, doubt("¿Uso SQLite o JSON para guardar? "))
    assert action.kind == "pause" and "repite la misma duda" in run.reason


def test_a_stage_may_ask_eurus_only_a_few_times():
    from eurus.application.flows import MAX_QUESTIONS

    run = run_of(ASKING)
    doubts = [
        "¿JSON o SQLite?",
        "La ruta del archivo no está en el spec: ¿storage/ o el directorio de la app?",
        "¿Cuántos mensajes como máximo se guardan?",
        "¿Se borran los permisos al reiniciar?",
    ]
    for text in doubts[:MAX_QUESTIONS]:
        step(run, doubt(text))
        step(run, Outcome("Hecho así.", verdict=status_verdict_of("Estado: listo")))
    action = step(run, doubt(doubts[-1]))
    assert action.kind == "pause" and f"ya hizo {MAX_QUESTIONS} dudas" in run.reason


def test_on_question_must_be_user_or_an_eurus_stage():
    flow, errors = parse(ASKING.replace("on_question: eurus", "on_question: nada"))
    assert flow is None and any("on_question" in e for e in errors)
    assert parse(ASKING.replace("on_question: eurus", "on_question: user"))[1] == []


def test_client_tools_are_valid_before_the_client_connects():
    text = ASKING.replace("prompt: Responde", "tools: [client_acp_show]\n    prompt: Responde")
    assert parse(text, {"web_search"})[1] == []


def test_acp_is_only_the_voice_brain():
    stage = "  - {id: build, run: llm, provider: acp, model: m, input: i, prompt: p, output: o}\n"
    _, errors = parse(flow_md(stage))
    assert any(e.startswith("stages.build.provider: acp") for e in errors)
    ok = (
        "  - {id: build, run: llm, provider: anthropic, model: m, input: i, prompt: p, output: o}\n"
    )
    _, errors = parse(flow_md(ok, extra="judge: {provider: acp, model: m}\n"))
    assert any(e.startswith("judge.provider: acp") for e in errors)

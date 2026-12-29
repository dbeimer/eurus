import asyncio
import json
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from eurus.adapters import flow_file
from eurus.adapters.livekit import factory
from eurus.adapters.livekit.flow_rpc import FlowEngine, FlowError
from eurus.application import flows as F
from eurus.config.paths import FLOWS_DIR

pytestmark = pytest.mark.asyncio

INPUTS = {"objective": "correo", "criteria": ["a", "b"]}


def goal(run: str = "acp", max_turns: int = 6) -> F.Flow:
    """`goal` folded into one work stage whose criteria are its own checklist and whose
    `Estado:` line moves it (no hidden judge); the shipped two-stage goal has tests below."""
    flow, errors = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    assert not errors
    del flow.stages["judge"]
    stage = flow.stages["work"]
    stage.criteria, stage.next, stage.output = ["{inputs.criteria}"], None, ""
    stage.run, stage.max_turns = run, max_turns
    if run == "llm":
        stage.provider, stage.model = "anthropic", "m"
    flow.judge = {"provider": "anthropic", "model": "judge"}
    return flow


def verdict(kind: str, *met: bool) -> str:
    return json.dumps(
        {
            "verdict": kind,
            "reason": f"r-{kind}",
            "criteria": [{"met": m} for m in met],
            "output": {"met": kind == "done", "reason": f"salida-{kind}"},
        }
    )


class Script:
    """LLM falso: el agente responde lo que diga `replies` (o «turno N»); el juez de una etapa
    `judge` devuelve los veredictos en orden."""

    def __init__(self, *verdicts: str, replies: list[str] | None = None):
        self.verdicts = list(verdicts)
        self.replies = list(replies or [])
        self.sent: list[str] = []

    async def llm_for(self, provider, model):
        return model

    async def complete(self, llm, ctx):
        if llm == "judge":
            return self.verdicts.pop(0)
        self.sent.append(ctx.items[-1].text_content)
        return self.replies.pop(0) if self.replies else f"turno {len(self.sent)}"


def fake_voice(host="desk", busy=False):
    sessions = [{"session": "s1", "cwd": "/repo", "isActive": True, "busy": busy}]

    async def resolve(session):
        return next((s for s in sessions if session in (None, s["session"])), None)

    return SimpleNamespace(
        host=host,
        _resolve=resolve,
        send=AsyncMock(return_value="sent"),
        _rpc=AsyncMock(return_value={"success": True, "session": "s2"}),
        _enter=AsyncMock(),
        queue=SimpleNamespace(sources={}, post=AsyncMock()),
        runtime=SimpleNamespace(),
        _flush=AsyncMock(),
        outbox=SimpleNamespace(withdraw=AsyncMock()),
    )


def engine_for(script: Script, notices: list[str] | None = None, **kwargs) -> FlowEngine:
    on_notice = (lambda run, text: notices.append(text)) if notices is not None else None
    return FlowEngine(
        llm_for=script.llm_for,
        complete=script.complete,
        available=lambda p: True,
        on_notice=on_notice,
        **kwargs,
    )


# ─── Ejecutor llm ────────────────────────────────────────────────────────────


async def test_llm_goal_status_lines_pause_for_the_user_continue_and_finish():
    """No hidden judge: the agent's `Estado:` line moves the stage."""
    script = Script(
        replies=[
            "¿Para qué cliente?\nEstado: necesito al usuario",
            "Hice a.\nEstado: sigo",
            "Hice b.\n**Estado:** listo",
        ]
    )
    notices: list[str] = []
    engine = engine_for(script, notices)
    run = await engine.launch(goal("llm"), INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "paused" and "¿Para qué cliente?" in run.reason
    assert "La meta: correo" in script.sent[0] and "- a\n- b" in script.sent[0]
    assert "«Estado: listo»" in script.sent[0]
    assert len(notices) == 1 and "en pausa" in notices[0]

    await engine.resume(run.id, "el cliente es Ana")
    await engine.wait(run.id)
    assert run.status == "done" and run.turns == 3
    assert "el cliente es Ana" in script.sent[1]
    assert script.sent[2] == "Continúa con lo que falta."
    assert all(c.met for c in run.current.criteria)  # the agent's checklist, done
    assert len(notices) == 2 and "terminado" in notices[1]


async def test_a_turn_without_status_line_is_reminded_then_a_loop_pauses():
    script = Script(  # never a status line, each turn different
        replies=["Leí el motor.", "Escribí dos pruebas nuevas en otro archivo.", "Ruff pasó."]
    )
    engine = engine_for(script, [])
    run = await engine.launch(goal("llm"), INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert script.sent[1] == F.STATUS_MISSING
    assert run.status == "paused" and "3 veces seguidas el mismo mensaje" in run.reason
    assert len(script.sent) == 3


async def test_stage_budget_pauses_without_on_fail():
    script = Script(replies=["Hice a.\nEstado: sigo", "Ahora c.\nEstado: sigo"])
    engine = engine_for(script, [])
    run = await engine.launch(goal("llm", max_turns=2), INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "paused" and "agotó sus 2 turnos" in run.reason


async def test_failed_check_skips_judge():
    flow = goal("llm", max_turns=1)
    flow.stages["work"].checks = ["false"]
    engine = engine_for(Script(), [])  # el juez no debe llamarse: pop() fallaría
    run = await engine.launch(flow, INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "paused" and run.feedback.startswith("La comprobación `false`")


# ─── Ejecutor acp ────────────────────────────────────────────────────────────


async def test_acp_goal_sends_prompt_continues_and_finishes_with_notice():
    voice = fake_voice()
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(goal(), INPUTS)
    assert (run.session, run.cwd) == ("s1", "/repo")
    session, prompt = voice.send.call_args.args
    assert session == "s1" and "La meta: correo" in prompt and "- a\n- b" in prompt
    assert engine.takes("s1") and not engine.takes("otra")

    await engine.on_turn("s1", "t1", "hice a\nEstado: sigo")
    assert voice.send.call_args.args[1] == "Continúa con lo que falta."
    voice.queue.post.assert_not_called()
    await engine.on_turn("s1", "t1", "hice a\nEstado: sigo")  # reenvío del mismo turno
    assert voice.send.call_count == 2

    await engine.on_turn("s1", "t2", "hice b\nEstado: listo")
    assert run.status == "done" and not engine.takes("s1")
    notice = voice.queue.post.call_args.args[0]
    assert (notice.source, notice.kind, notice.subject) == ("flow", "flow_finished", run.id)
    assert notice.origin == (run.id,) and notice.text.startswith("terminado en")
    assert notice.data == {"name": "flujo goal", "topic": "goal · work"}
    voice._flush.assert_awaited_with("s1")


async def test_acp_new_session_uses_profile_and_cwd(tmp_path):
    voice = fake_voice()
    flow = goal()
    flow.stages["work"].session, flow.stages["work"].agent = "new", "opencode"
    flow.stages["work"].model = "sonnet"
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(flow, INPUTS, cwd=str(tmp_path))
    method, payload = voice._rpc.call_args.args
    assert method == "createAcpSession"
    assert payload["profile"] == "opencode" and payload["cwd"] == str(tmp_path)
    assert payload["model"] == "sonnet"
    assert "message" not in payload  # created empty: a message here would be a voice turn
    session, message = voice.send.call_args.args
    assert session == "s2" and "La meta: correo" in message
    assert voice.send.call_args.kwargs["turn_id"].startswith(f"flow-{run.id}-")
    assert engine._brief(run)["sessions"] == ["s2"]
    assert engine.takes("s2") and run.session is None


async def test_acp_queued_send_waits_for_delivery():
    voice = fake_voice()
    voice.send.return_value = "queued"
    engine = engine_for(Script(), voice=voice)
    await engine.launch(goal(), INPUTS)
    assert not engine.takes("s1")  # el turno que termina es el del usuario
    engine.delivered("s1")
    assert engine.takes("s1")


async def test_acp_interrupt_pauses_quietly_and_resume_sends_continuation():
    voice = fake_voice()
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(goal(), INPUTS)
    await engine.interrupt("s1", "el usuario canceló su turno")
    assert run.status == "paused" and not engine.takes("s1")
    voice.queue.post.assert_not_called()
    await engine.on_turn("s1", "t1", "x")  # pausada: no se evalúa
    await engine.resume(run.id, "sigue")
    assert run.status == "running" and "sigue" in voice.send.call_args.args[1]


async def test_closed_panel_pauses_run():
    engine = engine_for(Script(), voice=fake_voice())
    run = await engine.launch(goal(), INPUTS)
    await engine.closed({"otra"})
    assert run.status == "paused" and run.reason == "sesión cerrada"


async def test_launch_errors():
    engine = engine_for(Script(), voice=fake_voice(host=None))
    with pytest.raises(FlowError) as exc:
        await engine.launch(goal(), INPUTS)
    assert exc.value.code == "no_acp_client"

    engine = engine_for(Script(), voice=fake_voice())
    with pytest.raises(FlowError) as exc:
        await engine.launch(goal(), {"objective": "x"})
    assert (exc.value.code, exc.value.detail) == ("missing_input", "criteria")
    await engine.launch(goal(), INPUTS)
    with pytest.raises(FlowError) as exc:
        await engine.launch(goal(), INPUTS)
    assert exc.value.code == "session_busy"

    engine._available = lambda p: p != "anthropic"
    with pytest.raises(FlowError) as exc:
        await engine.launch(goal("llm"), INPUTS)
    assert (exc.value.code, exc.value.detail) == ("provider_unavailable", "anthropic")


async def test_flow_run_event_on_each_change():
    emit = AsyncMock()
    engine = engine_for(Script(), emit=emit, voice=fake_voice())
    run = await engine.launch(goal(), INPUTS)
    await engine.on_turn("s1", "t1", "Estado: listo")
    kinds = [c.args[0] for c in emit.call_args_list]
    assert kinds == ["FLOW_RUN", "FLOW_RUN"]
    assert emit.call_args.args[1] == {
        "run": run.id,
        "flow": "goal",
        "stage": "work",
        "status": "done",
        "turn": 1,
        "met": 2,
        "total": 2,
        "sessions": ["s1"],
    }


# ─── Tools y nota ────────────────────────────────────────────────────────────


def tool(engine, name):
    return next(t for t in engine.tools if t.id == name)


async def test_tools_launch_control_and_errors():
    voice = fake_voice()
    engine = engine_for(Script(), voice=voice, voice_llm=lambda: "judge")  # goal sin `judge`
    flow_run, flow = tool(engine, "flow_run"), tool(engine, "flow")
    assert json.loads(await flow("status")) == {"error": "no_run", "detail": ""}
    missing = json.loads(await flow_run("goal", json.dumps({"objective": "x"})))
    assert missing == {"error": "missing_input", "detail": "criteria"}
    assert json.loads(await flow_run("nada", "{}"))["error"] == "unknown_flow"
    assert json.loads(await flow_run("goal", "no json"))["error"] == "invalid_inputs"

    result = json.loads(await flow_run("goal", json.dumps(INPUTS)))
    assert result["success"] and "criterios 0/2" in result["note"]
    busy = json.loads(await flow_run("goal", json.dumps(INPUTS)))
    assert busy["error"] == "session_busy"

    assert "- [pendiente] c" in json.loads(await flow("add", criterion="c"))["status"]
    assert "en pausa" in json.loads(await flow("pause"))["status"]
    assert "en curso" in json.loads(await flow("resume", criterion="ya está"))["status"]
    assert "ya está" in voice.send.call_args.args[1]
    assert "cancelado" in json.loads(await flow("cancel", run=result["run"]))["status"]


async def test_flow_list_reports_valid_and_invalid(tmp_path):
    (tmp_path / "goal").mkdir()
    (tmp_path / "goal/FLOW.md").write_text((FLOWS_DIR / "goal/FLOW.md").read_text())
    (tmp_path / "roto").mkdir()
    (tmp_path / "roto/FLOW.md").write_text(
        "---\nname: roto\ndescription: d\nstart: x\nstages:\n  - {id: x, run: robot}\n---\n"
    )
    engine = engine_for(Script(), flows_dir=tmp_path)
    result = json.loads(await tool(engine, "flow")("list"))
    assert [f["name"] for f in result["flows"]] == ["goal"]
    assert result["flows"][0]["inputs"]["criteria"] == {"required": True, "list": True}
    assert result["invalid"][0]["file"].endswith("roto/FLOW.md")
    assert any("stages.x.run" in e for e in result["invalid"][0]["errors"])


# ─── build_llm ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("provider", "env"),
    [
        ("openai", "EURUS_OPENAI_API_KEY"),
        ("openrouter", "EURUS_OPENROUTER_API_KEY"),
        ("anthropic", "EURUS_ANTHROPIC_API_KEY"),
    ],
)
async def test_build_llm_per_provider(monkeypatch, provider, env):
    monkeypatch.setenv(env, "test")
    assert factory.provider_available(provider)
    llm = await factory.build_llm(provider, "m")
    assert llm.model == "m"
    monkeypatch.delenv(env)
    assert not factory.provider_available(provider)


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-sonnet-5-6", {"output_config": {"effort": "low"}}),
        ("claude-haiku-5-5", {"thinking": {"type": "disabled"}}),
        ("claude-opus-5-6", {}),
    ],
)
async def test_only_the_voice_sonnet_thinks_with_low_effort(monkeypatch, model, expected):
    from livekit.agents import APIConnectOptions, llm

    monkeypatch.setenv("EURUS_ANTHROPIC_API_KEY", "test")

    async def sent(brain) -> dict:
        request = {}

        async def create(**kwargs):
            request.update(kwargs)
            raise RuntimeError("no network")

        monkeypatch.setattr(brain._client.messages, "create", create)
        ctx = llm.ChatContext()
        ctx.add_message(role="user", content="hola")
        with pytest.raises(Exception):
            async with brain.chat(
                chat_ctx=ctx, conn_options=APIConnectOptions(max_retry=0)
            ) as stream:
                async for _ in stream:
                    pass
        return request

    config = {
        "pipeline": {"llm_provider": "anthropic", "llm_model": model, "turn_detection": "vad"}
    }
    session = await factory.create_session(config, "pipeline", interaction="text")
    voice = await sent(session.llm)
    assert (
        voice["model"] == model
        and {k: voice[k] for k in ("thinking", "output_config") if k in voice} == expected
    )
    judge = await sent(await factory.build_llm("anthropic", model))  # flows keep the default
    assert judge["model"] == model and "output_config" not in judge
    assert "thinking" not in judge


async def test_build_llm_ollama_loads_the_model_when_chosen(monkeypatch):
    monkeypatch.delenv("EURUS_OLLAMA_URL", raising=False)
    loads = []
    monkeypatch.setattr(factory, "_preload", lambda url, body, *_: loads.append((url, body)))
    assert factory.provider_available("ollama")
    llm = await factory.build_llm("ollama", "eurus-qwen3.5")
    assert llm.model == "eurus-qwen3.5"
    assert str(llm._client.base_url).startswith("http://localhost:11434/v1")
    assert llm._opts.reasoning_effort == "none"
    assert llm._opts.extra_body == {"keep_alive": -1}  # nunca se descarga
    await asyncio.sleep(0.05)
    assert loads == [
        ("http://localhost:11434/api/generate", {"model": "eurus-qwen3.5", "keep_alive": -1})
    ]


def test_ollama_waits_for_the_prompt_and_does_not_retry():
    llm = factory._conn_options("ollama").llm_conn_options
    assert llm.timeout >= 300 and llm.max_retry == 0
    assert factory._conn_options("openrouter").llm_conn_options.timeout == 10


def test_preload_posts_json_and_survives_a_missing_server(monkeypatch):
    sent = []

    class Reply:
        def read(self):
            return b"{}"

    def urlopen(request, timeout):
        sent.append(
            (request.full_url, json.loads(request.data), request.get_header("Authorization"))
        )
        return Reply()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    factory._preload("http://x/api/generate", {"model": "m"}, {"Authorization": "Bearer k"}, "m")
    assert sent == [("http://x/api/generate", {"model": "m"}, "Bearer k")]
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    factory._preload("http://x/api/generate", {}, {}, "m")  # sin servidor: solo un aviso


async def test_build_llm_unknown_provider():
    assert not factory.provider_available("robot")
    with pytest.raises(ValueError):
        await factory.build_llm("robot")


async def test_file_evidence_reads_cited_files_and_reports_missing(tmp_path):
    from eurus.adapters.livekit.flow_rpc import file_evidence

    f = tmp_path / "resumen.md"
    f.write_text("# LangChain es el más usado")
    out = file_evidence(
        f"Escribí {f}. También {tmp_path}/falta.md, ver https://x.com/a.md", str(tmp_path)
    )
    assert "# LangChain es el más usado" in out
    assert f"{tmp_path}/falta.md: NOT FOUND" in out and "x.com" not in out


def test_file_evidence_reads_paths_relative_to_the_run_folder(tmp_path):
    """Run 202a96: the agent cited openspec/…/proposal.md and the judge, not seeing it,
    asked for its content for another round."""
    from eurus.adapters.livekit.flow_rpc import file_evidence

    (tmp_path / "openspec/c").mkdir(parents=True)
    (tmp_path / "openspec/c/proposal.md").write_text("## Why")
    out = file_evidence("[proposal](openspec/c/proposal.md), 4/4 artefactos", str(tmp_path))
    assert "--- openspec/c/proposal.md" in out and "## Why" in out
    assert file_evidence("openspec/c/proposal.md") == ""  # no folder: nothing relative


def test_file_evidence_ignores_tilde_approximations(tmp_path):
    from eurus.adapters.livekit.flow_rpc import file_evidence

    # «~1» era un usuario para expanduser: RuntimeError y la etapa en pausa (run 202a96)
    assert file_evidence("Unas ~150 líneas, ~1 KB", str(tmp_path)) == ""


# ─── Ejecutor llm con tools (tarea 3.1) ──────────────────────────────────────


def tool_flow(tools: list[str], max_steps: int = 12) -> F.Flow:
    flow = goal("llm", max_turns=1)
    flow.stages["work"].tools, flow.stages["work"].max_steps = tools, max_steps
    return flow


def tool_kit():
    from livekit.agents import RunContext, function_tool

    calls = []

    @function_tool()
    async def get_time(context: RunContext) -> str:
        """Time."""
        calls.append(("get_time", context))
        return "las 10"

    @function_tool()
    async def terminal(context: RunContext, command: str) -> str:
        """Shell."""
        calls.append(("terminal", command))
        return "nunca"

    return {"get_time": get_time, "terminal": terminal}, calls


def chat_script(*steps):
    """Chat falso: cada paso es (texto, [(tool, args)]); guarda las tools ofrecidas."""
    from livekit.agents.llm import FunctionToolCall

    steps, seen = list(steps), []

    async def chat(model, ctx, tools):
        seen.append((ctx.copy(), [t.info.name for t in tools]))
        text, calls = steps.pop(0)
        return text, [
            FunctionToolCall(name=n, arguments=a, call_id=f"c{i}") for i, (n, a) in enumerate(calls)
        ]

    return chat, seen


async def test_llm_stage_runs_allowed_tool_rejects_others_and_judges_final_text():
    tools, calls = tool_kit()
    chat, seen = chat_script(
        ("", [("get_time", "{}"), ("terminal", '{"command": "rm -rf /"}')]),
        ("son las 10\nEstado: listo", []),
    )
    script = Script()
    engine = FlowEngine(
        llm_for=script.llm_for,
        complete=script.complete,
        available=lambda p: True,
        on_notice=lambda r, t: None,
        tool_source=lambda: tools,
        chat=chat,
    )
    run = await engine.launch(tool_flow(["get_time"]), INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert [c[0] for c in calls] == ["get_time"]  # terminal never ran
    assert seen[0][1] == ["get_time"]  # only the allowed tools are offered
    outputs = [i for i in seen[1][0].items if i.type == "function_call_output"]
    assert outputs[0].output == "las 10" and not outputs[0].is_error
    assert outputs[1].is_error and "not enabled" in outputs[1].output
    assert run.status == "done" and "son las 10" in run.current.output


async def test_llm_stage_stops_at_max_steps():
    tools, calls = tool_kit()
    chat, seen = chat_script(*[("", [("get_time", "{}")])] * 5)
    script = Script(verdict("continue", False, False))
    engine = engine_for(script, [], tool_source=lambda: tools, chat=chat)
    run = await engine.launch(tool_flow(["get_time"], max_steps=3), INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert len(seen) == 3 and len(calls) == 3
    assert "agotó sus 3 pasos" in run.stages["work"].output


# ─── Ejecutor shell y checks (tarea 3.2) ─────────────────────────────────────

SHELL_FLOW = """---
name: sh
description: d
start: build
stages:
  - id: build
    run: shell
    command: "{cmd}"
    next: report
    on_fail: {on_fail}
  - id: report
    run: shell
    command: "echo recibido {{stages.build.output}}"
  - id: fix
    run: shell
    command: "echo arreglando"
---
"""


def shell_flow(cmd: str, on_fail: str = "fix") -> F.Flow:
    text = SHELL_FLOW.format(cmd=cmd, on_fail=on_fail)
    if on_fail == "none":
        text = text.replace("    on_fail: none\n", "")
    flow, errors = flow_file.parse(text)
    assert not errors, errors
    return flow


async def test_shell_ok_goes_next_with_output_and_no_judge():
    engine = engine_for(Script(), [])  # judge would pop() from an empty list
    run = await engine.launch(shell_flow("echo hola"), {}, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "done"
    assert run.stages["report"].output == "recibido hola"


async def test_shell_failure_goes_to_on_fail_or_pauses():
    engine = engine_for(Script(), [])
    run = await engine.launch(shell_flow("echo roto; false"), {}, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "done" and run.stages["fix"].output == "arreglando"
    assert run.feedback == "" or "roto" in run.feedback

    notices: list[str] = []
    engine = engine_for(Script(), notices)
    run = await engine.launch(shell_flow("echo roto; false", "none"), {}, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "paused" and "código 1" in run.reason and "roto" in run.reason
    assert len(notices) == 1


async def test_shell_timeout_pauses(monkeypatch):
    from eurus.adapters.livekit import flow_rpc

    monkeypatch.setattr(flow_rpc, "SHELL_TIMEOUT", 0.2)
    engine = engine_for(Script(), [])
    run = await engine.launch(shell_flow("sleep 5", "none"), {}, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "paused" and "tiempo límite" in run.reason


async def test_failed_check_output_reaches_the_continuation():
    flow = goal("llm", max_turns=2)
    flow.stages["work"].checks = ["echo fallo-visible; exit 3"]
    script = Script()
    engine = engine_for(script, [])
    run = await engine.launch(flow, INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert "código 3" in script.sent[1] and "fallo-visible" in script.sent[1]


async def test_a_check_the_shell_cannot_run_pauses_at_once():
    """Run d19958: `test` was a sentence; the agent got the sh syntax error 16 times."""
    flow = goal("llm", max_turns=8)
    flow.stages["work"].checks = ["El agente debe descubrir el comando (AGENTS.md) y usarlo."]
    script = Script()
    engine = engine_for(script, [])
    run = await engine.launch(flow, INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "paused" and "no es un comando" in run.reason
    assert len(script.sent) == 1  # nothing went back to the agent


async def test_eurus_stage_answers_a_doubt_with_its_voice_model_and_conversation():
    from livekit.agents.llm import ChatContext

    flow = goal("llm", max_turns=4)
    flow.stages["work"].on_question = "eurus"
    flow.stages["eurus"] = F.Stage(id="eurus", run="eurus", prompt="Responde dudas del flujo.")
    talk = ChatContext.empty()
    talk.add_message(role="user", content="Encárgate tú del correo, hoy no estaré.")
    seen: list[list[str]] = []
    script = Script(
        replies=[
            "¿Lo firmo como Ana o como el equipo?\nEstado: tengo una duda",
            "Como el equipo: el usuario me dejó a cargo.\nEstado: listo",
            "Correo enviado como el equipo.\nEstado: listo",
        ]
    )
    complete = script.complete

    async def spy(model, ctx):
        seen.append([i.text_content for i in ctx.items if i.type == "message"])
        return await complete(model, ctx)

    engine = FlowEngine(
        llm_for=script.llm_for,
        complete=spy,
        available=lambda p: True,
        voice_llm=lambda: "voz",
        tool_session=lambda: SimpleNamespace(history=talk),
    )
    run = await engine.launch(flow, INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "done" and run.trail == ["work", "eurus", "work"]
    eurus = seen[1]
    assert eurus[0] == "Responde dudas del flujo."  # its block's instructions
    assert "Encárgate tú del correo, hoy no estaré." in eurus[1]  # what the user told it
    assert eurus[-1].startswith("Duda de la etapa «work»")
    assert (
        script.sent[2]
        == "Respuesta de Eurus a tu duda:\nComo el equipo: el usuario me dejó a cargo."
    )
    assert run.decisions == ["Eurus decidió (work): Como el equipo: el usuario me dejó a cargo."]


async def test_eurus_stage_without_eurus_pauses():
    flow = goal("llm", max_turns=4)
    flow.stages["work"].on_question = "eurus"
    flow.stages["eurus"] = F.Stage(id="eurus", run="eurus", prompt="p")
    engine = engine_for(Script(replies=["¿A o B?\nEstado: tengo una duda"]), [])
    run = await engine.launch(flow, INPUTS, cwd="/tmp")
    await engine.wait(run.id)
    assert run.status == "paused" and "Eurus no está conectado" in run.reason


# ─── flow_manage (tarea 3.3) ─────────────────────────────────────────────────


def manage_engine(tmp_path):
    import shutil

    shutil.copytree(FLOWS_DIR / "goal", tmp_path / "goal")
    return FlowEngine(flows_dir=tmp_path, known_tools=lambda: {"terminal", "web_search"})


async def manage(engine, *args, **kwargs):
    return json.loads(await engine._tool_manage(*args, **kwargs))


async def test_flow_manage_invalid_edit_leaves_file_and_goal_is_protected(tmp_path):
    engine = manage_engine(tmp_path)
    before = (tmp_path / "goal/FLOW.md").read_text()
    broken = before.replace("start: work", "start: nada")
    out = await manage(engine, "update", "goal", broken)
    assert out["error"] == "invalid_flow" and any("start" in e for e in out["errors"])
    assert (tmp_path / "goal/FLOW.md").read_text() == before
    assert (await manage(engine, "delete", "goal"))["error"] == "protected"
    assert "[Meta]" in await engine._tool_manage("view", "goal")


async def test_flow_manage_create_appears_in_list_and_delete_removes_it(tmp_path):
    engine = manage_engine(tmp_path)
    text = (
        "---\nname: notas\ndescription: Resume notas\nstart: s\nstages:\n"
        "  - id: s\n    run: llm\n    input: i\n    output: o\n"
        "    provider: anthropic\n    model: m\n"
        "    prompt: Resume\n    tools: [web_search]\n---\nGuía.\n"
    )
    assert (await manage(engine, "create", "notas", text))["success"]
    names = [f["name"] for f in json.loads(await engine._tool_list())["flows"]]
    assert "notas" in names
    assert (await manage(engine, "create", "notas", text))["error"] == "exists"
    assert (await manage(engine, "delete", "notas"))["success"]
    assert not (tmp_path / "notas").exists()


async def test_flow_manage_commands_need_confirmation_after_a_user_turn(tmp_path, monkeypatch):
    from eurus.tools import skills_tool

    monkeypatch.setattr(skills_tool, "_user_turns", 0)
    engine = manage_engine(tmp_path)
    text = (
        (tmp_path / "goal/FLOW.md")
        .read_text()
        .replace("    criteria:", "    checks: [rm -rf build && pnpm build]\n    criteria:")
    )
    out = await manage(engine, "update", "goal", text)
    assert out == {
        "error": "needs_confirmation",
        "commands": ["judge check: rm -rf build && pnpm build"],
    }
    # Confirmed in the same turn the commands were read: still not saved.
    assert (await manage(engine, "update", "goal", text, confirmed=True))["error"]
    assert "rm -rf" not in (tmp_path / "goal/FLOW.md").read_text()
    skills_tool.note_user_turn()
    assert (await manage(engine, "update", "goal", text, confirmed=True))["success"]
    # Unchanged commands need no new confirmation.
    assert (await manage(engine, "update", "goal", text + "\nMás guía.\n"))["success"]


# ─── software-factory (tarea 3.4) ────────────────────────────────────────────


def factory_voice():
    """Each createAcpSession opens the next session: s2 (spec), s3 (build), s4 (review)."""
    voice = fake_voice()
    created = iter(["s2", "s3", "s4", "s5"])
    voice._rpc = AsyncMock(
        side_effect=lambda m, p: (
            {"success": True, "session": next(created)}
            if m == "createAcpSession"
            else {"success": True}
        )
    )
    return voice


def factory_engine(script: Script, voice, notices=None, **kwargs) -> FlowEngine:
    return engine_for(
        script, notices, voice=voice, judge={"provider": "anthropic", "model": "judge"}, **kwargs
    )


async def launch_factory(engine: FlowEngine, cwd) -> F.Run:
    flow, errors = flow_file.parse((FLOWS_DIR / "software-factory/FLOW.md").read_text())
    assert not errors
    return await engine.launch(flow, {"objective": "x"}, cwd=str(cwd))


SPEC_DONE = Script()  # no judge in software-factory: each stage's `Estado:` line moves it
BUILD_MORE = BUILD_DONE = SPEC_DONE


async def test_software_factory_goes_spec_build_review_build_review_done(tmp_path):
    voice = factory_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    turns = [("s2", "spec en openspec/changes/x\nEstado: listo")]
    builds = ["Modelo de datos", "Guardado en disco", "Lectura al arrancar", "Aviso de voz"]
    turns += [("s3", f"{b} implementado.\nEstado: sigo") for b in builds]
    turns += [("s3", "Pruebas en verde, todo hecho.\nEstado: listo")]  # five build iterations
    turns += [("s4", "No aprobada: 3.2 falta el aviso al reiniciar\nEstado: no aprobada")]
    for n, (session, text) in enumerate(turns):
        await engine.on_turn(session, f"t{n}", text)
        await engine.wait(run.id)
    assert run.stage == "build"
    fix = voice.send.call_args.args
    # build already ran: its session gets only what review found, not its prompt again
    assert fix[0] == "s3" and fix[1].startswith("No aprobada: 3.2 falta el aviso al reiniciar")
    assert "Implementa las tareas" not in fix[1]
    await engine.on_turn("s3", "t-fix", "3.2 hecha\nEstado: listo")
    await engine.wait(run.id)
    await engine.on_turn("s4", "t-ok", "Aprobada: 3.1 y 3.2 comparadas\nEstado: listo")
    await engine.wait(run.id)
    assert run.status == "done"
    assert run.trail == ["spec", "build", "review", "build", "review"]
    sent = [c.args[0] for c in voice.send.call_args_list]
    assert sent == ["s2"] + ["s3"] * 5 + ["s4", "s3", "s4"]  # build never goes to spec's


async def test_software_factory_pause_and_resume_keep_each_stage_session(tmp_path):
    voice = factory_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    await engine.on_turn("s2", "t1", "spec lista\nEstado: listo")
    await engine.wait(run.id)
    await engine.pause(run.id)
    await engine.resume(run.id, "sigue")
    assert voice.send.call_args.args[0] == "s3"
    creates = [c for c in voice._rpc.call_args_list if c.args[0] == "createAcpSession"]
    assert len(creates) == 2  # spec and build, nothing new on resume


async def test_resume_after_talking_to_the_agent_directly_reads_its_answer(tmp_path):
    """Run 29307b: the user closed the spec with the agent directly; resume sent «Continúa»
    and the spec agent asked whether to start implementing."""
    voice = factory_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    await engine.interrupt("s2", "el usuario escribió directamente en su panel")
    engine.heard("s2", "change add-x validado\nEstado: listo")
    engine.heard("otra", "no es del flujo")  # a panel outside the run: ignored
    await engine.resume(run.id)
    await engine.wait(run.id)
    assert run.stage == "build" and voice.send.call_args.args[0] == "s3"
    assert "change add-x validado" in voice.send.call_args.args[1]  # {stages.spec.output}
    assert [c.args[0] for c in voice.send.call_args_list] == ["s2", "s3"]  # no extra round


async def test_resume_without_a_direct_answer_sends_the_continuation(tmp_path):
    voice = factory_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    await engine.pause(run.id)
    await engine.resume(run.id)
    assert voice.send.call_args.args == ("s2", F.CONTINUE)
    assert run.stage == "spec"


async def test_goto_moves_straight_to_a_stage_with_the_direct_answer_as_output(tmp_path):
    voice = factory_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    await engine.interrupt("s2", "el usuario escribió directamente en su panel")
    engine.heard("s2", "change add-y listo\nEstado: tengo una duda — ¿empiezo a implementar?")
    out = json.loads(await engine._tool_flow("goto", run.id, "solo las tareas 1.x", "build"))
    assert out["run"] == run.id and run.status == "running" and run.stage == "build"
    session, message = voice.send.call_args.args
    assert session == "s3" and "Implementa las tareas" in message  # never ran: full message
    assert "change add-y listo" in message and "solo las tareas 1.x" in message
    assert "¿empiezo" not in message  # the status line is not part of the output
    await engine.on_turn("s3", "t1", "hecho\nEstado: listo")
    await engine.wait(run.id)
    assert run.stage == "review"
    # Back to a stage that already ran: only the note goes to its session.
    await engine._tool_flow("goto", run.id, "falta 2.1", "build")
    assert voice.send.call_args.args == ("s3", "falta 2.1")
    bad = json.loads(await engine._tool_flow("goto", run.id, None, "deploy"))
    assert bad["error"] == "unknown_stage"
    assert json.loads(await engine._tool_flow("goto", run.id))["error"] == "missing_stage"


async def test_software_factory_restart_restores_run_in_same_session(tmp_path):
    runs = tmp_path / "runs"
    voice = factory_voice()
    engine = factory_engine(Script(), voice, runs_dir=runs)
    run = await launch_factory(engine, tmp_path)
    await engine.on_turn("s2", "t1", "spec lista\nEstado: listo")
    await engine.wait(run.id)
    assert run.stage == "build" and voice.send.call_args.args[0] == "s3"

    # Eurus restarts mid-build: a new worker, a new engine, the same history on disk.
    engine.close()  # the old worker is gone
    voice2, notices = fake_voice(), []
    engine2 = factory_engine(Script(), voice2, notices, runs_dir=runs)
    [back] = await engine2.restore()
    assert back.id == run.id and back.status == "paused" and back.stage == "build"
    assert len(notices) == 1 and "se reinició" in notices[0]
    await engine2.resume(run.id)
    assert voice2.send.call_args.args[0] == "s3"
    assert not [c for c in voice2._rpc.call_args_list if c.args[0] == "createAcpSession"]
    await engine2.on_turn("s3", "t2", "build hecho\nEstado: listo")
    await engine2.wait(run.id)
    assert back.stage == "review"  # the restored run goes on
    assert await engine2.restore() == []  # already held: not restored twice


async def test_software_factory_folder_comes_from_the_flow_then_the_active_panel(tmp_path):
    """Runs b78691/e07697: launched without a folder, they ran their checks in ~."""
    flow, _ = flow_file.parse((FLOWS_DIR / "software-factory/FLOW.md").read_text())
    inputs = {"objective": "x"}

    flow.cwd = str(tmp_path)  # the folder set in its FLOW.md
    run = await factory_engine(Script(), factory_voice()).launch(flow, inputs)
    assert run.cwd == str(tmp_path)

    flow.cwd = ""  # none: the active panel's
    run = await factory_engine(Script(), factory_voice()).launch(flow, inputs)
    assert run.cwd == "/repo"

    voice = factory_voice()
    voice._resolve = AsyncMock(return_value=None)  # no panel either: it does not start
    with pytest.raises(FlowError) as exc:
        await factory_engine(Script(), voice).launch(flow, inputs)
    assert exc.value.code == "no_cwd"


def test_flow_cwd_is_read_from_its_file():
    text = (
        (FLOWS_DIR / "goal/FLOW.md")
        .read_text()
        .replace("max_turns: 40", "cwd: ~/repo\nmax_turns: 40")
    )
    flow, errors = flow_file.parse(text)
    assert not errors and flow.cwd == "~/repo"


async def test_restart_keeps_why_a_run_was_paused_and_the_users_decisions(tmp_path):
    """Runs 0ac4d3/00abf4: a restart replaced "needs manual tests" with "Eurus restarted"."""
    runs = tmp_path / "runs"
    engine = factory_engine(Script(), factory_voice(), runs_dir=runs)
    run = await launch_factory(engine, tmp_path)
    await engine.pause(run.id, "faltan pruebas manuales")
    run.decisions.append("opción B")
    await engine._event(run)
    engine.close()

    engine2 = factory_engine(Script(), fake_voice(), runs_dir=runs)
    [back] = await engine2.restore()
    assert back.reason == "faltan pruebas manuales" and back.decisions == ["opción B"]


async def test_flow_run_fits_the_rpc_cap_dropping_the_oldest_history(tmp_path):
    """Run d19958 grew past 15 KiB and the window showed «Ejecución no disponible»."""
    from eurus.adapters.livekit.flow_rpc import RPC_LIMIT

    runs = tmp_path / "runs"
    engine = factory_engine(Script(), factory_voice(), runs_dir=runs)
    run = await launch_factory(engine, tmp_path)
    for n in range(40):
        engine._record(run, "output", text=f"turno {n} " + "x" * 3000)
    got = await engine.rpc_run({"run": run.id})
    assert len(json.dumps(got, ensure_ascii=False).encode()) <= RPC_LIMIT
    assert got["history_omitted"] > 0 and "turno 39" in got["history"][-1]["text"]


async def test_restart_leaves_a_run_untouched_for_a_day_lost(tmp_path):
    """Four runs from the day before came back paused on every restart, forever."""
    from eurus.adapters.livekit.flow_rpc import RESTORE_MAX_AGE

    runs = tmp_path / "runs"
    engine = factory_engine(Script(), factory_voice(), runs_dir=runs)
    run = await launch_factory(engine, tmp_path)
    await engine.pause(run.id)
    path = runs / f"{run.id}.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    for line in lines:
        line["t"] -= RESTORE_MAX_AGE + 60
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    engine.close()

    engine2 = factory_engine(Script(), fake_voice(), runs_dir=runs)
    assert await engine2.restore() == []
    assert engine2._past(run.id)["status"] == "lost"


async def test_new_call_leaves_a_run_alive_in_another_call_as_it_is(tmp_path):
    """Run a2e471: the iPhone connected while the desktop ran it and the new call paused it."""
    runs = tmp_path / "runs"
    desktop = factory_engine(Script(), factory_voice(), runs_dir=runs)
    run = await launch_factory(desktop, tmp_path)
    before = (runs / f"{run.id}.jsonl").read_text()

    notices = []
    phone = factory_engine(Script(), fake_voice(), notices, runs_dir=runs)
    assert await phone.restore() == [] and run.id not in phone.runs
    assert (runs / f"{run.id}.jsonl").read_text() == before  # no pause written
    assert phone._past(run.id)["status"] == "running"
    listed = {r["run"]: r for r in (await phone.rpc_runs({}))["runs"]}
    assert listed[run.id]["status"] == "running" and run.status == "running" and not notices

    desktop.close()  # the desktop's call ends: now it really stopped
    [back] = await phone.restore()
    assert back.id == run.id and back.status == "paused"
    assert await factory_engine(Script(), fake_voice(), runs_dir=runs).restore() == []


# ─── RPC de la ventana (tarea 4.1) ───────────────────────────────────────────


def window_engine(tmp_path, **kwargs):
    import shutil

    shutil.copytree(FLOWS_DIR / "goal", tmp_path / "goal")
    published: list[dict] = []

    async def publish(attrs):
        published.append(json.loads(attrs["eurus.flows"]))

    engine = FlowEngine(
        flows_dir=tmp_path, known_tools=lambda: {"web_search"}, publish=publish, **kwargs
    )
    return engine, published


async def test_flow_save_invalid_writes_nothing_and_valid_raises_rev(tmp_path):
    engine, published = window_engine(tmp_path)
    got = await engine.rpc_get({"name": "goal"})
    before = (tmp_path / "goal/FLOW.md").read_text()

    data = dict(got["data"], start="nada")
    bad = await engine.rpc_save({"name": "goal", "data": data, "guide": got["guide"]})
    assert bad["error"] == "invalid_flow" and "etapa inexistente" in bad["errors"]["start"]
    assert (tmp_path / "goal/FLOW.md").read_text() == before and engine.rev == 0

    llm = {
        "id": "x",
        "run": "llm",
        "input": "i",
        "prompt": "p",
        "output": "o",
        "ui": {"x": 1, "y": 2},
    }
    data = dict(got["data"], stages=[*got["data"]["stages"], llm])
    bad = await engine.rpc_save({"name": "goal", "data": data, "guide": got["guide"]})
    assert set(bad["errors"]) == {"stages.x.provider", "stages.x.model"}

    llm |= {"provider": "anthropic", "model": "claude-sonnet-5-5"}
    data["stages"][0]["next"] = "x"
    ok = await engine.rpc_save({"name": "goal", "data": data, "guide": got["guide"]})
    assert ok == {"success": True, "name": "goal", "rev": 1} and published[-1]["rev"] == 1
    flow, errors = flow_file.parse((tmp_path / "goal/FLOW.md").read_text())
    assert (
        not errors and flow.stages["work"].next == "x" and flow.stages["x"].ui == {"x": 1, "y": 2}
    )
    assert flow.guide == got["guide"]

    copy = await engine.rpc_save({"name": "copia", "data": dict(data, name="copia"), "create": 1})
    assert copy["success"] and engine.rev == 2
    again = await engine.rpc_save({"name": "copia", "data": dict(data, name="copia"), "create": 1})
    assert again["error"] == "exists"
    assert [f["name"] for f in (await engine.rpc_list({}))["flows"]] == ["copia", "goal"]
    assert (await engine.rpc_delete({"name": "copia"}))["success"] and engine.rev == 3
    assert (await engine.rpc_delete({"name": "goal"}))["error"] == "protected"


async def test_flow_action_matches_the_voice_tool_and_runs_push_rev(tmp_path):
    voice = fake_voice()
    engine, published = window_engine(
        tmp_path,
        voice=voice,
        llm_for=Script().llm_for,
        complete=Script().complete,
        available=lambda p: True,
    )
    run = await engine.launch(goal(), INPUTS)
    assert published[-1]["runs"][0]["run"] == run.id

    paused = await engine.rpc_action({"run": run.id, "action": "pause"})
    assert run.status == "paused" and "en pausa" in paused["status"]
    by_voice = json.loads(await tool(engine, "flow")("status", run=run.id))
    assert by_voice == await engine.rpc_action({"run": run.id, "action": "status"})
    await engine.rpc_action({"run": run.id, "action": "add", "criterion": "c"})
    await engine.rpc_action({"run": run.id, "action": "resume", "criterion": "ok"})
    assert run.status == "running" and "ok" in voice.send.call_args.args[1]
    await engine.rpc_action({"run": run.id, "action": "cancel"})
    assert run.status == "cancelled"
    assert (await engine.rpc_action({"action": "borrar"}))["error"] == "unknown_action"

    detail = await engine.rpc_run({"run": run.id})
    assert detail["trail"] == ["work"] and detail["stages"]["work"]["criteria"][-1]["text"] == "c"
    assert (await engine.rpc_runs({}))["runs"][0]["status"] == "cancelled"
    assert published[-1]["rev"] == engine.rev and engine.rev >= 5


async def test_flow_options_and_json_rpc_wrapper(tmp_path):
    voice = fake_voice()
    voice._rpc = AsyncMock(return_value={"profiles": ["claude", "opencode"]})
    engine, _ = window_engine(tmp_path, voice=voice, available=lambda p: p == "anthropic")
    options = await engine.rpc_options({})
    assert options["profiles"] == ["claude", "opencode"] and options["providers"] == ["anthropic"]
    assert options["tools"] == ["web_search"] and options["runners"] == [
        "acp",
        "llm",
        "shell",
        "judge",
        "eurus",
    ]

    handlers = {}
    engine.register(SimpleNamespace(register_rpc_method=handlers.__setitem__))
    assert set(handlers) == {
        "flowList",
        "flowGet",
        "flowSave",
        "flowDelete",
        "flowOptions",
        "flowRuns",
        "flowRun",
        "flowAction",
    }
    raw = await handlers["flowGet"](SimpleNamespace(payload='{"name": "goal"}'))
    assert json.loads(raw)["name"] == "goal"
    assert json.loads(await handlers["flowRun"](SimpleNamespace(payload="x")))["error"]


async def test_window_connections_drive_the_run(tmp_path):
    """Edges saved from the canvas: ✗ (on_fail) takes a failed stage to its target, ✓ (next)
    advances, and a stage with no incoming edge never runs."""
    marker = tmp_path / "orphan-ran"
    data = {
        "name": "edges",
        "description": "d",
        "start": "fails",
        "stages": [
            {"id": "fails", "run": "shell", "command": "exit 3", "on_fail": "fix"},
            {"id": "fix", "run": "shell", "command": "echo fixed", "next": "last"},
            {"id": "last", "run": "shell", "command": "echo last"},
            {"id": "orphan", "run": "shell", "command": f"touch {marker}", "ui": {"x": 0, "y": 0}},
        ],
    }
    engine, _ = window_engine(tmp_path)
    assert (await engine.rpc_save({"name": "edges", "data": data}))["success"]

    flow, errors = flow_file.parse((tmp_path / "edges/FLOW.md").read_text())
    assert not errors
    run = await engine.launch(flow, {}, cwd=str(tmp_path))
    await engine.wait(run.id)

    assert run.trail == ["fails", "fix", "last"] and run.status == "done"
    assert run.stages["fix"].output == "fixed"
    assert run.stages["last"].output == "last"
    assert "orphan" not in run.stages and not marker.exists()


# ─── goal con etapa de juez ──────────────────────────────────────────────────


async def test_goal_work_then_judge_stage_back_to_work_with_reasons_then_done():
    """work says «Estado: listo» → judge evaluates the criteria; unmet → back to work
    with each pending criterion and why; met criteria stay met; all met → done."""
    flow, errors = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    assert not errors and flow.stages["work"].next == "judge"
    assert flow.stages["judge"].run == "judge" and flow.stages["judge"].on_fail == "work"
    voice = fake_voice()
    script = Script(
        json.dumps(
            {
                "verdict": "continue",
                "reason": "falta b",
                "criteria": [
                    {"met": True, "reason": "a visto"},
                    {"met": False, "reason": "sin b"},
                    {"met": False, "reason": "sin c"},
                ],
            }
        ),
        verdict("done", False, True),  # a was verified earlier: it stays met
    )
    engine = engine_for(script, voice=voice, voice_llm=lambda: "judge")
    flow.judge = {"provider": "anthropic", "model": "judge"}
    run = await engine.launch(flow, INPUTS)
    assert "criterios 0/2" in F.note(run)  # the judge's criteria, while work runs
    await engine.add_criterion(run.id, "c")
    assert [c.text for c in F.pursued(run)] == ["a", "b", "c"] and not run.current.criteria

    await engine.on_turn("s1", "t1", "hice a\nEstado: listo")
    await engine.wait(run.id)
    assert run.stage == "work" and run.trail == ["work", "judge", "work"]
    sent = voice.send.call_args.args[1]
    assert sent == "- b: sin b\n- c: sin c"  # only what is new: no objective, rules or summary
    assert "\n- a" not in sent
    judge = run.stages["judge"]
    assert [(c.text, c.met) for c in judge.criteria] == [("a", True), ("b", False), ("c", False)]

    script.verdicts = [verdict("done", False, True, True)]
    await engine.on_turn("s1", "t2", "hice b y c\nEstado: listo")
    await engine.wait(run.id)
    assert run.status == "done" and all(c.met for c in run.stages["judge"].criteria)


async def test_goal_question_pauses_in_work_without_asking_the_judge():
    flow, _ = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    voice = fake_voice()
    engine = engine_for(Script(), voice=voice)  # the judge must not be called: pop() fails
    flow.judge = {"provider": "anthropic", "model": "judge"}
    run = await engine.launch(flow, INPUTS)
    await engine.on_turn("s1", "t1", "¿qué cuenta uso?\nEstado: necesito al usuario")
    await engine.wait(run.id)
    assert run.status == "paused" and run.stage == "work" and "¿qué cuenta uso?" in run.reason
    await engine.resume(run.id, "usa la personal")
    assert run.stage == "work" and "usa la personal" in voice.send.call_args.args[1]


async def test_goal_judge_blocked_pauses_and_resume_goes_to_work():
    flow, _ = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    voice = fake_voice()
    engine = engine_for(Script(verdict("blocked", False, False)), voice=voice)
    flow.judge = {"provider": "anthropic", "model": "judge"}
    run = await engine.launch(flow, INPUTS)
    await engine.on_turn("s1", "t1", "informe en a.txt\nEstado: listo")
    await engine.wait(run.id)
    assert run.status == "paused" and run.stage == "judge"
    await engine.resume(run.id, "usa la personal")
    assert run.stage == "work" and "usa la personal" in voice.send.call_args.args[1]


async def test_goal_judge_checks_the_output_against_its_output_instructions():
    """A work block is input + instructions + output; the judge gets work's output
    instructions and its output, and a verdict without the output met is not done."""
    flow, _ = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    work = flow.stages["work"]
    assert work.input and work.prompt and work.output
    assert "{stages.work.output}" in flow.stages["judge"].input
    flow.judge = {"provider": "anthropic", "model": "judge"}
    prompts: list[str] = []
    replies = [
        {  # every criterion met, but the output does not show the evidence it must
            "verdict": "done",
            "reason": "dice que terminó",
            "criteria": [{"met": True, "reason": "a.txt visto"}, {"met": True, "reason": "b"}],
            "output": {"met": False, "reason": "no muestra el contenido de b.txt"},
        },
        {
            "verdict": "done",
            "reason": "ok",
            "criteria": [],
            "output": {"met": True, "reason": "ok"},
        },
    ]

    async def complete(llm, ctx):
        prompts.append(ctx.items[-1].text_content)
        reply = replies.pop(0)
        if not reply["criteria"]:
            reply["criteria"] = [{"met": True}, {"met": True}]
        return json.dumps(reply)

    voice = fake_voice()
    engine = FlowEngine(
        voice=voice, llm_for=Script().llm_for, complete=complete, available=lambda p: True
    )
    run = await engine.launch(flow, INPUTS)
    first = voice.send.call_args.args[1]
    assert "Entrada (lo que recibes):\nLa meta: correo" in first
    assert "Salida (lo que debes entregar):\nSi crees que la meta está cumplida" in first

    await engine.on_turn("s1", "t1", "evidencia: a.txt contiene hola\nEstado: listo")
    await engine.wait(run.id)
    prompt = prompts[-1]
    assert "Output instructions of the stage" in prompt and "no pegues su contenido" in prompt
    assert "evidencia: a.txt contiene hola" in prompt  # work's output, the judge's input
    judge = run.stages["judge"]
    assert judge.output_check == (False, "no muestra el contenido de b.txt")
    assert judge.output.endswith(
        "✗ Salida según sus instrucciones: no muestra el contenido de b.txt"
    )
    assert run.stage == "work" and run.status == "running"  # not done: back to work
    assert "- Salida: no muestra el contenido de b.txt" in voice.send.call_args.args[1]

    await engine.on_turn("s1", "t2", "a.txt: hola; b.txt: adiós\nEstado: listo")
    await engine.wait(run.id)
    assert run.status == "done" and run.stages["judge"].output_check == (True, "ok")


async def test_stage_input_must_be_known_variables():
    text = (
        (FLOWS_DIR / "goal/FLOW.md")
        .read_text()
        .replace("{stages.work.output}", "{stages.nada.output}")
    )
    flow, errors = flow_file.parse(text)
    assert flow is None and any(e.startswith("stages.judge.input") for e in errors)


# ─── Historial en disco ──────────────────────────────────────────────────────


async def test_history_survives_a_new_worker(tmp_path):
    flow, _ = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    flow.judge = {"provider": "anthropic", "model": "judge"}
    script = Script("ilegible", verdict("done", True, True))
    first = engine_for(script, [], runs_dir=tmp_path, voice=fake_voice())
    run = await first.launch(flow, INPUTS)
    await first.on_turn("s1", "t1", "informe en a.txt\nEstado: listo")
    await first.wait(run.id)
    await first.on_turn("s1", "t2", "ahora también b, con sus fuentes\nEstado: listo")
    await first.wait(run.id)
    assert run.status == "done"

    engine = engine_for(Script(), runs_dir=tmp_path)  # the worker restarted
    runs = (await engine.rpc_runs({}))["runs"]
    assert [(r["run"], r["status"]) for r in runs] == [(run.id, "done")]
    history = (await engine.rpc_run({"run": run.id}))["history"]
    kinds = [h["type"] for h in history]
    assert kinds[0] == "launched" and kinds.count("output") == 2
    judges = [h for h in history if h["type"] == "judge"]
    assert judges[0]["failed"] and judges[0]["raw"] == "ilegible"  # the whole raw reply
    assert judges[1]["verdict"] == "done"


async def test_past_live_run_is_lost(tmp_path):
    script = Script()
    engine = engine_for(script, runs_dir=tmp_path)
    run = await engine.launch(goal("llm"), INPUTS, cwd="/tmp")
    engine._tasks[run.id].cancel()  # the worker dies mid-turn
    engine.close()
    detail = await engine_for(Script(), runs_dir=tmp_path).rpc_run({"run": run.id})
    assert detail["status"] == "lost"


async def test_goal_unreadable_judge_three_times_pauses_despite_work_turns():
    """The 219743 loop: a cut judge reply, back to work, again… work's turn must not reset
    the judge's failure count."""
    flow, _ = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    flow.judge = {"provider": "anthropic", "model": "judge"}
    engine = engine_for(Script('{"verdict": "done", "reason": "cort', "x", "y"), voice=fake_voice())
    run = await engine.launch(flow, INPUTS)
    texts = ["informe en a.txt", "añadí las fuentes con su URL", "y la tabla comparativa final"]
    for i, text in enumerate(texts):
        await engine.on_turn("s1", f"t{i}", f"{text}\nEstado: listo")
        await engine.wait(run.id)
    assert run.status == "paused" and run.reason == "el juez no responde"


async def test_judge_sees_head_and_tail_of_a_long_output():
    flow, _ = flow_file.parse((FLOWS_DIR / "goal/FLOW.md").read_text())
    run = F.new_run(flow, INPUTS, "/tmp", "x")
    F.enter(run, "judge")
    output = "CRITERIO-1 arriba\n" + "x" * 60000 + "\nVEREDICTO abajo"
    prompt = F.judge_prompt(run, output)
    assert "CRITERIO-1" in prompt and "VEREDICTO" in prompt and "caracteres omitidos" in prompt
    assert len(prompt) < F.JUDGE_OUTPUT_LIMIT + 2000


async def test_file_evidence_keeps_head_and_tail_of_a_long_deliverable(tmp_path):
    from eurus.adapters.livekit.flow_rpc import EVIDENCE_CHARS, file_evidence

    report = tmp_path / "informe.md"
    report.write_text("## Criterio 1\n" + "x" * (EVIDENCE_CHARS * 2) + "\n## Plan final\n")
    evidence = file_evidence(f"El informe está en {report}", str(tmp_path))
    assert "Criterio 1" in evidence and "Plan final" in evidence
    assert len(evidence) < EVIDENCE_CHARS + 500


# ─── Revisión: fallos que dejaban ejecuciones colgadas o filtraban datos ─────


async def test_file_evidence_skips_hidden_and_outside_files_unless_written_by_the_run(tmp_path):
    import os
    import time

    from eurus.adapters.livekit.flow_rpc import file_evidence

    project, outside = tmp_path / "repo", tmp_path / "fuera"
    (project / ".env").parent.mkdir()
    (project / ".env").write_text("API_KEY=secreto")
    outside.mkdir()
    old, new = outside / "viejo.md", outside / "informe.md"
    old.write_text("contenido viejo")
    os.utime(old, (1, 1))
    since = time.time() - 1
    new.write_text("informe de la ejecución")
    out = file_evidence(f"Ver {project}/.env, {old} y {new}", str(project), since)
    assert "secreto" not in out and "contenido viejo" not in out
    assert "informe de la ejecución" in out  # written during the run: evidence


async def test_queued_flow_message_keeps_its_flow_turn_id_and_run_origin():
    from eurus.adapters.livekit.acp_outbox import AcpOutbox
    from eurus.adapters.livekit.acp_rpc import AcpVoice

    voice = AcpVoice.__new__(AcpVoice)
    voice.labels, voice._roots, voice._last_root = {}, {}, {}
    voice._flushing = defaultdict(asyncio.Lock)
    voice._emit = AsyncMock()
    voice.outbox = AcpOutbox(voice._emit, voice._labelled, lambda: 0)
    calls: list[dict] = []
    replies = iter([{"error": "busy"}, {"success": True}])

    async def rpc(method, payload):
        calls.append(payload)
        return next(replies)

    voice._rpc = rpc
    code = await voice.send("s1", "continúa", turn_id="flow-abc-1", run="abc")
    assert code == "queued" and code.id == "q1"
    [entry] = voice.outbox.pending("s1")
    assert entry.origin == ("s1", "flow", "abc")
    await voice._flush("s1")
    assert calls[1]["turnId"] == "flow-abc-1"  # delivered later, still a flow turn
    assert not voice.outbox.pending()


async def test_pausing_a_run_takes_back_its_queued_message():
    voice = fake_voice(busy=True)
    voice.send.return_value = "queued"
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(goal(), INPUTS)
    await engine.pause(run.id)
    voice.outbox.withdraw.assert_awaited_with(run.id)
    assert engine.is_active(run.id) is False


async def test_new_session_stage_reuses_its_session_for_continuations(tmp_path):
    voice = fake_voice()
    flow = goal()
    flow.stages["work"].session = "new"
    engine = engine_for(
        Script(verdict("continue", True, False)), voice=voice, voice_llm=lambda: "judge"
    )
    run = await engine.launch(flow, INPUTS, cwd=str(tmp_path))
    await engine.on_turn("s2", "t1", "hice a")
    await engine.wait(run.id)
    creates = [c for c in voice._rpc.call_args_list if c.args[0] == "createAcpSession"]
    assert len(creates) == 1 and voice.send.call_args.args[0] == "s2"


async def test_error_in_checks_pauses_instead_of_hanging(tmp_path):
    flow = goal("llm", max_turns=1)
    flow.stages["work"].checks = ["true"]
    engine = engine_for(Script(), [])
    run = await engine.launch(flow, INPUTS, cwd=str(tmp_path))
    tmp_path.rmdir()  # cwd gone mid-run: the check cannot even start
    await engine.wait(run.id)
    assert run.status == "paused" and run.feedback.startswith("La comprobación `true`")


async def test_launch_rejects_a_missing_cwd(tmp_path):
    with pytest.raises(FlowError, match="invalid_cwd"):
        await engine_for(Script()).launch(goal("llm"), INPUTS, cwd=str(tmp_path / "no"))


async def test_cancel_stops_an_llm_stage_in_flight():
    import asyncio

    started = asyncio.Event()

    class Slow(Script):
        async def complete(self, llm, ctx):
            started.set()
            await asyncio.sleep(10)

    engine = engine_for(Slow(), [])
    run = await engine.launch(goal("llm"), INPUTS, cwd="/tmp")
    await started.wait()
    task = engine._tasks[run.id]
    await engine.cancel(run.id)
    await asyncio.sleep(0)
    assert run.status == "cancelled" and task.cancelled()
    assert not engine._histories  # per-run state is gone once it ends


async def test_closing_an_earlier_stage_panel_does_not_pause(tmp_path):
    voice = fake_voice()
    flow = goal()
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(flow, INPUTS)
    engine._sessions["viejo"] = run.id  # a session an earlier stage used
    await engine.closed({"s1"})
    assert run.status == "running"
    await engine.closed(set())
    assert run.status == "paused" and run.reason == "sesión cerrada"


async def test_resume_with_message_while_busy_sends_it():
    voice = fake_voice(busy=True)
    voice.send.return_value = "queued"
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(goal(), INPUTS)
    await engine.pause(run.id)
    await engine.resume(run.id, "el token es X")
    assert "el token es X" in voice.send.call_args.args[1]
    assert not engine.takes("s1")  # the turn in flight is superseded, not judged


async def test_flow_names_are_lower_case_only():
    assert F._ID.fullmatch("goal") and not F._ID.fullmatch("Goal")
    assert not F._ID.fullmatch("goal\n")


async def test_shared_session_applies_each_stage_model(tmp_path):
    voice = fake_voice()
    flow = goal()
    stage = flow.stages["work"]
    stage.session, stage.model = "shared", "fable"
    engine = engine_for(Script(), voice=voice, voice_llm=lambda: "judge")
    run = await engine.launch(flow, INPUTS, cwd=str(tmp_path))
    stage.model = "sonnet"  # a later stage on the same shared session
    await engine._send_acp(run, stage, "sigue")
    await engine._send_acp(run, stage, "otra vez")  # same model: no second change
    methods = [c.args for c in voice._rpc.call_args_list]
    assert [m for m, _ in methods].count("createAcpSession") == 1
    assert [p for m, p in methods if m == "setAcpOption"] == [
        {"configId": "model", "value": "sonnet", "session": "s2"}
    ]


async def test_software_factory_models_and_review_session(tmp_path):
    """Each stage opens its own session with its model; no git repo or clean tree needed."""
    (tmp_path / "sin_commit.txt").write_text("cambios")  # plain folder with loose changes
    voice = factory_voice()
    engine = engine_for(Script(), voice=voice, voice_llm=lambda: "judge")
    run = await launch_factory(engine, tmp_path)
    flow = run.flow
    await engine._send_acp(run, flow.stages["build"], "implementa")
    await engine._send_acp(run, flow.stages["review"], "revisa")
    base = {"cwd": str(tmp_path), "isolate": False, "profile": "claude"}
    assert [c.args for c in voice._rpc.call_args_list] == [
        ("createAcpSession", {**base, "model": "fable"}),
        ("createAcpSession", {**base, "model": "sonnet"}),
        ("createAcpSession", {**base, "model": "opus"}),
    ]
    assert [c.args[0] for c in voice.send.call_args_list] == ["s2", "s3", "s4"]


async def test_goto_stops_the_turn_of_the_stage_it_leaves(tmp_path):
    """Run 6fd428: launched at spec, sent to build a second later; spec kept working."""
    voice = factory_voice()
    busy = {"s2"}

    async def resolve(session):
        return {"session": session, "cwd": str(tmp_path), "busy": session in busy}

    voice._resolve = resolve
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    await engine.goto(run.id, "build", "spec: add-x")
    assert ("cancelAcp", {"session": "s2"}) in [c.args for c in voice._rpc.call_args_list]
    assert voice.send.call_args.args[0] == "s3"
    await engine.interrupt("s2", "el usuario canceló su turno")  # that cancel arriving
    assert run.status == "running" and run.stage == "build"


async def test_flow_run_can_start_at_a_later_stage(tmp_path):
    voice = factory_voice()
    engine = factory_engine(Script(), voice)
    flow, _ = flow_file.parse((FLOWS_DIR / "software-factory/FLOW.md").read_text())
    run = await engine.launch(
        flow, {"objective": "x"}, cwd=str(tmp_path), stage="build", note="spec: add-x"
    )
    assert run.stage == "build" and run.trail == ["build"]
    session, message = voice.send.call_args.args
    assert session == "s2" and "Implementa las tareas" in message and "spec: add-x" in message
    assert [c.args[0] for c in voice.send.call_args_list] == ["s2"]  # spec never started
    with pytest.raises(FlowError) as exc:
        await engine.launch(flow, {"objective": "x"}, cwd=str(tmp_path), stage="deploy")
    assert exc.value.code == "unknown_stage"


async def test_json_rpc_gzips_replies_past_the_livekit_cap():
    import base64
    import gzip

    from eurus.adapters.livekit.flow_rpc import RPC_LIMIT, _json_rpc

    big = {"content": "x" * (RPC_LIMIT + 1000)}
    raw = await _json_rpc(AsyncMock(return_value=big))(SimpleNamespace(payload="{}"))
    assert len(raw.encode()) <= RPC_LIMIT
    assert json.loads(gzip.decompress(base64.b64decode(json.loads(raw)["gz"]))) == big
    small = await _json_rpc(AsyncMock(return_value={"ok": 1}))(SimpleNamespace(payload="{}"))
    assert json.loads(small) == {"ok": 1}


async def test_flow_list_returns_every_bundled_flow_whole():
    result = json.loads(await engine_for(Script())._tool_list())
    assert "software-factory" in [f["name"] for f in result["flows"]]


async def test_flow_source_rules_end_over_pause_check_and_format():
    from eurus.adapters.livekit.flow_rpc import FlowSource
    from eurus.application.mailbox import Drop, Entry, Keep

    engine = engine_for(Script(), voice=fake_voice())
    run = await engine.launch(goal(), INPUTS)
    source = FlowSource(SimpleNamespace(), engine)
    data = {"name": "flujo goal", "topic": "goal · work"}
    pause = Entry("flow", "flow_paused", (run.id, "p"), "en pausa", subject=run.id, data=data)
    end = Entry("flow", "flow_finished", (run.id, "f"), "terminado", subject=run.id, data=data)
    assert source.merge(pause, end).obsolete and source.contradicts(pause, end)
    assert not source.contradicts(end, pause) and not source.merge(pause, pause).obsolete
    assert source.topic(end) == "goal · work" and source.name(end) == "flujo goal"
    assert source.open_subjects() == {run.id}
    assert isinstance(await source.check(pause), Drop)  # running again: the pause is gone
    await engine.pause(run.id)
    assert isinstance(await source.check(pause), Keep)
    assert isinstance(await source.check(end), Keep)


async def test_flow_tools_touch_the_run_so_its_notices_are_in_focus():
    voice = fake_voice()
    voice.queue.touch = Mock()
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(goal(), INPUTS)
    await engine._tool_flow("status", run.id)
    voice.queue.touch.assert_called_with(run.id)


# ─── Sesión de etapa cerrada, nueva o adoptada ───────────────────────────────


def live_voice(*open_ids: str):
    """factory_voice whose open sessions are `open_ids` plus every session the flow creates."""
    voice = factory_voice()
    live = set(open_ids)
    created = iter(["s2", "s3", "s4", "s5"])

    def rpc(method, payload):
        if method == "createAcpSession":
            session = next(created)
            live.add(session)
            return {"success": True, "session": session}
        return {"success": True}

    async def resolve(session):
        return {"session": session, "busy": False} if session in live else None

    voice._rpc = AsyncMock(side_effect=rpc)
    voice._resolve = resolve
    voice.live = live
    return voice


def creates(voice) -> list:
    return [c for c in voice._rpc.call_args_list if c.args[0] == "createAcpSession"]


async def test_closed_stage_session_is_forgotten_and_resume_opens_a_new_one(tmp_path):
    runs = tmp_path / "runs"
    voice = live_voice()
    engine = factory_engine(Script(), voice, runs_dir=runs)
    run = await launch_factory(engine, tmp_path)
    assert voice.send.call_args.args[0] == "s2"
    voice.live.discard("s2")
    await engine.closed(set(voice.live))
    assert run.status == "paused" and run.reason == "sesión cerrada"
    assert "s2" not in engine._sessions

    await engine.resume(run.id)
    session, message = voice.send.call_args.args
    assert session == "s3" and len(creates(voice)) == 2
    stage = run.flow.stages["spec"]
    assert message.startswith(F.stage_message(stage, run))  # a new session knows nothing yet

    # On disk too: a restarted worker goes back to s3, never to the closed s2.
    engine.close()
    voice2 = live_voice("s3")
    engine2 = factory_engine(Script(), voice2, runs_dir=runs)
    [back] = await engine2.restore()
    await engine2.resume(back.id)
    assert voice2.send.call_args.args[0] == "s3" and not creates(voice2)


async def test_goto_reuses_the_stage_session_unless_fresh(tmp_path):
    voice = live_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    await engine.goto(run.id, "spec", "otra vez")
    assert voice.send.call_args.args == ("s2", "otra vez") and len(creates(voice)) == 1

    await engine.goto(run.id, "spec", "con el MCP ya autorizado", fresh=True)
    session, message = voice.send.call_args.args
    assert session == "s3" and len(creates(voice)) == 2
    assert message.startswith(F.stage_message(run.flow.stages["spec"], run))
    assert message.endswith("con el MCP ya autorizado")
    assert engine.takes("s3") and not engine.takes("s2")


async def test_resume_fresh_opens_a_new_session(tmp_path):
    voice = live_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    await engine.pause(run.id)
    await engine.resume(run.id, fresh=True)
    assert run.status == "running" and voice.send.call_args.args[0] == "s3"
    assert len(creates(voice)) == 2


async def test_send_to_a_session_closed_unseen_opens_a_new_one(tmp_path):
    voice = live_voice()
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    voice.live.discard("s2")  # closed, but no listing told the engine yet
    voice.send.side_effect = lambda session, *a, **k: "error" if session == "s2" else "sent"
    await engine.goto(run.id, "spec", "sigue")
    assert run.status == "running" and voice.send.call_args.args[0] == "s3"


async def test_adopt_ties_the_stage_to_an_outside_session(tmp_path):
    runs = tmp_path / "runs"
    voice = live_voice("manual")
    engine = factory_engine(Script(), voice, runs_dir=runs)
    run = await launch_factory(engine, tmp_path)
    voice.live.discard("s2")
    await engine.closed(set(voice.live))
    sent = voice.send.call_count

    await engine.adopt(run.id, "manual")
    assert voice.send.call_count == sent  # adopting sends nothing
    await engine.resume(run.id)
    session, message = voice.send.call_args.args
    assert session == "manual" and len(creates(voice)) == 1
    assert message.startswith(F.stage_message(run.flow.stages["spec"], run))
    assert engine.takes("manual")

    engine.close()
    engine2 = factory_engine(Script(), live_voice("manual"), runs_dir=runs)
    [back] = await engine2.restore()
    assert engine2._stage_session(back, back.flow.stages["spec"]) == "manual"


async def test_adopt_errors(tmp_path):
    voice = live_voice("manual")
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)
    for args, code in (
        (("nada",), "unknown_session"),
        (("manual", "nope"), "unknown_stage"),
        (("manual", "eurus"), "not_acp_stage"),
    ):
        with pytest.raises(FlowError) as exc:
            await engine.adopt(run.id, *args)
        assert exc.value.code == code
    other = await launch_factory(engine, tmp_path)  # its spec opens s3
    with pytest.raises(FlowError) as exc:
        await engine.adopt(run.id, "s3")
    assert exc.value.code == "session_in_use" and other.id in exc.value.detail


async def test_flow_tool_adopts_the_active_session(tmp_path):
    voice = live_voice("manual")
    engine = factory_engine(Script(), voice)
    run = await launch_factory(engine, tmp_path)

    async def active(session):
        if session is None:
            return {"session": "manual", "busy": False}
        return {"session": session, "busy": False} if session in voice.live else None

    voice._resolve = active
    out = json.loads(await engine._tool_flow("adopt"))
    assert out["run"] == run.id and engine._stage_session(run, run.flow.stages["spec"]) == "manual"
    out = await engine.rpc_action({"action": "goto", "stage": "spec", "fresh": True})
    assert out["run"] == run.id and voice.send.call_args.args[0] == "s3"


async def test_a_paused_session_waits_without_failing_and_the_answer_resumes_the_stage():
    voice = fake_voice()
    voice.send = AsyncMock(return_value="waiting")
    engine = engine_for(Script(), [], voice=voice)
    run = await engine.launch(goal(), INPUTS, cwd="/tmp")
    assert run.status == "paused" and "espera tu respuesta" in run.reason
    assert engine.takes("s1", "flow-answer-1") and not engine.takes("s1", "turn-1")
    await engine.on_turn("s1", "flow-answer-1", "hice todo\nEstado: listo")
    assert run.status == "done"


async def test_a_doubt_for_the_user_raises_the_same_question_card():
    voice = fake_voice()
    voice.core = SimpleNamespace(call=AsyncMock(return_value={}))
    engine = engine_for(Script(), voice=voice)
    run = await engine.launch(goal(), INPUTS, cwd="/tmp")
    await engine.on_turn("s1", "t1", "¿qué cuenta uso?\nEstado: tengo una duda")
    assert run.status == "paused"
    call = voice.core.call.await_args
    assert call.args == ("question",) and call.kwargs["id"] == "s1"
    assert "¿qué cuenta uso?" in call.kwargs["card"]["detail"]

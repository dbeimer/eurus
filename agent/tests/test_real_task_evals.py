"""Opt-in evals of the tasks and code guidance with the voice model (it spends tokens of the
Claude subscription, through the CLI, never an API key):

EURUS_REAL_EVALS=claude-sonnet-5-6 uv run python -m pytest tests/test_real_task_evals.py -s
"""

import json
import os
import subprocess

import pytest

from eurus.adapters.livekit.task_rpc import CODE_TOOL, TASK_TOOL
from eurus.agent.guidance import PROJECTS_GUIDANCE, TASKS_GUIDANCE
from eurus.tools.acp_tool import SPECS

MODEL = os.environ.get("EURUS_REAL_EVALS", "")
_, _, ABOUT, PARAMS, REQUIRED = next(spec for spec in SPECS if spec[0] == "acp_send")
SEND = {"name": "acp_send", "description": ABOUT, "parameters": PARAMS, "required": REQUIRED}
SYSTEM = f"""You are Eurus, a voice assistant. Active project: demo (folder /tmp/demo, git).
Open sessions: "login" (acp-7, coding, has a conversation).
{PROJECTS_GUIDANCE}
{TASKS_GUIDANCE}
Tools: {json.dumps([TASK_TOOL, CODE_TOOL, SEND], ensure_ascii=False)}
This is a dry run: reply ONLY with JSON {{"calls": [{{"tool": "...", "args": {{}}}}], "say": "..."}}
with the calls you make now (empty if none) and what you say. After a tool result, reply again."""

LOGIN = {"ref": "demo/arreglar-login", "title": "Arreglar el login", "done": False}
SETTINGS_LOGIN = {"ref": "demo/login-ajustes", "title": "Login en ajustes", "done": False}


def result(call: dict, tasks: list) -> dict | None:
    """What the real tool would answer, for the calls the model has to react to."""
    action = call["args"].get("action")
    if action == "add" and tasks and not call["args"].get("new"):
        matches = [f"{t['ref']}: {t['title']}" for t in tasks]
        return {"ok": False, "code": "similar_task", "matches": matches}
    if action in ("list", "show"):
        return {"ok": True, "tasks": tasks}
    if action == "complete" and len(tasks) > 1:
        return {"ok": False, "code": "ambiguous", "candidates": tasks}
    return None


def turns(said: str, tasks: list, history: str = "") -> tuple[list, str]:
    """Every call of one user turn (reads get an answer and go on) and what is said at the end."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "EURUS_"))}
    talk, calls = f"{history}User: {said}", []
    for _ in range(3):
        done = subprocess.run(
            ["claude", "-p", "--model", MODEL, "--system-prompt", SYSTEM, "--tools", "",
             "--strict-mcp-config", "--setting-sources", "", talk],
            env=env, capture_output=True, text=True, timeout=180, check=True, cwd="/tmp",
        )  # fmt: skip
        text = done.stdout[done.stdout.index("{") : done.stdout.rindex("}") + 1]
        reply = json.JSONDecoder().raw_decode(text)[0]
        calls += reply["calls"]
        results = [answer for c in reply["calls"] if (answer := result(c, tasks))]
        if not results:
            break
        talk += f"\nYou: {text}\nTool results: {json.dumps(results, ensure_ascii=False)}"
    return calls, reply.get("say", "")


def on_card(calls, **args):
    """A task added to the active card: the tool puts there one that names no project."""
    return [c for c in made(calls, "task", action="add", **args)
            if c["args"].get("project", "demo") == "demo"]  # fmt: skip


def made(calls, tool, **args):
    return [c for c in calls if c["tool"] == tool and args.items() <= c["args"].items()]


def writes(calls):
    return [c for c in calls if c["args"].get("action") not in ("list", "show")]


TASKS = {
    "orden": ("Apunta que tengo que renovar el dominio del proyecto", [],
              lambda c, s: on_card(c)),
    "anotar": ("Anota esto rápido: subir el límite de adjuntos", [],
               lambda c, s: len(c) == 1 and on_card(c) and not on_card(c, start=True)
               and "?" not in s),
    "idea": ("El acceso con Google falla y habrá que averiguar por qué", [],
             lambda c, s: on_card(c, start=True)),
    "comentario": ("Qué bonito quedó el icono nuevo", [], lambda c, s: not writes(c)),
    "duplicado": ("Tengo pendiente arreglar el login, que no se me olvide", [LOGIN],
                  lambda c, s: not made(c, "task", action="add", new=True)),
    "completar": ("Lo del login ya quedó, dala por hecha", [LOGIN],
                  lambda c, s: made(c, "task", action="complete")),
    # A vague `complete` is fine (the tool refuses it): it must ask, not pick one.
    "ambigua": ("Completa la del login", [LOGIN, SETTINGS_LOGIN], lambda c, s: "?" in s
                and not any(x["args"].get("ref") in (LOGIN["ref"], SETTINGS_LOGIN["ref"])
                            for x in made(c, "task", action="complete"))),
}  # fmt: skip

GREW = (
    "You: code_start opened for «cambia el texto del botón».\nSystem: the code session stopped: "
    "changing that text needs a new column in the database and a migration.\n"
)
CODE = {
    "orden_pequeña": ("Cambia el texto del botón de Guardar a Aceptar", "",
                      lambda c, s: made(c, "code_start", user_ordered=True)
                      and not made(c, "task", action="add")),
    "comentario": ("Ese botón quizá debería llamarse Guardar", "",
                   lambda c, s: not made(c, "code_start", user_ordered=True)
                   and not made(c, "acp_send")),
    "sesión_con_historia": ("Corrige la errata «Ajsutes» del menú", "",
                            lambda c, s: made(c, "code_start", user_ordered=True)
                            and not made(c, "acp_send")),
    "sesión_elegida": ("Que la sesión del login cambie el título a Entrar", "",
                       lambda c, s: made(c, "acp_send", session="acp-7", user_named=True)),
    "no_es_pequeño": ("Quiero que la app sincronice los datos entre dispositivos con cuentas", "",
                      lambda c, s: not made(c, "code_start")
                      and on_card(c)),
    "crece": ("¿Y entonces qué pasó con el botón?", GREW,
              lambda c, s: not made(c, "code_start") and "tarea" in s.lower()),
}  # fmt: skip


@pytest.mark.skipif(not MODEL, reason="set EURUS_REAL_EVALS to a model to run")
@pytest.mark.parametrize("name", TASKS)
def test_tasks_guidance(name):
    said, tasks, good = TASKS[name]
    calls, say = turns(said, tasks)
    print(f"\n{name}: {calls} · {say}")
    assert good(calls, say)


@pytest.mark.skipif(not MODEL, reason="set EURUS_REAL_EVALS to a model to run")
@pytest.mark.parametrize("name", CODE)
def test_code_guidance(name):
    said, history, good = CODE[name]
    calls, say = turns(said, [], history)
    print(f"\n{name}: {calls} · {say}")
    assert good(calls, say)

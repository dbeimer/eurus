import json
import os
import time

import pytest
from livekit.agents import function_tool

from eurus.application import tool_scripts as T
from eurus.config import paths
from eurus.tools import skills_tool, tool_scripts
from eurus.tools.tool_scripts import ToolScripts

OPTIONS = {
    "enabled": True,
    "keep_days": 14,
    "judge": None,
    "exclude": ["script_run"],
    "reserved_tools": ["*send*", "*mail*"],
}


async def _echo(raw_arguments: dict) -> str:
    return "eco:" + raw_arguments.get("text", "")


def raw_tool(name, invoke=_echo):
    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    return function_tool(
        invoke, raw_schema={"name": name, "description": f"{name} tool", "parameters": schema}
    )


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setattr(skills_tool, "SKILL_APPROVALS_PATH", tmp_path / "approvals.json")
    monkeypatch.setattr(skills_tool, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(skills_tool, "_asked", {})
    monkeypatch.setattr(skills_tool, "_user_turns", 0)
    judged = []
    verdicts = ['{"verdict": "allow", "reason": "ok"}']

    async def fake_complete(model, ctx):
        judged.append(ctx)
        return verdicts[0]

    monkeypatch.setattr(tool_scripts, "complete", fake_complete)
    tools = {"echo": raw_tool("echo")}
    scripts = ToolScripts(dict(OPTIONS), tools=lambda: tools, voice_llm=lambda: object())
    return scripts, judged, verdicts, tools


def _out(result):
    return result.split("\n", 1)[1] if result.startswith("exit code") else result


@pytest.mark.asyncio
async def test_script_run_writes_file_with_date_and_slug_and_injects_env(env):
    scripts, judged, _, _ = env
    code = (
        "import os, eurus_tools\n"
        'print(os.environ["EURUS_TOOLS_URL"][:16])\n'
        'print(eurus_tools.echo(text="hi"))'
    )
    result = await scripts.script_run("Comparar precios", code)
    files = sorted(p.name for p in paths.TOOL_SCRIPTS_DIR.iterdir())
    assert "eurus_tools.py" in files and "log.jsonl" in files
    written = [f for f in files if f.endswith("-comparar-precios.py")]
    assert len(written) == 1 and written[0][:8].isdigit()
    assert result.startswith("exit code: 0") and "http://127.0.0.1" in result
    assert "eco:hi" in result  # the API reached the tool
    assert len(judged) == 1


@pytest.mark.asyncio
async def test_long_output_goes_through_offload(env):
    scripts, *_ = env
    result = await scripts.script_run("salida larga", "head -c 3000 /dev/zero | tr '\\0' x", "bash")
    assert "[ref r" in result and len(result) < 1000


@pytest.mark.asyncio
async def test_timeout_closes_the_api(env, monkeypatch):
    scripts, *_ = env
    closed = []
    real = tool_scripts.ToolServer.close

    async def close(self):
        closed.append(True)
        await real(self)

    monkeypatch.setattr(tool_scripts.ToolServer, "close", close)
    result = await scripts.script_run("dormir", "sleep 5", "bash", timeout=1)
    assert json.loads(result)["error"] == "timeout" and closed == [True]


def test_cleanup_removes_old_scripts_not_the_log(tmp_path):
    old, fresh, log = tmp_path / "a.py", tmp_path / "b.py", tmp_path / T.LOG_NAME
    for path in (old, fresh, log):
        path.write_text("x")
    past = time.time() - 20 * 86400
    os.utime(old, (past, past))
    os.utime(log, (past, past))
    assert T.cleanup(tmp_path, 14) == 1
    assert not old.exists() and fresh.exists() and log.exists()


@pytest.mark.asyncio
async def test_allow_runs_and_approves_the_hash(env):
    scripts, judged, _, _ = env
    first = await scripts.script_run("hola", "echo hola", "bash")
    again = await scripts.script_run("hola", "echo hola", "bash")
    assert "hola" in first and "hola" in again
    assert len(judged) == 1  # the same file and hash: no second judge call


@pytest.mark.asyncio
async def test_deny_needs_approval_with_reason_then_user_yes_runs(env):
    scripts, judged, verdicts, _ = env
    verdicts[0] = '```json\n{"verdict": "deny", "reason": "lee ~/.ssh"}\n```'
    blocked = json.loads(await scripts.script_run("claves", "echo secreto", "bash"))
    assert blocked["error"] == "needs_approval"
    assert (blocked["reason"], blocked["detail"]) == ("deny", "lee ~/.ssh")
    # approved without a user turn in between: still blocked
    again = json.loads(await scripts.script_run("claves", "echo secreto", "bash", approved=True))
    assert again["error"] == "needs_approval"
    skills_tool.note_user_turn()
    ran = await scripts.script_run("claves", "echo secreto", "bash", approved=True)
    assert ran.startswith("exit code: 0") and "secreto" in ran


@pytest.mark.asyncio
async def test_unreadable_judge_is_judge_unavailable(env):
    scripts, _, verdicts, _ = env
    verdicts[0] = "no sé"
    blocked = json.loads(await scripts.script_run("algo", "echo x", "bash"))
    assert blocked["reason"] == "judge_unavailable"


@pytest.mark.asyncio
async def test_judge_exception_is_judge_unavailable(env, monkeypatch):
    scripts, *_ = env

    async def boom(model, ctx):
        raise RuntimeError("sin red")

    monkeypatch.setattr(tool_scripts, "complete", boom)
    assert json.loads(await scripts.script_run("algo", "echo x", "bash"))["reason"] == (
        "judge_unavailable"
    )


@pytest.mark.asyncio
async def test_reserved_skips_the_judge_and_a_tool_pattern_counts(env):
    scripts, judged, _, tools = env
    git = json.loads(await scripts.script_run("subir", "git push origin main", "bash"))
    assert (git["error"], git["reason"]) == ("needs_approval", "reserved")
    tools["send_mail"] = raw_tool("send_mail")
    mail = json.loads(
        await scripts.script_run("avisar", "import eurus_tools\neurus_tools.send_mail(text='hola')")
    )
    assert mail["reason"] == "reserved" and "send_mail" in mail["detail"]
    assert judged == []


@pytest.mark.asyncio
async def test_similar_purposes_listed_on_the_third_run(env):
    scripts, *_ = env
    await scripts.script_run("buscar precio de zapatillas en tiendas", "echo 1", "bash")
    await scripts.script_run("buscar el precio de zapatillas en tres tiendas", "echo 2", "bash")
    await scripts.script_run("resumir correos del día", "echo 9", "bash")
    third = await scripts.script_run("buscar precio zapatillas en tiendas", "echo 3", "bash")
    listed = json.loads(third.split("[similar_purposes: ", 1)[1][:-1])
    assert len(listed) == 2 and all("zapatillas" in item["purpose"] for item in listed)
    lines = (paths.TOOL_SCRIPTS_DIR / T.LOG_NAME).read_text().splitlines()
    assert len(lines) == 4 and json.loads(lines[0])["verdict"] == "allow"


@pytest.mark.asyncio
async def test_window_opens_then_updates_and_never_without_the_tool(env, tmp_path):
    scripts, _, _, tools = env
    calls = []
    window_file = tmp_path / "scripts.sh"

    async def show(raw_arguments: dict) -> str:
        calls.append(("show", raw_arguments))
        return json.dumps({"windowId": "w1", "path": str(window_file)})

    async def update(raw_arguments: dict) -> str:
        calls.append(("update", raw_arguments))
        return '{"success": true}'

    await scripts.script_run("sin ventana", "echo a", "bash")
    assert calls == []
    tools["client_content_show"] = raw_tool("client_content_show", show)
    tools["client_content_update"] = raw_tool("client_content_update", update)
    await scripts.script_run("con ventana", "echo b", "bash")
    await scripts.script_run("otra vez", "echo c", "bash")
    assert [c[0] for c in calls] == ["show", "update"]
    shown = calls[0][1]
    assert shown["type"] == "text" and shown["title"] == "Scripts"
    assert "# con ventana" in shown["content"] and "veredicto: allow" in shown["content"]
    # Later scripts rewrite the window's file; update only checks the window is still open.
    assert calls[1][1] == {"windowId": "w1"} and "echo c" in window_file.read_text()


def _skill(tmp_path, body="echo desde-skill"):
    scripts = tmp_path / "skills" / "demo" / "scripts"
    scripts.mkdir(parents=True)
    (tmp_path / "skills" / "demo" / "SKILL.md").write_text(
        "---\nname: demo\ndescription: d\n---\n# Demo\nbody\n"
    )
    (scripts / "hi.sh").write_text(body)
    (scripts / "run.py").write_text("import eurus_tools\nprint(eurus_tools.echo(text='x'))\n")
    return scripts


@pytest.mark.asyncio
async def test_skill_run_both_modes_and_skill_view_hides_the_client(env, tmp_path):
    scripts, judged, _, _ = env
    _skill(tmp_path)
    off = json.loads(await skills_tool.skill_run(None, "demo", "hi.sh"))
    assert off["error"] == "needs_approval" and "reason" not in off and judged == []

    on = await skills_tool.skill_run(None, "demo", "hi.sh", tool_scripts=scripts)
    assert "desde-skill" in on and len(judged) == 1  # judge on the first run, no question
    again = await skills_tool.skill_run(None, "demo", "hi.sh", tool_scripts=scripts)
    assert "desde-skill" in again and len(judged) == 1

    py = await skills_tool.skill_run(None, "demo", "run.py", tool_scripts=scripts)
    assert "eco:x" in py
    assert (tmp_path / "skills/demo/scripts/eurus_tools.py").exists()
    view = await skills_tool.skill_view(None, "demo")
    assert "run.py" in view and "eurus_tools.py" not in view
    missing = json.loads(await skills_tool.skill_run(None, "demo", "eurus_tools.py"))
    assert missing["error"] == "not_found" and "eurus_tools.py" not in missing["available"]

import asyncio

import aiohttp
import pytest
import pytest_asyncio
from livekit.agents import RunContext, function_tool

from eurus.adapters.livekit.tool_server import ToolServer
from eurus.tools import recall_tool


def raw(name, invoke, properties=None, required=()):
    schema = {"type": "object", "properties": properties or {}, "required": list(required)}
    return function_tool(
        invoke, raw_schema={"name": name, "description": f"{name} tool", "parameters": schema}
    )


@function_tool()
async def echo(context: RunContext, text: str) -> str:
    """Repeat the text."""
    return text.upper()


async def _boom(raw_arguments: dict):
    raise RuntimeError("rechazado")


async def _slow(raw_arguments: dict):
    await asyncio.sleep(5)


async def _long(raw_arguments: dict):
    return recall_tool.offload("x" * 5000)


@pytest_asyncio.fixture
async def server():
    tools = {
        "echo": echo,
        "boom": raw("boom", _boom),
        "slow": raw("slow", _slow),
        "long": raw("long", _long),
        "skill_manage": raw("skill_manage", _boom),
    }
    srv = ToolServer(lambda: tools, exclude={"skill_manage"}, timeout=0.2)
    url, token = await srv.start()
    async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http:
        yield srv, url, http
    await srv.close()


@pytest.mark.asyncio
async def test_list_hides_excluded(server):
    _, url, http = server
    async with http.get(f"{url}/tools") as r:
        body = await r.json()
    names = {t["name"] for t in body["tools"]}
    assert body["ok"] and names == {"echo", "boom", "slow", "long"}
    echo_schema = next(t for t in body["tools"] if t["name"] == "echo")
    assert "text" in echo_schema["parameters"]["properties"]


@pytest.mark.asyncio
async def test_call_returns_full_output(server):
    _, url, http = server
    async with http.post(f"{url}/tools/echo", json={"text": "hola"}) as r:
        assert await r.json() == {"ok": True, "result": "HOLA"}
    async with http.post(f"{url}/tools/long", json={}) as r:
        assert (await r.json())["result"] == "x" * 5000  # not the offload preview


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path", "body", "status", "code"),
    [
        ("post", "/tools/nope", {}, 404, "unknown_tool"),
        ("post", "/tools/skill_manage", {}, 403, "forbidden"),
        ("post", "/tools/echo", {"text": 3}, 400, "invalid_arguments"),
        ("post", "/tools/boom", {}, 502, "tool_error"),
        ("post", "/tools/slow", {}, 504, "timeout"),
    ],
)
async def test_error_codes(server, method, path, body, status, code):
    _, url, http = server
    async with http.request(method, url + path, json=body) as r:
        data = await r.json()
    assert (r.status, data["code"], data["ok"]) == (status, code, False)


@pytest.mark.asyncio
async def test_not_json_is_invalid_arguments(server):
    _, url, http = server
    async with http.post(f"{url}/tools/echo", data=b"{no") as r:
        assert (r.status, (await r.json())["code"]) == (400, "invalid_arguments")


@pytest.mark.asyncio
async def test_unauthorized_and_close_invalidates_token(server):
    srv, url, _ = server
    async with aiohttp.ClientSession() as anon:
        async with anon.get(f"{url}/tools") as r:
            assert (r.status, (await r.json())["code"]) == (401, "unauthorized")
        token = srv.token
        await srv.close()
        with pytest.raises(aiohttp.ClientConnectionError):
            async with anon.get(f"{url}/tools", headers={"Authorization": f"Bearer {token}"}):
                pass


@pytest.mark.asyncio
async def test_generated_client_calls_tool_and_gets_tool_error(server, tmp_path):
    import os
    import sys

    from eurus.adapters.livekit.tool_server import schema_of
    from eurus.application.tool_scripts import render_client

    srv, url, _ = server
    (tmp_path / "eurus_tools.py").write_text(
        render_client([schema_of(t) for t in srv.exposed().values()])
    )
    script = tmp_path / "use.py"
    script.write_text(
        "import eurus_tools as t\n"
        "print(t.echo(text='hola'))\n"
        "print([x['name'] for x in t.list()])\n"
        "try:\n    t.skill_manage()\nexcept AttributeError:\n    print('sin skill_manage')\n"
        "try:\n    t._call('skill_manage', {})\nexcept t.ToolError as e:\n    print(e.code)\n"
    )
    env = {**os.environ, "EURUS_TOOLS_URL": url, "EURUS_TOOLS_TOKEN": srv.token}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(script), cwd=tmp_path, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )  # fmt: skip
    out, _ = await proc.communicate()
    lines = out.decode().splitlines()
    assert lines[0] == "HOLA"
    assert "skill_manage" not in lines[1]
    assert lines[-2:] == ["sin skill_manage", "forbidden"]

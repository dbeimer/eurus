import asyncio
import json
import os
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from livekit.agents import function_tool

from eurus.adapters.mcp.manager import MCPError, MCPManager, MCPUsageError, published_name


@pytest.mark.asyncio
async def test_discovery_is_non_executing_and_all_resources_close(local_server, capfd):
    config, pid_file, call_file = local_server
    initial_tasks = set(asyncio.all_tasks())
    manager = MCPManager(
        [
            config,
            replace(config, id="unreachable", transport="stdio", command="/missing/eurus-server"),
        ]
    )
    await manager.start()
    try:
        assert manager.status["local"] == "ready", manager.status
        assert manager.status["unreachable"] != "ready"
        assert len(manager.tools) == 4
        assert not call_file.exists()
        assert manager.catalog[("local", "echo")].schema["parameters"]["required"] == ["text"]
        assert pid_file.exists()
        pid = int(pid_file.read_text())
    finally:
        await manager.aclose()
    assert not manager.clients and not manager._pending
    await asyncio.sleep(0)
    assert not (set(asyncio.all_tasks()) - initial_tasks)
    if config.transport == "stdio":
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    assert "sentinel-secret" not in capfd.readouterr().err


@pytest.mark.asyncio
async def test_success_error_timeout_cancel_reuse_and_no_retry(local_server):
    config, _, calls = local_server
    manager = MCPManager([config])
    await manager.start()
    try:
        assert manager.status == {"local": "ready"}
        result = json.loads(await manager.tools[0]({"text": "hola"}))
        assert result["structuredContent"] == {"echo": "hola"}
        assert result["content"] == [{"type": "text", "text": "hola"}]
        media = await manager.call("local", "media", {"text": "unused"})
        assert media["content"][0]["type"] == "image"
        assert media["content"][0]["mimeType"].startswith("image/") and media["content"][0]["data"]
        with pytest.raises(MCPError, match="remote_error") as error:
            await manager.call("local", "fail", {"text": "unused"})
        assert "sentinel-secret" not in str(error.value)
        # The server's own error text reaches the model (not `str()`, which goes to logs).
        assert error.value.detail and error.value.detail not in str(error.value)
        with pytest.raises(MCPError, match="timeout"):
            await manager.call("local", "echo", {"text": "slow", "delay": 10})
        pending = asyncio.create_task(
            manager.call("local", "echo", {"text": "cancel", "delay": 10})
        )
        async with asyncio.timeout(2):
            while len(calls.read_text().splitlines()) < 5:
                await asyncio.sleep(0.01)
        await manager.cancel_pending()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert (await manager.call("local", "echo", {"text": "again"}))["structuredContent"] == {
            "echo": "again"
        }
        assert calls.read_text().splitlines() == ["echo", "media", "fail", "echo", "echo", "echo"]
    finally:
        await manager.aclose()
    assert not manager._pending and not manager.clients


@pytest.mark.asyncio
async def test_invalid_arguments_never_call_and_unknown_targets(local_server):
    config, _, calls = local_server
    manager = await MCPManager([config]).start()
    try:
        for arguments in ([], {}, {"text": 3}, {"text": "ok", "extra": True}):
            with pytest.raises(MCPUsageError):
                await manager.call("local", "echo", arguments)
        for server, tool in (("missing", "echo"), ("local", "missing")):
            with pytest.raises(MCPUsageError):
                await manager.call(server, tool, {})
        assert not calls.exists()
    finally:
        await manager.aclose()


@pytest.mark.asyncio
async def test_close_is_exhaustive_even_after_errors():
    from eurus.config.mcp import ServerConfig

    a = SimpleNamespace(
        initialize=AsyncMock(),
        list_tools=AsyncMock(return_value=[]),
        aclose=AsyncMock(side_effect=RuntimeError("secret")),
    )
    b = SimpleNamespace(
        initialize=AsyncMock(), list_tools=AsyncMock(return_value=[]), aclose=AsyncMock()
    )
    manager = await MCPManager(
        [ServerConfig("a", "stdio"), ServerConfig("b", "stdio")],
        client_factory=lambda c: {"a": a, "b": b}[c.id],
    ).start()
    await manager.aclose()
    a.aclose.assert_awaited_once()
    b.aclose.assert_awaited_once()
    assert manager.status["a"] == "close_error"
    assert not manager.clients


def test_published_names_stable_bounded_and_distinct():
    cases = [
        ("a", "echo"),
        ("b", "echo"),
        ("a", "get time"),
        ("a", "get.time"),
        ("a", "x" * 200),
        ("a_b", "c"),
        ("a", "b_c"),
    ]
    names = [published_name(*case) for case in cases]
    assert names == [published_name(*case) for case in cases]
    assert len(set(names)) == len(names)
    assert all(len(name) <= 64 for name in names)


@pytest.mark.asyncio
async def test_start_timeout_and_partial_discovery_release_all_clients():
    from eurus.config.mcp import ServerConfig

    slow = SimpleNamespace(
        initialize=AsyncMock(side_effect=lambda: None), list_tools=AsyncMock(), aclose=AsyncMock()
    )

    async def wait_forever():
        await asyncio.Event().wait()

    slow.initialize.side_effect = wait_forever
    bad = SimpleNamespace(
        initialize=AsyncMock(),
        list_tools=AsyncMock(side_effect=ValueError("sentinel-secret")),
        aclose=AsyncMock(),
    )
    good = SimpleNamespace(
        initialize=AsyncMock(), list_tools=AsyncMock(return_value=[]), aclose=AsyncMock()
    )
    clients = {"slow": slow, "bad": bad, "good": good}
    manager = await MCPManager(
        [ServerConfig(name, "stdio", connect_timeout_seconds=0.02) for name in clients],
        client_factory=lambda config: clients[config.id],
    ).start()
    assert manager.status == {"slow": "timeout", "bad": "unavailable", "good": "ready"}
    assert list(manager.clients) == ["good"]
    await manager.aclose()
    for client in clients.values():
        client.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_catalog_wrappers_keep_schema_route_original_and_reserve_integrated_names():
    from eurus.config.mcp import ServerConfig

    invoked = []
    names = ["get_time", "x" * 200, "a.b", "a b"]

    def make_client(config):
        tools = []
        for name in names:

            async def invoke(raw_arguments, original=name, server=config.id):
                invoked.append((server, original, raw_arguments))
                return "ok"

            tools.append(
                function_tool(
                    invoke,
                    raw_schema={
                        "name": name,
                        "description": "remote",
                        "parameters": {"type": "object"},
                    },
                )
            )
        return SimpleNamespace(
            initialize=AsyncMock(), list_tools=AsyncMock(return_value=tools), aclose=AsyncMock()
        )

    manager = await MCPManager(
        [ServerConfig("a", "stdio"), ServerConfig("b", "stdio")],
        reserved_names={"get_time", "terminal"},
        client_factory=make_client,
    ).start()
    try:
        assert len({tool.id for tool in manager.tools}) == 8
        assert all(tool.id not in {"get_time", "terminal"} for tool in manager.tools)
        for remote, wrapper in zip(manager.catalog.values(), manager.tools):
            assert wrapper.info.raw_schema["parameters"] == {"type": "object"}
            assert json.loads(await wrapper({})) == "ok"
            assert invoked[-1] == (remote.server_id, remote.original_name, {})
    finally:
        await manager.aclose()


@pytest.mark.asyncio
async def test_duplicate_catalog_is_rejected_before_registration():
    from eurus.config.mcp import ServerConfig

    @function_tool(raw_schema={"name": "same", "parameters": {"type": "object"}})
    async def same(raw_arguments):
        return "ok"

    client = SimpleNamespace(
        initialize=AsyncMock(), list_tools=AsyncMock(return_value=[same, same]), aclose=AsyncMock()
    )
    manager = await MCPManager(
        [ServerConfig("a", "stdio")], client_factory=lambda _: client
    ).start()
    assert not manager.tools and not manager.catalog
    assert manager.status["a"] == "unavailable"
    client.aclose.assert_awaited_once()
    await manager.aclose()


@pytest.mark.asyncio
async def test_disconnect_has_safe_error_and_does_not_retry(local_server):
    config, _, calls = local_server
    manager = await MCPManager([config]).start()
    try:
        with pytest.raises(MCPError, match="remote_error"):
            await manager.call("local", "disconnect", {"text": "unused"})
        assert calls.read_text().splitlines() == ["disconnect"]
    finally:
        await manager.aclose()


@pytest.mark.asyncio
async def test_close_cancels_pending_and_still_cleans_up_after_close_error(local_server):
    config, pid_file, calls = local_server
    initial_tasks = set(asyncio.all_tasks())
    manager = await MCPManager([config]).start()
    pid = int(pid_file.read_text())
    client = manager.clients["local"]
    original_close = client.aclose

    async def close_with_error():
        await original_close()
        raise RuntimeError("sentinel-secret")

    client.aclose = close_with_error
    pending = asyncio.create_task(manager.call("local", "echo", {"text": "old", "delay": 30}))
    async with asyncio.timeout(2):
        while not calls.exists():
            await asyncio.sleep(0.01)
    await manager.aclose()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await asyncio.sleep(0)
    assert not manager.clients and not manager._pending
    assert manager.status["local"] == "close_error"
    assert not (set(asyncio.all_tasks()) - initial_tasks)
    if config.transport == "stdio":
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


@pytest.mark.asyncio
async def test_cancelling_start_terminates_the_stdio_process(tmp_path):
    import sys

    from eurus.config.mcp import ServerConfig

    pid_file = tmp_path / "pid"
    script = (
        "import os, pathlib, time; "
        "pathlib.Path(__import__('sys').argv[1]).write_text(str(os.getpid())); "
        "time.sleep(30)"
    )
    config = ServerConfig(
        "slow", "stdio", command=sys.executable, args=("-c", script, str(pid_file))
    )
    manager = MCPManager([config])
    pending = asyncio.create_task(manager.start())
    async with asyncio.timeout(3):
        while not pid_file.exists():
            await asyncio.sleep(0.01)
    pid = int(pid_file.read_text())
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert not manager.clients
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.mark.asyncio
async def test_add_and_remove_server_mid_session(local_server):
    config, _, calls = local_server
    other = replace(config, id="other")
    manager = MCPManager([other])
    await manager.start()
    try:
        assert await manager.add_server(config) == "ready"
        names = {t.id for t in manager.tools}
        assert names >= {published_name("local", "echo"), published_name("other", "echo")}
        pending = asyncio.create_task(manager.call("local", "echo", {"text": "x", "delay": 10}))
        async with asyncio.timeout(2):
            while not calls.exists() or not calls.read_text().strip():
                await asyncio.sleep(0.01)
        await manager.remove_server("local")
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert "local" not in manager.clients and "local" not in manager.status
        assert not any(k[0] == "local" for k in manager.catalog)
        assert published_name("local", "echo") not in {t.id for t in manager.tools}
        with pytest.raises(MCPUsageError):
            await manager.call("local", "echo", {"text": "gone"})
        result = await manager.call("other", "echo", {"text": "still"})
        assert result["structuredContent"] == {"echo": "still"}
        await manager.remove_server("missing")  # no-op
    finally:
        await manager.aclose()
    assert not manager._pending and not manager.clients


@pytest.mark.asyncio
async def test_add_server_keeps_a_connected_one_survives_cancel_and_serializes():
    from eurus.config.mcp import ServerConfig

    started = asyncio.Event()

    def make(config):
        async def init():
            if config.id == "slow":
                started.set()
                await asyncio.sleep(10)

        return SimpleNamespace(
            initialize=AsyncMock(side_effect=init),
            list_tools=AsyncMock(return_value=[]),
            aclose=AsyncMock(),
        )

    made = []
    manager = await MCPManager(
        [ServerConfig("a", "stdio")], client_factory=lambda c: made.append(c.id) or make(c)
    ).start()
    try:
        # Already connected: same client, no second connection.
        assert await manager.add_server(ServerConfig("a", "stdio")) == "ready"
        assert made == ["a"]
        # Cancelling one add closes only that server, never the manager.
        task = asyncio.create_task(manager.add_server(ServerConfig("slow", "stdio")))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not manager._closed and "slow" not in manager.configs
        assert manager.status["a"] == "ready"
        # Parallel adds run one after another.
        got = await asyncio.gather(
            manager.add_server(ServerConfig("b", "stdio")),
            manager.add_server(ServerConfig("c", "stdio")),
        )
        assert got == ["ready", "ready"] and made.count("b") == made.count("c") == 1
    finally:
        await manager.aclose()


@pytest.mark.asyncio
async def test_image_blocks_are_attached_to_the_agent(local_server):
    from types import SimpleNamespace

    config, _, _ = local_server
    manager = await MCPManager([config]).start()
    try:
        attached = []

        async def _attach(image, *, source):
            attached.append((image, source))

        context = SimpleNamespace(
            session=SimpleNamespace(current_agent=SimpleNamespace(_attach=_attach))
        )
        media = next(t for t in manager.tools if t.info.name == published_name("local", "media"))
        result = json.loads(await media({"text": "unused"}, context=context))
        assert len(attached) == 1 and attached[0][1] == published_name("local", "media")
        assert attached[0][0].startswith("data:image/")
        assert result["content"] == [{"type": "image", "mimeType": "image/png", "attached": True}]
        # Without a run context (CLI, tests) the data stays in the result.
        assert "iVBOR" in await media({"text": "unused"})
    finally:
        await manager.aclose()


def test_resolve_result_keeps_embedded_text_and_links():
    from mcp import types

    from eurus.adapters.mcp.manager import resolve_result

    result = types.CallToolResult(
        content=[
            types.EmbeddedResource(
                type="resource",
                resource=types.TextResourceContents(uri="file:///a", text="hola"),
            ),
            types.ResourceLink(type="resource_link", name="doc", uri="file:///b"),
        ]
    )
    got = resolve_result(SimpleNamespace(result=result))
    assert got["content"] == [
        {"type": "text", "text": "hola"},
        {"type": "text", "text": "doc: file:///b"},
    ]


def test_resolve_result_turns_json_base64_png_into_an_image():
    from mcp import types

    from eurus.adapters.mcp.manager import resolve_result

    text = json.dumps({"base64_png": "iVBORw0KGgo=", "width": 2})
    result = types.CallToolResult(content=[types.TextContent(type="text", text=text)])
    got = resolve_result(SimpleNamespace(result=result))
    assert got["content"] == [
        {"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"},
        {"type": "text", "text": '{"width": 2}'},
    ]


@pytest.mark.asyncio
async def test_disabled_tools_are_not_published_or_callable(local_server):
    config, _, _ = local_server
    manager = await MCPManager(
        [replace(config, disabled_tools=frozenset({"fail", "media"}))]
    ).start()
    try:
        assert {t.info.name for t in manager.tools} == {
            published_name("local", "echo"),
            published_name("local", "disconnect"),
        }
        with pytest.raises(MCPUsageError, match="unknown_tool"):
            await manager.call("local", "fail", {"text": "x"})
    finally:
        await manager.aclose()

import asyncio
import socket
import sys
from pathlib import Path

import pytest_asyncio

from eurus.config.settings import settings_from_dict

SERVER = Path(__file__).resolve().parents[2] / "fixtures/mcp_server.py"


@pytest_asyncio.fixture(params=["stdio", "streamable_http", "sse"])
async def local_server(request, tmp_path):
    transport = request.param
    pid_file, call_file = tmp_path / "pid", tmp_path / "calls"
    command_args = [str(SERVER), "--pid-file", str(pid_file), "--call-file", str(call_file)]
    process = None
    entry = {"transport": transport, "connect_timeout_seconds": 5, "call_timeout_seconds": 1}
    try:
        if transport == "stdio":
            entry.update(
                command=sys.executable, args=command_args, env={"TOKEN": "sentinel-secret"}
            )
        else:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                *command_args,
                "--transport",
                transport,
                "--port",
                str(port),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            for _ in range(150):
                if process.returncode is not None:
                    raise RuntimeError("fixture server exited")
                try:
                    _, writer = await asyncio.open_connection("127.0.0.1", port)
                    writer.close()
                    await writer.wait_closed()
                    break
                except OSError:
                    await asyncio.sleep(0.02)
            else:
                raise RuntimeError("fixture server did not start")
            endpoint = "/sse" if transport == "sse" else "/mcp/"
            entry.update(url=f"http://127.0.0.1:{port}{endpoint}")
        config = settings_from_dict({"mcp": {"servers": {"local": entry}}}).mcp_servers[0]
        yield config, pid_file, call_file
    finally:
        if process is not None and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 3)
            except TimeoutError:
                process.kill()
                await process.wait()

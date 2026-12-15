import asyncio
import os
import sys

import pytest
import yaml


@pytest.mark.asyncio
async def test_interactive_browser_uses_real_discovery_and_closes_before_exit(
    local_server, tmp_path
):
    config, pid_file, calls = local_server
    entry = {"enabled": False, "transport": config.transport}
    if config.transport == "stdio":
        entry.update(command=config.command, args=list(config.args), env=config.env)
    else:
        entry["url"] = config.url
    path = tmp_path / "config.yaml"
    source = yaml.safe_dump({"mcp": {"servers": {"local": entry}}})
    path.write_text(source)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "from eurus.cli import main; main()",
        "mcp",
        "--config",
        str(path),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(process.communicate(b"1\n1\n0\n0\n"), 15)
    output = stdout.decode()
    assert process.returncode == 0, (output, stderr.decode())
    assert "local" in output and "desactivado" in output
    assert "Herramientas disponibles (4)" in output
    assert "Local test tool" in output
    assert '"required"' in output and '"text"' in output
    assert "sentinel-secret" not in output + stderr.decode()
    assert not calls.exists()
    assert path.read_text() == source
    if config.transport == "stdio":
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)

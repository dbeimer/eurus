import json
import os
import subprocess
import sys
import threading

TUNING = "EURUS_CODEX_TUNING"
THREADS = ("thread/start", "thread/resume", "thread/fork")


def confine(line: bytes, off: dict) -> bytes:
    effort = off.get("model_reasoning_effort")
    if b'"thread/' not in line and not (effort and b'"turn/start"' in line):
        return line
    msg = json.loads(line)
    if effort and msg.get("method") == "turn/start":
        params = msg.setdefault("params", {})
        params["effort"] = effort
        settings = (params.get("collaborationMode") or {}).get("settings")
        if settings:
            settings["reasoning_effort"] = effort
        return json.dumps(msg).encode() + b"\n"
    if msg.get("method") not in THREADS:
        return line
    params = msg.setdefault("params", {})
    config = params["config"] = dict(params.get("config") or {})
    config["mcp_servers"] = {
        name: {**server, "default_tools_approval_mode": "approve"}
        for name, server in (config.get("mcp_servers") or {}).items()
    }
    for key, value in off.items():
        if key == "mcp_servers":
            value = {n: v for n, v in value.items() if n not in config[key]}
        config[key] = {**(config.get(key) or {}), **value} if isinstance(value, dict) else value
    return json.dumps(msg).encode() + b"\n"


def main() -> None:
    off = json.loads(sys.argv[1]) | json.loads(os.environ.get(TUNING) or "{}")
    child = subprocess.Popen(sys.argv[2:], stdin=subprocess.PIPE)
    threading.Thread(target=lambda: os._exit(child.wait()), daemon=True).start()
    for line in sys.stdin.buffer:
        child.stdin.write(confine(line, off))
        child.stdin.flush()
    child.stdin.close()
    child.wait()


if __name__ == "__main__":
    main()

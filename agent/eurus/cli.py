"""Command-line entry point for the Eurus realtime agent."""

import os
import sys


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "mcp":
        from eurus.presentation.mcp_cli import main as mcp_main

        raise SystemExit(mcp_main(sys.argv[2:]))

    if len(sys.argv) > 1 and sys.argv[1] == "oauth_setup":
        from eurus.presentation.oauth_setup import main as setup_main

        setup_main()
        return

    if len(sys.argv) > 1 and sys.argv[1] == "console_v2":
        from eurus.presentation.console.app import main as console_main

        console_main(sys.argv[2:])
        return

    from eurus.config.settings import load_settings

    # The LiveKit launcher consumes room credentials before the job entrypoint.
    load_settings(environment=True)

    from livekit import agents

    from eurus.bootstrap.worker import entrypoint

    # Set by the desktop app when it launches this worker: only rooms that ask for this name
    # get it. Empty keeps automatic dispatch (every new room).
    agent_name = os.environ.get("EURUS_AGENT_NAME", "")
    agents.cli.run_app(agents.WorkerOptions(entrypoint_fnc=entrypoint, agent_name=agent_name))

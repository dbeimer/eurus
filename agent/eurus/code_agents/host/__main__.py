import contextlib
import resource

from eurus.code_agents.host.server import main

# Started from the app, the host inherits launchd's 256 open files; the agents (Node) it spawns
# inherit it too and their settings watchers fail with EMFILE. 10240 = macOS maxfilesperproc.
soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
with contextlib.suppress(ValueError, OSError):
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, min(10240, hard)), hard))

main()

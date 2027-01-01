import pytest


@pytest.fixture(autouse=True)
def isolated_overrides(monkeypatch, tmp_path):
    """Tests never read or write the developer's `storage/config.overrides.yaml`."""
    from eurus.config import overrides

    monkeypatch.setattr(overrides, "OVERRIDES_PATH", tmp_path / "config.overrides.yaml")


@pytest.fixture(autouse=True)
def isolated_context_files(monkeypatch, tmp_path):
    """Conversation context files stay off (no summary call) unless a test turns them on."""
    from eurus.application import context_files

    monkeypatch.setattr(context_files, "DIR", tmp_path / "conversations")
    monkeypatch.setattr(context_files, "KEEP", 0)
    monkeypatch.setattr(context_files, "_current", None)
    monkeypatch.setattr(context_files, "_title", "")
    monkeypatch.setattr(context_files, "_held", None)


@pytest.fixture(autouse=True)
def isolated_conversation_storage(monkeypatch, tmp_path):
    """`configure` (worker start, live config) resolves its paths under `tmp_path`, never the
    developer's `storage/`: a clean start would empty the real transcript and read the real
    `last` conversation. Whatever it sets is undone after the test."""
    from eurus.application import context_files, transcript

    monkeypatch.setattr(transcript, "PATH", tmp_path / "conversation.json")
    for module in (transcript, context_files):
        monkeypatch.setattr(module, "project_path", lambda path: tmp_path / path)
    for name in ("LIMIT",):
        monkeypatch.setattr(transcript, name, getattr(transcript, name))
    for name in ("MAX_BYTES", "WINDOW"):
        monkeypatch.setattr(context_files, name, getattr(context_files, name))


@pytest.fixture(autouse=True)
def isolated_active_project(monkeypatch, tmp_path):
    """The active card name is saved under `tmp_path`, never the developer's `storage/`."""
    from eurus.config import paths

    monkeypatch.setattr(paths, "ACTIVE_PROJECT_PATH", tmp_path / "active_project")
    monkeypatch.setattr(paths, "MEMORY_INDEX_PATH", tmp_path / "memory.db")
    monkeypatch.setattr(paths, "NOTES_INDEX_PATH", tmp_path / "notes.db")
    monkeypatch.setattr(paths, "TOOLS_OFF_PATH", tmp_path / "tools_off.json")
    monkeypatch.setattr(paths, "TOOL_GROUPS_PATH", tmp_path / "tool_groups.json")
    monkeypatch.setattr(paths, "TOOL_GROUPS_LOG_PATH", tmp_path / "tool_groups.jsonl")
    monkeypatch.setattr(paths, "SKILLS_OFF_PATH", tmp_path / "skills_off.json")
    monkeypatch.setattr(paths, "PROJECTS_DIR", tmp_path / "no-projects")
    monkeypatch.setattr(paths, "ROUTINES_PATH", tmp_path / "routines.json")
    monkeypatch.setattr(paths, "REVIEWS_PATH", tmp_path / "reviews.json")


@pytest.fixture(autouse=True)
def isolated_flow_runs(monkeypatch, tmp_path):
    """The worker restores runs cut by a restart: never from the developer's `storage/`."""
    from eurus.config import paths

    monkeypatch.setattr(paths, "FLOW_RUNS_DIR", tmp_path / "flow_runs")


@pytest.fixture(autouse=True)
def isolated_voice_settings(monkeypatch, tmp_path):
    """Voice switches and tool scripts never touch the developer's `storage/`."""
    from eurus.application import settings_registry
    from eurus.config import paths

    monkeypatch.setattr(paths, "SETTINGS_OVERLAY_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(paths, "TOOL_SCRIPTS_DIR", tmp_path / "tool_scripts")
    for switch in settings_registry.SWITCHES.values():
        monkeypatch.setattr(switch, "value", None)
        monkeypatch.setattr(switch, "apply", None)
    monkeypatch.setattr(settings_registry, "listeners", [])


class NoCore:
    """Stand-in for the code-agents core client: tests never reach (or start) the real one."""

    def __init__(self) -> None:
        self.voice = False
        self.listeners: list = []
        self.on_connect: list = []
        self.calls: list[tuple[str, dict]] = []

    def keep_alive(self) -> None:
        pass

    async def call(self, op: str, **args) -> dict:
        self.calls.append((op, args))
        raise ConnectionError("no code-agents core in tests")


@pytest.fixture(autouse=True)
def isolated_code_agents_core():
    """The `acp_*` tools and `AcpVoice` talk to `NoCore` unless a test installs its own."""
    from eurus.code_agents import client

    client.reset_for_tests(NoCore())
    yield
    client.reset_for_tests(None)


@pytest.fixture(autouse=True)
def isolated_dataset(monkeypatch, tmp_path):
    """LLM calls in tests never land in the developer's training dataset."""
    from eurus.agent import dataset

    monkeypatch.setattr(dataset, "DIR", tmp_path / "dataset")

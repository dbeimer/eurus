"""The table of design D3 against the real tool names (agent and desktop manifest)."""

import re
from pathlib import Path

import pytest
from livekit.agents.llm.tool_context import find_function_tools

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.contexts import CONTEXT_NAMES, ENABLEABLE, default_contexts
from eurus.tools.acp_tool import NAMES as ACP_TOOLS

CLIENT_MANIFEST = Path(__file__).resolve().parents[3] / "eurus-tauri/src/client-capabilities.ts"
# Tools the agent builds outside its decorated methods: reading (reader), the code agents'
# (`acp_*`), AcpVoice's and FlowEngine's.
OWN = (
    {t.id for t in find_function_tools(EurusVoiceAgent)}
    | set(ACP_TOOLS)
    | {
        "reading",
        "bridge",
        "acp_outbox",
        "permission_choose",
        "permission_describe",
        "flow_manage",
    }
)
GENERAL_TRIGGERS = {
    "acp_create_session",
    "acp_load_session",
    "client_content_show",
    "tool_context",
}


def client_names() -> set[str]:
    if not CLIENT_MANIFEST.exists():
        pytest.skip("desktop manifest not checked out next to eurus-agent")
    pairs = re.findall(r"namespace: '(\w+)',\s*name: '(\w+)'", CLIENT_MANIFEST.read_text())
    return {f"client_{ns}_{name}" for ns, name in pairs}


def test_every_name_in_the_table_exists():
    known = OWN | client_names()
    for context in default_contexts():
        missing = (context.tools | context.exclude) - known
        assert not missing, f"{context.name}: {sorted(missing)}"
        for rule in context.activates + context.releases:
            assert rule.tool in known, rule
            assert rule.contexts <= set(CONTEXT_NAMES), rule


def test_triggers_and_tool_context_are_general():
    specific = set().union(*(c.tools for c in default_contexts()))
    assert not GENERAL_TRIGGERS & specific
    assert set(ENABLEABLE) <= set(CONTEXT_NAMES)
    assert "tool_context" in OWN

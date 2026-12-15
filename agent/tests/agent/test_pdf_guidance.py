from livekit.agents.llm import ToolContext

from eurus.agent.agent import EurusVoiceAgent
from eurus.agent.guidance import PDF_EDIT_DELEGATION
from eurus.agent.prompts import build_instructions


def test_pdf_guidance_replaces_delegation_only_with_pdf_viewer():
    with_viewer = build_instructions(contexts={"pdf"})
    assert "client_editor_get_context" in with_viewer and "pdf_comments" in with_viewer
    assert "`highlight`" in with_viewer and "snippet" in with_viewer
    assert "hand them to a code agent" not in with_viewer
    without = build_instructions()
    assert "client_editor_get_context" not in without
    assert "hand them to a code agent" in without


def test_pdf_guidance_delegates_edits_with_the_agent_rules():
    prompt = build_instructions(contexts={"pdf"})
    assert "Never edit the PDF yourself" in prompt and "activeComment" in prompt
    assert PDF_EDIT_DELEGATION in prompt
    for rule in (".orig.pdf", '"author": "agent"', '"applied" only if you applied it', '"open"'):
        assert rule in PDF_EDIT_DELEGATION


def test_agent_exposes_pdf_comments_instead_of_notes():
    tools = ToolContext(EurusVoiceAgent().base_tools).function_tools  # candidates
    assert "pdf_comments" in tools and "pdf_notes" not in tools

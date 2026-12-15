"""Client line, guidance by form and client context descriptions (protocol D5)."""

from eurus.agent.guidance import CLIENT_GUIDANCE
from eurus.agent.prompts import build_instructions

DESKTOP = {"id": "eurus-desktop", "form": "desktop", "os": "macos", "version": "1"}
MOBILE = {"id": "eurus-mobile", "form": "mobile", "os": "ios", "version": "1"}
TOOLS = {"get_time", "tool_context"}


def build(**kw) -> str:
    return build_instructions(tool_names=TOOLS, **kw)


def test_desktop_and_mobile_differ_only_in_their_line_and_guidance():
    desktop, mobile = build(client=DESKTOP), build(client=MOBILE)
    assert CLIENT_GUIDANCE["desktop"] in desktop and CLIENT_GUIDANCE["mobile"] not in desktop
    assert CLIENT_GUIDANCE["mobile"] in mobile and CLIENT_GUIDANCE["desktop"] not in mobile
    strip = lambda text, c: text.replace(  # noqa: E731
        f"Client: {c['id']} ({c['form']}, {c['os']})\n\n{CLIENT_GUIDANCE[c['form']]}\n\n", ""
    )
    assert strip(desktop, DESKTOP) == strip(mobile, MOBILE) == build()


def test_long_client_description_becomes_one_short_line():
    text = build(client_contexts=[("notes", ("línea larga\n" * 50).strip())])
    line = next(line for line in text.splitlines() if line.startswith("- `notes`"))
    assert len(line) <= 200 and "\n" not in line


def test_no_client_block_keeps_the_previous_prompt():
    assert build(client=None, client_contexts=[]) == build()


def test_mcp_guidance_only_with_the_client_mcp_tools():
    assert "## MCP servers" not in build_instructions(tool_names=TOOLS)
    text = build_instructions(tool_names=TOOLS | {"client_mcp_add", "client_mcp_enable"})
    assert "## MCP servers" in text and "config.yaml" in text

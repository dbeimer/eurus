from eurus.agent.guidance import SCREEN_DELEGATE_PDF, SCREEN_GUIDANCE


def test_screen_guidance_covers_local_images_and_delegates_documents():
    assert "`path`" in SCREEN_GUIDANCE and "image" in SCREEN_GUIDANCE
    assert "PDF" in SCREEN_DELEGATE_PDF and "code agent" in SCREEN_DELEGATE_PDF


def test_screen_guidance_looks_unasked_only_when_allowed():
    assert "without asking" in SCREEN_GUIDANCE and "do not look" in SCREEN_GUIDANCE
    assert "`looking allowed: yes`" in SCREEN_GUIDANCE and "private app" in SCREEN_GUIDANCE
    assert "`list_windows`" in SCREEN_GUIDANCE


def test_peekaboo_guidance_only_with_its_tools():
    from eurus.agent.prompts import build_instructions

    assert "Peekaboo" not in build_instructions(tool_names={"look_at_screen"})
    prompt = build_instructions(tool_names={"look_at_screen", "mcp_peekaboo_see"})
    assert "## Mac apps (Peekaboo, fallback)" in prompt and "`mcp_mac_use_*`" in prompt


def test_mac_use_guidance_only_with_its_tools():
    from eurus.agent.prompts import build_instructions

    assert "mac-use-mcp" not in build_instructions(tool_names={"look_at_screen"})
    prompt = build_instructions(tool_names={"look_at_screen", "mcp_mac_use_click"})
    assert "## Mac apps (mac-use-mcp)" in prompt and "mode `region`" in prompt
    assert "Peekaboo" not in prompt

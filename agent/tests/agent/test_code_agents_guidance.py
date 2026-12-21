from eurus.agent.prompts import build_instructions


def _local():
    """The prompt without `code`, minus the fixed contexts guidance that names its tools."""
    prompt = build_instructions()
    return prompt.replace(prompt.split("## Tool contexts")[1].split("\n## ")[0], "")


def test_code_agent_guidance_only_with_acp_client():
    assert "## Code agents" in build_instructions(contexts={"code"})
    assert "## Code agents" not in build_instructions()


def test_resume_guidance_only_with_acp_client():
    with_acp = build_instructions(contexts={"code"})
    assert "acp_list_history" in with_acp
    assert "acp_load_session" in with_acp
    local = _local()
    assert "acp_list_history" not in local
    assert "acp_load_session" not in local


def test_panel_status_guidance_only_with_acp_client():
    with_acp = build_instructions(contexts={"code"})
    assert "needs_permission" in with_acp
    assert "`acp_session` list" in with_acp
    assert "needs_permission" not in build_instructions()


def test_bridge_and_outbox_guidance_only_with_acp_client():
    with_acp = build_instructions(contexts={"code"})
    assert "`bridge` with `enter`" in with_acp and "queued: true" in with_acp
    local = _local()
    assert "`bridge`" not in local and "queued: true" not in local


def test_worktree_guidance_only_with_acp_client():
    with_acp = build_instructions(contexts={"code"})
    assert "isolate: false" in with_acp and "worktree_missing" in with_acp
    assert "isolate" not in build_instructions()


def test_screen_guidance_always_and_share_offer_only_with_screen_client():
    assert "look_at_screen" in build_instructions()
    assert "client_screen_share" not in build_instructions()
    assert "client_screen_share" in build_instructions(screen_share=True)


def test_cancel_and_resume_guidance_only_with_acp_client():
    with_acp = build_instructions(contexts={"code"})
    assert "`acp_session` cancel" in with_acp and "continúa" in with_acp
    assert "acp_session` cancel" not in _local()


def test_auto_reply_guidance_only_with_acp_client():
    with_acp = build_instructions(contexts={"code"})
    rule = with_acp[with_acp.index("answer a finished agent's question") :]
    assert "fact already stated" in rule and "destructive" in rule and "one sentence" in rule
    assert "finished agent's question" not in build_instructions()


def test_last_turns_guidance_only_with_acp_client():
    assert "acp_read_last_turns" in build_instructions(contexts={"code"})
    assert "acp_read_last_turns" not in build_instructions()


def test_status_comes_from_the_session_list_not_the_history():
    with_acp = build_instructions(contexts={"code"})
    rule = with_acp[with_acp.index("Before saying how one session or all") :]
    assert "`acp_session` list" in rule and "the list" in rule and "wins" in rule
    assert "could not check" in rule and "last reading" in rule
    assert "Never repeat a state you read earlier" in rule
    assert "Before saying how one session" not in build_instructions()


def test_pending_permission_does_not_block_the_conversation():
    with_acp = build_instructions(contexts={"code"})
    assert "does not block the conversation" in with_acp
    assert "resolve it before starting anything else" not in with_acp


def test_start_guidance_with_an_acp_client_before_any_session():
    prompt = build_instructions(code_agents=True)
    assert "acp_list_history" in prompt and "acp_read_last_turns" in prompt
    assert "accepts something you offered" in prompt
    assert "## Open code-agent sessions" not in prompt


def test_spec_decisions_and_approvals_guidance_only_with_acp_client():
    from eurus.adapters.livekit.acp_rpc import AUTO_REPLY_INSTRUCTIONS, PERMISSION_INSTRUCTIONS

    with_acp = build_instructions(contexts={"code"})
    assert "client_specs_view" in with_acp and "tasks.md" in with_acp
    assert "client_specs_view" not in build_instructions()
    for text in ("client_specs_view", "fixing the failing tests", "repeating the build"):
        assert text in AUTO_REPLY_INSTRUCTIONS
    assert "next pending task" in AUTO_REPLY_INSTRUCTIONS
    assert "design or artifact approval" in AUTO_REPLY_INSTRUCTIONS
    for text in ("`trusted`", "`ordered`", "window of approved commands", "`note`"):
        assert text in PERMISSION_INSTRUCTIONS


def test_outbox_correction_guidance_only_with_the_code_context():
    with_acp = build_instructions(contexts={"code"})
    assert "`replaces`" in with_acp and "`acp_outbox`" in with_acp and "already_sent" in with_acp
    assert "never read ids aloud" in " ".join(with_acp.split()).lower()
    assert "`replaces`" not in _local()


def test_notice_format_guidance_names_the_three_shapes_and_not_the_old_rule():
    from eurus.adapters.livekit import acp_rpc

    with_acp = " ".join(build_instructions(contexts={"code"}).split())
    assert "Name each session by its project and agent" not in with_acp
    assert "Name each session by its project and agent" not in acp_rpc.TURN_DONE_INSTRUCTIONS
    assert "Without «sobre»" in with_acp and "«sobre «topic» (name)»" in with_acp
    assert "never say «la sesión dice»" in with_acp.lower()
    assert acp_rpc.AUTO_REPLY_INSTRUCTIONS.startswith(acp_rpc.TURN_DONE_INSTRUCTIONS)

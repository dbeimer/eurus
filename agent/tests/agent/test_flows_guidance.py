from eurus.agent.prompts import build_instructions


def test_flows_guidance_only_with_flow_tools():
    with_flows = build_instructions(tool_names={"flow_run", "flow", "flow_list"})
    assert "## Flows" in with_flows and "`flow_run`" in with_flows
    assert "## Flows" not in build_instructions(tool_names=set())

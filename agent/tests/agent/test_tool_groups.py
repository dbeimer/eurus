from eurus.agent import tool_groups


def test_groups_are_made_moved_and_recorded():
    assert tool_groups.apply({"op": "create", "group": "Memoria"})[1]
    assert tool_groups.apply({"op": "create", "group": "Web"})[1]
    assert not tool_groups.apply({"op": "create", "group": "Web"})[1]  # already there
    tool_groups.apply({"op": "move", "tool": "memory", "group": "Memoria"})
    tool_groups.apply({"op": "move", "tool": "recall", "group": "Memoria", "index": 0})
    groups, _ = tool_groups.apply({"op": "move", "tool": "memory", "group": "Web"})
    assert groups == [
        {"name": "Memoria", "tools": ["recall"]},
        {"name": "Web", "tools": ["memory"]},
    ]
    assert not tool_groups.apply({"op": "move", "tool": "x", "group": "Nadie"})[1]
    assert not tool_groups.apply({"op": "rename", "group": "Web", "to": "Memoria"})[1]
    tool_groups.apply({"op": "rename", "group": "Web", "to": "Internet"})
    tool_groups.apply({"op": "move", "tool": "recall"})  # back to no group
    groups, _ = tool_groups.apply({"op": "delete", "group": "Memoria"})
    assert tool_groups.load() == groups == [{"name": "Internet", "tools": ["memory"]}]
    assert [h["op"] for h in tool_groups.history()] == [
        "create",
        "create",
        "move",
        "move",
        "move",
        "rename",
        "move",
        "delete",
    ]

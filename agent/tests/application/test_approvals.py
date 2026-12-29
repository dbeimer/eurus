import pytest

from eurus.application.approvals import DETAIL_BYTES, acts, detail, may_act

EVENTS = {"properties": {"action": {"enum": ["read", "create", "update", "delete"]}}}


@pytest.mark.parametrize(
    "tool, arguments",
    [
        ("send_message", {}),
        ("gmail_send_email", {}),
        ("sendMessage", {}),
        ("reply", {}),
        ("calendar_create_event", {}),
        ("update_event", {}),
        ("respond_to_event", {}),
        ("trash_message", {}),
        ("calendar_events", {"action": "create"}),
        ("calendar_events", {"action": "delete"}),
        ("issue_write", {"method": "create"}),
        ("add_issue_comment", {}),
    ],
)
def test_what_acts_for_the_user_waits(tool, arguments):
    assert acts(tool, arguments)


@pytest.mark.parametrize(
    "tool, arguments",
    [
        ("calendar_events", {"action": "read"}),
        ("calendar_list_events", {}),
        ("search_threads", {}),
        ("create_draft", {}),
        ("create_label", {}),
        ("get_order", {}),
        # Computer use and local files: a question per click would make them useless.
        ("click", {}),
        ("type_text", {}),
        ("launch_app", {}),
        ("write_file", {}),
        ("move_file", {}),
        ("echo", {}),
    ],
)
def test_reading_drafting_and_clicking_do_not(tool, arguments):
    assert not acts(tool, arguments)


def test_a_tool_whose_verb_is_an_argument_may_act():
    assert may_act("calendar_events", EVENTS)
    assert not may_act("calendar_calendars", {"properties": {"action": {"enum": ["read"]}}})
    assert may_act("events", {"properties": {"action": {"type": "string"}}})  # nobody can tell
    assert not may_act("click", {"properties": {"x": {}}})


def test_the_card_says_when_it_does_not_show_everything():
    assert detail({"to": "ana@x.pe", "cc": ["b"]}) == 'to: ana@x.pe\ncc: ["b"]'
    long = detail({"body": "ñ" * DETAIL_BYTES})
    assert len(long.encode()) < DETAIL_BYTES + 100 and "recortado" in long

"""ContextRegistry: resolve, activation, pending release, state signals (design D1, D2, D7, D8)."""

import json
import logging

import pytest

from eurus.agent.contexts import Context, ContextRegistry, Rule

CANDIDATES = {"terminal", "reading", "pdf_comments", "client_content_close", "skill_manage"}


def registry():
    reg = ContextRegistry()
    reg.register(
        Context("pdf", frozenset({"pdf_comments", "reading"}), frozenset({"client_content_close"}))
    )
    reg.register(Context("reading", frozenset({"reading"})))
    reg.register(Context("admin", frozenset({"skill_manage"})))
    return reg


def test_resolve_without_contexts_returns_every_candidate():
    assert ContextRegistry().resolve(CANDIDATES) == CANDIDATES


def test_inactive_context_hides_its_tools_and_active_one_shows_them():
    reg = registry()
    assert reg.resolve(CANDIDATES) == {"terminal", "client_content_close"}
    assert reg.activate({"admin"}, "tool_context") == {"admin"}
    assert reg.resolve(CANDIDATES) == {"terminal", "client_content_close", "skill_manage"}
    assert reg.activate({"admin"}, "tool_context") == set()  # already active: no change


def test_tool_in_two_contexts_is_published_with_either():
    reg = registry()
    reg.activate({"pdf"}, "x")
    assert "reading" in reg.resolve(CANDIDATES)
    reg.reset()
    reg.activate({"reading"}, "x")
    assert "reading" in reg.resolve(CANDIDATES) and "pdf_comments" not in reg.resolve(CANDIDATES)


def test_exclude_of_an_active_context_wins_over_a_general_tool():
    reg = registry()
    reg.activate({"pdf"}, "x")
    assert "client_content_close" not in reg.resolve(CANDIDATES)
    reg.reset()
    assert "client_content_close" in reg.resolve(CANDIDATES)


def test_unknown_context_activates_without_error_and_publishes_nothing():
    reg = registry()
    assert reg.activate({"fotos"}, "x") == {"fotos"}
    assert reg.resolve(CANDIDATES) == {"terminal", "client_content_close"}


# ── D2: rules ─────────────────────────────────────────────────────────────────


def rules_registry():
    reg = registry()
    reg.register(
        Context(
            "code",
            frozenset({"acp_send"}),
            activates=(
                Rule("acp_create_session", {"ok": True}, frozenset({"code"})),
                Rule("mcp_fake_open", {"args.kind": "repo"}, frozenset({"code", "admin"})),
            ),
            releases=(Rule("acp_send", {"code": "state_gone"}, frozenset({"code"})),),
        )
    )
    reg.contexts["pdf"].activates = (
        Rule("client_content_show", {"args.type": "pdf"}, frozenset({"pdf"})),
    )
    return reg


def test_argument_rule_activates_only_on_the_matching_value():
    reg = rules_registry()
    assert not reg.evaluate("client_content_show", {"type": "video"}, '{"ok": true}', False)
    assert reg.active == set()
    assert reg.evaluate("client_content_show", {"type": "pdf"}, '{"ok": true}', False)
    assert reg.active == {"pdf"} and reg.last_cause == "client_content_show"


def test_error_or_ok_false_never_activates():
    reg = rules_registry()
    assert not reg.evaluate("acp_create_session", {}, "timeout", True)
    assert not reg.evaluate("acp_create_session", {}, '{"ok": false}', False)
    assert reg.active == set()
    assert reg.evaluate("acp_create_session", {}, '{"ok": true, "session": "s1"}', False)
    assert reg.active == {"code"}


def test_one_rule_activates_two_contexts_in_one_change():
    reg = rules_registry()
    assert reg.evaluate("mcp_fake_open", {"kind": "repo"}, "opened", False)
    assert reg.active == {"code", "admin"} and reg.last_cause == "mcp_fake_open"


def test_a_failing_rule_changes_nothing_and_is_logged(caplog):
    reg = rules_registry()
    reg.contexts["code"].activates += (Rule("terminal", {"bogus": 1}, frozenset({"code"})),)
    with caplog.at_level(logging.ERROR, logger="eurus.agent.contexts"):
        assert not reg.evaluate("terminal", {}, "ls", False)
    assert reg.active == set()
    assert any("rule failed" in r.message for r in caplog.records)


def test_recognised_error_releases_and_other_errors_do_not():
    reg = rules_registry()
    reg.activate({"code"}, "x")
    assert not reg.evaluate("acp_send", {}, "timeout", True)
    assert not reg.evaluate("acp_send", {}, '{"ok": false}', False)
    assert reg.pending == set()
    assert reg.evaluate("acp_send", {}, json.dumps({"ok": False, "code": "state_gone"}), 0)
    assert reg.pending == {"code"} and "acp_send" in reg.resolve({"acp_send"})


# ── D7: pending release, hold, on_release ─────────────────────────────────────


@pytest.mark.asyncio
async def test_release_takes_effect_only_at_apply_pending():
    reg = registry()
    reg.activate({"admin"}, "x")
    assert reg.release({"admin"}, "y") == {"admin"}
    assert "skill_manage" in reg.resolve(CANDIDATES)
    assert await reg.apply_pending() == {"admin"}
    assert "skill_manage" not in reg.resolve(CANDIDATES) and reg.active == set()


@pytest.mark.asyncio
async def test_activate_then_release_before_apply_cancel_out():
    reg = registry()
    before = reg.resolve(CANDIDATES)
    reg.activate({"admin"}, "x")
    reg.release({"admin"}, "y")
    await reg.apply_pending()
    assert reg.resolve(CANDIDATES) == before and reg.active == set()
    # and a release followed by a re-activation keeps the context
    reg.activate({"admin"}, "x")
    reg.release({"admin"}, "y")
    reg.activate({"admin"}, "z")
    await reg.apply_pending()
    assert reg.active == {"admin"}


@pytest.mark.asyncio
async def test_hold_defers_the_exit_and_on_release_runs_once():
    held = {"value": True}
    calls = []

    async def on_release():
        calls.append(1)

    reg = ContextRegistry()
    reg.register(
        Context("pdf", frozenset({"reading"}), hold=lambda: held["value"], on_release=on_release)
    )
    reg.activate({"pdf"}, "x")
    reg.release({"pdf"}, "y")
    assert await reg.apply_pending() == set() and reg.active == {"pdf"}
    held["value"] = False
    assert await reg.apply_pending() == {"pdf"}
    assert await reg.apply_pending() == set()
    assert calls == [1]


# ── D8: state signals ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_state_signal_activates_and_releases_without_any_tool_call(caplog):
    reg = ContextRegistry()
    reg.register(Context("tabs", frozenset({"tab_close"}), state_key="tabs_open"))
    assert not reg.set_state("desk", "tabs_open", None)  # unknown decides nothing
    assert reg.set_state("desk", "tabs_open", 2) and reg.active == {"tabs"}
    assert reg.set_state("desk", "tabs_open", 0) and reg.pending == {"tabs"}
    await reg.apply_pending()
    assert reg.active == set()
    with caplog.at_level(logging.WARNING, logger="eurus.agent.contexts"):
        assert not reg.set_state("desk", "tabs_open", "many")
        assert not reg.set_state("desk", "tabs_open", -1)
    assert sum("invalid state value" in r.message for r in caplog.records) == 1


@pytest.mark.asyncio
async def test_a_zero_older_than_the_trigger_does_not_undo_it():
    reg = ContextRegistry()
    reg.register(Context("code", frozenset({"acp_send"}), state_key="acp_sessions"))
    reg.set_state("desk", "acp_sessions", 0)
    reg.activate({"code"}, "acp_create_session")
    assert reg.pending == set()
    reg.set_state("desk", "acp_sessions", 0)  # a value after the trigger does release
    assert reg.pending == {"code"}


def test_assigned_mcp_tools_follow_their_context():
    reg = registry()
    reg.assign("admin", {"mcp_fs_write"})
    assert "mcp_fs_write" not in reg.resolve({"mcp_fs_write", "mcp_fs_read"})
    assert "mcp_fs_read" in reg.resolve({"mcp_fs_write", "mcp_fs_read"})  # no context: general
    reg.activate({"admin"}, "x")
    assert "mcp_fs_write" in reg.resolve({"mcp_fs_write"})


# ── D3 release rules: a recognised error code, nothing else ───────────────────


def test_state_gone_releases_code_and_other_failures_do_not():
    from eurus.agent.contexts import default_contexts

    reg = ContextRegistry()
    for context in default_contexts():
        reg.register(context)
    reg.activate({"code"}, "acp_create_session")
    assert not reg.evaluate("acp_send", {}, "timeout", True)  # ToolError: no code
    assert not reg.evaluate("acp_send", {}, '{"success": false, "error": "busy"}', False)
    assert reg.pending == set()
    assert reg.evaluate("acp_send", {}, '{"ok": false, "code": "state_gone"}', False)
    assert reg.pending == {"code"}

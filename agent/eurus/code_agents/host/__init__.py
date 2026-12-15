"""Eurus' ACP host: one process for every client (`python -m eurus.code_agents.host`).

It owns the ACP agents (process, protocol, session state, permissions, file writes, worktrees,
restore). The desktop app, Eurus (each call) and, through Eurus, the iPhone are clients of its
Unix socket `~/.eurus/acp.sock`. Contract: docs/acp.md.
"""

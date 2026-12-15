# Repository Guidelines

Commands and setup are in `README.md`; the layered architecture is in `docs/architecture.md`. This file adds the repo's coding conventions.

## Long tool results

Any text a tool, RPC or adapter returns to the LLM that may exceed ~1,000 characters goes
through `offload()` from `eurus/tools/recall_tool.py`, never `text[:N]` or a raw `json.dumps`.
The LLM gets a preview plus a `ref` and reads the rest with `recall` only on demand. Key moments,
limits and exclusions are in `docs/long-results.md`; update that table when adding a source.

## Coding Style & Naming Conventions

Use Python 3.12-compatible code, four-space indentation, and a 100-character line limit. Use `snake_case` for modules, functions, and variables; `PascalCase` for classes; and `UPPER_SNAKE_CASE` for constants. Follow existing type annotations and module boundaries. Ruff enables error, undefined-name, import-ordering, and Python-modernization checks (`E`, `F`, `I`, `UP`).

## Testing Guidelines

Use pytest with files named `test_*.py` and functions named `test_*`, plus pytest-asyncio for asynchronous tests. Add focused tests for changed behavior, especially configuration, prompt assembly, and tool discovery. Keep tests independent of live credentials and services. Run tests and lint before submitting changes.

## Commits

Concise, imperative messages such as `fix: handle missing runtime configuration`. Explain configuration or dependency changes; update `uv.lock` when dependencies change.

## Security & Configuration

Copy `.env.example` to `.env` and supply the LLM provider and LiveKit credentials locally. Never commit `.env`, secrets, personal memory (`eurus/memory/`), the active transcript (`storage/conversation.json`), or sensitive logs and prompt traces. Review generated storage files before including them in a change.

---
name: python-uv-setup
description: Set up a Python project using uv (fast dependency manager)
category: python
tags: [python, uv, dependencies, setup]
version: "1.0"
---

# Python Project Setup with uv

## When to use
The user wants to start a new Python project or migrate from pip/poetry to uv.

## Steps

### Create new project
```bash
uv init my-project
cd my-project
```

This creates `pyproject.toml`, `.python-version`, and a hello.py.

### Add dependencies
```bash
uv add fastapi loguru aiosqlite
uv add --dev pytest ruff
```

### Sync environment
```bash
uv sync
```
Creates `.venv/` and installs everything declared in pyproject.toml.

### Run scripts
```bash
uv run python main.py
uv run pytest
```
No need to activate the venv — `uv run` handles it.

## Notes
- `uv.lock` is the lockfile — commit it to git
- `.venv/` should be in `.gitignore`
- `uv` is much faster than pip/poetry (Rust-based)

"""The card format is one: every card Eurus is taught to write fits `docs/card.schema.json`."""

import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).parents[2]
SCHEMA = Draft202012Validator(json.loads((ROOT / "docs/card.schema.json").read_text()))
SOURCES = ["eurus/agent/guidance.py", "eurus/code_agents/host/acp.py", "docs/acp.md"]


def written_cards() -> list[tuple[str, dict]]:
    """Each JSON object with a `kind` that the prompts and the docs show as a card."""
    found = []
    for source in SOURCES:
        text = (ROOT / source).read_text()
        for match in re.finditer(r'\{"kind": "', text):
            try:
                card, _ = json.JSONDecoder().raw_decode(text[match.start() :])
            except json.JSONDecodeError:
                continue  # an example cut short with «…»
            found.append((source, card))
    return found


def test_the_examples_are_found() -> None:
    assert len(written_cards()) >= 5


@pytest.mark.parametrize(("source", "card"), written_cards())
def test_every_written_card_fits_the_schema(source: str, card: dict) -> None:
    errors = [error.message for error in SCHEMA.iter_errors(card)]
    assert not errors, f"{source}: {card.get('title')}: {errors}"


def test_what_no_client_should_draw_is_refused() -> None:
    remote = {
        "kind": "info",
        "title": "x",
        "parts": [{"type": "image", "path": "https://example.com/a.png"}],
    }
    assert list(SCHEMA.iter_errors(remote))
    assert list(SCHEMA.iter_errors({"kind": "poll", "title": "x"}))
    assert list(SCHEMA.iter_errors({"kind": "review", "title": "x"}))

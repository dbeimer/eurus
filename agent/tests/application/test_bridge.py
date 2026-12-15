import pytest

from eurus.application.bridge import addressed_to_assistant, strip_for_speech


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Eurus, qué hora es", "qué hora es"),
        ("eurus vuelve al modo normal", "vuelve al modo normal"),
        ("Euros, vuelve", "vuelve"),  # configured alias
        ("Eurús dime algo", "dime algo"),  # fuzzy, above threshold
        ("Eurus.", "Eurus."),  # name alone: still addressed, nothing to strip
        ("Ok, Eurus vuelve.", "vuelve."),  # name after a filler word
        ("oye eurus, qué hora es", "qué hora es"),
        ("haz lo que dijo Eurus antes", None),  # name beyond the lead words: for the agent
        ("añade tests al módulo de pagos", None),
        ("Europa es un continente", None),  # below threshold
        ("", None),
    ],
)
def test_addressed_to_assistant(text, expected):
    assert addressed_to_assistant(text, "Eurus", ["euros"], 0.8) == expected


def test_threshold_is_configurable():
    assert addressed_to_assistant("Europa, hola", "Eurus", (), 0.5) == "hola"
    assert addressed_to_assistant("Europa, hola", "Eurus", (), 0.9) is None


def test_strip_for_speech_removes_code_marks_and_refs():
    text = (
        "## Listo\n\nAñadí **tres** tests en `tests/pay.py` y pasan.\n"
        "```python\nassert True\n```\n- ver [docs](http://x)\n"
        "[ref r3: 5000 chars stored. Call recall('r3') only if the user asks.]"
    )
    assert strip_for_speech(text) == "Listo Añadí tres tests en tests/pay.py y pasan. ver docs"
    assert strip_for_speech("") == ""


def test_tail_words_accepts_a_closing_vocative_only_when_asked():
    text = "¿me oyes bien desde ahí, Eurus?"
    assert addressed_to_assistant(text, "Eurus", (), 0.8) is None  # bridge default
    assert addressed_to_assistant(text, "Eurus", (), 0.8, tail_words=1) == "¿me oyes bien desde ahí"
    middle = "ayer le pregunté a Eurus por el tiempo"
    assert addressed_to_assistant(middle, "Eurus", (), 0.8, tail_words=1) is None

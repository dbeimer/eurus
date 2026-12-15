import pytest

from eurus.adapters.audio.streaming import segment_cut


def pieces(text, limit=120):
    out = []
    while cut := segment_cut(text, limit):
        out.append(text[:cut])
        text = text[cut:]
    return out, text


def test_decimals_and_dotted_names_are_not_cut():
    assert pieces("Cuesta 3.5 soles en Next.js. Fin") == (["Cuesta 3.5 soles en Next.js. "], "Fin")


def test_version_numbers_are_not_cut():
    assert pieces("Usa v1.2.3 ahora mismo, gracias") == ([], "Usa v1.2.3 ahora mismo, gracias")


def test_ellipsis_ends_a_sentence_even_after_one_word():
    assert pieces("Bueno… veamos. Sí") == (["Bueno… "], "veamos. Sí")
    assert pieces("Bueno… veamos esto. Sí") == (["Bueno… ", "veamos esto. "], "Sí")


def test_a_lone_word_before_a_plain_stop_is_not_cut():
    # Existing guard for every local TTS: "Sí. " alone is a poor segment.
    assert pieces("Sí. Claro que sí") == ([], "Sí. Claro que sí")


def test_long_text_cuts_at_the_last_space_before_the_limit():
    text = "uno dos tres cuatro cinco seis"
    cut = segment_cut(text, 16)
    assert text[:cut] == "uno dos tres "


def test_single_word_is_cut_by_length_when_it_has_no_space():
    assert segment_cut("a" * 20, 16) == 16


@pytest.mark.parametrize("mark", [".", "!", "?", "…", ";", ":"])
def test_every_strong_stop_cuts_when_followed_by_space(mark):
    assert pieces(f"Dos palabras{mark} resto")[0] == [f"Dos palabras{mark} "]

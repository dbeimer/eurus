"""Capability index: lexical and dense rankers, fusion, graph and state gate."""

import pytest

from eurus.application.capability_index import (
    Capability,
    CapabilityIndex,
    Dense,
    Lexical,
    StateGate,
    ToolGraph,
    alike,
    fold,
    fuse,
    tokens,
)

CAPS = [
    Capability("mcp_spotify_play", "Start playback on Spotify.", examples=("pon música",)),
    Capability("mcp_spotify_pause", "Pause playback.", examples=("para la música",)),
    Capability("client_canvas_show", "Open an architecture design window."),
    Capability("client_canvas_write", "Add nodes and edges to the design.", context="canvas"),
    Capability(
        "acp_send",
        "Send an instruction to a code agent session.",
        context="code",
        examples=("dile al agente que agregue tests",),
    ),
    Capability("get_time", "Get the current date and time.", keywords=("hora", "fecha")),
]


def test_fold_and_tokens_drop_accents_stopwords_and_endings():
    assert fold("Canción ÁRBOL") == "cancion arbol"
    assert tokens("pon la canción de jazz") == ["pon", "cancion", "jazz"]
    assert tokens("client_canvas_write") == ["client", "canv", "writ"]  # stems


def test_lexical_finds_by_examples_and_keywords():
    lexical = Lexical(CAPS)
    assert lexical.rank("qué hora es")[0][0] == "get_time"
    assert lexical.rank("pon música")[0][0] == "mcp_spotify_play"
    without = Lexical(CAPS, with_examples=False)
    assert not without.rank("música")  # the descriptions are in English


def test_fuse_rewards_agreement():
    a = [("x", 1.0), ("y", 0.5)]
    b = [("y", 1.0), ("z", 0.5)]
    assert fuse([a, b])[0][0] == "y"
    assert fuse([a, b], weights=[1.0, 0.0])[0][0] == "x"


def test_graph_lifts_a_follow_up_but_never_above_its_seed():
    graph = ToolGraph.build(CAPS, follows=[("client_canvas_show", "client_canvas_write")])
    ranking = [("client_canvas_show", 1.0), ("get_time", 0.3)]
    out = dict(graph.expand(ranking))
    assert out["client_canvas_write"] == 0.5
    assert out["client_canvas_write"] <= out["client_canvas_show"]


def test_graph_links_a_group_and_a_context():
    graph = ToolGraph.build(CAPS)
    assert graph.edges["mcp_spotify_play"]["mcp_spotify_pause"] == 0.3


def test_state_gate_boosts_live_contexts_and_lowers_absent_ones():
    gate = StateGate(CAPS)
    ranking = [("acp_send", 1.0), ("get_time", 0.8)]
    assert gate.apply(ranking, {})[0][0] == "get_time"  # no session: 0.5 < 0.8
    assert gate.apply(ranking, {"acp_sessions": 1})[0] == ("acp_send", 1.5)
    assert gate.apply(ranking, {"acp_sessions": "x"})[0][0] == "get_time"  # not an int


class FakeEmbedder:
    """Two dimensions: music and time."""

    def embed(self, texts):
        return [
            (1.0, 0.0)
            if any(w in t.lower() for w in ("music", "música", "spotify", "jazz"))
            else (0.0, 1.0)
            if any(w in t.lower() for w in ("time", "hora"))
            else (0.6, 0.8)
            for t in texts
        ]


def test_dense_scores_the_best_vector_of_each_capability():
    dense = Dense(CAPS, FakeEmbedder())
    assert dense.rank("algo de jazz")[0][0] in {"mcp_spotify_play", "mcp_spotify_pause"}
    cached = Dense(CAPS, FakeEmbedder(), vectors=dense.cache)
    assert cached.cache == dense.cache


def test_dense_uses_the_embedders_stack_and_dot_when_offered():
    calls = []

    class Fast(FakeEmbedder):
        def stack(self, vectors):
            return list(vectors)

        def dot(self, q, stacked):
            calls.append(len(stacked))
            return [sum(a * b for a, b in zip(q, v, strict=True)) for v in stacked]

    Dense(CAPS, Fast()).rank("jazz")
    assert calls


def test_index_search_chains_everything_and_honours_exclude():
    index = CapabilityIndex(CAPS, embedder=FakeEmbedder(), graph=ToolGraph.build(CAPS))
    hits = index.search("dile al agente que agregue tests", {"acp_sessions": 1}, k=3)
    assert hits[0].capability.name == "acp_send"
    hits = index.search("pon música", k=2, exclude=lambda n: n == "mcp_spotify_play")
    assert all(h.capability.name != "mcp_spotify_play" for h in hits)
    assert len(hits) <= 2


def test_signature_is_one_short_line():
    cap = Capability("x_y", "First sentence. Second one.", params={"a": "", "b": ""})
    assert cap.signature() == "x_y(a, b): First sentence."
    assert len(Capability("z", "w " * 200).signature(40)) <= 52


def test_graph_ignores_follow_ups_outside_the_index():
    graph = ToolGraph.build(CAPS, follows=[("get_time", "not_indexed")])
    assert "not_indexed" not in graph.edges
    index = CapabilityIndex(CAPS, graph=graph)
    graph.link("get_time", "ghost", 1.0)  # even a stray edge never yields a missing hit
    assert all(h.capability.name != "ghost" for h in index.search("qué hora es", k=10))


@pytest.mark.parametrize("title, same", [
    ("Arreglar login", True),
    ("arréglar el LOGIN con Google", True),
    ("Arreglar el menú", False),
    ("Login Apple", False),
    ("", False),
])  # fmt: skip
def test_alike(title, same):
    assert alike(title, "Arreglar el login") is same

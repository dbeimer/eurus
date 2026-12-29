"""Capability index: find the tools, skills and flows a request needs without an LLM call.

Standard library only (application layer). Rankers:

- `Lexical`: BM25 over name, description, parameters, keywords and example requests, with
  accent folding and a light Spanish/English stemmer.
- `Dense`: cosine over vectors from an injected `Embedder` (an adapter; none here).
- `fuse`: reciprocal rank fusion of several rankings.
- `ToolGraph`: typed edges between capabilities (same server or namespace, same context,
  declared follow-ups, co-usage) that spread part of a seed's score to its neighbours.
- `StateGate`: live signals (`acp_sessions`, `windows.pdf`…) boost the capabilities of an
  active context and push down those whose context is absent.

`CapabilityIndex.search(query, state, k)` chains them and returns the top `k` hits. See
docs/capability-index.md.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Capability:
    """One thing the assistant can use: a tool, a skill, a flow or a project card."""

    name: str
    description: str = ""
    kind: str = "tool"  # tool | skill | flow | project
    params: Mapping[str, str] = field(default_factory=dict)  # name → description
    context: str | None = None
    origin: str = ""  # eurus | client | mcp | skill …
    keywords: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()

    @property
    def group(self) -> str:
        """Server or namespace: `mcp_github_create_issue` → `mcp_github`."""
        parts = self.name.replace(":", "_").split("_")
        return "_".join(parts[:2]) if len(parts) > 2 else parts[0]

    def signature(self, limit: int = 160) -> str:
        """One compact line for the model: `name(a, b): first sentence of the description`."""
        desc = " ".join(self.description.split())
        first = re.split(r"(?<=[.!?])\s", desc, maxsplit=1)[0]
        if len(first) > limit:
            first = first[: limit - 1].rstrip() + "…"
        return f"{self.name}({', '.join(self.params)}): {first}"


# ---------------------------------------------------------------- text normalisation

_STOP = frozenset(
    """a al algo algun alguna ante con contra de del desde donde dos e el ella ellas ellos en
    entre era es esa ese eso esta este esto ha hay la las le les lo los mas me mi mis muy no nos
    o otra otro para pero por que quien se sea ser si sin sobre su sus te tu tus un una uno unos
    y ya yo dime dame haz quiero puedes podrias porfa porfavor favor ahora
    the of to in on for with by an and or is are be it this that from at as your you
    when use only returns return not do does can its their""".split()
)

_SUFFIXES = (
    "aciones",
    "iciones",
    "amiento",
    "imiento",
    "adoras",
    "adores",
    "ancias",
    "encias",
    "acion",
    "icion",
    "mente",
    "ables",
    "ibles",
    "istas",
    "adora",
    "ador",
    "ante",
    "ando",
    "iendo",
    "able",
    "ible",
    "ista",
    "ings",
    "ing",
    "ers",
    "ies",
    "ied",
    "ed",
    "er",
    "es",
    "as",
    "os",
    "ar",
    "er",
    "ir",
    "a",
    "o",
    "e",
    "s",
)


def fold(text: str) -> str:
    """Lower case without accents: `Canción` → `cancion`."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def stem(word: str) -> str:
    """Strip one common Spanish/English ending, keeping at least four letters."""
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", fold(text.replace("_", " ")))
    return [stem(w) for w in words if w not in _STOP and len(w) > 1]


def alike(a: str, b: str) -> bool:
    mine, theirs = set(tokens(a)), set(tokens(b))
    return bool(mine and theirs) and len(mine & theirs) / len(mine | theirs) >= 0.5


# ---------------------------------------------------------------- rankers

Ranking = list[tuple[str, float]]  # (name, score), best first


class Ranker(Protocol):
    def rank(self, query: str) -> Ranking: ...


def document(cap: Capability, *, with_examples: bool = True) -> str:
    """The text a ranker indexes for one capability. The name counts twice."""
    name = cap.name.split(":", 1)[-1]
    parts = [name, name, cap.description, " ".join(cap.keywords)]
    parts += [f"{k} {v}" for k, v in cap.params.items()]
    if with_examples:
        parts += list(cap.examples)
    return "\n".join(p for p in parts if p)


class Lexical:
    """Okapi BM25 over `document(cap)`."""

    def __init__(
        self,
        caps: Sequence[Capability],
        *,
        k1: float = 1.2,
        b: float = 0.75,
        with_examples: bool = True,
    ) -> None:
        self.names = [c.name for c in caps]
        self.docs = [Counter(tokens(document(c, with_examples=with_examples))) for c in caps]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lengths) / max(len(self.lengths), 1)
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.k1, self.b = k1, b

    def rank(self, query: str) -> Ranking:
        terms = [t for t in tokens(query) if t in self.idf]
        scores = []
        for name, doc, length in zip(self.names, self.docs, self.lengths, strict=True):
            s = 0.0
            for t in terms:
                f = doc.get(t, 0)
                if f:
                    norm = f + self.k1 * (1 - self.b + self.b * length / self.avg)
                    s += self.idf[t] * f * (self.k1 + 1) / norm
            if s > 0:
                scores.append((name, s))
        return sorted(scores, key=lambda x: -x[1])


class Embedder(Protocol):
    """Text → unit vectors. An adapter implements it. It may also offer `stack(vectors)` and
    `dot(query, stacked) -> list[float]` (e.g. with numpy); without them the cosine is a
    plain Python loop, fine for a few hundred rows."""

    def embed(self, texts: Sequence[str]) -> list[Sequence[float]]: ...


class Dense:
    """Cosine similarity. Each capability is its description and, if any, each example;
    a capability scores its best match (max over its vectors)."""

    def __init__(
        self,
        caps: Sequence[Capability],
        embedder: Embedder,
        *,
        with_examples: bool = True,
        vectors: Mapping[str, Sequence[float]] | None = None,
    ) -> None:
        self.embedder = embedder
        self.rows: list[tuple[str, Sequence[float]]] = []
        texts, owners = [], []
        for c in caps:
            base = f"{c.name.split(':', 1)[-1].replace('_', ' ')}: {c.description}"
            items = [base] + (list(c.examples) if with_examples else [])
            for text in items:
                texts.append(text)
                owners.append(c.name)
        cached = vectors or {}
        missing = [t for t in texts if t not in cached]
        fresh = dict(zip(missing, embedder.embed(missing), strict=True)) if missing else {}
        self.cache = {**cached, **fresh}
        self.owners = owners
        vectors_in_order = [self.cache[t] for t in texts]
        stack = getattr(embedder, "stack", None)
        self.stacked = stack(vectors_in_order) if stack and vectors_in_order else None
        self.rows = list(zip(owners, vectors_in_order, strict=True))

    def scores(self, query: str) -> list[float]:
        (q,) = self.embedder.embed([query])
        if self.stacked is not None:
            return list(self.embedder.dot(q, self.stacked))  # type: ignore[attr-defined]
        return [sum(a * b for a, b in zip(q, v, strict=False)) for _, v in self.rows]

    def rank(self, query: str) -> Ranking:
        best: dict[str, float] = {}
        for name, s in zip(self.owners, self.scores(query), strict=True):
            if s > best.get(name, -2.0):
                best[name] = s
        return sorted(best.items(), key=lambda x: -x[1])


def fuse(
    rankings: Iterable[Ranking], *, k: int = 60, weights: Sequence[float] | None = None
) -> Ranking:
    """Reciprocal rank fusion: score = Σ weight / (k + rank)."""
    scores: dict[str, float] = defaultdict(float)
    for i, ranking in enumerate(rankings):
        w = weights[i] if weights else 1.0
        for rank, (name, _) in enumerate(ranking):
            scores[name] += w / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: -x[1])


# ---------------------------------------------------------------- graph and state


class ToolGraph:
    """Weighted, undirected edges between capabilities. `expand` adds to each neighbour of
    the top seeds `spread × edge weight × seed score`, never above the seed itself."""

    def __init__(self) -> None:
        self.edges: dict[str, dict[str, float]] = defaultdict(dict)

    def link(self, a: str, b: str, weight: float) -> None:
        if a == b:
            return
        self.edges[a][b] = max(self.edges[a].get(b, 0.0), weight)
        self.edges[b][a] = max(self.edges[b].get(a, 0.0), weight)

    @classmethod
    def build(
        cls,
        caps: Sequence[Capability],
        *,
        follows: Iterable[tuple[str, str]] = (),
        co_usage: Mapping[tuple[str, str], int] | None = None,
    ) -> ToolGraph:
        """Edges: same group 0.3, same context 0.4, declared follow-up 1.0, co-usage up to 0.8
        (log of the count)."""
        g = cls()
        by_group: dict[str, list[str]] = defaultdict(list)
        by_context: dict[str, list[str]] = defaultdict(list)
        for c in caps:
            by_group[c.group].append(c.name)
            if c.context:
                by_context[c.context].append(c.name)
        for members, w in [(m, 0.3) for m in by_group.values()] + [
            (m, 0.4) for m in by_context.values()
        ]:
            if len(members) > 40:  # a huge group links everything to everything: no signal
                continue
            for i, a in enumerate(members):
                for b in members[i + 1 :]:
                    g.link(a, b, w)
        known = {c.name for c in caps}
        for a, b in follows:  # only between indexed capabilities
            if a in known and b in known:
                g.link(a, b, 1.0)
        for (a, b), n in (co_usage or {}).items():
            if a in known and b in known:
                g.link(a, b, min(0.8, 0.2 * math.log1p(n)))
        return g

    def expand(self, ranking: Ranking, *, seeds: int = 3, spread: float = 0.5) -> Ranking:
        scores = dict(ranking)
        for name, score in ranking[:seeds]:
            for other, w in self.edges.get(name, {}).items():
                bonus = spread * w * score
                scores[other] = max(
                    scores.get(other, 0.0), min(score, scores.get(other, 0.0) + bonus)
                )
        return sorted(scores.items(), key=lambda x: -x[1])


# Context → live signal that says it is in use (contexts.py, client-contexts.md).
STATE_KEYS: dict[str, str] = {
    "code": "acp_sessions",
    "permission": "permission",
    "pdf": "windows.pdf",
    "content": "windows.content",
    "canvas": "windows.canvas",
}


class StateGate:
    """Multiplies a capability's score by `boost` when its context's signal is on and by
    `penalty` when the signal is off. Capabilities with no context, or a context with no
    signal (`admin`, `reading`), are left alone."""

    def __init__(
        self,
        caps: Sequence[Capability],
        *,
        boost: float = 1.5,
        penalty: float = 0.5,
        keys: Mapping[str, str] = STATE_KEYS,
    ) -> None:
        self.key = {c.name: keys.get(c.context or "") for c in caps}
        self.boost, self.penalty = boost, penalty

    def apply(self, ranking: Ranking, state: Mapping[str, object]) -> Ranking:
        out = []
        for name, score in ranking:
            key = self.key.get(name)
            if key:
                on = isinstance(state.get(key), int) and state[key] > 0  # type: ignore[operator]
                score *= self.boost if on else self.penalty
            out.append((name, score))
        return sorted(out, key=lambda x: -x[1])


# ---------------------------------------------------------------- the index


@dataclass
class Hit:
    capability: Capability
    score: float


class CapabilityIndex:
    """Rankers → fusion → graph → state gate. Built once per catalog change."""

    def __init__(
        self,
        caps: Sequence[Capability],
        *,
        embedder: Embedder | None = None,
        graph: ToolGraph | None = None,
        state_gate: bool = True,
        with_examples: bool = True,
        vectors: Mapping[str, Sequence[float]] | None = None,
        weights: Sequence[float] | None = None,
    ) -> None:
        self.caps = {c.name: c for c in caps}
        self.rankers: list[Ranker] = [Lexical(caps, with_examples=with_examples)]
        self.dense: Dense | None = None
        if embedder is not None:
            self.dense = Dense(caps, embedder, with_examples=with_examples, vectors=vectors)
            self.rankers.append(self.dense)
        self.weights = weights
        self.graph = graph
        self.gate = StateGate(caps) if state_gate else None

    def ranking(self, query: str, state: Mapping[str, object] | None = None) -> Ranking:
        rankings = [r.rank(query) for r in self.rankers]
        ranking = rankings[0] if len(rankings) == 1 else fuse(rankings, weights=self.weights)
        if len(rankings) == 1 and ranking:  # BM25 alone: scale to (0, 1] for graph and gate
            top = ranking[0][1]
            ranking = [(n, s / top) for n, s in ranking]
        if self.graph is not None:
            ranking = [(n, x) for n, x in self.graph.expand(ranking) if n in self.caps]
        if self.gate is not None:
            ranking = self.gate.apply(ranking, state or {})
        return ranking

    def search(
        self,
        query: str,
        state: Mapping[str, object] | None = None,
        k: int = 5,
        exclude: Callable[[str], bool] | None = None,
    ) -> list[Hit]:
        out = []
        for name, score in self.ranking(query, state):
            if exclude is not None and exclude(name):
                continue
            out.append(Hit(self.caps[name], score))
            if len(out) == k:
                break
        return out

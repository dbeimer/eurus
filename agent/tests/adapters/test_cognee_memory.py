import sys

import pytest

from eurus.adapters.cognee_memory import CogneeMemory, compact, documents

WORKER = """
import json, sys

kept = {}
for line in sys.stdin:
    request = json.loads(line)
    args = request["args"]
    if request["op"] == "sync":
        for name in args["gone"]:
            del kept[name]
        if any("crash" in item["text"] for item in args["changed"]):
            sys.exit(1)
        if any("refuse" in item["text"] for item in args["changed"]):
            print(json.dumps({"id": request["id"], "error": "refused"}), flush=True)
            continue
        kept |= {item["name"]: item["text"] for item in args["changed"]}
        reply = {"spent": {"input": len(args["changed"]), "output": 1}}
    else:
        reply = {"context": "## Relevant passages\\n" + "\\n".join(kept.values())}
    print(json.dumps({"id": request["id"], **reply}), flush=True)
"""


DAY = 1_780_000_000.0


@pytest.fixture
def entries() -> list[tuple[float, str]]:
    return [(DAY, "Carla vive en Cusco"), (DAY, "El auto es rojo")]


@pytest.fixture
def opened(tmp_path, entries):
    return lambda key="sk": CogneeMemory(
        tmp_path / "cognee",
        {"memory": lambda: documents({"archive": ("", lambda: entries)}, split="archive")},
        key,
        (sys.executable, "-c", WORKER),
    )


async def sync(cognee: CogneeMemory) -> None:
    cognee.refresh()
    await cognee.synced()


@pytest.mark.asyncio
async def test_only_what_changed_goes_to_the_model(entries, opened):
    cognee = opened()
    await sync(cognee)
    assert cognee.spent["input"] == 2
    entries[1] = (DAY, "El auto es azul")
    await sync(cognee)
    await sync(cognee)
    found = await cognee.found("memory", "auto", 6)
    assert cognee.spent["input"] == 3
    assert "azul" in found and "rojo" not in found and "· archive] Carla" in found
    await cognee.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["crash", "refuse"])
async def test_what_was_not_saved_is_sent_again(entries, opened, text):
    entries.append((0.0, text))
    cognee = opened()
    await sync(cognee)
    assert await cognee.found("memory", "auto", 6) is None
    entries.pop()
    await sync(cognee)
    assert "rojo" in await cognee.found("memory", "auto", 6)
    await cognee.close()


@pytest.mark.asyncio
async def test_without_a_key_it_neither_starts_nor_answers(opened):
    cognee = opened(key="")
    await sync(cognee)
    assert await cognee.found("memory", "auto", 6) is None
    assert await cognee.found("notes", "auto", 6) is None
    await cognee.close()


def test_a_source_is_one_document_and_each_entry_of_the_archive_another():
    said = {
        "archive": ("", lambda: [(0.0, "uno"), (0.0, "dos")]),
        "20260101-100000": ("", lambda: [(DAY, "Usuario: a"), (0.0, "Usuario: b")]),
        "empty": ("", lambda: []),
    }
    texts = [doc["text"] for doc in documents(said, split="archive").values()]
    assert texts[:2] == ["[archive] uno", "[archive] dos"]
    assert len(texts) == 3 and texts[2].endswith("· 20260101-100000] Usuario: a\nUsuario: b")


def test_the_context_keeps_what_answers():
    context = """Answer using this sectioned context.
Context:
`## Relevant passages
Carla vive en Cusco
---
## Relevant entities
### carla (person)
- carla is a person.
- Document chunk mentions carla: vive en Cusco
- Carla es hermana de Rosa.
## Fact conflicts
Carla vivía en Lima y ahora vive en Cusco.`"""
    assert compact(context) == (
        "What changed, with the value that holds now:\nCarla vivía en Lima y ahora vive en Cusco."
        "\n\nBest matches first:\nCarla vive en Cusco\n---"
        "\n\nRelated facts:\n- Carla es hermana de Rosa."
    )

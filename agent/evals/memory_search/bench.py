"""Memory search benchmark: does each question find its fact, with few words in common?

    uv run python evals/memory_search/bench.py [--words]

Downloads the embeddings model of `tool_search.embeddings` if it is missing; `--words` runs
without it. Prints success@1, @3 and @6 (what `memory_search` returns) and ms per search.
See docs/memory.md."""

from __future__ import annotations

import argparse
import asyncio
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from eurus.adapters import embeddings  # noqa: E402
from eurus.adapters.memory_index import MemoryIndex  # noqa: E402
from eurus.config.paths import PROJECT_DIR  # noqa: E402
from eurus.config.settings import tool_search_options  # noqa: E402

FACTS = [  # (what was saved or said, how it is asked weeks later)
    ("Su hermana Carla cumple años el 14 de mayo", "¿qué día le compro un regalo a Carla?"),
    ("Vendió el auto en marzo", "¿cuándo me deshice del coche?"),
    ("El doctor Paredes atiende los martes por la tarde", "¿qué día puedo ir al médico?"),
    ("La contraseña del wifi está pegada detrás del router", "¿dónde veo la clave de internet?"),
    ("Decidimos usar SQLite porque no queremos un servidor aparte", "¿por qué no Postgres?"),
    ("El contrato del departamento vence en junio", "¿hasta cuándo tengo el alquiler?"),
    ("El perro toma su pastilla cada doce horas", "¿cada cuánto le doy el remedio a la mascota?"),
    ("El vuelo a Cusco sale a las seis y diez de la mañana", "¿a qué hora viajo?"),
    ("El cliente pidió la entrega para la primera semana de febrero", "¿qué plazo nos dieron?"),
    ("Guarda las facturas en la carpeta Contabilidad de Drive", "¿dónde están los recibos?"),
    ("El micrófono bueno es el Shure, el otro mete ruido", "¿con qué conviene grabar la voz?"),
    ("Quiere aprender alemán antes de mudarse a Berlín", "¿qué idioma estoy estudiando?"),
    ("El gimnasio cierra los domingos", "¿puedo entrenar el fin de semana?"),
    ("La reunión con los inversionistas salió bien, piden más cifras", "¿cómo nos fue al pitch?"),
    ("La receta lleva ají amarillo, leche evaporada y pan remojado", "¿qué compro para cocinar?"),
    ("El despliegue falla si no se cierra antes la VPN", "¿por qué no subía la app al servidor?"),
    ("Rosa se encarga del diseño y Marco de los pagos", "¿quién ve la parte gráfica?"),
    ("Dejó el café, ahora toma té verde", "¿qué bebo por las mañanas?"),
    ("La cámara se enfoca sola solo con la luz prendida", "¿por qué el video salía borroso?"),
    ("El plan gratis permite cien correos al día", "¿cuál es el límite de envíos?"),
]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--words", action="store_true")
    words = parser.parse_args().words
    options = tool_search_options({})
    factory = None
    if not words:
        embedder = embeddings.factory(options, PROJECT_DIR)()  # a failed download stops here
        factory = lambda: embedder  # noqa: E731
    facts = [(float(i), text) for i, (text, _) in enumerate(FACTS)]
    with tempfile.TemporaryDirectory() as folder:
        index = MemoryIndex(
            Path(folder) / "memory.db", lambda: {"facts": ("1", lambda: facts)}, factory
        )
        await index.search("calentar")
        ranks, start = [], time.perf_counter()
        for fact, question in FACTS:
            hits, _ = await index.search(question)
            found = [h.text for h in hits]
            ranks.append(found.index(fact) + 1 if fact in found else None)
        ms = (time.perf_counter() - start) * 1000 / len(FACTS)
    print("words" if words else options["embeddings"]["path"], f"· {ms:.0f} ms/search")
    for k in (1, 3, 6):
        print(f"  success@{k}: {sum(r is not None and r <= k for r in ranks)}/{len(FACTS)}")
    for (fact, question), rank in zip(FACTS, ranks, strict=True):
        if rank is None:
            print(f"  missed: {question} → {fact}")


asyncio.run(main())

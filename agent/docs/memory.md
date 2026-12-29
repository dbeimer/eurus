# Memoria

Lo que Eurus recuerda entre conversaciones, en dos niveles. Uno va siempre entero en el prompt;
el otro no tiene límite y se busca por significado cuando hace falta. Nada se borra por falta de
espacio.

| Nivel | Dónde | Qué guarda | Límite |
|---|---|---|---|
| Siempre cargada | `eurus/memory/USER.md` | Lo que no puede faltar: quién es el usuario, sus preferencias, cómo quiere que Eurus trabaje | 1375 caracteres, solo un aviso: nunca se rechaza ni se corta |
| Siempre cargada | `eurus/memory/MEMORY.md` | Las pocas notas útiles en cualquier conversación: entorno, convenciones | 2200 caracteres: la nota nueva que no cabe va al archivo |
| Se busca | `eurus/memory/ARCHIVE.md` | Todo lo demás que siga siendo cierto: personas, fechas, decisiones, detalles | Sin límite |
| Se busca | `storage/conversations/` | Las conversaciones pasadas, enteras ([conversation-resume.md](conversation-resume.md)) | Sin límite |
| Se busca | Tu bóveda de Obsidian o `projects.dir` | Tus notas: lo que quieres saber o consultar después ([notes.md](notes.md)) | Sin límite |

La memoria a corto plazo es la conversación en curso. Los archivos son Markdown, una entrada por
línea (`- …`), y se pueden editar a mano. Las entradas del archivo llevan delante su día
(`- 2026-12-18: …`). `VOCABULARY.md` es aparte: términos para el reconocimiento de voz.

Código: `eurus/tools/memory_tool.py` (guardar), `eurus/tools/memory_search_tool.py` (qué se
busca y cómo se cuenta), `eurus/adapters/memory_index.py` (índice).

## Qué nivel le toca a cada dato

Lo elige el modelo al guardar, con la regla de `MEMORY_GUIDANCE`: lo que el usuario llama esencial
va a `USER`; entre `MEMORY` y el archivo, el archivo. `memory` con `move` pasa una entrada de un
nivel a otro (primero la escribe en el nuevo y luego la quita del anterior). **Eurus nunca mueve ni
recorta por su cuenta lo que ya estaba cargado.** Si `USER` pasa de su tamaño, la respuesta de la
tool pide al modelo juntar entradas o mover detalles, y preguntar antes de mover algo esencial.

Al actualizar, `USER.md` y `MEMORY.md` siguen como estaban y se cargan enteros, aunque `MEMORY.md`
ya pase de su límite: solo dejan de crecer.

## En la misma sesión

Cada llamada a `memory` reconstruye el prompt, así que un dato de `USER` o `MEMORY` cuenta desde la
respuesta siguiente. Con un cerebro ACP, que guarda su propio historial, el dato ya está en su
sesión y entra en las instrucciones de la próxima.

## `memory_search`

| Argumento | Qué hace |
|---|---|
| `query` | Lo que se busca. Vacío: las conversaciones del periodo, con su título y resumen |
| `since`, `until` | Primer y último día: fecha (`2026-12-18`) o días atrás (`14`) |
| `conversation` | Id de una conversación, para leerla entera; lo largo va por `recall` |
| `where` | `memory` o `notes`; vacío, las dos: 3 fragmentos de memoria y hasta 4 de notas |
| `note` | Nombre de una nota, para leerla entera, o `Nombre#Encabezado` |

Devuelve 6 fragmentos con su fecha y su origen, y el día de hoy, para que «la semana pasada» se
pueda situar. La usa el modelo cuando la necesita (`MEMORY_SEARCH_GUIDANCE`): no se añade nada a
cada turno. No hay umbral de parecido, por la misma razón que en [tool-search.md](tool-search.md):
siempre vuelve lo más cercano, y el modelo decide si responde a la pregunta. `USER` y `MEMORY` no
se buscan, porque ya están en el prompt. De la conversación en curso solo se busca lo que una
compactación sacó del contexto.

Con la búsqueda de tools encendida, `memory_search` es directa (`tool_search.core`). Si cambiaste
esa lista, añádela en «Contexto en vivo» → Tools.

## El índice

`storage/memory.db` (SQLite, de la biblioteca estándar) se deriva de los archivos: si se borra, se
rehace. Cada búsqueda lo pone al día con los que cambiaron.

1. Cada conversación se parte en intercambios (lo que dijo el usuario y lo que se le respondió) y
   cada uno en trozos de hasta 450 caracteres, con el mismo corte de frases que la lectura en voz
   alta. Las salidas de las tools no se indexan.
2. **Palabras:** BM25 de FTS5, sin tildes ni terminaciones, con el normalizador de la búsqueda de
   tools.
3. **Significado:** embeddings locales con el mismo modelo que la búsqueda de tools
   (`tool_search.embeddings`, por defecto `multilingual-e5-small`), cargado una sola vez.
4. Las dos listas se funden por *reciprocal rank fusion*.

El modelo (~130 MB) se descarga la primera vez que se busca, no al arrancar. Una búsqueda espera
los vectores 2 s como mucho, y nada si faltan muchos: mientras faltan, responde solo por palabras, lo dice, y el resto se
calcula en segundo plano para la siguiente. Sin conexión ni modelo sigue buscando por palabras.
Nada sale del equipo, salvo lo que el modelo de voz lee en la respuesta.

Para buscar en otra fuente, `MemoryIndex` recibe una función que devuelve
`{nombre: (sello, leer)}`: `sello` es un texto que cambia cuando cambia la fuente y `leer` da sus
textos con su fecha. Solo se vuelve a leer lo que cambió, y un trozo que sigue igual conserva su
vector.

No se usa el BM25 en memoria de la búsqueda de tools: con cientos de tools basta, pero con 30 000
intercambios tarda ~5 s en construirse y habría que rehacerlo en cada arranque y cada cambio.

## Borrar

Borrar una conversación del historial, o una entrada con `memory` `remove`, la quita también del
índice. Las conversaciones que pasan de `context_keep` van a `storage/conversations/archive/`: para
olvidar una de esas, borra su `.md` y su `.jsonl` de esa carpeta; sale del índice en la búsqueda
siguiente.

## Evaluación

`uv run python evals/memory_search/bench.py`: 20 datos y 20 preguntas en español que casi no
comparten palabras con ellos. Solo con palabras (`--words`) encuentra 2 de 20, así que mide
casi solo el significado. Con el
modelo, pendiente de medir en un Mac.

En un contenedor Linux con vectores simulados, sin contar el tiempo del modelo: 5 ms por búsqueda
con 30 conversaciones y ~140 ms con 1000 (30 000 intercambios); la primera indexación de esas 1000
tardó ~8 s.

## Por qué no un grafo

Un grafo de conocimiento (Graphiti, Cognee, Mem0) extrae entidades y relaciones con un LLM en cada
escritura y necesita su propio servidor; las cifras están en [tool-search.md](tool-search.md). Lo
que aporta y esto no tiene: marcar solo un dato como vencido cuando otro lo contradice, y responder
siguiendo varias relaciones. Aquí cada resultado lleva su fecha y el modelo se queda con el más
nuevo.

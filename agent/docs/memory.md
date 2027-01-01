# Memoria

Lo que Eurus recuerda entre conversaciones, en dos niveles. Uno va siempre entero en el prompt;
el otro no tiene límite y se busca por significado cuando hace falta. Nada se borra por falta de
espacio.

| Nivel | Dónde | Qué guarda | Límite |
|---|---|---|---|
| Siempre cargada | `eurus/memory/USER.md` | Lo que no puede faltar: quién es el usuario, sus preferencias, cómo quiere que Eurus trabaje | 1375 caracteres: lo nuevo que no cabe va al archivo |
| Siempre cargada | `eurus/memory/MEMORY.md` | Las pocas notas útiles en cualquier conversación: entorno, convenciones | 2200 caracteres: lo nuevo que no cabe va al archivo |
| Se busca | `eurus/memory/ARCHIVE.md` | Todo lo demás que siga siendo cierto: personas, fechas, decisiones, detalles | Sin límite |
| Se busca | `storage/conversations/` | Las conversaciones pasadas, enteras ([conversation-resume.md](conversation-resume.md)) | Sin límite |
| Se busca | Tu bóveda de Obsidian (si la usas) y `projects.dir` | Tus notas: lo que quieres saber o consultar después ([notes.md](notes.md)) | Sin límite |

La memoria a corto plazo es la conversación en curso. Los archivos son Markdown, una entrada por
línea (`- …`), y se pueden editar a mano. Las entradas del archivo llevan delante su día
(`- 2026-12-18: …`). `VOCABULARY.md` es aparte: términos para el reconocimiento de voz.

Código: `eurus/tools/memory_tool.py` (guardar), `eurus/tools/memory_search_tool.py` (qué se
busca y cómo se cuenta), `eurus/adapters/memory_index.py` (índice).

## Qué nivel le toca a cada dato

Lo elige el modelo al guardar, con la regla de `MEMORY_GUIDANCE`: por defecto, el archivo. A `USER`
o `MEMORY` solo va lo que hace falta en casi cualquier conversación o lo que el usuario llama
esencial, y unido con `replace` a la entrada del mismo tema en vez de otra línea.

`add`, `replace` y `move` respetan el límite (`_fits`): el resultado tiene que caber, o al menos no
ser mayor que lo que ya había, para que un bloque que ya se pasó se pueda acortar. Un `add` sin
sitio se guarda en el archivo y la respuesta lo dice. `replace` cambia la entrada entera. `move`
pasa una entrada, o una lista, de un nivel a otro: primero la escribe en el nuevo y luego la quita
del anterior.

**Eurus nunca mueve ni recorta por su cuenta lo que ya estaba cargado.** Si un bloque pasa de su
límite, ofrece ordenarlo una vez; con el sí llama a `memory` con `review`, que no cambia nada:
devuelve el uso y las entradas que tendrían que salir para que quepa, las más largas primero,
recortadas a 120 caracteres y con un identificador que vale de `old_text`. Las muestra en una
tarjeta con una lista (15 filas como mucho), el usuario quita las que no quiere mover y Eurus mueve
al archivo solo las que quedan. Nada se borra.

Al actualizar, `USER.md` y `MEMORY.md` siguen como estaban y se cargan enteros aunque ya pasen de
su límite: solo dejan de crecer.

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
siempre vuelve lo más cercano, y el modelo decide si responde a la pregunta. Para ayudarle, la
respuesta dice qué palabras de la búsqueda no están en ningún texto del periodo: así un nombre del
que nunca se habló no se confunde con lo que se le parece. `USER` y `MEMORY` no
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
4. Las dos listas se funden por *reciprocal rank fusion*. En un trozo que aún no tiene vector, su
   puesto por palabras cuenta por las dos: si no, lo recién guardado quedaría detrás de todo.

Un trozo repetido en varias fuentes (una conversación retomada repite sus mensajes) se calcula una
vez y sale una sola vez en los resultados.

Guardar una entrada con `memory` calcula su vector en segundo plano, sin esperar a la búsqueda.

El modelo (~130 MB) se descarga la primera vez que se busca, no al arrancar. Una búsqueda espera
los vectores 2 s como mucho, y nada si faltan muchos: mientras faltan, responde solo por palabras, lo
dice, y el resto se
calcula en segundo plano para la siguiente. Sin conexión ni modelo sigue buscando por palabras.
Nada sale del equipo, salvo lo que el modelo de voz lee en la respuesta.

Para buscar en otra fuente, `MemoryIndex` recibe una función que devuelve
`{nombre: (sello, leer)}`: `sello` es un texto que cambia cuando cambia la fuente y `leer` da sus
textos con su fecha. Solo se vuelve a leer lo que cambió, y un trozo que sigue igual conserva su
vector.

No se usa el BM25 en memoria de la búsqueda de tools: con cientos de tools basta, pero con 30 000
intercambios tarda ~5 s en construirse y habría que rehacerlo en cada arranque y cada cambio.

## Ver el índice en Ajustes

Ajustes → «Memoria» muestra cómo se hace el índice. Mirarlo nunca lo crea.

| Parte | Qué muestra |
|---|---|
| Índice | El estado (sin crear, indexando, listo, solo por palabras), la barra y los recuentos de fuentes, fragmentos y vectores. «Crear índice» no espera a la primera búsqueda; «Rehacer» lo borra y lo vuelve a sacar de los archivos |
| Notas de Obsidian | La bóveda en uso o que no hay ninguna, cuántas notas hay indexadas, el botón para elegirla y el interruptor «Usar mis notas de Obsidian» ([notes.md](notes.md)). Vale al momento, sin reiniciar |
| Proyectos | La carpeta de proyectos y el botón para elegir otra, dentro o fuera de la bóveda (`projects.dir`). Pide confirmar y cuenta al reiniciar Eurus |
| Probar búsqueda | Los 6 fragmentos que encontraría Eurus, con su origen y fecha, y si se buscó por significado. Sin índice, lo crea |
| Indexado | (Sin las notas, que tienen su propio índice.) Cada conversación y el archivo de memoria, con sus fragmentos. Lo borrado desaparece |
| Registro | Las últimas 30 líneas desde que se inició Eurus: lecturas, vectores y fallos del modelo. Lo anterior, en el log del agente |

«Probar búsqueda» mira la memoria, no las notas. Los ajustes de las notas se guardan con
`setAgentConfig` (`notes.enabled`, `notes.vault`).

Si el modelo no carga, se vuelve a intentar al reiniciar Eurus, no al rehacer.

La pestaña (`desktop/src/components/MemoryTab.tsx`) pregunta cada segundo mientras está abierta.
RPC en `eurus/adapters/livekit/memory_rpc.py`; con un error de la base responden
`{"ok": false, "message"}`:

| RPC | Pide | Responde |
|---|---|---|
| `memoryStatus` | | `state` (`none`, `indexing`, `words`, `ready`), `read`, `total`, `sources`, `pieces`, `vectors`, `model`, `log`, `notes` (`enabled`, `vault`, `chosen`, `projects`, `projects_inside`, `indexing`, `indexed`) |
| `memorySources` | `offset` | `sources` (`name`, `title`, `pieces`, `vectors`, `at`), hasta 100, y `next` |
| `memoryPieces` | `source`, `offset` | `pieces` (`at`, `text`, `vector`), hasta 20, y `next` |
| `memorySearch` | `query` | `hits` (`source`, `title`, `at`, `text`), `by_meaning` |
| `memoryBuild` | `rebuild` | Al momento; el progreso está en `memoryStatus` |

## Borrar

Borrar una conversación del historial, o una entrada con `memory` `remove`, la quita también del
índice. Las conversaciones que pasan de `context_keep` van a `storage/conversations/archive/`: para
olvidar una de esas, borra su `.md` y su `.jsonl` de esa carpeta; sale del índice en la búsqueda
siguiente.

## Evaluación

`uv run python evals/memory_search/bench.py`: 20 datos y 20 preguntas en español que casi no
comparten palabras con ellos. Solo con palabras (`--words`) encuentra 2 de 20, así que mide
casi solo el significado. Con el modelo, en un Mac M1: 19 de 20.

Solos, esos datos son fáciles. Mezclados con los 637 textos distintos de un índice real (29-12-2026),
entre los 6 primeros:

| Fusión | Por significado (20) | Con una palabra que solo está en el dato (60) |
|---|---|---|
| Vectores tal cual | 4 | 60 |
| Vectores centrados (lo que se usa) | 13 | 60 |
| Centrados y las palabras a la mitad de peso | 15 | 21 |

Centrar es restar a cada vector la media de todos: con este modelo dos textos cualesquiera se
parecen ~0,8, y unos pocos fragmentos salían para cualquier pregunta. Se hace a partir de 50
fragmentos. Los prefijos `query:` y `passage:` del modelo no mejoraron nada.

En un contenedor Linux con vectores simulados, sin contar el tiempo del modelo: 5 ms por búsqueda
con 30 conversaciones y ~140 ms con 1000 (30 000 intercambios); la primera indexación de esas 1000
tardó ~8 s.

## Por qué no un grafo

Medido el 29-12-2026 con 682 textos (los del índice real, más datos de prueba), aciertos entre los 6
primeros. «Dos saltos» son 12 preguntas cuya respuesta está en otro texto que el que nombran
(«¿cuándo vuelve el contador?»: uno dice que es Nicanor, otro cuándo vuelve Nicanor); cuenta si salen
los dos.

| | Significado (20) | Palabra exacta (60) | Dos saltos (12) |
|---|---|---|---|
| Lo que se usa | 11 | 60 | 9 |
| Grafo solo | 1 | 60 | 9 |
| Grafo que parte de lo que se usa | 8 | 60 | 10 |
| Los dos fundidos | 10 | 60 | 10 |
| Lo que se usa, buscando otra vez el nombre hallado | | | 12 |

Es un grafo de términos con PageRank personalizado, sin LLM que extraiga entidades: uno con LLM
puede ir mejor, y no se ha medido. La segunda búsqueda ya la puede hacer el modelo por su cuenta.


Un grafo de conocimiento (Graphiti, Cognee, Mem0) extrae entidades y relaciones con un LLM en cada
escritura y necesita su propio servidor; las cifras están en [tool-search.md](tool-search.md). Lo
que aporta y esto no tiene: marcar solo un dato como vencido cuando otro lo contradice, y responder
siguiendo varias relaciones. Aquí cada resultado lleva su fecha y el modelo se queda con el más
nuevo. Cognee ya no necesita servidor: se puede probar en lugar de este índice, y las medidas están
en [cognee.md](cognee.md).

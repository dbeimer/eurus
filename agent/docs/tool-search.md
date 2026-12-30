# Búsqueda de tools

Con `tool_search.enabled`, el modelo deja de recibir los ~120 esquemas de tools en cada turno.
Recibe solo las tools base, las de los contextos activos y dos meta-tools: `tool_call` y
`tool_find`. El resto de tools, skills y flujos son **descubribles**: cuando una tarea necesita
una tool que no tiene, el modelo llama `tool_find` y un índice local (palabras y embeddings,
sin LLM) le devuelve las mejores coincidencias. Si no busca, no se añade nada: un «hola» lleva
solo las tools base.

Código: `eurus/application/capability_index.py` (índice, solo biblioteca estándar),
`eurus/agent/tool_search.py` (integración), `eurus/adapters/embeddings/` (modelo de
embeddings y su descarga). Evaluación: `evals/tool_search/`.

## Activarlo

En la app: **Ajustes → Eurus → Búsqueda de tools**. El interruptor y las opciones (`top_k`,
`skills`, `learn_examples`, `locked`) se aplican al momento. Qué tools van directas (`core`) se
elige por tool, no como texto: «Contexto en vivo» → Tools, «directa» o «búsqueda» en cada fila
o en todo un grupo (`toolSet` con `direct`). Eurus crea un índice nuevo y
republica las tools en el mismo turno, sin reiniciar. También se puede poner
`tool_search.enabled: true` en `config.yaml`.

El modelo de embeddings de la búsqueda híbrida (`tool_search.embeddings.*`) se ve en Ajustes pero
solo se cambia en `config.yaml`: es un archivo que Eurus carga, y la sala no elige qué archivos
se cargan (docs/agent-config.md). Al cambiar las otras opciones, un modelo ya cargado se reutiliza.

## Con un agente ACP como cerebro

El agente ya trae su propia búsqueda (en Claude Code, `ToolSearch`), así que el índice de Eurus,
`tool_find` y `tool_call` no se publican. El interruptor decide qué deja cargado el agente: con
él, solo las tools directas (`core`) y las de los contextos activos van marcadas
`anthropic/alwaysLoad` en el MCP de Eurus; las demás las aplaza Claude Code y las busca cuando
las necesita. Sin él, todas van cargadas. Codex no lee esa marca: las recibe todas.

Medido con `scripts/brain_tools_probe.py` (cerebro real en un host aparte, 105 tools del puente,
18 directas, tres pasadas): un saludo pasa de 77 353 a 20 865 tokens y tarda lo mismo; pedir una
tool aplazada la encontró las tres veces, con cerca de 1 s más hasta la llamada (2,7 s frente
a 1,7 s).

## Un turno

1. **Conversación.** El usuario habla. Si basta con las tools base (o ninguna), el modelo
   responde como siempre: la petición lleva solo el prompt y las tools publicadas.
2. **Una tarea sin tool.** El modelo llama `tool_find("mover una ventana a la esquina")`. El
   índice responde en ~3 ms con e5-small, fuera del event loop:

   ```
   <tools_for_this_request>
   - client_window_move(windowId: string, x: number, y: number): Move a window…
   - skill:diagnostico_espacio(): Skill (a saved procedure): … → skill_view(skill_name='diagnostico_espacio')
   Run one with tool_call(name, arguments). If none fits, tool_find(query) with other words.
   </tools_for_this_request>
   ```

   Con la guía de las 3 primeras al final, si la tienen. El modelo llama
   `tool_call(name, arguments)`. Para una tarea de varios pasos usa `script_run` (modo código).
   Buscar cuesta una llamada más al modelo y ~730 tokens del resultado, solo en ese turno.
3. **Resultado.** El modelo responde. Las llamadas a tools de turnos anteriores no viajan en
   las peticiones siguientes (`strip_old_tool_calls`): el modelo ve lo que se pidió y lo que se
   respondió, no cómo se hizo. Las llamadas del turno en curso sí viajan, y también las que
   Eurus hizo después de sus últimas palabras: si el usuario habla encima, nada más dice que ya
   se hicieron. Una llamada `acp_*` que sigue en marcha se muestra como tal (`with_running_calls`).

Cuándo buscar lo decide el modelo (`TOOL_SEARCH_GUIDANCE`): solo para una acción que sus tools
no cubren, nunca para conversación. No hay umbral de similitud: con e5 el parecido de un saludo
y el de una petición real se solapan, así que un umbral automático añadía tools a cada mensaje
o se perdía peticiones. Los esquemas publicados no cambian de un turno a otro, así que la caché
del prompt del proveedor se conserva.

## Qué se publica

| Grupo | Cuáles | Cómo llegan al modelo |
|---|---|---|
| Directas | `tool_search.core`, por defecto solo las que tus palabras no piden: `memory` (guardar sin que lo pidas), `memory_search` (acordarse antes de decir que no lo sabe), `recall` (leer un resultado largo por su `ref`), `resume_last_conversation` (el «sí» a la oferta), `sleep`, `stay_silent`, `goals_review` (el cierre al despedirte) y `script_run` (modo código) | publicadas siempre |
| Contextos activos | las de `code`, `permission`, `pdf`, `canvas`… mientras están activos (ver [tool-contexts](tool-contexts.md)) | publicadas mientras dure el contexto |
| Cargadas | las que el modelo cargó con `tool_load` (contexto `loaded`) y las de una skill cargada (`skill:<nombre>`, su `tools:`; ver [skills](skills.md)) | el modelo carga las de una tarea de varios pasos (un uso puntual va por `tool_call`, regla en `TOOL_SEARCH_GUIDANCE`); publicadas hasta que las descarga (`tool_load` con `unload`) o se reinicia la conversación; al cargar, la respuesta sigue en un turno encadenado que ya las ve |
| Meta | `tool_call`, `tool_find` (`count`: cuántas pide el modelo; mínimo 5, máximo `top_k`), `tool_load` | publicadas |
| Descubribles | el resto de candidatas: propias, del cliente, MCP | las devuelve `tool_find` cuando el modelo busca; se ejecutan con `tool_call` |
| Bloqueadas | las de `tool_search.locked` (`admin`) mientras su contexto no esté activo | no se descubren |

Las tools de un contexto inactivo, también las de un servidor MCP con `context`
(docs/mcp.md), se pueden descubrir: «revisa el issue 12» encuentra la tool de GitHub sin abrir
antes una sesión de código. Si el contexto tiene señal de estado (`code`, `pdf`…), bajan en el
orden mientras está inactivo. Para ocultarlas del todo hasta que se active, añade el contexto a
`locked`. Una tool ejecutada con `tool_call` dispara las mismas reglas de contexto que si la
hubiera llamado el modelo: `acp_load_session` activa `code`, y `project` activa su ficha.

Las tools que el usuario apagó (`tools_off`) y las excluidas por un contexto activo nunca se
descubren. `tool_call` valida los argumentos con el esquema (`invalid_arguments`) y ejecuta la
tool por el mismo camino que la API de scripts (`invoke_tool`). Su salida pasa por `offload`.
La API de scripts expone también las descubribles.

La guía que depende de una tool (`GUIDANCE_BY_TOOL` en `prompts.py`: terminal, flujos,
canvas, proyectos, MCP…) va en el system prompt solo si la tool está publicada. Si la tool es
descubrible, su guía llega en el resultado de `tool_find` cuando la tool queda entre las 3 primeras
(`GUIDED_HITS`). El índice de proyectos (`<available_projects>`) sale del prompt: el modelo
llama `project` `list`. El índice de skills (`<available_skills>`) también sale: las skills
entran al índice y llegan por turno como `skill:<nombre>`. `TOOL_SEARCH_GUIDANCE`
explica el bloque al modelo.

## El índice

Cada capacidad (tool, skill) se indexa con su nombre, descripción, parámetros y, si tiene,
**frases de ejemplo y palabras clave en español**. Las de las tools propias y del cliente
vienen en `eurus/config/tool_examples.json`. Para una tool sin ejemplos (un MCP nuevo), con
`learn_examples` el modelo de voz los escribe una sola vez, en segundo plano. Se guardan en
`storage/tool_examples.json` y se indexan en el siguiente `rebuild()`.

Cadena de una búsqueda:

1. **Palabras (BM25).** Normaliza tildes, quita palabras vacías y recorta terminaciones
   comunes del español y el inglés.
2. **Embeddings.** Coseno entre la petición y la descripción y cada ejemplo; cuenta
   el mejor. Se fusiona con BM25 por *reciprocal rank fusion* con peso (`lexical_weight`).
3. **Grafo.** Une capacidades del mismo servidor o espacio de nombres (0,3), del mismo contexto
   (0,4) y continuaciones declaradas (`FOLLOWS`: `client_canvas_show` → `client_canvas_write`,
   `acp_create_session` → `acp_send`…, 1,0). Las `seeds` primeras reparten `spread` de su
   puntuación a sus vecinas, sin superarse a sí mismas.
4. **Estado.** Multiplica por `boost` las capacidades de un contexto cuya señal está activa
   (`acp_sessions`, `windows.pdf`, `windows.canvas`, `windows.content`, `permission`) y por
   `penalty` las de un contexto ausente.

Parámetros en `tool_search.ranking`. Los valores por defecto salen de `evals/tool_search/sweep.py`: se eligieron con la
mitad de las frases y se midieron con la otra mitad.

## Modelo de embeddings

No hay búsqueda solo por palabras: el índice siempre combina palabras y embeddings. Modelo por
defecto: **multilingual-e5-small cuantizado a int8** (384 dimensiones, ~130 MB, ~3 ms por
consulta). `tokenizers` y `huggingface-hub` son dependencias normales y `onnxruntime` ya lo
era, así que `uv sync` basta.

La primera vez que la búsqueda se enciende, Eurus descarga el modelo de `repo` (el `.onnx` y
`tokenizer.json`) en `path`, en segundo plano. Los valores por defecto, que no hace falta
escribir:

```yaml
tool_search:
  enabled: true
  embeddings: {kind: onnx, path: storage/models/e5-small, pooling: mean,
               repo: Xenova/multilingual-e5-small}
```

Alternativa con más acierto y más coste: **bge-m3 int8** (`Xenova/bge-m3`, 1024 dimensiones,
~570 MB, `pooling: cls`, `repo: Xenova/bge-m3`). En un Mac con Apple Silicon, con los pesos de `ranking` y las
137 frases (éxito@8):

| Modelo | Con ejemplos | Sin ejemplos | ms/consulta | Tamaño |
|---|---|---|---|---|
| **e5-small** (por defecto, sin prefijos) | 0,971 | 0,664 | ~3 | ~130 MB |
| bge-m3 | 0,985 | 0,876 | ~17 | ~570 MB |
| Solo palabras | 0,934 | — | 0,1 | — |

Se eligió e5-small por la latencia: una o dos frases menos de 137, a un sexto del tiempo. Su
punto débil son las tools sin frases de ejemplo (un MCP recién añadido), y dura hasta que
`learn_examples` las escribe. Los prefijos que recomienda e5 (`query:`/`passage:`) suben el
caso sin ejemplos a ~0,72-0,78 pero no mejoran el caso con ejemplos, así que no se usan.

- `kind: onnx`: cualquier encoder ONNX. Usa la salida `sentence_embedding` si existe; si no,
  agrupa `last_hidden_state` con `pooling: cls` (bge-m3) o `mean` (e5). `file` elige el `.onnx`
  (por defecto busca `model_quantized.onnx` y `onnx/model_quantized.onnx`).
- `kind: bert`: una carpeta de sentence-transformers con `model.safetensors`, ejecutada en
  numpy sin torch (extra `embeddings`, por `safetensors`; sin descarga automática). Por ejemplo `paraphrase-multilingual-MiniLM-L12-v2` (384 dimensiones,
  ~470 MB).

El índice se construye en un hilo: en un Mac, ~12 s la primera vez con la descarga y menos de
1 s después, porque los vectores quedan en `storage/tool_vectors/<modelo>.json`. **Mientras no
está listo, Eurus publica todas las tools**, como con la búsqueda apagada; al terminar, el
índice pide un `rebuild()` y pasa a publicar solo las base. Si la descarga o el modelo fallan,
sigue con todas las tools y un aviso en el log, y no se reintenta en cada `rebuild()`. Cuando
cambia el catálogo (un MCP nuevo), el índice anterior sigue en uso hasta que el nuevo está.

La descarga de los dos modelos desde Hugging Face se probó en un Mac. En la primera
evaluación, bge-m3 salió de la imagen pública
`semitechnologies/transformers-inference:baai-bge-m3-onnx`, con el mismo `model_quantized.onnx`.

## Evaluación

`evals/tool_search/`:

- **Catálogo:** 143 capacidades. Son las 43 tools propias y las 36 del cliente de escritorio
  reales, 59 tools MCP sintéticas de servidores comunes como distractores (GitHub, Gmail,
  Calendar, Notion, Spotify, Home Assistant…) y las 5 skills.
- **Frases:** 137 frases coloquiales (la mayoría en español), con las tools que esperan y, en
  algunas, el estado en vivo.
- **Ejemplos:** las frases de ejemplo las escribió un modelo Haiku sin ver las frases de
  prueba. Simulan `learn_examples`.

```bash
uv run python evals/tool_search/bench.py                                  # solo palabras
uv run python evals/tool_search/bench.py --onnx DIR --label bge-m3
uv run python evals/tool_search/sweep.py --onnx DIR --label bge-m3
uv run python evals/tool_search/agent_tokens.py [DIR]  # tokens por turno
uv run python evals/tool_search/e2e.py emit OUT.txt [--onnx DIR]
```

### Recuperación (137 frases, éxito@k = todas las tools esperadas entre las k primeras)

| Configuración | @1 | @5 | @8 | MRR | ms/consulta |
|---|---|---|---|---|---|
| S1 palabras (BM25) | 0,197 | 0,321 | 0,336 | 0,259 | 0,05 |
| S1+ palabras + ejemplos | 0,715 | 0,905 | 0,920 | 0,813 | 0,07 |
| S3 palabras + ejemplos + grafo + estado | 0,752 | 0,912 | 0,942 | 0,839 | 0,08 |
| S2 embeddings MiniLM (numpy) | 0,394 | 0,686 | 0,752 | 0,545 | ~36* |
| S2+ MiniLM + ejemplos | 0,650 | 0,839 | 0,883 | 0,760 | ~36* |
| S4+ híbrida MiniLM + ejemplos | 0,715 | 0,920 | 0,949 | 0,823 | ~36* |
| S2 embeddings bge-m3 (ONNX int8) | 0,533 | 0,832 | 0,883 | 0,675 | ~40* |
| S2+ bge-m3 + ejemplos | 0,781 | 0,912 | 0,956 | 0,862 | ~40* |
| **S4+ híbrida bge-m3 + ejemplos** | **0,796** | **0,949** | **0,978** | **0,880** | ~40* |
| S5 híbrida bge-m3 + ejemplos + grafo + estado | 0,810 | 0,912 | 0,956 | 0,882 | ~40* |

\* Medido en un contenedor Linux con 4 CPU: el tiempo de calcular el vector de la consulta.
La comparación con los vectores del catálogo, con numpy, tarda menos de 1 ms. En un Mac con
Apple Silicon debería tardar menos, pero no se midió.

**Mitad no vista** (`sweep.py`: parámetros elegidos con las frases pares, medidos con las 68
impares):

| Variante | @1 | @5 | @8 | MRR |
|---|---|---|---|---|
| Palabras, valores por defecto | 0,750 | 0,912 | 0,956 | 0,834 |
| Híbrida MiniLM, ajustada | 0,721 | 0,926 | 0,956 | 0,825 |
| Híbrida bge-m3, sin grafo ni estado | 0,765 | 0,971 | 0,971 | 0,858 |
| Híbrida bge-m3, ajustada (`dense_ranking`) | 0,824 | 0,956 | 0,985 | 0,890 |

Una frase equivale a ~1,5 puntos en la mitad, así que las diferencias pequeñas son ruido. El
grafo y el estado suben sobre todo @1 y el MRR. Lo que más aporta son las frases de ejemplo:
+57 puntos @5 en palabras y +8 a +15 con embeddings, porque las descripciones están en inglés
y las peticiones en español.

### De punta a punta (Haiku elige la tool)

Medido con la versión anterior, que añadía las 8 encontradas a cada mensaje. La búsqueda bajo
demanda (el modelo decide cuándo llamar `tool_find`) todavía no tiene evaluación de punta a
punta: falta medir cuántas veces el modelo busca cuando hace falta y cuántas busca de más.

| Qué ve el modelo | Éxito | Tokens por turno |
|---|---|---|
| Todas las tools (línea base) | 0,985 (135/137) | ~17 900 |
| Base + 8 encontradas, híbrida bge-m3 | **0,985 (135/137)** | ~8 400 |
| Base + 8 encontradas, solo palabras | 0,964 (132/137) | ~8 300 |

Los tokens por turno son esquemas publicados + instrucciones + bloque, medidos en
`EurusVoiceAgent` real con el mismo catálogo (`agent_tokens.py`; caracteres / 4):

- 117 → 13 tools publicadas.
- 12 659 → 2 698 tokens de esquemas.
- +298 a 357 tokens de bloque.

El ahorro del historial (llamadas de turnos anteriores) es aparte y crece con la conversación.
Las respuestas de Haiku están en `baseline_haiku.json`, `e2e_lexical_haiku.json` y
`e2e_hybrid_haiku.json`. Eran una sola pasada sobre el texto, no turnos de voz reales.

## Alternativas descartadas

- **Graphiti, Cognee, Mem0, LightRAG.** Construyen el grafo con un LLM en cada escritura,
  necesitan un servidor de grafos (Neo4j o FalkorDB; el backend embebido Kuzu está obsoleto) y
  guardar un cambio tarda segundos. Un catálogo de tools ya está estructurado y los contextos en
  vivo cambian en milisegundos. El único paso con LLM que sí sirve es escribir las frases de
  ejemplo, una vez por tool (`learn_examples`).
- **Bases vectoriales (LanceDB, sqlite-vec, Qdrant).** Con cientos de capacidades, una matriz
  en memoria compara todo en menos de 1 ms.
- **Selección por LLM** (`tool_search` del proveedor, o un router). Añade una vuelta al LLM o
  ata a un proveedor; Eurus usa varios.

## Límites y siguientes pasos

- Las peticiones que solo necesitan una tool base también reciben un bloque (~300 tokens). Un
  umbral de relevancia podría omitirlo.
- La guía de las tools descubribles sigue en el prompt. Moverla al bloque cuando su tool
  aparece ahorraría la mayor parte de las ~5 300 tokens de instrucciones.
- Una tarea de varios pasos con tools distintas puede necesitar `tool_find` o `script_run`
  para el segundo paso, porque el bloque refleja la petición, no los pasos intermedios.
- Pendiente probarlo en voz real (Mac, Haiku por API): latencia total del turno y aciertos
  sobre conversaciones con varios turnos.

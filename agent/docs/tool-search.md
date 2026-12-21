# Búsqueda de tools

Con `tool_search.enabled`, el modelo deja de recibir los ~120 esquemas de tools en cada turno.
Recibe solo las tools base, las de los contextos activos y dos meta-tools: `tool_call` y
`tool_find`. El resto de tools, skills y flujos son **descubribles**. Antes de cada llamada al
LLM, un índice local (sin LLM) busca qué necesita la última petición del usuario y añade las
mejores coincidencias al final de ese mensaje, solo para esa llamada.

Código: `eurus/application/capability_index.py` (índice, solo biblioteca estándar),
`eurus/agent/tool_search.py` (integración), `eurus/adapters/embeddings/` (embeddings
opcionales). Evaluación: `evals/tool_search/`.

## Activarlo

En la app: **Ajustes → Eurus → Búsqueda de tools**. El interruptor y las opciones (`top_k`,
`skills`, `learn_examples`, `core`, `locked`) se aplican al momento. Eurus crea un índice nuevo y
republica las tools en el mismo turno, sin reiniciar. También se puede poner
`tool_search.enabled: true` en `config.yaml`.

El modelo de embeddings de la búsqueda híbrida (`tool_search.embeddings.*`) se ve en Ajustes pero
solo se cambia en `config.yaml`: es un archivo que Eurus carga, y la sala no elige qué archivos
se cargan (docs/agent-config.md). Al cambiar las otras opciones, un modelo ya cargado se reutiliza.

## Un turno

1. **Objetivo.** El usuario habla. `llm_node` toma su último mensaje y lo pasa por el índice:
   unos 0,1 ms solo con palabras y ~35 ms con embeddings, fuera del event loop.
2. **Plan y ejecución.** El mensaje llega al modelo con un bloque al final:

   ```
   <tools_for_this_request>
   - client_canvas_write(windowId?: string, syntax: string): Add or update elements with the short syntax…
   - skill:diagnostico_espacio(): Skill (a saved procedure): … → skill_view(skill_name='diagnostico_espacio')
   Run one with tool_call(name, arguments). If none fits, tool_find(query) with other words.
   </tools_for_this_request>
   ```

   El modelo llama `tool_call(name, arguments)`. Para una tarea de varios pasos usa
   `script_run` (modo código), que llama a todas las tools por la API local sin pasar los
   resultados intermedios por el modelo.
3. **Resultado.** El modelo responde. El historial guarda el mensaje tal como lo dijo el
   usuario, sin el bloque. Las llamadas a tools de turnos anteriores tampoco viajan en las
   peticiones siguientes (`strip_old_tool_calls`): el modelo ve lo que se pidió y lo que se
   respondió, no cómo se hizo. Las llamadas del turno en curso sí viajan.

El bloque se inyecta en `llm_node`, no en `on_user_turn_completed`. Así la generación
anticipada (preemptive) sigue valiendo, el bloque acompaña a cada paso de herramientas del
mismo turno y nunca entra al historial. Los esquemas publicados no cambian de un turno a otro,
así que la caché del prompt del proveedor se conserva.

## Qué se publica

| Grupo | Cuáles | Cómo llegan al modelo |
|---|---|---|
| Base | `tool_search.core`, por defecto `get_time`, `web_search`, `memory`, `recall`, `terminal`, `look_at_screen`, `new_conversation`, `sleep`, `stay_silent`, `skill_view`, `script_run`, `client_window_list`, `client_content_show`, `acp_create_session`, `resume_last_conversation` | publicadas siempre |
| Contextos activos | las de `code`, `permission`, `pdf`, `canvas`… mientras están activos (ver [tool-contexts](tool-contexts.md)) | publicadas mientras dure el contexto |
| Meta | `tool_call`, `tool_find` | publicadas |
| Descubribles | el resto de candidatas: propias, del cliente, MCP | en el bloque del turno; se ejecutan con `tool_call` |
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

La guía del system prompt sigue a todas las tools alcanzables (publicadas y descubribles),
así que no se pierde comportamiento. El índice de skills (`<available_skills>`) sale del prompt:
las skills entran al índice y llegan por turno como `skill:<nombre>`. `TOOL_SEARCH_GUIDANCE`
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
2. **Embeddings** (opcional). Coseno entre la petición y la descripción y cada ejemplo; cuenta
   el mejor. Se fusiona con BM25 por *reciprocal rank fusion* con peso (`lexical_weight`).
3. **Grafo.** Une capacidades del mismo servidor o espacio de nombres (0,3), del mismo contexto
   (0,4) y continuaciones declaradas (`FOLLOWS`: `client_canvas_show` → `client_canvas_write`,
   `acp_create_session` → `acp_send`…, 1,0). Las `seeds` primeras reparten `spread` de su
   puntuación a sus vecinas, sin superarse a sí mismas.
4. **Estado.** Multiplica por `boost` las capacidades de un contexto cuya señal está activa
   (`acp_sessions`, `windows.pdf`, `windows.canvas`, `windows.content`, `permission`) y por
   `penalty` las de un contexto ausente.

Parámetros en `tool_search.ranking` (solo palabras) y `tool_search.dense_ranking` (con
embeddings). Los valores por defecto salen de `evals/tool_search/sweep.py`: se eligieron con la
mitad de las frases y se midieron con la otra mitad.

## Embeddings (opcional)

Extra `embeddings` (`tokenizers`, `safetensors`); `onnxruntime` ya es dependencia. Modelo
por defecto: **multilingual-e5-small cuantizado a int8** (384 dimensiones, ~130 MB, ~3 ms por
consulta). `config.yaml` ya apunta a su carpeta; si falta la carpeta o el extra, queda el
índice por palabras con un aviso en el log.

```bash
uv sync --extra embeddings
uv run hf download Xenova/multilingual-e5-small onnx/model_quantized.onnx tokenizer.json \
  --local-dir storage/models/e5-small
```

```yaml
tool_search:
  enabled: true
  embeddings: {kind: onnx, path: storage/models/e5-small, pooling: mean}
```

Alternativa con más acierto y más coste: **bge-m3 int8** (`Xenova/bge-m3`, 1024 dimensiones,
~570 MB, `pooling: cls`). En un Mac con Apple Silicon, con los pesos de `dense_ranking` y las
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
  numpy sin torch. Por ejemplo `paraphrase-multilingual-MiniLM-L12-v2` (384 dimensiones,
  ~470 MB).

Al arrancar, el índice por palabras está listo de inmediato. El híbrido se construye en un hilo
y lo reemplaza cuando termina: ~20 s la primera vez y ~2 s después, porque los vectores quedan
en `storage/tool_vectors/<modelo>.json`. Si el modelo falta o falla, queda el índice por
palabras con un aviso en el log, y no se reintenta en cada `rebuild()`.

La descarga con `hf download` de los dos modelos se probó en un Mac. En la primera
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
uv run --extra embeddings python evals/tool_search/bench.py --onnx DIR --label bge-m3
uv run --extra embeddings python evals/tool_search/sweep.py --onnx DIR --label bge-m3
uv run --extra embeddings python evals/tool_search/agent_tokens.py [DIR]  # tokens por turno
uv run --extra embeddings python evals/tool_search/e2e.py emit OUT.txt [--onnx DIR]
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

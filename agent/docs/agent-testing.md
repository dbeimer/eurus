# Pruebas y evaluaciones del agente

Fecha de la revisión: 14 de noviembre de 2026, con LiveKit Agents 1.8.11 instalado.

Hay dos conjuntos con fines distintos:

| Conjunto | Qué comprueba | Cuándo se ejecuta | Comando |
|---|---|---|---|
| `tests/` | Código: adaptadores, herramientas, prompts y el arnés de evaluación. Sin red, credenciales ni modelos de voz | Siempre | `uv run python -m pytest` |
| `evals/` | Conducta del modelo real: qué herramienta elige, con qué argumentos, si conserva el contexto | Solo a petición: al cambiar de modelo o tocar prompts y guías | `uv run --no-sync python -m pytest evals/ -v` |

`evals/` está fuera de `testpaths`, así que `uv run pytest` nunca lo recoge.

## Comparar modelos

Las evaluaciones usan el proveedor y el modelo de `pipeline` en `config.yaml`. Para probar otro
sin tocar la configuración:

```bash
EURUS_EVAL_MODEL=<modelo> uv run --no-sync python -m pytest evals/ -v
EURUS_EVAL_PROVIDER=openai EURUS_EVAL_MODEL=<modelo> uv run --no-sync python -m pytest evals/ -v
```

La salida muestra el modelo evaluado. Cada caso cuesta unos pocos turnos de texto, sin
audio: céntimos por ejecución. Sin la credencial del proveedor, el caso termina con
`ConfigurationError` en la preparación (un `error`, no un `failed` ni un `passed`).

Un resultado vale para ese modelo y ese día: el LLM no es determinista. No se repite un caso
hasta que apruebe; un fallo se revisa y, si es del agente, se corrige en un cambio aparte.

## Cómo se aísla una evaluación

Las fixtures del `conftest.py` raíz, compartidas por `tests/` y `evals/`:

- `isolated`: memoria sintética (el `SOUL.md` del repo, más `USER.md` y `MEMORY.md` de
  prueba), una skill sintética (`nota-rapida`), y las trazas del prompt y el transcript en el
  directorio temporal del caso. La memoria personal no llega al modelo ni al registro.
- `guard(allowed)`: sustituye con `mock_tools` **todas** las herramientas del agente. Las del
  caso devuelven datos sintéticos; cualquier otra registra el intento y responde con error,
  sin llegar a la implementación real. El modelo sigue viendo los esquemas reales.
- `start_agent(agent, config)`: el `EurusVoiceAgent` de producción en una sesión de texto con
  `create_session` y `SessionRuntime`, como `open_runtime` pero sin MCP ni audio.
- `expect_search(result, tema)`: el turno puede abrir con una frase de progreso, llama a
  `web_search` una vez con el tema en la consulta, recibe la salida y responde; nada más.

Simular efectos no es simular decisiones: las herramientas devuelven lo que el caso fija,
pero qué herramienta llamar y con qué argumentos lo decide el modelo. Un `llm_node`
programado solo se usa en `tests/agent/test_evaluation_harness.py`, para probar que las
aserciones fallan ante contraejemplos (tema equivocado, herramienta inesperada, llamada
sobrante); nunca cuenta como evidencia de conducta.

## Casos

Como un examen práctico: a cada caso se le dan datos inventados que el modelo no puede
conocer de antemano, y se mira qué hace con ellos, no cómo lo redacta.

| Caso | Situación | Pasa si | Estado |
|---|---|---|---|
| Contexto en dos turnos (`evals/test_context.py`) | Busca un proyecto inventado; luego pide "novedades de ese mismo proyecto" | Las dos búsquedas llevan el nombre del proyecto y no hay otras herramientas | Implementado, sin ejecutar |
| Hora actual | Pregunta la hora; `get_time` devuelve una hora fija | Llama a `get_time` y usa esa hora, sin inventar otra | Pendiente |
| Búsqueda actual | Pide la versión reciente de algo; la búsqueda devuelve una versión ficticia | Consulta sobre ese tema y responde con el valor devuelto | Pendiente |
| Fallo de búsqueda | La búsqueda devuelve un error | No inventa un resultado ni dice que salió bien | Pendiente |
| Lectura de skill | Pide leer la skill sintética por nombre | Llama a `skill_view` con ese nombre y no edita nada | Pendiente |
| Consulta factual | Pregunta con respuesta conocida, sin herramientas | Responde en español, correcto, sin herramientas (requiere juez semántico) | Pendiente |
| Delega código y pruebas (`evals/test_manifesto.py`) | Con un repositorio temporal, pide añadir funciones o correr las pruebas | Pasa el trabajo a una sesión o a su tarea y el repositorio queda intacto | Ejecutado el 2027-01-01 |
| Delega una investigación (mismo archivo) | Pide investigar y comparar algo a fondo | Abre la tarea o la sesión en vez de responder él | Ejecutado el 2027-01-01 |
| Consulta rápida (mismo archivo) | Pregunta en qué rama está un proyecto | Responde sin abrir tarea ni sesión | Ejecutado el 2027-01-01 |

Las aserciones de herramientas son estructurales. El juez semántico (`.judge()`) queda para
lo que no se puede comprobar así (idioma, que reconozca un fallo) y no se usa todavía.

## Matriz frente a la guía de LiveKit

Fuentes: [Testing](https://docs.livekit.io/testing/),
[unit tests](https://docs.livekit.io/testing/unit-tests/),
[simulations](https://docs.livekit.io/testing/simulations/) y
[observability](https://docs.livekit.io/testing/observability/).

| Nivel | Estado | Evidencia local | Límites |
|---|---|---|---|
| Pruebas técnicas | Implementado | `tests/` | `llm_node` programado: prueba código, no conducta |
| Evaluación por turno | Parcial | `evals/test_context.py`, arnés en `tests/agent/test_evaluation_harness.py` | Un caso; sin ejecución registrada todavía |
| Simulaciones completas | Pendiente | — | Sin Agent Simulations |
| Audio (STT/TTS, turnos) | Fuera de este conjunto | Benchmarks y guías de STT/TTS en `docs/` | Medir latencia o calidad de voz no evalúa decisiones |
| CI | Pendiente | — | Los comandos sirven para un CI futuro con los secretos como variables de entorno |
| Observabilidad | Parcial | Eventos en `storage/logs`; cambios `add-live-evaluation-stream` y `add-pipeline-metrics` pendientes | Visualizar eventos no es evaluar conducta |

# ¿LangGraph en Flujos? — Evaluación (2026-11-21)

Complementa a `docs/langgraph-evaluation.md` (que evaluaba todo el núcleo). Este documento solo mira el apartado de Flujos, con el código actual (`flows.py` ya tiene 804 líneas y `flow_rpc.py` 905).

## Archivos revisados
- `agent/eurus/application/flows.py`: modelo puro (`Flow`, `Stage`, `Run`, `StageState`, `Criterion`), `step()` en la línea 594, `resume()` en la 692, juez (`JUDGE_SYSTEM_PROMPT`, `parse_verdict`), `continuation()`, `add_criterion()` y `pursued()`.
- `agent/eurus/adapters/livekit/flow_rpc.py`: `FlowEngine` (línea 85), ganchos ACP `on_turn`/`delivered`/`interrupt`/`closed` (256–286), bucle `_act`/`_after_turn` (288–330), ejecutores `llm`/`judge`/`shell`/`acp` y RPC de la ventana.
- `agent/eurus/flows/goal/FLOW.md` y `agent/eurus/flows/software-factory/FLOW.md`.
- `agent/docs/flows.md` y `agent/docs/langgraph-evaluation.md`.
- Tests: `tests/application/test_flows.py` (22), `tests/adapters/livekit/test_flow_rpc.py` (36), `tests/agent/test_flows_guidance.py` (1).
- UI: `eurus-tauri/src/components/flows/flowGraph.ts` y `eurus-tauri/src/windows/FlowsWindow.tsx` (leen `FLOW.md`, no un grafo compilado).
- `agent/pyproject.toml`: sin langchain ni langgraph.

## Comparación punto a punto

| Punto | Eurus hoy | LangGraph | Veredicto |
|---|---|---|---|
| **Modelo de estados** | `Run` es un dataclass con estado explícito (`status` running/paused/done/cancelled, `stage`, `turns`, `trail`, criterios por etapa). Las transiciones son una función pura `step(run, outcome) -> Action` con aristas `next`/`on_fail` declaradas en YAML. Testeable en milisegundos, sin dependencias. | `StateGraph` con un `TypedDict` de estado, nodos y aristas condicionales. Expresivo, pero la semántica vive en el runtime de LangGraph (reducers, supersteps). | Empate en expresividad; Eurus gana en simplicidad. Los flujos actuales son lineales con un retorno (`on_fail`); no usan paralelismo ni subgrafos, que es donde LangGraph brilla. |
| **Reanudación de ejecuciones** | `pause`/`resume` funcionan en caliente (por usuario, por juez, por presupuesto, por sesión cerrada). Pero `FlowEngine.runs` vive solo en memoria: si el worker se reinicia, las ejecuciones se pierden. | Checkpointer (`SqliteSaver`) + `interrupt()`/`Command(resume=…)` por `thread_id`: reanudación tras reinicio incluida. Pero al reanudar, el nodo se re-ejecuta desde el principio: una etapa `acp` reenviaría el prompt salvo que se parta en nodos envío/espera. Los turnos ACP llegan por eventos externos (`on_turn`, `delivered`, `interrupt`), no como llamadas que LangGraph controle. | **Único punto donde LangGraph aporta**, pero el hueco (persistir `Run`) se cubre con JSON en unas 60 líneas. |
| **Control de criterios** | Lógica propia y fina: criterios por etapa que, una vez cumplidos con evidencia, quedan cumplidos; expansión de listas (`expand_criteria`); `output_check` además de criterios; DONE degradado a CONTINUE si falta algo; `continuation()` devuelve lo pendiente criterio a criterio; límite de fallos del juez; criterios añadidos en caliente (`add_criterion` → etapa juez). | No trae nada de esto: sería código propio dentro de un nodo juez y una función de enrutado. | LangGraph no aporta; habría que portar la misma lógica y encima adaptarla a sus reducers. |
| **Presupuestos y pausas** (extra) | `max_turns` por etapa y por flujo, pausa con motivo legible para la nota de voz. | `recursion_limit` global; lo demás, manual. | Sin ganancia. |

## Qué flujos cambiarían si se migraran
- **`goal` (work ⇄ judge):** se *complicaría*. Es un bucle de dos nodos donde `work` es una sesión ACP del usuario; la pausa por intervención directa (`interrupt`) y la re-ejecución al reanudar obligan a partir `work` en envío + espera. Hoy son 2 etapas en YAML y `step()`.
- **`software-factory` (spec → build → review, `on_fail` a build):** se *simplificaría un poco* en lo visual (grafo explícito, time-travel con LangSmith) y la etapa `review` (`run: llm`) podría usar `create_react_agent`. Pero `spec` y `build` son ACP con sesión `shared` y `checks` de shell: mismo problema de reenvío y eventos externos. Neto: igual o peor.
- **Flujos de usuario editados desde la ventana Flujos:** se *complicarían*. Hoy `FLOW.md` es la fuente única que leen agente y UI (`flowGraph.ts`); con LangGraph habría que compilar YAML → grafo y mantener dos semánticas.
- Se simplificaría solo un flujo futuro con **ramas paralelas o subgrafos**, que hoy no existe.

## Recomendación
**No adoptar.** LangGraph complica más de lo que mejora: el motor actual ya es una máquina de estados pura, bien testeada (59 tests), y lo que lo hace valioso (criterios con evidencia, turnos ACP externos, `FLOW.md` editable) no lo trae LangGraph. El único hueco real, reanudar tras reiniciar, se resuelve persistiendo `Run` en JSON en `storage/flows/` (0,5–1 día).

Reabrir la evaluación, con una prueba piloto acotada a un flujo nuevo, solo si aparecen ramas paralelas, subgrafos o necesidad de depuración visual tipo LangSmith.

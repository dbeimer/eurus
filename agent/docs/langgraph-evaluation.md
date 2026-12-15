# ¿LangGraph en el núcleo de Eurus? — Informe (2026-11-21)

## Contexto
Se pidió evaluar si adoptar LangGraph en el núcleo de Eurus (`eurus-agent/`, Python 3.12 sobre LiveKit Agents 1.8.11) aporta beneficio real, cuánto costaría y qué se perdería. Este informe solo analiza; no cambia código.

## Qué es hoy el núcleo (evidencia)
- `eurus-agent/pyproject.toml`: depende de `livekit-agents[anthropic,mcp,openai]~=1.8`; no tiene langchain ni langgraph (grep sin resultados; en `.venv` solo hay paquetes `livekit*`).
- El bucle de turno de voz (STT → LLM → TTS, interrupciones, turnos preventivos) es `AgentSession` de LiveKit; Eurus lo personaliza en `eurus/agent/agent.py` (`on_user_turn_completed` en la línea 317 y `llm_node` en la 390, que delega en `Agent.default.llm_node`).
- Herramientas visibles por contexto: `eurus/agent/contexts.py` (`ContextRegistry` y reglas `activates/releases`; stdlib).
- Voz proactiva: `eurus/application/proactive.py` (`ProactiveQueue`, 246 líneas: prioridades, TTL, gracia).
- Estado y reset: `eurus/application/conversation.py` y `state` (fases y generación de conversación).
- **Flujos**, la única parte con forma de grafo: `eurus/application/flows.py` (616 líneas, puro) + `eurus/adapters/livekit/flow_rpc.py` (694, `FlowEngine`). Las etapas tienen las aristas `start`/`next`/`on_fail`, un juez (`parse_verdict`), presupuestos de turnos, `pause`/`resume` y los ejecutores `acp|llm|shell`. `step(run, outcome) -> Action` (línea 479) es una máquina de estados pura. Tests: `tests/application/test_flows.py` (21), `tests/adapters/livekit/test_flow_rpc.py` y `tests/agent/test_flows_guidance.py`.
- Las ejecuciones (`Run`, línea 286) viven solo en memoria: el único `write_text` de `flow_rpc.py` (línea 668) guarda `FLOW.md`, no las ejecuciones. Si el worker se reinicia, se pierden.

## Criterio 1 — Qué se beneficia y qué no

| Parte | ¿Beneficio de LangGraph? | Por qué |
|---|---|---|
| Bucle de voz en tiempo real (`AgentSession`, `llm_node`, wake word, turnos) | **No** | LiveKit ya resuelve el streaming, las interrupciones y la latencia. LangGraph solo entraría como `llm_node` (adaptador `livekit-plugins-langchain`, `LLMAdapter`). Eso añade una capa por turno y pierde el control fino de Realtime y de la modalidad texto/voz. |
| Contextos de herramientas (`contexts.py`) | No | Son reglas declarativas sobre qué tools se publican, no un grafo de ejecución. |
| Cola proactiva (`proactive.py`) | No | Es planificación temporal (gracia, TTL, prioridad) atada a eventos de voz; LangGraph no modela esto. |
| Estado de conversación y reset | No | Ya está aislado por la generación; los checkpoints de LangGraph duplicarían el `chat_ctx` de LiveKit. |
| Memoria y skills | No | Son archivos y tools; no hay orquestación. |
| **Flujos (`flows.py` y `flow_rpc.py`)** | **Parcial** | Coinciden de forma natural: `StateGraph`, aristas condicionales (juez → next/on_fail), `interrupt()` para pausas y turnos ACP, y un **checkpointer** que daría ejecuciones persistentes y reanudables tras reiniciar. Es lo único que hoy falta y LangGraph lo trae hecho. |
| Etapa `llm` con tools (`_llm_turn` y `_call_tool`) | Marginal | Es un bucle ReAct de unas 80 líneas; `create_react_agent` lo reemplaza, pero las tools son `FunctionTool` de LiveKit y habría que envolverlas. |

## Criterio 2 — Esfuerzo estimado (solo Flujos, el único caso con sentido)
Las cifras son para una persona con Claude Code y conocimiento del código.

1. **Spike (1–2 días):** compilar un `FLOW.md` a `StateGraph` (un nodo por etapa más un nodo juez; aristas condicionales desde `step`), con `MemorySaver`, y correr `goal` con el ejecutor `shell`.
2. **Turnos ACP asíncronos (3–5 días):** hoy llegan por RPC (`on_turn`, `delivered`, `interrupt`, `closed`). Hay que mapearlos a `interrupt()` y `Command(resume=…)` por `thread_id`, conservar el outbox y la cola, y las pausas por edición directa, puente o panel cerrado. Es la parte más delicada.
3. **Etapa `llm` con tools (1–2 días):** envolver las `FunctionTool` de LiveKit como tools de LangChain y mantener las guardas (`terminal` solo lectura) y el `RunContext` sustituto.
4. **Persistencia (1 día):** `SqliteSaver` en `storage/`, reanudar al arrancar y decidir qué pasa con sesiones ACP que ya no existen.
5. **Tests y paridad (2–3 días):** reescribir `test_flow_rpc.py`, mantener `test_flows.py` (validación y plantillas siguen puras) y verificar en la app la ventana Flujos (lienzo y ejecuciones) y la nota por turno.
6. **Dependencias (0,5–1 día):** `langgraph` y `langchain-core` (más `langchain-anthropic`/`openai` si el juez usa LangChain). Hay que reinstalar los requirements locales tras `uv sync`, según CLAUDE.md.

**Base de la estimación:** el código afectado son las 694 líneas de `flow_rpc.py` (34 métodos), que se reescriben casi enteras. Las 616 de `flows.py` se conservan en gran parte (parse, validate, render, juez). Las etapas suman 8,5–14 días laborables. No se comprobó con un spike; es una estimación razonada, no medida.

**Total: unas 2–3 semanas para Flujos.** El núcleo de voz completo no se estima: migrarlo sería reescribir sobre LiveKit sin ganancia (más de 6 semanas y con regresión de latencia).

**Alternativa sin LangGraph:** dar persistencia a `Run` con `dataclasses.asdict` y JSON en `storage/flows/` y rehidratarlo al arrancar. Son 0,5–1 día y unas 60 líneas.

## Criterio 3 — Recomendación
**No adoptar LangGraph en el núcleo.** Opcionalmente, reevaluarlo solo para Flujos si en el futuro se necesitan ramas paralelas, subgrafos o time-travel/depuración visual con LangSmith.

Lo que sí conviene hacer ya: persistir las ejecuciones de flujo con JSON, porque es el único hueco real que LangGraph cubriría.

**Riesgos de adoptarlo:**
- Habría dos modelos de estado: el `chat_ctx` de LiveKit y los checkpoints de LangGraph. Se desincronizan en reset y reconexión.
- Los turnos ACP son eventos externos de larga duración. Encajarlos en `interrupt()` es posible, pero frágil (resume duplicado o perdido).
- Las dependencias son pesadas y cambian rápido (langchain-core), y chocan con el `uv sync` exacto de este repo.
- **Reejecución al reanudar (documentado):** al reanudar un `interrupt()`, el nodo se ejecuta desde el principio. Una etapa `acp` que envía el prompt y luego espera el turno volvería a enviarlo. Hay que separar envío y espera en nodos distintos o hacer el envío idempotente, y eso suma tiempo a la etapa 2.
- Con `LLMAdapter`, más latencia por turno de voz y pérdida de funciones de Realtime.

**Lo que se perdería:**
- La capa `application/` pura y solo stdlib (regla de arquitectura en `docs/architecture.md`). `step()` dejaría de ser una función pura testeable en milisegundos.
- `FLOW.md` como fuente única y legible: pasaría a compilarse a un grafo con semántica propia de LangGraph.
- Control directo del orden del outbox, la cola proactiva y las pausas sin juez, ya afinados y con tests.

## Fuentes
- Código local citado arriba (rutas bajo `~/Documents/projects/assistant/eurus-agent/`).
- LiveKit `livekit-plugins-langchain`, verificada el 2026-11-21: https://docs.livekit.io/agents/integrations/llm/langchain/. Dice: «This plugin allows you to use LangGraph workflows and LangChain agents as an LLM provider for your voice agents». Se conecta con `AgentSession(llm=langchain.LLMAdapter(graph=...))`, solo acepta `stream_mode` `messages` o `custom` y advierte que los flujos no pensados para voz pueden añadir latencia.
- Persistencia de LangGraph, verificada: https://docs.langchain.com/oss/python/langgraph/persistence. Dice: «`MemorySaver` and `InMemorySaver` store checkpoints in RAM. When the process restarts, all checkpoints are lost». `SqliteSaver` está en el paquete aparte `langgraph-checkpoint-sqlite`.
- Interrupciones, verificada: https://docs.langchain.com/oss/python/langgraph/interrupts. Dice: «The node restarts from the beginning of the node where the interrupt was called when resumed, so any code before the interrupt runs again». Es necesario un checkpointer y el mismo `thread_id`.
- Checkpointers: https://docs.langchain.com/oss/python/langgraph/checkpointers

## Siguiente paso propuesto (si se aprueba)
Implementar la persistencia JSON de `Run` en `flow_rpc.py`, con un test en `tests/adapters/livekit/test_flow_rpc.py` que guarde, recargue y reanude una ejecución.

## Verificación
- `uv run python -m pytest tests/application/test_flows.py tests/adapters/livekit/test_flow_rpc.py`
- Reiniciar el worker con un flujo `goal` en pausa y comprobar en la ventana Flujos que sigue listado y se puede reanudar.

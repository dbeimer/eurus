# Observabilidad: trazas con Arize Phoenix

Eurus envía las trazas OpenTelemetry de LiveKit Agents a un colector OTLP. Cada turno del usuario trae STT, fin de turno, la llamada al LLM (con prompt, respuesta, tokens y tiempo al primer token), las tools (con argumentos y resultado) y el TTS. Sirven para ver por qué un turno tardó o por qué el modelo respondió algo raro.

Las trazas llevan la conversación completa y la memoria del prompt, así que el colector corre en la Mac: Arize Phoenix, local.

## Uso

```bash
uv tool install arize-phoenix   # una vez
PHOENIX_WORKING_DIR=storage/phoenix PHOENIX_HOST=127.0.0.1 phoenix serve
```

En `.env`: `EURUS_OTEL_ENDPOINT=http://127.0.0.1:6006/v1/traces`. Al conectarse, el worker registra `Tracing on`. Las trazas se ven en http://127.0.0.1:6006, proyecto `eurus`, agrupadas por sala.

Sin `EURUS_OTEL_ENDPOINT` no se instala nada. Para usar otro colector (Langfuse, LangSmith), basta con cambiar la dirección: el código habla OTLP. La base de Phoenix (`storage/phoenix/`) no entra a git.

Código: `eurus/adapters/observability/tracing.py`, llamado desde `bootstrap/worker.py`.

## Línea base de la voz

Sin colector, Eurus ya anota cada turno en `eurus/storage/logs/eurus*.log`: `Turn latency`
(escuchar, pensar, hablar), `Reply latency` (fin de la voz → primer audio), `LLM call` (tokens y
caché con un modelo directo) y `ACP usage` (tokens y caché del turno con el cerebro por ACP).

```bash
uv run python scripts/baseline.py [carpeta_de_logs] [--llm acp] [--since 2026-12-27] [--brain] [--json]
```

Da n, p50 y p90 de cada medida y el p50 de cada día, para comparar una mejora con lo anterior.
Solo lee cifras: lo dicho en la conversación no se toca. Los logs duran siete días. Con `--brain` suma los tokens y la caché de cada llamada del cerebro ACP, del uso
que Claude Code anota en sus transcripts (`~/.claude/projects/*--eurus-llm`).

### Datos: cuánto tarda cada cosa en llegar a la pantalla

Para saber si los eventos y las consultas que van por LiveKit frenan la conversación, se mide
antes de mover nada. Cada evento de herramienta lleva su hora de envío (`sentAt`) y la app
cronometra cada RPC que pide a Eurus (tareas, flujos, conversaciones, ajustes). Cada 30 s la
app devuelve las muestras (`clientTiming`) y Eurus anota una línea `Data latency | kind= ms=`
por muestra, sin contenido. `baseline.py` las resume como `data_event_ms` y
`data_rpc_<método>_ms`, junto a las de la voz: si `e2e_ms` no empeora en los turnos con muchos
eventos y los datos llegan en decenas de milisegundos, no hay motivo para otro canal.

## El canal, medido aparte

`scripts/channel_probe.py` mide el canal de LiveKit sin Eurus: dos participantes en un servidor
propio (otros puertos, nunca el que Eurus usa), uno publica audio y eventos y hace RPC, el otro
recibe. Dos fases: en calma y cargado con datos grandes. Medido el 30-dic-2026 en el Mac de 8 GB,
con Eurus en uso al lado (cinco repeticiones de 12 s):

| Fase | Evento p50 / p95 | RPC p50 / p95 | Hueco entre tramas de audio p50 / p95 |
|---|---|---|---|
| En calma | 1 ms / 2–5 ms | 2 ms / 6–9 ms | 10,0 ms / 11 ms |
| 700 KB/s de datos | 1 ms / 65–94 ms | 2 ms / 73–95 ms | 10,0 ms / 11–12 ms |
| 3 MB/s de datos | 4 ms / 372 ms | 10 ms / 376 ms | 10,0 ms / 16 ms |

Decisión: el canal no es el cuello de botella y no hace falta otro para los datos. Los eventos y
las RPC tardan milisegundos, y el audio no se retrasa ni con una carga muy por encima de la real
(una respuesta RPC pesa como mucho 15 KiB). Lo que hacía esperar a las ventanas era que la llamada
aún no existía: eso lo cubre la última lista vista (`desktop/src/lib/lastSeen.ts`), que se muestra
al abrir y se reemplaza cuando Eurus contesta. Las cifras de uso real quedan en `Data latency`.

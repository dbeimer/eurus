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

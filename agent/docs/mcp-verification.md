# Verificación de add-mcp-support

Verificado el 6 de noviembre de 2026, Python 3.12, LiveKit Agents 1.8.11 y MCP SDK 2.3.0.
No se usaron credenciales reales, modelos remotos ni dispositivos de audio.

## Resultados

- Suite completa: **215 passed, 3 failed**. Los tres fallos coinciden con la
  línea base tomada antes de integrar MCP; no aparecieron regresiones nuevas.
- Ruff: `ruff check .` sin errores. Los 18 archivos Python afectados pasan
  `ruff format --check`.
- `openspec validate add-mcp-support --strict`: válido.
- `uv build`: wheel y distribución fuente construidos; el wheel incluye los
  cuatro módulos MCP de configuración, adaptador, composición y presentación.
- Los clientes públicos `MCPServerStdio` y `MCPServerHTTP` se importan correctamente.
  El lockfile conserva las versiones anteriores y agrega el extra MCP y su árbol.
- Los paquetes opcionales de audio que retiró `uv sync` fueron restaurados en
  `.venv` con sus versiones originales, sin modificar el manifiesto por ese motivo.

Los fallos previos son:

1. `tests/adapters/auth/test_oauth_llm.py::test_interactive_configuration_preserves_other_settings`:
   asume un bloque `pipeline.kokoro` activo, ausente en la configuración existente.
2. `tests/agent/test_project.py::test_runtime_config_uses_openai_realtime`:
   asume un bloque `llm` activo; la configuración existente usa pipeline/OAuth.
3. `tests/agent/test_project.py::test_environment_template_contains_required_keys`:
   la expectativa no contempla `EURUS_ELEVENLABS_API_KEY` del archivo existente.

No se cambiaron esas preferencias ni sus pruebas dentro del cambio MCP.

## Recorrido reproducible

Desde la raíz del proyecto, con el entorno instalado:

```sh
uv run pytest tests/config/test_mcp.py tests/adapters/mcp -q
```

Las fixtures `tests/fixtures/mcp_server.py` y `tests/adapters/mcp/conftest.py`
levantan servidores reales en procesos locales, por stdio, Streamable HTTP y SSE.
Las pruebas HTTP requieren permiso para escuchar en localhost. Cada fixture libera
sus procesos, puertos y archivos temporales.

`test_cli.py` escribe una configuración temporal y ejecuta el punto de entrada
real equivalente a:

```sh
uv run eurus mcp --config /ruta/config-local.yaml test
uv run eurus mcp --config /ruta/config-local.yaml call local echo --arguments '{"text":"hola"}'
```

Se observa `ready` y cuatro herramientas en el descubrimiento, sin archivo de
llamadas. La invocación agrega exactamente `echo` al registro y devuelve texto
`hola` y `structuredContent: {"echo": "hola"}`. El error remoto devuelve código 1;
JSON/esquema/destinos inválidos devuelven 2. Un secreto centinela emitido por el
servidor en stderr y en errores remotos no aparece en salida ni diagnósticos.
Este recorrido stdio también se ejecutó por separado: se comprobó que el PID
terminó después de cada comando.

`test_models.py` usa los adaptadores reales de OpenAI Chat Completions, OAuth
Responses y Realtime con respuestas de modelo simuladas. Verifica registro,
llamada y entrega del resultado al modelo y al asistente; herramientas integradas,
texto sin TTS, cambios de modalidad y nuevo uso después de limpiar.

`test_integration.py` inicia una llamada pendiente, limpia la conversación antes
del timeout y vuelve a usar el mismo cliente. El resultado antiguo no llega a la
conversación nueva. Prueba también identidades de eventos, omisión de contenido
sensible y fallos al construir modelo, agente o runtime.

`test_manager.py` cubre errores, timeout, desconexión y cancelación sin reintentos;
catálogo/esquemas y nombres; cierre parcial, errores de cierre y cancelación durante
el inicio. Comprueba ausencia de tareas nuevas pendientes y terminación de procesos
stdio después del cierre.

También se ejecutaron `eurus --help`, `eurus console_v2 --help`, `eurus mcp --help`
y `eurus mcp test`. Los comandos previos `console`, `dev` y `connect` siguen en el
lanzador; los ejemplos MCP desactivados producen `{"servers": []}` y código 0.
Las pruebas de bootstrap verifican las rutas de worker existentes.

## Alcance de esta verificación

La prueba de modelos es simulada: no comprueba una cuenta o servicio externo ni
hardware de audio. Cancelar no deshace efectos que ya haya ejecutado un servidor.
Los transportes y extensiones admitidos se describen en [MCP](mcp.md).

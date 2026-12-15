# Alternativas a LiveKit (investigación del 21-11-2026)

## Alternativas

| Alternativa | Última novedad relevante | Voz en tiempo real | SDK Python / Node.js |
|---|---|---|---|
| Pipecat (Daily, BSD-2) | v1.16.0, 12-11-2026 (PyPI). v1.5.0 (jul-2026) integró Pipecat Flows; v1.3.0 (29-05-2026) añadió multiagente | Sí: pipeline STT→LLM→TTS, transportes WebRTC (Daily, SmallWebRTC, Vonage) y WebSocket | Python (servidor). Cliente JS/TS para navegador (`pipecat-client-js`); no hay SDK de servidor en Node |
| TEN Framework (Agora) | 0.11.73, build del 22-09-2026 (marcada «Latest»); repo actualizado el 11-10-2026 | Sí: voz, visión y multimodal en tiempo real | Extensiones en Python, Go, C++ y JS/TS (Node) |
| NVIDIA NeMo Voice Agent | 06-08-2026: pasa a repositorio propio (paquete `nemo_voice_agent` sin cambios) | Sí: cliente de navegador por WebSocket; servidor basado en Pipecat | Python |
| FastRTC (Gradio / Hugging Face) | 0.0.34, 24-11-2025 (según agregador); sin versión en 2026 | Sí: convierte una función Python en stream de audio por WebRTC o WebSocket | Python |

Conclusión: la única alternativa con actividad reciente y madura para el caso de Eurus es **Pipecat**. TEN es viable pero con licencia y versionado confusos; NeMo Voice Agent es en la práctica Pipecat + modelos NVIDIA; FastRTC está parado.

## Plan de adaptación (a Pipecat, por ser la de menor fricción)

Acoplamiento medido hoy: 4280 líneas en `eurus/adapters/livekit/`, 7 tools que importan `RunContext` de LiveKit, `agent/agent.py` usa `Agent`/`function_tool` de LiveKit, 45 llamadas a `registerRpcMethod` en el cliente. `application/` ya no depende de LiveKit (capa de puertos), así que el cambio se concentra en adaptadores.

1. **Transporte y sala**
   - `eurus-tauri/src-tauri/src/bridge.rs`: hoy acuña el token LiveKit; pasaría a pedir/crear la sesión WebRTC de Pipecat (SmallWebRTC, sin servidor externo) o una sala Daily.
   - `eurus-tauri/src-tauri/Cargo.toml`: quitar `livekit-api` y `livekit-protocol`.
   - `eurus-tauri/package.json`: sustituir `livekit-client` y `@livekit/components-*` por `@pipecat-ai/client-js` + `@pipecat-ai/client-react`.
   - `eurus-tauri/src/hooks/useLiveKit.ts`: reescritura principal. Las 45 RPC (`registerRpcMethod`) no tienen equivalente directo: Pipecat usa mensajes RTVI (`server-message`/`client-message`); habría que montar un request/response con id encima.
   - `eurus-tauri/src/components/VoiceCube.tsx`, `ConversationTranscript.tsx`, `EurusTranscript.tsx`: dependen de hooks/eventos de `@livekit/components-react` (niveles de audio, transcripciones).
2. **Agente**
   - `eurus/adapters/livekit/` (session.py, factory.py, backend.py, context.py, client_tools.py, acp_rpc.py, flow_rpc.py, notify_rpc.py, screen.py, response_audio.py, deferred_voice.py, conversation_context.py): crear `eurus/adapters/pipecat/` que implemente los mismos puertos de `eurus/application/ports.py`. `client_tools.py` (getCapabilities → `client_<ns>_<name>`) se reescribe sobre el RPC sobre RTVI del paso 1.
   - `eurus/agent/agent.py` y las tools con `RunContext` (`eurus/tools/{recall,memory,terminal,time,skills,web_search}_tool.py`, `reading_tool.py` con `livekit.rtc`): definir un contexto propio en `application/` y que cada adaptador lo rellene, en vez de importar `RunContext`.
   - `eurus/adapters/audio/*.py` (kokoro, mlx_whisper, whisper, phonon, pocket_tts, nemotron, streaming, wakeword): hoy heredan de las clases STT/TTS de LiveKit; habría que portarlas a `STTService`/`TTSService` de Pipecat (varias ya existen en Pipecat: Whisper, Kokoro).
   - `eurus/bootstrap/worker.py`, `eurus/bootstrap/local.py`, `eurus/cli.py`: el worker de LiveKit pasa a ser un `PipelineRunner` de Pipecat; el modo `console` usaría `LocalAudioTransport`.
   - `eurus/application/flows.py` + `docs/flows.md`: Pipecat Flows (dentro de `pipecat-ai` desde v1.5.0) podría sustituir el motor de flujos propio; evaluar aparte.
   - `pyproject.toml`: cambiar `livekit-agents[...]` y `livekit-plugins-noise-cancellation` por `pipecat-ai[...]`.
3. **Orden sugerido**: prueba de concepto sólo en `console` (local, sin cliente) → adaptador de puertos → RPC sobre RTVI y cliente → retirar LiveKit.

## Lo que no pude verificar

- No probé ninguna alternativa ni compilé nada; el plan es una estimación por lectura de código.
- TEN Framework: las fuentes dan versiones y fechas contradictorias (0.11.73 del 22-09-2026 frente a 0.11.75 del «03 Nov» sin año) y licencias distintas (Apache 2.0 con restricciones, Apache 2.0, MIT).
- FastRTC: la fecha de 0.0.34 viene de un agregador (dev.co), no de GitHub/PyPI; no confirmé si hubo versiones en 2026. Vocode no apareció con ninguna novedad en 2026.
- NeMo Voice Agent: las dos copias de sus release notes difieren (06-08-2026 frente a 13-06-2026).
- Que Pipecat no tenga SDK de servidor en Node.js y que sus transportes encajen con el webview de Tauri en macOS se basa en lo que conozco, no lo verifiqué en esta búsqueda.
- No revisé las novedades recientes del propio LiveKit (p. ej. agents 1.8+) que podrían restar motivo al cambio.

## Fuentes

- https://pypi.org/project/pipecat-ai/
- https://github.com/pipecat-ai/pipecat/releases
- https://newreleases.io/project/pypi/pipecat-ai/release/1.3.0
- https://github.com/TEN-framework/ten-framework/releases
- https://github.com/TEN-framework
- https://docs.nvidia.com/nemo/labs-voice-agent/about/release-notes
- https://docs.nvidia.com/nemo/labs-voice-agent/about/overview
- https://dev.co/ai/frameworks/fastrtc
- https://huggingface.co/blog/fastrtc
- https://futureagi.com/blog/livekit-alternatives-2026/
- https://www.dograh.com/hub/blogs/livekit-alternatives

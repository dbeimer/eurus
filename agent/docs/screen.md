# Pantalla compartida

Eurus puede mirar la pantalla del usuario cuando este se lo pide. La pantalla llega por la
misma sala de voz como un track de vídeo que publica el cliente de escritorio; el agente no
habilita vídeo en la sesión (`video_enabled` queda apagado), así que compartir no cuesta
nada hasta que alguien pregunta.

La app de escritorio ya no comparte pantalla (el iPhone sí): en el Mac Eurus mira con las tools
de control del Mac (`mcp_cua_driver_*`: `list_windows` y el estado o una captura de la ventana
delantera), por iniciativa propia cuando la pregunta depende de lo que el usuario tiene delante.
El ajuste `place.level` ([live-state.md](live-state.md)) lo gobierna: solo con `content` puede
mirar; con `off` o `app`, `look_at_screen` sin `path` se niega salvo que el usuario haya
compartido la pantalla él mismo, y nunca mira con una app de `place.exclude` delante.

## Cómo funciona

1. **El cliente comparte** la pantalla principal (botón del orbe, o por voz con el tool
   `client_screen_share` → RPC `setScreenShare {"active": true}`), a 1280 px de ancho y
   unos 1 fps, sin audio (eurus-tauri captura con `screencapture` porque WKWebView no tiene
   `getDisplayMedia`). macOS pide el permiso de grabación de pantalla la primera vez; tras
   concederlo hay que reiniciar la app ("Eurus, reinicia la app").
2. **`ScreenWatch`** (`eurus/adapters/livekit/screen.py`) se suscribe al track con
   `source == SOURCE_SCREENSHARE` y guarda solo el último fotograma en memoria. Al terminar
   el track lo descarta.
3. **`look_at_screen`** (tool del agente): el modelo la llama cuando el usuario pregunta por
   algo visible ("¿qué dice este error?"). Añade un mensaje de usuario con el fotograma como
   `ImageContent` (ancho `screen.width`) y el modelo responde a partir de él en la siguiente
   llamada. Sin fotograma devuelve "screen not shared" y la guía hace que Eurus ofrezca
   compartirla si el cliente lo permite.

## Imágenes locales por ruta

`look_at_screen` acepta además `path`: la ruta de una imagen del equipo (PNG, JPEG, WebP o
GIF). Usa el mismo camino que el fotograma (un `ImageContent` en el contexto del modelo), no
necesita pantalla compartida y no hay una herramienta aparte. La respuesta de la herramienta
es solo el nombre, las dimensiones y si se redujo; los bytes nunca van a logs ni a eventos.

- La ruta se resuelve (enlaces simbólicos incluidos) y debe quedar bajo `files.roots`; un
  directorio, una ruta fuera de las raíces, un archivo corrupto o que no sea imagen se
  rechazan con la causa y sin adjuntar nada.
- Imágenes de más de `files.max_image_side` px de lado se reducen; archivos de más de
  `files.max_file_mb` MB se rechazan.
- PDF y otros documentos no se leen aquí: sin visor PDF en el cliente, la guía le indica a Eurus delegarlos a un agente
  de código.
- Con un agente ACP como cerebro, el proveedor (`acp_llm.py`) le pasa la imagen: en el resultado
  MCP de la tool si la pidió él, o como bloque `image` del prompt si la adjuntó el usuario.
- Con un motor sin soporte de imágenes (p. ej. OpenAI Realtime según el modelo) pasa lo mismo
  que con la pantalla compartida.
- Cada imagen se reenvía al proveedor en todos los turnos siguientes de la conversación; por
  eso se reducen y la guía pide no mirar dos veces la misma.

Probado a mano el 2026-11-12 en `uv run eurus console` modo texto: una captura del escritorio por
ruta, sin pantalla compartida, se describe bien y los logs no muestran bytes de la imagen.

## Configuración

```yaml
screen:
  width: 1280 # ancho de inferencia del fotograma enviado al modelo

files:
  roots: ["~"] # mismo alcance que el MCP filesystem; acótalo para restringir
  max_file_mb: 20
  max_image_side: 1568 # px del lado mayor
```

## Coste y límites

- Una imagen por invocación del tool; nada por turno.
- Requiere un LLM con visión. El modo pipeline por defecto (Claude por OpenRouter) lo
  acepta; con OpenAI Realtime depende de la versión del modelo.
- Solo la pantalla principal, sin selector de ventana.

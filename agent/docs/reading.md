# Modo lectura

Herramienta de lectura en voz alta. Eurus la maneja, pero no es Eurus hablando: el lector
sintetiza el audio con el motor de voz local ya cargado y lo reproduce directamente. Nada de
lo que lee forma parte de la conversación: no entra al historial del modelo, ni a
`storage/conversation.json`, ni a la transcripción que reciben los clientes.

Solo existe con sintetizador local (`pipeline.tts_provider: phonon` o `pocket_tts`) en modo
pipeline. En modo realtime o con un sintetizador en la nube la herramienta `reading` no se
registra y la guía no aparece en el prompt.

## Flujo

| El usuario dice | Qué pasa |
|---|---|
| "léeme `~/notas/libro.md`" | `reading start` con la ruta. Eurus lo anuncia en una frase y la lectura empieza cuando termina de hablar. |
| "léeme el libro que tengo en Descargas" | Eurus lo busca con las herramientas de archivos, dice el nombre y espera confirmación antes de `start`. |
| "léeme este PDF desde aquí" | El PDF debe estar abierto en el visor (si no, Eurus lo abre con `client_content_show`). Empieza en la página visible, o en `page`. El visor resalta la frase que suena y pasa de página. |
| Cualquier cosa, mientras lee | El audio se corta mientras hablas y el turno se atiende como cualquier otro. Al terminar, la lectura retoma sola en la frase interrumpida. |
| "espera un momento" | `reading pause`: conserva la posición y no retoma sola. |
| "sigue" | `reading continue` tras una pausa. |
| "ya está bien por hoy" | `reading stop`: termina y descarta la posición. |
| "¿qué quiere decir eso?" | Eurus no tiene el texto: delega en un agente de código con la ruta del documento. |

No hay comandos cerrados: el modelo decide por el significado de lo que dijiste. Los turnos no
llevan el estado de la lectura: cuando lo necesita, el modelo llama a `reading` `status`, que
da nombre, tamaño, progreso y si está interrumpida o en pausa, nunca el texto. Al acabar el documento, el lector le pide al modelo que lo
diga con sus palabras (`generate_reply`); es la única frase de Eurus que provoca la lectura.

## Cómo funciona

- **Corte por código.** `sentences()` en `eurus/tools/reading_tool.py` corta en puntuación
  fuerte seguida de espacio (`.`, `?`, `!`, `;`, `…`) o en fin de párrafo, sin abrir frase en
  abreviaturas ("Sr.") ni decimales ("3.5"). Una oración más larga que el `segment_chars` del
  sintetizador se parte en la última coma o espacio. El modelo no genera ni reescribe nada.
- **Un solo flujo de audio.** El lector sintetiza frase a frase con `read_audio()` del
  adaptador (`PhononTTS`, `PocketTTS`), que comparte motor y `_generation_lock` con la voz de
  Eurus, y lo entrega con `session.say("", audio=frames, add_to_chat_ctx=False)`. Texto vacío:
  sin transcripción. `add_to_chat_ctx=False`: sin historial. La síntesis va por delante de la
  reproducción a través de una cola: la frase siguiente se sintetiza mientras suena la actual,
  así la voz no se corta en cada punto.
- **Títulos y párrafos.** Una frase que termina en fin de párrafo sin puntuación (un título,
  un párrafo sin punto) se envía al sintetizador con un punto final, para que cierre la frase.
  En PDF el visor marca fin de párrafo cuando cambia el tamaño de letra o el salto entre
  líneas supera el interlineado (`readingText` en `src/lib/pdfText.ts`).
- **Ritmo.** La salida de sala no frena y el motor sintetiza más rápido que el tiempo real, así
  que el lector no entrega más de `lead_seconds` de audio por delante del reloj.
- **Posición.** Para cada frase se anota su desplazamiento y el segundo de audio en que
  empieza. Al interrumpirse, se retoma en el inicio de la frase que sonaba: se repite como
  mucho una frase y no se salta texto.
- **Reanudación.** Tras una interrupción el lector espera a que la sesión esté en reposo
  (usuario callado, sin respuesta de Eurus sonando ni en cola) durante
  `resume_delay_seconds`, y retoma. Con `auto_resume: false` queda en pausa hasta `continue`.

## Fuentes

El lector recibe un `Source` (nombre, texto y, opcional, seguimiento) y se comporta igual con
todos. Añadir otra superficie (markdown, web) es añadir una fuente.

| Fuente | Texto | Seguimiento |
|---|---|---|
| Archivo de texto | `load_text`: UTF-8 bajo `files.roots`, hasta `reading.max_file_mb`. Rechaza binarios y vacíos. | Ninguno: solo se oye. |
| PDF en el visor | `PdfSource` (`eurus/adapters/livekit/reading_pdf.py`): pide el texto página a página al cliente con el RPC interno `readContentText`. | `updateContent` con `page` y `highlight` al empezar cada frase. |

`readContentText` no está en el manifiesto de capacidades del cliente, así que no se convierte
en herramienta `client_*`: el modelo no puede traer el texto a su contexto. Ver
[pdf.md](pdf.md).

## Configuración

```yaml
reading:
  max_file_mb: 5
  lead_seconds: 1.0            # audio sintetizado por delante; súbelo si la voz se entrecorta
  resume_delay_seconds: 1.5    # silencio tras tu turno antes de retomar
  auto_resume: true            # false: una interrupción deja la lectura en pausa
  # Voz de lectura propia sobre el mismo motor Phonon:
  # voice: halsey
  # voice_path: storage/models/phonon-voices/halsey.safetensors
```

Las raíces permitidas son las de `files.roots`. La voz de lectura se registra al cargar el
motor Phonon (`add_voice`); sin `voice`, o con Pocket (una sola voz por proceso), la lectura
usa la voz ya configurada. Un valor inválido detiene el arranque nombrando el campo.

## Modo texto

La lectura también funciona con Eurus en modo texto desde el escritorio: suena la lectura y
las respuestas de Eurus siguen siendo solo texto. Si la voz aún no estaba cargada, la primera
lectura la carga (el mismo motor que usaría el modo voz), así que tarda unos segundos en
empezar. El micrófono sigue apagado: se interrumpe escribiendo, y la lectura retoma sola al
terminar el turno. En la consola local no hay dispositivo de audio abierto en modo texto, así
que ahí la lectura se rechaza (o queda en pausa si cambias de modo a mitad).

## Consola y sala

- **Sala (escritorio):** el cliente tiene cancelación de eco y la lectura se interrumpe
  hablando, con las reglas de `pipeline.interruption`. Algo más corto que `min_duration`
  (0,8 s) corta el audio al cerrarse el turno, no al instante.
- **Consola local:** el micrófono sigue cerrado mientras suena audio; la lectura se interrumpe
  con la tecla `m`. No hay visor, así que un PDF se rechaza con una frase.

## Límites

- Un archivo de texto no tiene seguimiento visual.
- PDF: cabeceras, pies y números de página se leen como texto; columnas y tablas salen en el
  orden de pdf.js; una página escaneada no tiene texto y se salta (si es la primera, se
  rechaza); una página con más de 15 KiB de texto no cabe en el RPC.
- El resaltado reutiliza la marca azul de `highlight`: un clic en el PDF la borra hasta la
  frase siguiente. Va por delante de la voz como mucho `lead_seconds`.
- Una pausa por falsa interrupción de LiveKit no detiene el reloj del lector: si justo después
  hay una interrupción real, se puede repetir menos de una frase completa.
- Fuera por ahora: EPUB, OCR, voz de lectura propia en Pocket, leer solo la selección,
  marcadores entre sesiones, velocidad de lectura.

## Prueba manual

Pendiente de anotar aquí: resultado al oído (continuidad entre frases), y los `lead_seconds`
y `resume_delay_seconds` que mejor ajustan.

## Contexto `reading`

Desde `add-tool-contexts`, `reading` no se publica al inicio: pertenece a los contextos
`reading` y `pdf`. Para leer un archivo de texto el modelo entra con `tool_context enable
reading` y la lectura empieza en el turno encadenado. Ver [tool-contexts](tool-contexts.md).

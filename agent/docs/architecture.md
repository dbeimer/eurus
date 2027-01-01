# Arquitectura de Eurus

La interfaz visual es una presentación opcional. Texto y voz son modos de
interacción; pipeline y Realtime son motores independientes de la presentación.

```text
eurus/
  application/       estado, operaciones, contratos y eventos de conversación
  agent/             agente LiveKit, prompts y guidance
  adapters/
    livekit/         sesión, fábrica, contexto remoto, modalidad y voz diferida
    audio/           dispositivos locales, STT y TTS locales, palabra de activación
    observability/   logging
  bootstrap/         construcción común y entrada del worker
  config/            carga explícita, validación, rutas y YAML
  presentation/
    console/         vistas, partículas, teclado, terminal, logs, feedback y demo
  tools/             herramientas con contexto de eventos inyectado
  cli.py             selección de entrada, conservando comandos existentes
```

## Dependencias y estado

`application` solo importa biblioteca estándar y sus propios módulos. Sus
contratos en `ports.py` no exponen tipos LiveKit ni Rich. Los adaptadores
implementan esos contratos y bootstrap los conecta. Presentación consume
aplicación y bootstrap; ninguna de esas capas importa presentación.

`ConversationState` contiene mensajes, transcripción, modo, mute, fase e
identidades de sesión y conversación. Las fases serializan operaciones e impiden
nuevos turnos si un reset falla. `OperationResult` comunica aceptación, código y
detalle; las tareas de aplicación permiten observar la finalización. Los handles
del SDK permanecen dentro del adaptador.

`InteractionController.before_reset` es una lista de corrutinas sin argumentos que
el reset ejecuta en orden antes de limpiar la conversación. Los tres caminos de
reset (herramienta de voz, RPC del cliente y tecla de la consola) pasan por
`launch("reset")`, así que todo enganche corre en los tres. Un enganche que falla
se registra y no impide el reset. `bootstrap/local.py` registra uno: libera todos los
contextos de herramientas y publica las generales (`reset_contexts`).

`ConsoleView` conserva borrador, scroll, medidores y estado de logs. Traduce los
resultados y eventos estructurados en `feedback.py`; sanitiza únicamente al
dibujar. Un envío rechazado conserva su borrador; reset exitoso cambia la
identidad conversacional y limpia el estado visual. Renderizar no modifica los
mensajes originales. La demo permanece íntegramente en presentación.

## Sesión y eventos

`SessionRuntime` adapta callbacks LiveKit y gestiona su desmontaje. Worker y
consola usan `bootstrap.local.open_runtime`, con transporte de sala o audio local
según el anfitrión. El anfitrión decide si genera un saludo. El cierre es
idempotente y también se ejecuta cuando falla el arranque.

Cada runtime posee su bus. Las herramientas reciben un `EventContext` al entrar
en la ejecución; captura sesión y generación de conversación. Trabajos tardíos
retienen su generación original y no aparecen tras reset. Una herramienta fuera
de contexto no emite actividad hacia otras conversaciones.

Cada suscriptor tiene cola propia, por defecto 256 eventos. Al llenarse descarta
el más antiguo y entrega `EVENTS_DROPPED` con el contador. Un consumidor lento no
bloquea a otros. Sin suscriptores no se almacenan eventos. Los callbacks críticos
y las operaciones actualizan el estado directamente, sin depender de telemetría
que pueda descartarse. Cerrar el bus cancela consumidores y termina streams.

## Voz proactiva

Todo lo que Eurus dice sin que el usuario haya hablado pasa por una sola cola,
`eurus/application/proactive.py` (`ProactiveQueue`), salvo el fallo de sesión y el fin de
lectura, que hablan en el acto. Cada entrada (`Entry`) lleva origen (`source`), tipo (`kind`),
clave y prioridad: `question` (una a la vez; bloquea los informes hasta `resolve`) o `report`.

La cola decide cuándo y en qué orden: momento seguro y gracia (`GRACE`), preguntas antes que
informes, orden de llegada, un origen por intervención, caducidad (`TTL`), límite por origen
(`LIMIT`), reintento tras una interrupción sin mensaje (`RETRIES`) y descarte si el usuario
habló. Cada origen decide solo cómo se dice lo suyo con un `Source` (`ready`, `prefetch`,
`prepare`, `deliver`, `ask`, `on_stage`); el resto usa la fuente de texto genérica. La voz entra
por `VoicePort` (`ports.py`); `eurus/adapters/livekit/proactive.py` lo implementa y crea una
sola cola por runtime (`queue_for`). Cada cambio de etapa emite `NOTICE`.

### Buzón común

La cola guarda sus entradas en un `Mailbox` (`eurus/application/mailbox.py`), el mismo almacén
que usarán las entradas hacia los agentes de código. `ProactiveQueue.entries` es una vista de
solo lectura de él. Cada `Entry` añade a lo anterior:

- **Identidad.** `subject` (de qué cosa trata: sesión, flujo, terminal; por defecto `source`) y
  `origin` (el tema concreto; por defecto `key`). Solo dos pendientes con el mismo `source` y
  `origin` son el mismo tema; el buzón nunca compara textos. Un `key` repetido en el mismo
  `source` es un duplicado y se rechaza.
- **Combinación.** Si llega un pendiente con el `origin` de otro que espera, el dueño
  (`Source.merge`, por defecto acumula los textos en orden) decide qué queda. El absorbido sale
  como `dropped` con `reason: "merged"`, o `"superseded"` si el dueño lo declara obsoleto. El
  combinado conserva `received_at` del más antiguo y cuenta `merges`.
- **Retención.** `hold` (segundos desde la primera llegada): mientras dure no sale. Sin `hold`,
  sale al llegar.
- **Caducidad.** `expires` (segundos desde la primera llegada): pasado el plazo se descarta con
  `reason: "expired"`. Sin `expires` solo actúa el `TTL` de 300 s, que marca `stale`.
- **Comprobación.** Justo antes de `deliver`, `Source.check` (asíncrono, 1 s de plazo) devuelve
  `Keep`, `Drop` (`reason: "check"`) o `Replace(entry)`. Si falla o vence, la entrada sigue y se
  registra.

Valores por defecto por origen, y por `kind` dentro de él, en `config.yaml`:

```yaml
mailbox:
  sources:
    acp: {hold: 0, expires: null}
```

Sin la sección no cambia nada. Cada productor puede sobrescribirlos en su `Entry`.

Todo `dropped` del evento `NOTICE` lleva `reason`: `merged`, `superseded`, `expired`, `check`,
`limit` (el origen superó `LIMIT`), `cleared` (`clear`) o `user` (el usuario habló o cortó, o se
agotaron los reintentos). Los demás campos no cambian.

### Mensaje en curso, foco y formato

`ProactiveQueue` conoce lo que suena (`playing`, fijado antes de `deliver`) y lo protege: un
aviso nuevo solo afecta a lo que suena si comparte `source` y `origin` con ello. Si lo amplía,
sale en cuanto acaba el audio, sin gracia (`Entry.continues`); si lo contradice por la regla de
su fuente (`Source.contradicts`) y la fuente admite el corte (`Source.cuttable`), la cola corta
su propio audio (`handle.interrupt()`), descarta lo obsoleto, combina lo vigente en el nuevo y
lo entrega de inmediato (`Entry.cut`). El corte propio no es una interrupción del usuario:
no consume reintentos ni descarta por cambio de tema. Además guarda el foco (`touch`,
`focus_window`) y los sujetos presentados, y compone la línea `[notification]` (`line`) con el
`topic`, el `name` y el `body` que da cada `Source`; hay una instrucción común para decirla
(`NOTICE_INSTRUCTIONS`). Tabla de orígenes, reglas por fuente y formatos: [code-agents.md](code-agents.md),
«Avisos». Valores por defecto de retención y caducidad: sección `mailbox` de `config.yaml`.

Entradas públicas: `ProactiveQueue.post(entry)` desde Python y el RPC `notify` desde el cliente
(`docs/notify.md`). Hoy publican los agentes de código (origen `acp`: avisos y permisos,
`docs/code-agents.md`) y los clientes por `notify`. `clear()` la vacía en `resetContext`;
`clear(source=...)` solo un origen, como al salir del modo código.

Los flujos (`FlowEngine`, `adapters/livekit/flow_rpc.py`) también publican por el origen `acp`:
solo el final y las pausas de una ejecución; sus turnos intermedios no pasan por la cola. Ver
[flows.md](flows.md).

Las rutinas (`RoutineEngine`, `adapters/livekit/routines.py`) publican por el origen `routines` lo
que encuentran al encender Eurus y a sus horas. Ver [routines.md](routines.md).

El cierre del día (`ReviewEngine`, `adapters/livekit/reviews.py`) publica por el origen `reviews` su
oferta y lo que quedó del último, con el mismo reloj que las rutinas. Ver [reviews.md](reviews.md).

## Configuración y recursos de voz

`load_settings()` carga YAML explícitamente; `environment=True` carga `.env`.
Importar application/bootstrap no lee configuración ni inicia logging o audio.
El CLI carga `.env` explícitamente antes del launcher LiveKit, que necesita las
credenciales de sala antes de invocar el entrypoint del job.
La validación de credenciales de voz se difiere cuando la interacción inicial
es texto. Las rutas comunes viven en `config.paths`: memoria, skills, trazas y
logs conservan su ubicación en `eurus/`; tokens y modelos conservan el storage
de la raíz del proyecto. Las rutas relativas de configuración/modelos usan la
raíz del proyecto y las de logging la raíz del paquete, con independencia del cwd.

Pipeline en texto usa nodos delegados sin construir Whisper, TTS o VAD de Eurus.
El primer cambio a voz prepara sus componentes antes de habilitar entrada y
salida, conserva la misma sesión y reutiliza los componentes al alternar. Fallos
de preparación conservan texto silencioso y permiten reintento. Los dispositivos
locales también se adquieren bajo demanda si se inicia en texto.

Texto deshabilita síntesis, no solo reproducción. Realtime solicita modalidad
text antes de conectar y conserva esa política en continuaciones y reconexión.
El SDK LiveKit tiene imports y recursos internos propios; los adaptadores aíslan
sus APIs privadas de reset y modalidad para revisarlas al actualizarlo.

En la sala, con el pipeline, Eurus empieza dormido y solo atiende cuando lo llamas «Eurus»:
`application/wake.py` decide, `adapters/wake_address.py` distingue llamada de mención, el
gancho de turno del agente descarta lo que no toca y `adapters/audio/wakeword.py` añade un
detector acústico opcional. Ver [wake-word.md](wake-word.md).

## Uso sin interfaz

El anfitrión proporciona credenciales y el contexto HTTP requerido por LiveKit:

```python
from livekit.agents.utils import http_context
from eurus.application.state import ConversationState
from eurus.bootstrap.local import open_runtime
from eurus.config.settings import load_settings

settings = load_settings(environment=True)
settings.validate_credentials(interaction="text")
state = ConversationState(interaction_mode="text")
async with http_context.open():
    async with open_runtime(settings, state=state) as runtime:
        await runtime.start(runtime.agent)
        result = runtime.interaction.submit("Hola")
        if result.accepted:
            completion = await runtime.interaction.reply_task
        if runtime.interaction.launch("reset"):
            completion = await runtime.interaction.task
```

`set_mode("text" | "voice")` devuelve un resultado cuya aceptación es falsa si
el modo ya estaba activo; `interaction.task` observa cambios y reinicios.
`interrupt()` y `aclose()` son async. `submit(text)` recibe el mensaje, sin
administrar borradores. El reset elimina contexto transitorio y conserva
identidad, memoria persistente, herramientas y preferencias de interacción.

Los comandos `eurus console_v2`, `eurus console`, `eurus dev` y `eurus connect`
conservan sus nombres. Los imports internos anteriores se
han sustituido; no hay reexportaciones frontend en la raíz.

## Contextos de herramientas

`agent/contexts.py` (solo biblioteca estándar) declara los contextos como datos:
herramientas, exclusiones, reglas de activación y liberación, clave de estado,
retención y `on_release`. `ContextRegistry` guarda los activos y `resolve()`
convierte los candidatos en los nombres a publicar. `EurusVoiceAgent.rebuild()`
es el único que publica instrucciones y herramientas: reúne los candidatos
(propias, del cliente, de `AcpVoice`, MCP), pide `resolve()`, reconstruye las
instrucciones con esos nombres y no envía nada si ni la lista ni el texto
cambiaron. Nadie más llama a `update_tools` ni a `update_instructions`. Detalle y
tabla de contextos: [tool-contexts](tool-contexts.md).

## Herramientas MCP

`config/mcp.py` valida el bloque opcional y resuelve referencias de entorno para
entradas habilitadas, antes de adquirir recursos. `adapters/mcp/manager.py` posee
un cliente LiveKit por servidor y sesión, el catálogo de nombres originales y
los wrappers con nombres independientes. La única especialización de transporte
usa el hook público stdio y el SDK MCP para descartar stderr. No usa clientes ni
métodos privados, salvo la lista sin procesar de LiveKit, de donde lee qué herramientas marca el
servidor como de solo lectura. `bootstrap/mcp.py` compone el mismo adaptador para diagnóstico;
`presentation/mcp_cli.py` define argumentos y salida JSON. No inicializa voz ni LLM.

`bootstrap/local.py` adquiere MCP antes del agente y lo inyecta junto a las
herramientas integradas; consola y worker siguen compartiendo este ciclo. Si falla
la construcción de modelo, runtime o agente, se cierran los recursos ya adquiridos.
El orden normal es: cancelar llamadas MCP, cerrar interacción/audio/sesión y sus
componentes, cerrar el bus, y finalmente cerrar todos los clientes MCP. El gestor
intenta cerrar cada cliente aunque otro falle, con límite por cliente. Los errores
de cierre aparecen en diagnóstico CLI y eventos cuando el bus aún está disponible.

`LiveKitBackend.interrupt()` cancela llamadas MCP antes de interrumpir y drenar el
SDK. El reset existente espera las entregas antiguas antes de incrementar la
identidad de conversación. Las conexiones sanas y el catálogo sobreviven al reset.
Cada llamada captura `EventContext` al comenzar; los eventos `TOOL_MCP` de éxito,
error, timeout o cancelación retienen esa identidad. Solo contienen servidor,
herramienta publicada, etapa, código y duración. No incluyen argumentos ni resultados.
El logging de herramientas MCP omite su contenido; las trazas de transporte se
suprimen por contexto y los campos sensibles de ejecución LiveKit se redactan.
`application/` conserva sus eventos y puertos genéricos, sin importar MCP ni UI.

Formato, ejemplos desactivados, comandos y límites: [MCP](mcp.md).

## Uso de contexto

Tras cada llamada al modelo, `SessionRuntime` guarda en el estado los tokens del prompt
(`prompt_tokens` en pipeline, `input_tokens` en realtime; cuenta la última del turno).
La ventana sale de `context_windows` en `config.yaml` por modelo, con `default`. Con un agente
ACP como cerebro, los tokens usados y la ventana son los que el agente informa (`usage_update`).
El worker publica en los atributos del participante local de Eurus, como texto y solo
al cambiar: `eurus.context.used` (fracción 0 a 1, dos decimales), `eurus.context.size`
(ventana en tokens; `0` si se desconoce) y `eurus.context.tokens` (los `prompt_tokens` exactos
de la última llamada al modelo; la barra lateral los muestra tal cual). Cada llamada deja
también una línea `LLM call | prompt_tokens=… cached=…` en el log, por voz o por texto. Llegan también a quien entra tarde.
El cliente de escritorio añade partículas interiores al cubo con esa fracción, sin
cambiar su forma; la consola local lee la fracción del estado y la suaviza.

## Imágenes desde la caja de texto

Cuando el texto escrito va a Eurus, el cliente de escritorio envía cada imagen que el
usuario arrastra o pega como byte stream con el tema `eurus.image` (`sendFile`). El
worker la valida y la reduce igual que `look_at_screen` con ruta (`encode_image`, límites
`files.max_file_mb` y `files.max_image_side`) y la añade al contexto del modelo; el
siguiente turno escrito pregunta por ella. Si el texto va a un agente de código, las
imágenes siguen yendo a su panel.

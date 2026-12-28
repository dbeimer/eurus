# Voz para agentes externos

Un agente que corre fuera de Eurus (por ejemplo, Claude Code en una terminal) conversa por voz con
el usuario usando la llamada abierta de Eurus: su micrófono, su VAD, su final de turno, su STT y su
TTS. No se abre otro micrófono ni se cargan otros modelos.

```mermaid
flowchart LR
  CC[Claude Code] -- "eurus_listen / eurus_speak" --> MCP["--eurus-mcp"]
  MCP --> B["app: POST /voice"]
  B -- "RPC externalVoice" --> E["ExternalVoice (agente)"]
  E -- texto del usuario --> B
```

Código: `eurus/adapters/livekit/external_voice.py`; en el escritorio, `mcp.rs` y `bridge.rs`.

## Herramientas

| Tool | Qué hace |
| --- | --- |
| `eurus_listen` | Devuelve lo que dice el usuario. La primera llamada pide permiso y activa el modo voz. |
| `eurus_speak` | Dice un texto. Vuelve al momento; con `more: true` la frase siguiente continúa la misma voz. Es la única forma de responder. |
| `eurus_voice_stop` | Devuelve la voz y el micrófono a Eurus. |

Las sesiones que Eurus aloja no las ven (`EURUS_HOSTED`): Eurus ya habla por ellas. La marca va en el
servidor que la app les da y en el proceso del agente, para que tampoco las ofrezca el `eurus` instalado
en la configuración del propio agente cuando el de la app está apagado.

## Habla mientras se escribe

El agente llama a `eurus_speak` una vez por frase, todas en el mismo mensaje y con `eurus_listen` al
final. Claude Code ejecuta cada llamada en cuanto termina de escribirla y en orden, así que la primera
frase suena mientras genera las demás (medido con la 2.1.352: menos de 0,1 s después de cada frase).

El texto normal del agente no se lee. La primera versión lo tomaba del hook `MessageDisplay`, pero
Claude Code entrega parte de lo que escribe antes de una herramienta como narración, para la que no
ejecuta ese hook: esas respuestas quedaban mudas. Si el agente vuelve a escuchar sin haber dicho nada
desde lo último que oyó, `eurus_listen` devuelve `unspoken`, una vez por turno, para que lo diga.

Fuera de Claude Code `eurus_listen` espera 45 s como mucho, porque Codex corta una tool a los 60.

## Instalarlo

Ajustes → MCP → «Voz de Eurus en otros agentes» (`voice_agents.rs`, `VoiceAgentsSection.tsx`): por
cada agente que encuentra en el equipo, Instalar, Reinstalar, Actualizar (la ruta de Eurus cambió o
falta su hook) y Quitar. Registra el servidor `eurus` en la configuración de usuario del agente con
su propia CLI (`claude`, `codex` y `gemini mcp add`). En Claude Code pone o quita además su hook
(`PreToolUse`, `PostToolUseFailure` y `PermissionRequest` de `settings.json`), sin tocar el resto, y retira el de la
primera versión. El hook no arranca nada si ningún agente tiene la voz (`~/.eurus/voice-hook`).
«Otro agente» copia la configuración para
pegarla. Vale desde la siguiente sesión del agente. Una actualización normal de la app no cambia la
ruta, así que no hay que repetirlo.

## Reglas

- **Colas:** para hablar, la cola proactiva (`Source` `external`), como las sesiones. Lo que el
  usuario dice mientras el agente trabaja espera en un `AcpOutbox`, sin aviso fijo, y lo que el
  agente iba a decir se calla (`interrupted`). Hoy `acp_outbox` no ve esta cola: para corregir algo,
  se dice de nuevo y manda lo último.
- **Interrumpir el trabajo:** decide el agente, que lee esas palabras antes de su siguiente paso (el
  hook de Claude Code retiene la herramienta y se las da, op `take`): para, corrige o sigue. Si
  hay un comando en marcha no se espera: `watch` avisa al servidor MCP, que lo congela al momento
  (`SIGSTOP`) y pregunta (`judge`) si esas palabras piden cortarlo. Decide `voice_judge.py` con el
  proveedor y el modelo del cerebro (`pipeline.llm_provider`, `llm_model`), en una conversación aparte
  que se abre y se cierra con el modo voz. Sin listas de palabras: vale en cualquier idioma. Si es que
  sí, lo termina; si no, o sin respuesta en 8 s, lo reanuda. Una frase nueva cancela la evaluación en
  curso y se juzgan todas en orden: manda la última. Si el comando termina o se cierra el modo voz,
  la evaluación se cancela. Alcanza a los comandos lanzados en este turno,
  también los que dejó en segundo plano; los de turnos anteriores ni se tocan. La conversación no se
  pierde: el agente ve un comando fallido y el motivo.
- **Permisos** (hook `PermissionRequest`, op `permission`): mientras la terminal muestra su pregunta,
  Eurus la hace en voz alta. La redacta y entiende la respuesta el mismo modelo del juez, en el idioma
  del usuario. Un sí claro permite esa vez; un no, una corrección o una duda lo rechazan y el agente
  recibe las palabras; si no tiene que ver, sigue pendiente y el agente las lee después. Nada se aprueba
  sin haber sonado la pregunta ni sin veredicto. También se puede contestar en la terminal: gana quien
  responda primero y Eurus deja de preguntar. Lo que pide más que un sí o un no (`AskUserQuestion`,
  `ExitPlanMode`), o con el micrófono apagado, solo se avisa para revisarlo en la terminal.
- **Límites:** cortar comandos, los permisos por voz y el aviso entre pasos son solo de Claude Code; los demás se enteran al
  hablar o escuchar. Un subagente no recibe las palabras: las lee el agente principal en su
  siguiente paso. Lo ya hecho no se deshace.
- **Aislamiento:** nada entra en el historial ni en el modelo de Eurus, ni la despierta. Lo que dice
  el agente tampoco se publica como transcripción (`transcription_node`): ningún cliente lo muestra
  ni lo guarda en la conversación de Eurus.
- **La conversación del cerebro no interviene** (solo se usa su modelo para juzgar un corte): ni la respuesta preventiva, ni el final de turno, ni el clasificador
  de activación llaman a un modelo con lo dicho al agente externo, y no cuenta como turno del
  usuario al aprobar permisos. Si el modo voz termina a media frase, esa frase se descarta. Lo
  comprueba `test_with_the_real_sdk_the_brain_never_runs_for_the_agents_turns`.
- **Para hablar con Eurus** se empieza el turno con su nombre. La respuesta a una pregunta que Eurus
  acaba de hacer también es suya.
- **Avisos de Eurus:** esperan mientras el agente escucha.
- **Interrupción:** se calla y descarta el resto de esa respuesta, hasta que el agente vuelve a escuchar.
- **Uno a la vez** (`busy`). Si el agente desaparece, a los 90 s la voz vuelve a Eurus.
- **Cliente:** el atributo `eurus.external` lleva el nombre del agente mientras tiene la voz y
  `eurus.external.state` dice si escucha (`listening`), habla (`speaking`) o trabaja (`working`).
  La etiqueta de la llamada los muestra.
- Necesita la app abierta, la llamada conectada y `voice.mode: pipeline`.

## RPC `externalVoice`

`{"op", "client", ...}` → `{"ok", "code", ...}`. Operaciones: `open` (`name`), `renew`, `say`
(`text`, `final`), `listen` y `watch` (`wait`, como mucho 8 s por consulta), `take`,
`judge` (`text`, `command` → `cut` o `keep`; sin `text` cancela lo que se evaluaba), `permission`
(`id`, `tool`, `input`, `wait` → `asking`, `allow`, `deny` con `text`, o `terminal`) y `close`.

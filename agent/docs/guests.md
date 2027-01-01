# Invitados

Un invitado es otro agente, con su propio modelo, al que Eurus cede la conversación para una
actividad y que la devuelve al terminar. Sirve para dar cada actividad al modelo que mejor la
hace (por ejemplo, practicar un idioma con un modelo Realtime, que oye el acento).

```
usuario ── Eurus ──hand_over(guest, reason)──▶ invitado ──back_to_eurus(summary)──▶ Eurus
            │  cierra su turno con una frase      │  responde desde el turno siguiente
            └─ la MISMA instancia vuelve, con su historial y una línea de resumen
```

## Activarlo

Sección `guests` de `config.yaml`. Vacía (`guests: {}`, de fábrica) no hay tool ni texto en el
prompt. Se lee al abrir la sesión.

```yaml
guests:
  tutor:
    description: Tutor de inglés para practicar conversación.   # lo que lee Eurus para elegir
    instructions: You are an English tutor. Speak English and correct the user briefly.
    llm: {provider: anthropic, model: claude-haiku-5-5}
    share_turns: 6   # últimos mensajes (usuario y Eurus) que recibe; 0: ninguno
```

`llm.provider` admite los de `pipeline.llm_provider` (`openai`, `openrouter`, `anthropic`,
`ollama`, `acp`) y `realtime`. Con `acp` el invitado usa otra sesión del host,
`eurus-guest-<nombre>`, con el perfil de `pipeline.acp`: no comparte conversación ni turno con
el cerebro principal.

Un modelo Realtime se pone igual, solo con configuración. **No probado, sin gastos**: nunca se
ha conectado; usa `EURUS_OPENAI_API_KEY`.

```yaml
guests:
  idiomas:
    description: Práctica de pronunciación en inglés; oye el acento.
    instructions: You are a pronunciation coach. Listen to the accent and correct it.
    llm: {provider: realtime, voice: cedar}   # model: opcional
```

## Qué recibe el invitado y qué vuelve

- **Recibe**: sus `instructions`, una línea fija (es un invitado; al terminar llama a
  `back_to_eurus`), el motivo que dio Eurus (`reason`) y los últimos `share_turns` mensajes del
  usuario y de Eurus, solo texto: sin tools, imágenes ni avisos. No recibe el prompt, la memoria
  ni las tools de Eurus.
- **Vuelve**: una sola línea en el historial de Eurus, `[guest <nombre> handed back: <resumen>]`,
  que no cuenta como turno del usuario. Lo hablado con el invitado no entra en el historial de
  Eurus. Con el cerebro ACP esa línea le llega con el turno siguiente.
- Si el modelo del invitado no se puede crear (sin clave, sin host), `hand_over` devuelve un
  error y Eurus sigue con la conversación.

## Mientras habla el invitado

- Los avisos proactivos de Eurus esperan a que vuelva.
- Cada turno con el invitado mantiene a Eurus despierto; el dictado sigue sin respuesta.
- Lo que actúa sobre el agente en curso (reiniciar la conversación, un mensaje escrito, el
  resumen hablado de un agente de código) le llega al invitado, no a Eurus.

Código: `eurus/agent/guest.py`, `hand_over` en `eurus/agent/agent.py`, `build_guest_llm` en
`eurus/adapters/livekit/factory.py`. Pruebas: `tests/agent/test_guests.py` y, con dos cerebros
ACP reales en un host aparte, `evals/test_guest.py`.

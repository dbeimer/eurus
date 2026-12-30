---
name: novedades-de-tecnologia
description: Revisar qué hay nuevo en la tecnología que Eurus usa (voz, modelos, agentes) y proponer el cambio si algo es claramente mejor
category: productividad
---
# Novedades de tecnología

## When to use
El usuario pide «qué hay nuevo», «revisa si salió algo mejor» o pregunta por una pieza concreta (voz, transcripción, modelo, agente de código). Solo bajo demanda: nunca por iniciativa propia ni en una rutina.

## Steps
1. Mirar qué usa hoy: `settings list` para la voz, la transcripción y el cerebro; `docs/` del repositorio de Eurus para lo demás.
2. Buscar con `web_search` lo publicado en los últimos meses sobre cada pieza; leer la fuente original (repositorio, notas de versión, benchmark), no un resumen de terceros.
3. Quedarse solo con lo que cumple las reglas de la casa: corre en local o entra en la suscripción ya pagada, y cabe en este equipo. Lo demás se menciona en una línea como descartado y por qué.
4. Contar de viva voz como mucho tres novedades, una frase cada una; la lista con fuente y fecha, en pantalla.
5. Si algo es claramente mejor (medido, no prometido), ofrecer una tarea de código que lo pruebe contra la línea base (`scripts/baseline.py`) y abra un PR en borrador. Nunca publicar ni fusionar sin el sí del usuario.

## Pitfalls
- No dar por nueva una versión sin comprobar su fecha en la fuente.
- No proponer nada de pago aparte ni que suba datos del equipo.
- «Mejor» es una cifra comparada en este equipo; sin medir, es solo una candidata.

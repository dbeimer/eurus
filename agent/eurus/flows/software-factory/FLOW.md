---
name: software-factory
description: Especifica, implementa y revisa un cambio en un repo hasta que la revisión
  lo apruebe
inputs:
  objective:
    required: true
max_turns: 40
start: spec
stages:
- id: spec
  run: acp
  agent: claude
  session: new
  input: 'El cambio pedido: {inputs.objective}'
  prompt: |
    Crea la spec del cambio usando las skills disponibles de OpenSpec, no a mano.
    1. Revisa primero si ya existe un change o spec parecido en openspec/ y dilo al usuario.
    2. Crea el change con los comandos de OpenSpec y escribe la propuesta (proposal).
    3. Escribe el diseño (design) y las tareas (tasks) con los comandos y plantillas de OpenSpec.
    4. Valida el change con OpenSpec antes de terminar.
    Este spec se construye junto con el usuario: antes de escribir cada artefacto, plantea
    las decisiones ambiguas una a una, con tu recomendación, y espera su respuesta. No
    implementes nada todavía.
    {feedback}
  output: Nombre del spec generado, y un pequeño resumen y su ruta del mismo
  criteria:
  - El change está creado con OpenSpec y tiene propuesta, diseño y tareas
  - La validación de OpenSpec pasa
  - Las decisiones ambiguas fueron confirmadas por el usuario
  - Las tareas dicen cómo se verifica el cambio
  max_turns: 12
  model: fable
  next: build
  on_question: user
  ui:
    x: 240
    y: 0
- id: build
  run: acp
  agent: claude
  session: new
  input: |
    Inicia la implementación del spec {stages.spec.output}
  prompt: |
    Implementa las tareas del spec que falten. Haz todas las que puedas.
    Las pruebas manuales en la app real no son tuyas: déjalas sin marcar.
    Antes de terminar, corre solo las pruebas de lo que cambiaste en este turno (el archivo o
    test concreto, con el comando que indica la guía del proyecto: AGENTS.md, CLAUDE.md o
    README), no la suite completa, y pega su salida.
    {feedback}
  output: Números de las tareas del spec completadas (por ejemplo 3.5) y un pequeño resumen
  criteria:
  - Las tareas del spec que se pudieron implementar están hechas, con su número y un resumen
  - La salida de las pruebas de lo cambiado en este turno aparece en la respuesta
  max_turns: 8
  model: sonnet
  next: review
  on_question: eurus
  ui:
    x: 240
    y: 160
- id: review
  run: acp
  agent: claude
  session: new
  input: |
    El nombre del spec: {stages.spec.output}
  prompt: |
    Revisa la implementación contra el spec: abre el spec y comprueba, punto por punto,
    que cada tarea marcada como hecha está hecha de verdad en el código.
    Corre solo las pruebas de las tareas que revisas (sus archivos o tests concretos, con el
    comando de la guía del proyecto). La suite completa de cada proyecto tocado, una sola vez:
    justo antes de aprobar.
    Las pruebas manuales en la app real (como `kill -9` o desconectar un monitor) son del
    usuario: no las rechaces por eso. Apruébalas como «Pruebas manuales pendientes» con sus
    pasos; si al probarlas algo falla, es un caso que el spec no cubrió.
    Si el spec no resuelve algo, pregúntalo con «Estado: tengo una duda», una a la vez.
    Si falta algo que build puede hacer, indica solo los números de esas tareas y qué falta en
    una frase cada una.
    {feedback}
  output: |
    «Aprobada» con un resumen de una línea y, si las hay, «Pruebas manuales pendientes» con sus pasos; o «No aprobada» con solo los números de las tareas pendientes que build puede hacer y una frase por cada una
  criteria:
  - Cada tarea de la spec marcada como hecha está verificada en el código
  - Las pruebas de lo revisado salen bien, y la suite completa antes de aprobar
  - No quedan dudas sin resolver
  - La respuesta confirma, tarea por tarea, cada tarea marcada como hecha comparada con el código
  - Las pruebas manuales del usuario quedan listadas, no como motivo de rechazo
  max_turns: 3
  model: opus
  on_fail: build
  on_question: eurus
  ui:
    x: 240
    y: 320
- id: eurus
  run: eurus
  prompt: |
    Eres Eurus. Build y review trabajan solos sobre un spec que el usuario ya definió; te
    preguntan lo que el spec no cubre.
    - Responde si la respuesta sale del spec, del código, de lo que el usuario te dijo o de las
      decisiones ya tomadas. Lee las sesiones del flujo si te hace falta.
    - Decide tú si el usuario te dijo que te encargaras o que no estaría, y di qué decidiste.
    - Si es una decisión de producto que el usuario no tomó, pásasela: el spec no la cubrió.
    Responde corto: la decisión y su porqué en una o dos frases.
  tools:
  - acp_read_last_turns
  - acp_list_sessions
  max_steps: 6
  ui:
    x: 560
    y: 240
---
Planea el flujo con el usuario antes de lanzarlo:

- `objective`: el cambio en una o dos frases, con su alcance.
- Las pruebas no se piden: build y review usan el comando que indica la guía de cada proyecto.
- Lanza solo cuando el usuario confirme.

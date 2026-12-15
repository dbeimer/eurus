---
name: content-factory
description: "Arma el contenido de un video a partir de una idea: investigación, guion, escenas con imágenes y planos, y edición"
inputs:
  idea:
    required: true
max_turns: 40
start: research
stages:
- id: research
  run: acp
  agent: claude
  session: new
  input: 'La idea del video: {inputs.idea}'
  prompt: |
    Investiga la idea del video.
    1. Define el tema y el mensaje que se quiere transmitir.
    2. Valora la viabilidad: si la idea tiene buena acogida en internet, con búsqueda web.
    3. Reúne recursos propios de la carpeta de contenido (imágenes, referencias) y recursos de internet, y lista cuáles usar.
    Plantea las decisiones ambiguas una a una, con tu recomendación, y espera la respuesta del usuario.
    {feedback}
  output: "Tema, mensaje, veredicto de viabilidad y lista de recursos con su ruta o enlace"
  criteria:
  - El tema y el mensaje están definidos
  - La viabilidad está valorada con fuentes
  - Hay una lista de recursos propios e internet
  max_turns: 12
  model: fable
  next: script
  on_question: user
  ui:
    x: 240
    y: 0
- id: script
  run: acp
  agent: claude
  session: new
  input: 'La investigación: {stages.research.output}'
  prompt: |
    Escribe el guion del video a partir de la investigación.
    Divide el video en escenas, con texto hablado y duración estimada de cada una.
    Plantea las decisiones ambiguas una a una y espera la respuesta del usuario.
    {feedback}
  output: "Guion dividido en escenas, con texto y duración"
  criteria:
  - El guion tiene escenas con texto y duración
  max_turns: 12
  model: fable
  next: scenes
  on_question: user
  ui:
    x: 480
    y: 0
- id: scenes
  run: acp
  agent: claude
  session: new
  input: 'El guion: {stages.script.output}'
  prompt: |
    Para cada escena del guion, prepara las imágenes y los planos: qué se ve, encuadre y recurso a usar (propio o generado).
    {feedback}
  output: "Plano y recursos de cada escena"
  criteria:
  - Cada escena tiene plano y recursos
  max_turns: 12
  model: fable
  next: edit
  on_question: user
  ui:
    x: 720
    y: 0
- id: edit
  run: acp
  agent: claude
  session: new
  input: 'Las escenas: {stages.scenes.output}'
  prompt: |
    Prepara el armado del video: orden de escenas, música de fondo propuesta y transiciones.
    {feedback}
  output: "Plan de edición con orden, música y transiciones"
  criteria:
  - El plan de edición tiene orden, música y transiciones
  max_turns: 12
  model: fable
  ui:
    x: 960
    y: 0
---

Planea el flujo con el usuario antes de lanzarlo:

- `idea`: el tema del video en una o dos frases.
- Lee el tema y confirma el alcance antes de lanzar.
- Lanza solo cuando el usuario confirme.

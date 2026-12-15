---
name: goal
description: Trabaja en una sesión hasta cumplir una meta con criterios
inputs:
  objective: {required: true}
  criteria: {required: true, list: true}
max_turns: 40
start: work
stages:
  - id: work
    ui: {x: 240, y: 0}
    run: acp
    session: current
    input: |
      La meta: {inputs.objective}
      Los criterios que debe cumplir: {inputs.criteria}
    prompt: |
      [Meta] Avanza hacia la meta con el siguiente paso concreto.
      Si necesitas al usuario, dilo y detente.
    output: |
      Si crees que la meta está cumplida: la ruta de cada archivo entregado (el flujo lo lee
      del disco; no pegues su contenido) y lo que no está en archivos: salida de los comandos
      y fuentes con su URL. Si no, qué hiciste en este turno y qué falta.
    next: judge
  - id: judge
    ui: {x: 240, y: 240}
    run: judge
    input: "Lo que entregó work: {stages.work.output}"
    prompt: "{inputs.objective}"
    criteria: "{inputs.criteria}"
    output: El veredicto de cada criterio y de la salida de work, con su motivo
    on_fail: work
---
Planea la meta con el usuario:

- Resume el objetivo en una frase.
- Propón de 1 a 8 criterios verificables: cada uno debe poder comprobarse leyendo la
  respuesta del agente o corriendo un comando (tests, lint, un archivo que existe).
- Evita criterios vagos ("código limpio") o contradictorios.
- Lo que solo el usuario prueba a mano no es criterio.
- Lee los criterios al usuario y lanza solo cuando los confirme.

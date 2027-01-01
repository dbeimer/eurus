# cognee en la búsqueda de la memoria (en prueba)

[cognee](https://github.com/topoteretes/cognee) arma un grafo de datos y relaciones con un LLM y busca
en él. Aquí puede contestar `memory_search` en lugar del índice propio ([memory.md](memory.md)).
Viene apagado.

No sustituye los archivos: el archivo, las conversaciones y las notas siguen siendo Markdown, y el
grafo sale de ellos. `USER.md` y `MEMORY.md` van enteros en el prompt, no se buscan, y quedan igual.

## Probarlo

Las dos comparaciones miden lo mismo: Eurus hoy, Eurus devolviendo más recuerdos y cognee. Se corren
desde `agent/`, con la `EURUS_ANTHROPIC_API_KEY` de tu `.env`. La primera vez instalan cognee
(1,4 GB).

1. Con textos inventados, que gasta unos centavos de Claude Haiku:

   ```bash
   uv run python evals/memory_search/compare.py
   ```

2. Con tus conversaciones, tu archivo, tus notas y tus proyectos:

   ```bash
   uv run python evals/memory_search/compare.py --real
   ```

   Lo tuyo solo se lee: trabaja sobre una copia en `storage/compare`, que git ignora. Pregunta en la
   terminal antes de cada envío a la API de Anthropic, y con «n» no sale nada:

   | Pregunta | Qué se envía |
   |---|---|
   | Escribir las preguntas | 30 fragmentos tuyos al azar (`--questions`) |
   | Medir el costo real | Los 20 textos más nuevos, enteros |
   | El resto | Todo lo copiado, con su costo y tiempo ya medidos |

   Para enviar menos: `--only memory` (archivo y conversaciones), `--only notes`, `--days 90` o
   `--only-index`, que no usa cognee. Si lo cortas, al repetir no se paga otra vez lo ya guardado.

   Lo que imprime son solo cifras; las preguntas y los textos hallados quedan en `storage/compare`.
   Borra esa carpeta al terminar.

Las preguntas se guardan en `storage/compare/questions.yaml`, y ahí añades las tuyas. No valen igual:

- **A mano:** son las que deciden. Con unas 10 que de verdad harías se ve más que con las otras 30;
  incluye datos que cambiaron y respuestas que unen dos notas.
- **De Claude:** sirven para comparar en cantidad, pero salen de un solo fragmento. No prueban lo que
  cognee hace mejor, unir datos y notar cuál venció.

Para usar cognee en tus conversaciones, en `config.yaml`, y vuelve a conectar:

```yaml
cognee:
  use: [memory, notes]
```

`memory` es el archivo y las conversaciones; `notes`, las notas y los proyectos. Lo guardado se
procesa en segundo plano; hasta entonces, y si cognee falla o tarda más de 2 segundos, contesta el
índice propio. También lo que lleva fechas, porque cognee no filtra por ellas sin un LLM.

Para dejarlo: `use: []` y borra `storage/cognee`.

## Qué sale de tu computadora

Cada texto guardado va a la API de Anthropic para extraer sus datos: con `notes`, toda la bóveda. La
búsqueda no llama a ningún LLM. cognee envía telemetría de serie; Eurus la apaga.

Al borrar algo deja de salir en las búsquedas, pero su texto sigue en los archivos de
`storage/cognee` hasta que borras la carpeta. El índice propio sí lo borra del disco.

## Lo medido

El 1-1-2027, en Linux con 4 núcleos: 86 textos inventados y 64 preguntas en español
(`evals/memory_search/corpus.json`). Cuenta si la respuesta está en el texto que recibe el modelo.

| | Índice propio | Índice propio, más fragmentos | cognee |
|---|---|---|---|
| Significado (20) | 7 | 14 | 15 |
| Nombre exacto (15) | 14 | 15 | 15 |
| Dos saltos (12) | 5 | 8 | 9 |
| Dato que cambió (7) | 5 | 6 | 6 |
| Notas y proyectos (10) | 10 | 10 | 10 |
| **Total (64)** | **41** | **53** | **55** |
| Aciertos con 900 textos más | 34 | 43 | 48 |
| Texto que recibe el modelo | 1180 caracteres | 1690 | 2900 |
| Por búsqueda | 12 ms | 10 ms | 460 a 680 ms |
| Guardar los 86 textos | 0,1 s | 0,1 s | 54 s más el LLM |
| Memoria RAM | la de Eurus | la de Eurus | 700 MB más |
| Costo por texto guardado | 0 | 0 | unos 0,0003 USD |

«Más fragmentos» es el índice de hoy devolviendo 8 de la memoria y 7 de las notas, no 3 y 4. La fila
de 900 textos más se midió antes de la integración, con unos 2100 caracteres de cognee.

Lo que cognee hace y el índice no: cuando dos datos se contradicen, dice cuál vale ahora. Cuesta otra
llamada al LLM cada vez que se guarda.

Son cifras a favor de cognee y no las de una Mac:

- Los grafos no los extrajo Claude Haiku: se escribieron aparte, más limpios de lo que saldrán.
- Los vectores eran palabras en español, iguales para los dos, no los de `multilingual-e5-small`.
- El costo sale de contar 4 caracteres por token, a 0,10 y 0,50 USD por millón.
- No se probó la API real de Anthropic ni una conversación de voz. En tu Mac, `compare.py` usa la
  API real y los vectores de Eurus.

## Por qué va en su propio proceso

Instalado con Eurus, pasa de 105 a 213 paquetes y baja de versión `huggingface-hub`, `tokenizers`,
`onnxruntime` y `websockets`. Con `uv run --script` tiene su entorno (`cognee_worker.py`) y habla
con Eurus por una línea JSON por pedido.

cognee no dice de qué conversación sale cada dato más que al principio de ella, así que abrirla
entera con `conversation` es más difícil que con el índice propio.

# Visor de PDF por voz

El cliente de escritorio muestra el PDF y Eurus lo acompaña: lo abre, navega, busca, sabe qué
página ve el usuario y qué texto ha marcado. Los comentarios y correcciones viven en un archivo
junto al documento que leen el visor, Eurus y los agentes de código. Solo se activa
cuando el cliente declara el tipo `pdf` en `content.show` (`metadata.supportedTypes`); sin él, la
guía manda los PDF a un agente de código como antes.

## Flujo

| El usuario dice | Eurus usa |
|---|---|
| "ábreme el informe" | `client_content_show` con `type: "pdf"` y `path`. Responde `{page, resumed}`; si retoma, lo dice. |
| "ve a la página 12" | `client_content_update` con `page`. Fuera de rango: `page_out_of_range` con `pageCount`. |
| "busca penalización", "la siguiente" | `client_content_update` con `find`. Sin mayúsculas ni acentos, desde la página siguiente, con vuelta al inicio. El visor resalta en amarillo las coincidencias de esa página. Responde `{page, matches, snippet}` o `not_found`; `snippet` es el texto alrededor de la primera. |
| "¿hay algo sobre plazos?" | `find` de un término, lee el `snippet` y marca el pasaje con `client_content_update` + `highlight` (cita exacta corta) y `page`. El visor lo resalta en azul y lo centra. Responde `{page}` o `not_found`. Un clic en el PDF borra las marcas. |
| "léeme esto desde aquí" | `reading start` con la ruta del PDF abierto. El lector pide el texto página a página al visor (`readContentText`, RPC interno que no es herramienta del modelo), lo lee con la voz de lectura y resalta la frase que suena con `highlight`, pasando de página. Ver [reading.md](reading.md). |
| "¿qué quiere decir esto?" | `client_editor_get_context`. Devuelve `language: "pdf"` y `editor` con `page`, `pageCount`, `selectedText` (nulo sin selección), `truncated`, `selection` (`{page, anchor}` listo para comentar), `images` de la página visible y `activeComment`. Solo se consulta si el turno trata del documento. |
| "comenta que hay que verificarlo" | `pdf_comments add` con `path`, el `page` y el `anchor` de `selection`, `text` y `author: "user"`. |
| "esto debería decir 5 meses" | `add` con `kind: "correction"` y `proposal: "5 meses"`. |
| "cambia la primera imagen por una mejor" | `add` con `kind: "correction"`, `anchor: {"type":"image","index":1}` sacado de `images` y `author: "assistant"`. |
| "responde que ya lo hablé", "resuélvelo" | `reply` o `set_status` sobre `activeComment`. |
| "¿qué comentarios hay?" | `list`, con `status: "open"` para ver solo los pendientes. |
| "exporta los comentarios al escritorio" | `export` con `to`, que escribe un informe Markdown; si el archivo existe, pregunta antes de `overwrite`. |
| "aplica las correcciones abiertas" | Eurus no edita el PDF: delega en un agente de código con la ruta del PDF, la del `.comments.json`, los ids y las reglas de `PDF_EDIT_DELEGATION`. |

## Comentarios

Cada PDF tiene sus comentarios en `<nombre>.comments.json`, junto al documento. Lo escriben `pdf_comments` en Eurus (`eurus/tools/pdf_comments_tool.py`), el visor y los agentes de código. Se crea con el primer comentario.

```json
{
  "version": 1,
  "pdf": "informe.pdf",
  "about": "Comentarios del visor de Eurus. Para aplicar una corrección: …",
  "lastId": 4,
  "comments": [
    {
      "id": "c4", "kind": "correction", "status": "open", "page": 7,
      "anchor": { "type": "text", "quote": "dura 4 meses", "prefix": "La implementación ", "suffix": " desde la firma" },
      "proposal": "dura 5 meses",
      "thread": [{ "author": "user", "at": "2026-11-12T14:10:00", "text": "El cliente pidió margen." }]
    }
  ]
}
```

- **Tipos:** `comment` es una observación; `correction` lleva además una `proposal`.
- **Estados:** `open`, `applied` y `resolved`.
- **Ids:** `c1`, `c2`… `lastId` evita reutilizar un id después de borrar.
- **Hilo:** cada entrada lleva `author` (`user`, `assistant` o `agent`, con `name` opcional), `at` y `text`. Solo se añade al final.
- **Anclas:**
  - `text`: cita más contexto antes y después.
  - `image`: su orden en la página, de arriba abajo y de izquierda a derecha. Las imágenes de menos del 2 % del área no cuentan.
  - `region`: `rect` en fracciones de página, `text`, o ambos.
- **Al cambiar el PDF**, el visor reubica cada ancla:
  - El texto se busca por cita y contexto en todo el documento y gana el que mejor encaja, empezando por la última página conocida.
  - Si una corrección abierta ya no encuentra su cita pero sí su propuesta, se muestra como *parece aplicada*, en verde.
  - Lo que no encuentra queda *sin ubicar* en el panel, sin borrarse.
- **Escritura:** se relee el archivo, se escribe un `.tmp` y se renombra. Un JSON inválido no se sobrescribe: hay que arreglarlo a mano.

**En el visor:**
- Seleccionar texto muestra el botón "Comentar".
- Alt + arrastrar marca una región y Alt + clic selecciona una imagen.
- Un clic en un comentario abre su hilo en el panel, que también se abre con el botón de la cabecera.
- Si el PDF o el archivo de comentarios cambian en disco, el visor se actualiza solo y conserva la página.

**Colores:**

| Tipo o estado | Color |
|---|---|
| Comentario abierto | Amarillo |
| Corrección abierta | Rojo con tachado |
| Aplicada, o *parece aplicada* | Verde |
| Resuelta | Gris |

**Agentes de código:** reciben las reglas de `PDF_EDIT_DELEGATION` (`eurus/agent/guidance.py`), que el campo `about` del archivo repite:
- guardar `<nombre>.orig.pdf` antes de la primera edición;
- responder en el hilo con lo que cambiaron;
- marcar `applied` solo lo aplicado.

## Límites

- La selección se recorta a 4 000 caracteres en el cliente; `truncated` avisa a Eurus.
- Un PDF escaneado no tiene texto seleccionable: Eurus ofrece `look_at_screen` o un agente de código.
- `highlight` marca la primera aparición de la cita en la página; no cruza páginas.
- Los gráficos vectoriales (logotipos dibujados con trazos) no cuentan como imágenes: se comentan con una región.
- Si una herramienta reescribe el PDF y cambia el orden de las imágenes, un ancla de imagen puede apuntar a otra imagen.
- Las notas `.notes.md` de la versión anterior no se migran.
- Lectura en voz alta: cabeceras, pies y números de página se leen como texto; una página escaneada no se puede leer; una página con más de 15 KiB de texto no cabe en el RPC.
- Fuera de alcance: texto completo de página para el modelo, OCR y exportar como anotaciones nativas del PDF.

## Contexto `pdf`

Desde `add-tool-contexts`, `pdf_comments` y `reading` solo se publican con el contexto `pdf`
activo, que entra al abrir un PDF con `client_content_show` (`type: "pdf"`) y sigue a las
ventanas PDF abiertas (`windows.pdf`, ver [windows.md](windows.md)): cerrar a mano el último PDF
lo libera en el turno siguiente. Mientras está activo, `client_content_close_by_source` queda
excluida. Un PDF se cierra con `client_window` (`close`) (la retirada `client_content_close` hacía
lo mismo). Ver [tool-contexts](tool-contexts.md).

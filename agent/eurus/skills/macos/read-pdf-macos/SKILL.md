---
name: read-pdf-macos
description: Extraer texto de un PDF local en macOS con PDFKit sin instalar librerías de Python.
category: macos
---
# Leer PDF en macOS
## When to use
Cuando se necesite leer texto de un PDF local y no haya una herramienta dedicada disponible. Preferir una herramienta específica de PDF si existe.
## Steps
1. Confirmar la ruta del PDF con `ls -l`.
2. Usar PDFKit mediante JavaScript for Automation; sustituir la ruta relativa al home:
```sh
/usr/bin/osascript -l JavaScript -e 'ObjC.import("PDFKit"); ObjC.import("Foundation"); var p = $.NSHomeDirectory().stringByAppendingPathComponent("Downloads/Desiderata Poem.pdf"); var d = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(p)); if (!d) throw Error("No se pudo abrir el PDF"); ObjC.unwrap(d.string);'
```
3. Si la salida se trunca, extraer páginas individuales con `ObjC.unwrap(d.pageAtIndex(0).string)` (índice desde cero), o fragmentos del texto; no afirmar haber leído partes truncadas.
## Pitfalls / Verify
- Verificar que el texto extraído corresponde al documento solicitado.
- Un PDF escaneado puede no tener texto; en ese caso hace falta OCR.
- `mdls` puede devolver contenido nulo aun cuando PDFKit pueda extraerlo.
- En el entorno probado no estaban disponibles pdftotext, pypdf, fitz ni pdfplumber; Swift agotó el tiempo, pero osascript con PDFKit funcionó.
- No instalar dependencias ni modificar el PDF para esta lectura.

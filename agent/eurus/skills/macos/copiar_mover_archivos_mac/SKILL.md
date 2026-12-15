---
name: copiar_mover_archivos_mac
description: Copiar o mover archivos en macOS usando comandos de terminal
category: macos
---
# Copiar y mover archivos en macOS

## Cuándo usar
Usa esta skill cuando necesites copiar o mover archivos o carpetas en macOS mediante comandos de terminal, como `cp` y `mv`.

## Pasos
1. Para copiar un archivo o carpeta, usa `cp`:
   ```bash
   cp origen destino
   ```
   - Ejemplo para copiar un archivo al directorio `~/Backup`:
     ```bash
     cp ~/Desktop/archivo.txt ~/Backup/
     ```
   - Para copiar una carpeta y su contenido, usa la opción `-R`:
     ```bash
     cp -R ~/Desktop/carpeta ~/Backup/
     ```

2. Para mover un archivo o carpeta, usa `mv`:
   ```bash
   mv origen destino
   ```
   - Ejemplo para mover un archivo al directorio `~/Backup`:
     ```bash
     mv ~/Desktop/archivo.txt ~/Backup/
     ```

## Verificaciones y consejos
- Asegúrate de que las rutas de origen y destino existan.
- Ten cuidado al sobrescribir archivos en el destino, ya que `cp` y `mv` no piden confirmación por defecto.
- Usa comillas si las rutas tienen espacios, por ejemplo:
  ```bash
  mv "~/Mi Carpeta/origen.txt" "~/Mi Carpeta/destino.txt"
  ```
- Para ver más opciones, consulta:
  ```bash
  man cp
  man mv
  ```
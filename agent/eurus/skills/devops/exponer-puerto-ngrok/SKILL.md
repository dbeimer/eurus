---
name: exponer-puerto-ngrok
description: Exponer un puerto local con una dirección pública usando ngrok, sin crear archivos
category: devops
---
# Exponer un puerto local con ngrok

## When to use
Cuando el usuario pide una dirección pública para un proyecto local, por ejemplo para probar desde otro dispositivo o un servicio externo.

## Steps
1. Confirmar con el usuario, o con la configuración del proyecto, cuál es el puerto local a exponer.
2. Arrancar ngrok en segundo plano sobre ese puerto, con el comando ngrok http seguido del puerto.
3. Leer la dirección pública en el panel local de ngrok (localhost, puerto 4040), en su API de túneles.
4. Mostrar la dirección en una ventana de texto, no en voz, y no crear ningún archivo.

## Pitfalls
- No guardar la dirección en archivos del Escritorio ni del proyecto, salvo que el usuario lo pida.
- ngrok está instalado en Homebrew; si el panel 4040 no responde, esperar unos segundos y reintentar.
- La dirección cambia cada vez que se reinicia el túnel.

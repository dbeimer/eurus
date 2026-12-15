---
name: extraer_audio_personaje
description: Extraer el audio de un personaje concreto de un video (transcribir con Whisper, asignar tramos a personajes con el agente y cortar por tiempos)
category: macos
---
# Extraer audio de un personaje

## When to use
Cuando el usuario quiere separar los diálogos de uno o varios personajes de un video o audio (por ejemplo, las líneas de J.A.R.V.I.S. en una escena).

## Steps
1. Obtener el audio del video y separar la voz de la música si hace falta.
2. Transcribir con Whisper y guardar la transcripción con tiempos (inicio y fin de cada frase).
3. Usar el mismo agente de código que transcribió para leer la transcripción y asignar cada tramo a un personaje (con sus tiempos).
4. Con esos tiempos, cortar el audio: un archivo por personaje o por tramo.
5. Unir los cortes de un mismo personaje si se quiere un solo archivo, y normalizar el volumen (unos -16 LUFS) si se pide.
6. Dejar el original intacto; todos los resultados van en una carpeta aparte.

## Pitfalls
- No es diarización estricta: el agente asigna personajes leyendo la transcripción, no por voz. Sirve para extraer audio, pero conviene revisar los cortes.
- Usar el mismo agente para transcribir y asignar personajes, porque ya tiene el contexto.
- Lo que no funcionó: pasos de prueba sueltos. Seguir solo el flujo de arriba.
- Verificar que los cortes empiezan y terminan en el punto correcto escuchando un tramo.

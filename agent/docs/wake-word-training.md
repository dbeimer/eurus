# Entrenar `eurus.onnx`

Guía de principio a fin para entrenar el modelo de la palabra «Eurus» en Google Colab, traerlo
al proyecto y calibrarlo con tu voz. Contexto general en [wake-word.md](wake-word.md).

El modelo es **opcional**: sin él Eurus ya despierta cuando la transcripción empieza o termina
con «Eurus». El modelo acústico solo añade un filtro contra transcripciones erróneas.

**Por qué en Colab:** el notebook descarga ~16 GB de audio negativo precalculado y genera miles
de clips (~25 GB en total) y entrena mucho más rápido con GPU. En Colab el disco y una GPU T4
salen gratis; en un M1 con poco disco no es viable. Aquí solo se hacen la prueba final y la
calibración, que únicamente necesitan el `.onnx` (unos 200 KB).

Tiempo estimado: ~1–1,5 h en Colab, casi todo esperando.

## Resumen

1. Abrir el notebook oficial en Colab con GPU T4.
2. Instalar dependencias, quitando las que no hacen falta.
3. Escuchar grafías inglesas de «Eurus» y elegir las que suenan bien.
4. (Opcional) Grabar tu voz para añadirla a los positivos.
5. Configurar y entrenar.
6. Descargar `eurus.onnx` y copiarlo al proyecto.
7. Probar con 20 grabaciones tuyas y 10 min de conversación ajena; fijar `threshold`.
8. Anotar parámetros y resultados en `wake-word.md`.

## 1. Abrir el notebook

1. Abre
   <https://colab.research.google.com/github/dscripka/openWakeWord/blob/main/notebooks/automatic_model_training.ipynb>.
2. **Entorno de ejecución → Cambiar tipo de entorno → GPU T4**. Guarda.
3. Crea una celda al principio y ejecútala para confirmar la GPU y la versión de Python:

   ```
   !python --version && nvidia-smi --query-gpu=name --format=csv
   ```

Colab borra todo al cerrar la sesión o tras un rato inactivo: descarga el modelo en cuanto
termine (paso 6).

## 2. Instalar

En la celda de instalación (debajo de «Environment Setup»), en la línea larga de
`pip install`, **borra** estos tres paquetes y ejecuta la celda:

```
tensorflow-cpu==2.8.1 tensorflow_probability==0.16.0 onnx_tf==1.10.0
```

Solo sirven para exportar a `.tflite`; Eurus usa `.onnx`. Además esas versiones no tienen
paquetes para el Python actual de Colab y, si una falla, pip no instala ninguna de la línea.

Si falla `piper-phonemize`, cámbialo por `piper-phonemize-cross` (fork con paquetes para Python
reciente; sin probar aquí). Si fallan otras versiones fijadas, quita la versión (`==x.y.z`) del
paquete que falle y repite.

Después ejecuta, en orden, las celdas de imports y de **Download Data** (respuestas de sala,
AudioSet/FMA y los dos `.npy` de features). En la de FMA puedes subir `n_hours = 1` a `3` para
más variedad de música de fondo.

## 3. Elegir la grafía

El generador de voces (Piper, `en_US-libritts_r-medium`) solo habla inglés: «eurus» lo
pronunciaría «YÚ-rus». Hay que escribirlo como lo leería un angloparlante para que suene a
«ÉU-rus». Añade esta celda y ejecútala:

```python
import sys, IPython.display as ipd

sys.path.insert(0, "piper-sample-generator/")
from generate_samples import generate_samples

candidates = ["eh-oo-roos", "ay oo roose", "eyoo roos", "eh oo rus", "eurus"]
for i, text in enumerate(candidates):
    generate_samples(
        text=[text],
        max_samples=3,
        output_dir="./spelling_test",
        file_names=[f"{i}_a.wav", f"{i}_b.wav", f"{i}_c.wav"],
        model="piper-sample-generator/models/en_US-libritts_r-medium.pt",
        batch_size=1,
        auto_reduce_batch_size=True,
    )
    print(i, text)
    for s in "abc":
        ipd.display(ipd.Audio(f"./spelling_test/{i}_{s}.wav"))
```

Cada grafía sale con tres voces. Quédate con **2–3** que suenen a «ÉU-rus» (la «e» y la «u»
juntas, «r» simple, acento en la primera sílaba). Si ninguna convence, edita `candidates` y
repite. Anota las elegidas: van en `target_phrase` en el paso 5.

## 4. (Opcional) Añadir tu voz

Los positivos son voces sintéticas en inglés. Si al probar (paso 7) detecta menos de 18 de 20,
vuelve aquí: añadir grabaciones reales suele ser lo que más mejora el acierto. No está en el
notebook; el script de entrenamiento lee todos los WAV de la carpeta de positivos al aumentar,
así que basta con copiarlos ahí antes del paso de *augment*.

Graba en el Mac 30–50 «Eurus» variando tono, volumen, distancia y frases («Eurus», «oye
Eurus», «¿Eurus?»). Con `sox` (está en Homebrew), 2 s por toma, 16 kHz mono:

```bash
mkdir -p storage/wakeword-tests/train && cd storage/wakeword-tests/train
for i in $(seq -w 1 40); do
  read -r "?Toma $i: pulsa Enter y di «Eurus»"
  rec -q -r 16000 -c 1 -b 16 "eurus_$i.wav" trim 0 2
done
```

Sube la carpeta a Colab (icono de carpeta a la izquierda → subir) y, **después** del paso
`--generate_clips` y **antes** de `--augment_clips`, cópialos (con `output_dir` y `model_name`
del paso 5):

```
!cp /content/train/*.wav my_custom_model/eurus/positive_train/
```

Para que pesen más que los sintéticos, cópialos varias veces con otro nombre (p. ej. 20
copias = 800 clips). Estas grabaciones son personales: quedan en `storage/`, que no se versiona.

## 5. Configurar y entrenar

Sustituye la celda que edita `config` (la que pone `config["target_phrase"] = ["hey sebastian"]`)
por esta, con tus grafías del paso 3:

```python
config["target_phrase"] = ["eh-oo-roos", "eyoo roos"]  # las grafías elegidas en el paso 3
config["model_name"] = "eurus"  # así el archivo sale como eurus.onnx
# Palabras parecidas que NO deben despertar (euros, ¿eres?, nuestros…), en grafía inglesa.
# El script ya añade por su cuenta frases fonéticamente parecidas a target_phrase.
config["custom_negative_phrases"] = ["eh-oo-ros", "eh-res", "noo-es-tros", "oo-roos", "eh-oo-ro"]
config["n_samples"] = 10000  # el notebook trae 1000; más = mejor modelo, más tiempo
config["n_samples_val"] = 2000
config["steps"] = 25000
config["target_accuracy"] = 0.6
config["target_recall"] = 0.25

config["background_paths"] = ["./audioset_16k", "./fma"]
config["false_positive_validation_data_path"] = "validation_set_features.npy"
config["feature_data_files"] = {
    "ACAV100M_sample": "openwakeword_features_ACAV100M_2000_hrs_16bit.npy"
}

with open("my_model.yaml", "w") as file:
    yaml.dump(config, file)
```

Ejecuta los tres pasos del notebook en orden:

| Paso | Comando | Tiempo aprox. (T4) |
| --- | --- | --- |
| Generar clips | `train.py --training_config my_model.yaml --generate_clips` | 20–40 min con 10 000 |
| (Opcional) Copiar tu voz | ver paso 4 | — |
| Aumentar | `train.py --training_config my_model.yaml --augment_clips` | 10–20 min |
| Entrenar | `train.py --training_config my_model.yaml --train_model` | 20–40 min |

Si la generación se corta, vuelve a ejecutarla: continúa donde iba. Al final el script intenta
convertir a `.tflite` y fallará sin TensorFlow: es esperado, el `.onnx` ya está guardado antes.
**No ejecutes** la celda opcional de conversión a TFLite.

Antes de descargar, apunta de la salida del entrenamiento la precisión, el *recall* y los falsos
positivos por hora de validación: van a `wake-word.md`.

## 6. Descargar y copiar al proyecto

En Colab:

```python
from google.colab import files

files.download("my_custom_model/eurus.onnx")
```

En el Mac, desde `eurus-agent/`:

```bash
mkdir -p storage/models/wakeword
mv ~/Downloads/eurus.onnx storage/models/wakeword/eurus.onnx
uv pip install --python .venv/bin/python -r requirements-wakeword.txt  # si no está instalado
```

## 7. Probar y fijar `threshold`

Objetivo (tarea 6.1): **≥ 18 de 20** pronunciaciones reales detectadas y **≤ 1** falso positivo
en 10 min de conversación ajena.

### 7.1 Grabaciones de prueba

Graba 20 tomas nuevas (no las del paso 4) en condiciones normales: a tu distancia habitual del
micro, algunas en frase («Eurus, ¿qué hora es?»), alguna bajita:

```bash
mkdir -p storage/wakeword-tests/positive && cd storage/wakeword-tests/positive
for i in $(seq -w 1 20); do
  read -r "?Toma $i: pulsa Enter y habla"
  rec -q -r 16000 -c 1 -b 16 "test_$i.wav" trim 0 3
done
cd ../../..
```

Y 10 min de conversación ajena (un pódcast o vídeo en español sonando por los altavoces, o una
charla real sin decir «Eurus»):

```bash
mkdir -p storage/wakeword-tests/negative
rec -r 16000 -c 1 -b 16 storage/wakeword-tests/negative/talk.wav trim 0 10:00
```

### 7.2 Puntuar

Desde `eurus-agent/`:

```bash
.venv/bin/python - <<'EOF'
from pathlib import Path
from openwakeword.model import Model

base = "storage/models/wakeword"
model = Model(wakeword_models=[f"{base}/eurus.onnx"], inference_framework="onnx",
              melspec_model_path=f"{base}/melspectrogram.onnx",
              embedding_model_path=f"{base}/embedding_model.onnx")
tests = Path("storage/wakeword-tests")
for wav in sorted((tests / "positive").glob("*.wav")):
    print(f"{wav.name}: {max(p['eurus'] for p in model.predict_clip(str(wav))):.2f}")
    model.reset()
for wav in sorted((tests / "negative").glob("*.wav")):
    scores = [p["eurus"] for p in model.predict_clip(str(wav))]
    model.reset()
    for t in (0.3, 0.4, 0.5, 0.6, 0.7):
        # bloques de 80 ms; las detecciones a menos de 1 s cuentan como una (como el detector)
        hits, quiet = 0, -1
        for i, s in enumerate(scores):
            if s >= t and i >= quiet:
                hits, quiet = hits + 1, i + 13
        print(f"{wav.name} umbral {t}: {hits} falsos positivos")
EOF
```

Elige el `threshold` más alto que siga detectando ≥ 18 de las 20 positivas, y comprueba que con
él los falsos positivos son ≤ 1. Ponlo en `eurus/config/config.yaml`
(`pipeline.wake_word.threshold`).

- Si ningún umbral cumple ambas cosas: vuelve al paso 4 (tu voz) o sube `n_samples`, añade
  negativos parecidos en `custom_negative_phrases` y reentrena.
- Recuerda que el detector solo abre la ventana: la transcripción tiene que contener «Eurus»
  para despertar, así que un falso positivo acústico casi nunca despierta a Eurus. Por eso el
  umbral puede ser algo permisivo.

### 7.3 En la app

Con `uv run eurus dev` y `pnpm tauri dev` (en `eurus-tauri/`), mira las puntuaciones en vivo:

```bash
tail -f storage/logs/eurus.log | grep "Wake word"
```

El log del archivo siempre guarda `DEBUG`; salen las puntuaciones desde la mitad del umbral.
Al arrancar debe aparecer `Wake word | model=… threshold=…` y el cubo atenuado con «Dormido».
Luego sigue la prueba manual (tarea 5.3) de [wake-word.md](wake-word.md#prueba-manual).

## 8. Anotar

En [wake-word.md](wake-word.md#obtener-eurusonnx), sustituye el «Pendiente» por:

- Grafías de `target_phrase` y `custom_negative_phrases` usadas.
- `n_samples`, `n_samples_val`, `steps`, y si se añadió voz real (cuántas tomas y copias).
- Métricas del entrenamiento (precisión, recall, falsos positivos/h).
- Puntuaciones de las 20 tomas, falsos positivos por umbral y el `threshold` elegido.

Después marca la tarea 6.1 en `openspec/changes/add-wake-word-detection/tasks.md` (en la raíz
del workspace).

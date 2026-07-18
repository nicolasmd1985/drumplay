# DrumPlay 🥁

**DrumPlay** es una plataforma interactiva de aprendizaje y práctica para batería electrónica, específicamente pre-mapeada y optimizada para la **Alesis Nitro Mesh** (estándar General MIDI).

Esta aplicación destaca por su sistema de **pentagrama doble paralelo** que permite comparar de forma visual e intuitiva la partitura oficial con la transcripción directa del audio en tiempo real:
1. **Pentagrama Superior (Cian):** Partitura oficial verificada (de MIDI local o extraída de la base de datos abierta de Songsterr).
2. **Pentagrama Inferior (Naranja):** Transcripción directa de transitorios físicos del archivo de audio MP3/WAV mediante procesamiento digital de señales (DSP).

---

## 🛠️ Requisitos Previos

Antes de ejecutar la aplicación, asegúrate de tener instalado en tu sistema:

1. **Python 3.10 o superior** (para ejecutar el servidor backend).
2. **FFmpeg** (indispensable para el procesamiento de audio con `librosa`, `pydub` y `demucs`):
   * En Linux (Ubuntu/Debian): `sudo apt install ffmpeg`
   * En macOS: `brew install ffmpeg`
   * En Windows: Descárgalo desde el sitio oficial y agrégalo al `PATH` del sistema.
3. **Navegador Web compatible con Web MIDI API** (Google Chrome, Microsoft Edge u Opera). *Nota: Firefox no soporta Web MIDI de forma nativa.*

---

## 🚀 Instalación y Configuración

### 1. Clonar o acceder al directorio del proyecto
```bash
cd /home/nicolas/Development/DrumPlay
```

### 2. Configurar el Entorno Virtual de Python (Backend)
El proyecto ya cuenta con un directorio `venv`. Para usarlo e instalar las dependencias:

```bash
# 1. Activar el entorno virtual
source venv/bin/activate

# 2. Instalar o actualizar las dependencias
pip install -r backend/requirements.txt
```

---

## 🏃 Cómo Ejecutar la Aplicación

Para ejecutar DrumPlay, necesitas iniciar tanto el **Servidor Backend** (API de procesamiento de canciones) como un **Servidor Estático** para la interfaz web (Frontend).

### Paso 1: Iniciar el Servidor Backend
En una terminal con el entorno virtual activo:

```bash
source venv/bin/activate
python backend/server.py
```
El servidor backend iniciará en **`http://localhost:5000`**.

### Paso 2: Iniciar el Servidor Frontend
Dado que el frontend está desarrollado con tecnologías web estándar (HTML, CSS, JS), es necesario servirlo sobre HTTP para evitar restricciones de CORS y permitir el correcto funcionamiento de Web MIDI.

Abre una nueva terminal en el directorio raíz del proyecto y ejecuta:

```bash
python3 -m http.server 8000
```
La interfaz web estará disponible en **`http://localhost:8000`**.

### Paso 3: Abrir la Aplicación
1. Abre tu navegador web (preferiblemente **Google Chrome**).
2. Ve a la dirección: **`http://localhost:8000`**.
3. Asegúrate de conectar tu batería **Alesis Nitro Mesh** mediante USB a tu ordenador antes o después de abrir la página. El navegador detectará el dispositivo MIDI automáticamente.

---

## 🎛️ Características Principales y Uso

* **Cargar una Canción:** Puedes subir archivos `.mp3`, `.wav` o partituras pre-procesadas en formato `.json` a través del botón **"Cargar Canción"**. El sistema ejecutará el flujo de separación de instrumentos (Meta AI Demucs), alineación matemática mediante correlación cruzada y transcripción DSP en el backend.
* **Control de Velocidad:** Puedes ralentizar la canción al 50%, 75% o 90% para practicar secciones complejas sin alterar el tono (*pitch-preserved time stretching*).
* **Calibración de Sincro / Offset:** Ajusta el retraso de audio para compensar la latencia de tus auriculares/altavoces con los botones de offset o el deslizador en vivo.
* **Modo Espera (Wait Mode):** La reproducción se detendrá de forma inteligente en cada nota hasta que golpees el pad correcto de tu batería.
* **Bucle (Loop):** Selecciona regiones específicas para repetir infinitamente tus prácticas.
* **Metrónomo:** Activa el metrónomo click-track integrado de alta precisión.
* **Kit Virtual Interactiva:** Un kit de batería top-down vectorizado te guiará iluminando los pads en tiempo real antes de cada golpe.
* **Partitura PAS Tradicional:** Opcionalmente, puedes desplegar la partitura clásica en notación estándar PAS (estilo libro en papel) para practicar lectura formal.

---

## 📁 Estructura del Código del Proyecto

* **[index.html](file:///home/nicolas/Development/DrumPlay/index.html):** Estructura principal de la interfaz web.
* **`js/`:** Lógica cliente-side.
  * **[app.js](file:///home/nicolas/Development/DrumPlay/js/app.js):** Coordinador de la aplicación.
  * **[audio.js](file:///home/nicolas/Development/DrumPlay/js/audio.js):** Manejador de la API Web Audio (reproductor, timestretch, metrónomo).
  * **[midi.js](file:///home/nicolas/Development/DrumPlay/js/midi.js):** Controlador Web MIDI (recepción de golpes físicos de Alesis).
  * **[score.js](file:///home/nicolas/Development/DrumPlay/js/score.js):** Motor del juego y renderizador de los dos pentagramas en Canvas.
  * **[drumkit.js](file:///home/nicolas/Development/DrumPlay/js/drumkit.js):** Renderizador del kit SVG y guías visuales de luz.
  * **[traditional_score.js](file:///home/nicolas/Development/DrumPlay/js/traditional_score.js):** Generador dinámico de partitura tradicional PAS.
* **`backend/`:** Lógica del servidor y DSP.
  * **[server.py](file:///home/nicolas/Development/DrumPlay/backend/server.py):** Servidor Flask con los endpoints REST.
  * **[process_song.py](file:///home/nicolas/Development/DrumPlay/backend/process_song.py):** Parser de MIDI y orquestador del pipeline (incluye Demucs).
  * **[percussion_dsp_transcriber.py](file:///home/nicolas/Development/DrumPlay/backend/percussion_dsp_transcriber.py):** Transcriptor espectral multibanda de transitorios de audio.
  * **[cross_correlation_sync.py](file:///home/nicolas/Development/DrumPlay/backend/cross_correlation_sync.py):** Alineador por correlación cruzada de señales.
  * **[hybrid_ensemble.py](file:///home/nicolas/Development/DrumPlay/backend/hybrid_ensemble.py):** Micro-alineador por snapping de notas verificadas a golpes reales.
  * **[songsterr_score_extractor.py](file:///home/nicolas/Development/DrumPlay/backend/songsterr_score_extractor.py):** Buscador oficial de tablaturas de batería de Songsterr.
  * **[midi_search.py](file:///home/nicolas/Development/DrumPlay/backend/midi_search.py):** Buscador y descargador de MIDIs en BitMidi / FreeMIDI.

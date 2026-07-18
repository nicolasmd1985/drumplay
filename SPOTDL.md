# Guía: Descarga de Audio Comercial con SpotDL 🎵

Esta guía detalla cómo utilizar **SpotDL** para descargar cualquier canción, álbum o playlist de Spotify directamente a tu computadora en formato MP3 de alta calidad, con nombres de archivo limpios y metadatos oficiales embebidos.

Este método es ideal para obtener archivos de audio listos para procesar en **DrumPlay**, ya que genera nombres de archivo en formato nativo `"Artista - Título.mp3"` que facilitan la búsqueda automática de partituras en el backend.

---

## 🛠️ Prerrequisitos

Antes de instalar SpotDL, asegúrate de contar con:
1. **Python 3.8 o superior** instalado en el sistema.
2. **FFmpeg** instalado y configurado en el PATH del sistema (indispensable para realizar la conversión de formatos de audio). *Nota: Si ya configuraste DrumPlay, ya tienes FFmpeg instalado en tu sistema.*

---

## 🚀 Instalación de SpotDL

Abre tu terminal y ejecuta el siguiente comando para instalar SpotDL globalmente usando `pip`:

```bash
pip install spotdl
```

*Nota: Si estás usando Linux y experimentas problemas de permisos, puedes instalarlo para tu usuario actual:*
```bash
pip install --user spotdl
```

---

## 📖 Instrucciones de Uso

SpotDL descarga el audio buscando la coincidencia de Spotify directamente en YouTube y convirtiéndolo de forma automática a MP3.

### 1. Descargar por Búsqueda de Texto (Recomendado)
Puedes descargar cualquier tema escribiendo el nombre del artista y la canción entre comillas:

```bash
spotdl "Korn - Blind"
```
*Esto buscará la canción, la descargará en la carpeta actual y la guardará de forma limpia como: `Korn - Blind.mp3`.*

### 2. Descargar usando un Enlace de Spotify (Canción Única)
Copia el enlace de compartir de la canción desde la app de Spotify o el navegador y ejecútalo así:

```bash
spotdl https://open.spotify.com/track/7i151Px8Ns9CYu4xi6nIqH
```

### 3. Descargar una Playlist Completa
Si quieres armar tu repertorio de práctica para DrumPlay, copia el enlace de una playlist:

```bash
spotdl https://open.spotify.com/playlist/37i9dQZF1DX8t169EsW9v6
```
*SpotDL descargará todas las canciones de la lista una por una en la carpeta donde ejecutes el comando.*

### 4. Descargar un Álbum Completo
Copia el enlace del álbum desde Spotify:

```bash
spotdl https://open.spotify.com/album/4aawyABuN9Z3uV3772wN46
```

---

## 💡 Consejos para usar con DrumPlay

* **Ejecuta el comando en tu carpeta de descargas** para ubicar fácilmente los archivos.
* **Nombres limpios automáticos:** SpotDL guarda los archivos en el formato `Artista - Título.mp3` de forma nativa (eliminando caracteres extraños o tags molestos), asegurando un **100% de coincidencia** en el pipeline de búsqueda de partituras de DrumPlay.
* **Metadatos e Imagen:** El archivo resultante tendrá incrustada la carátula del álbum y los metadatos oficiales del tag ID3, lo que permite que los reproductores muestren la información correctamente.

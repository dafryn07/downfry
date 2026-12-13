# 🍟 Downfry — YouTube Media Downloader para Windows 11 (`v1.1`)

[![GitHub Release](https://img.shields.io/github/v/release/dafryn07/downfry?style=flat-square&color=00C896)](https://github.com/dafryn07/downfry/releases/tag/v1.1)
[![License: MIT](https://img.shields.io/badge/License-MIT-00A8E8.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011%20(64--bit)-blue?style=flat-square)](#)
[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12-blue?style=flat-square)](#)

---

## ⬇️ Descarga Rápida para Windows (Portable con `Downfry.exe`)

👉 **[Ir a la descarga de Downfry v1.1](https://github.com/dafryn07/downfry/releases/tag/v1.1)**  
📋 **[Ver todos los Releases](https://github.com/dafryn07/downfry/releases)**

1. En la página del Release, baja a la sección **Assets** y descarga **`Downfry-v1.1-Windows-Portable.zip`**.
2. Haz clic derecho sobre el `.zip` y elige **Extraer todo...** en cualquier carpeta.
3. Abre la carpeta extraída y haz doble clic en **`Downfry.exe`**. *(No necesitas instalar Python ni FFmpeg.)*

> **⚠️ Importante:** **No** uses el botón verde **`<> Code → Download ZIP`** de arriba si solo quieres usar el programa — ese ZIP únicamente descarga el código fuente (`.py`) y **no incluye `Downfry.exe`**.

---

Una aplicación de escritorio moderna y fluida para **Windows 10 y Windows 11** diseñada con **Fluent Design 2** (Mica, acrílico, temas claro/oscuro sincronizados con el color de énfasis de Windows).

Downfry te permite descargar videos, shorts, directos, playlists y canales completos de YouTube sin cookies, organizando tus archivos automáticamente en disco con plantillas personalizables de nombres, metadatos enriquecidos, control adaptativo de duplicados y papelera interna.

---

## ✨ Características Principales

### 🎬 Descarga Multimedia Potente y Flexible
- **Formatos de Video**: Descargas en MP4 hasta 4K UHD (2160p), 2K (1440p), 1080p Full HD, 720p HD, 480p, 360p, 240p y 144p, con soporte de resolución efectiva para videos verticales (Shorts 9:16), ultrawide y cuadrados.
- **Extracción de Audio Nativa y Ligera**: `M4A` (AAC) por defecto con copia directa del stream de YouTube sin recodificar (`M4A`, `OPUS`, `FLAC`, `WAV`), además de `MP3` con bitrates reales (`192`, `160`, `128`, `96`, `64 kbps`) y carátula oficial incrustada.
- **Incrustación de Metadatos y Capítulos**: Etiquetas ID3/MP4 completas con título, artista/canal, fecha de publicación, descripción, miniatura en alta resolución y marcas de capítulos interactivos para VLC y reproductores del sistema.
- **Subtítulos**: Incrustación de subtítulos disponibles en español e inglés directamente en el contenedor del video, con tolerancia ante límites HTTP 429.
- **Timestamps NTFS Reales**: Conserva la fecha y hora original de publicación del video como Fecha de Creación y Modificación en Windows.
- **Filtro por Rango de Fechas y Resiliencia Sin Cookies**: Filtrado rápido por fecha en playlists y canales (`Última semana`, `Último mes`, `Último año` o rango personalizado), omisión limpia de videos con DRM o solo para miembros, cadena automática de clientes y limitador de velocidad fijo en kilobits por segundo (`kbps`).

### 🧩 Plantillas Personalizables de Nombres y Organización Inteligente
Desde **Configuración → Formato de nombres de archivo** puedes elegir presets listos, insertar o reordenar variables visualmente o editar la plantilla libremente con vista previa en vivo:

- **Variables disponibles**:
  - Básicas: `{title}`, `{channel}`, `{quality}`, `{id}`, `{mode}`, `{playlist}`, `{index}`
  - Tiempo: `{duration}` (formato seguro NTFS `12m34s`), `{date}` (`YYYY-MM-DD`), `{year}`
  - Técnicas: `{resolution}` (`1920x1080`), `{fps}` (`60fps`), `{vcodec}`, `{acodec}`
- **Formato por defecto**: `{title} [{quality}] - {channel}`  
  *Ejemplo:* `Análisis Gran Premio de Mónaco [1080p] - F1.mp4`
- **Limpieza automática**: cualquier corchete o separador de una variable que no aplique (ej. `{vcodec}` o `{fps}` en modo Audio) se elimina automáticamente.

Al descargar **canales completos**, Downfry organiza el contenido automáticamente por **Año**, **Mes en español** y **Categoría**:
```text
<Carpeta de Descargas>/<Nombre del Canal>/
    ├── 2024/
    │   ├── 01 - Enero/
    │   │   ├── Videos/
    │   │   │   └── Video normal [1080p] - Canal.mp4
    │   │   ├── Shorts/
    │   │   │   └── Mi short viral [1080p] - Canal.mp4
    │   │   └── Directos/
    │   │       └── Transmisión en vivo [1080p] - Canal.mp4
    │   └── 02 - Febrero/
    └── download_archive.txt
```
- **Detección Dinámica y Adaptativa en Disco**: Si borras o mueves un video fuera de la app, Downfry detecta la ausencia física y lo vuelve a descargar al actualizar el canal, reconociendo tanto nombres con tu plantilla activa como formatos anteriores.
- **Filtros por pestaña**: Elige descargar solo Videos, Shorts, Directos o cualquier combinación de ellos.

### 🖥️ 5 Vistas Integradas en Fluent Design
1. **Inicio**: Pegado rápido de enlaces, previsualización con miniatura/duración/capítulos, estimación de tamaño y espacio libre en disco, más detección inteligente de duplicados en descargas individuales.
2. **Descargas**: Cola con hasta 10 descargas simultáneas reales (incluso dentro de playlists y canales) con sub-tarjetas en árbol por video, minimizado inteligente a la bandeja del sistema de Windows (`^`) con notificaciones, reintento y cancelación segura.
3. **Historial y Registro Antiduplicados**: Acceso directo para abrir archivos con tu reproductor predeterminado, localizarlos en el Explorador, buscar por título o formato y gestionar los IDs del registro antiduplicados.
4. **Papelera de Reciclaje**: Borrado seguro a carpeta oculta con retención configurable (`24h`, `3d`, `7d`, `14d`, `30d`, `60d`, `90d` o nunca) y restauración con un clic.
5. **Configuración**: Carpeta predeterminada, tema Claro/Oscuro/Auto, metadatos y fecha de publicación, editor híbrido de nombres de archivo, límite de velocidad, descargas simultáneas, acceso a logs de diagnóstico y actualización del motor `yt-dlp`.

---

## 🛠️ Ejecución desde Código Fuente (Desarrolladores)

### Requisitos del Sistema
- **Sistema Operativo**: Windows 10 u 11 (64-bit) o distribuciones Linux recientes.
- **Python**: Versión 3.11 o superior (recomendado 3.12).
- **FFmpeg**: Se detecta en el sistema o se utiliza `imageio-ffmpeg` incluido.

### Pasos
1. Clona el repositorio:
   ```bash
   git clone https://github.com/dafryn07/downfry.git
   cd downfry
   ```

2. Crea y activa un entorno virtual:
   ```bash
   python -m venv .venv
   .venv\Scripts\activate
   ```

3. Instala las dependencias:
   ```bash
   pip install -r requirements.txt
   ```

4. Inicia la aplicación:
   ```bash
   python run.py
   ```

---

## 🧪 Pruebas Automatizadas y Calidad

Downfry incluye una suite modular de pruebas unitarias y verificación estática con `ruff`:

```bash
ruff check downfry tests
python -m unittest discover -s tests -p "test_*.py" -v
```

---

## 📦 Compilación de Versión Portable `.exe` y `.zip`

Para empaquetar Downfry como ejecutable independiente y generar el paquete `.zip` portable con su `SHA256SUMS.txt`:

```bash
python build_exe.py --zip
```
El ejecutable se generará en `dist/Downfry/` y el paquete comprimido en `dist/Downfry-v1.1-Windows-Portable.zip`.

---

## 🔧 Tecnologías Utilizadas

- **Interfaz Gráfica**: [PyQt6](https://www.riverbankcomputing.com/software/pyqt/) + [PyQt6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt6-Fluent-Widgets)
- **Motor de Descarga**: [yt-dlp](https://github.com/yt-dlp/yt-dlp) + [mutagen](https://github.com/quodlibet/mutagen)
- **Postprocesamiento Multimedia**: `FFmpeg` (`imageio-ffmpeg` o binario del sistema)
- **Integración de Sistema**: Windows Mica/Acrylic, timestamps NTFS nativos y temas claro/oscuro de Windows 11.

---

## 📄 Licencia

Este proyecto está bajo la Licencia **MIT**. Consulta el archivo [LICENSE](LICENSE) para más detalles.

# Changelog

Todos los cambios notables de **Downfry** se documentan en este archivo.

## [1.2] - 2026-12-13

### Novedades y Mejoras
- **Catálogo oculto por canal (`.downfry_catalog.json`) + metadatos de playlists y podcasts**:
  - Indexa en paralelo `/podcasts` y `/playlists` del canal con numeración estable y guarda por cada `video_id` su categoría, pertenencia a playlists/podcasts, fechas, capítulos, descripción, tags, estadísticas y ruta local relativa (también para videos ya existentes en disco).
  - Incrusta `downfry_category`, `downfry_playlists` y `downfry_podcasts` directamente en los metadatos FFmpeg de cada archivo descargado.
- **Concurrencia y límite de velocidad en vivo**:
  - Cambiar *Descargas simultáneas* (`1`–`10`) en Configuración se aplica en vivo sobre lotes y colas activas sin reiniciar.
  - Cambiar el límite de velocidad (`kbps`) actualiza `ratelimit` al instante sobre descargas en curso y se reparte **de forma global** entre todos los hilos activos (rebalanceándose al terminar cada video).
- **Visor de registros integrado en Configuración**:
  - Nueva subpágina **Registros de actividad** encima de *Motor yt-dlp y Diagnóstico* con `PlainTextEdit` de Fluent Design, filtros (*Todos*, *Errores y avisos*, *Omitidos*), actualización, copiado rápido y acceso a la carpeta de logs.
- **Identidad nativa en Windows 11**:
  - `Downfry.exe` embebe `python3XX.dll` en proceso para aparecer como **Downfry** (con su ícono) en el Administrador de tareas en lugar de `Python`.
  - Registro de `AppUserModelId\Downfry` para mostrar el nombre limpio **Downfry** en notificaciones nativas.

### Correcciones y Estabilidad
- **Sin falsos positivos de "Protegido / Solo miembros"**: los errores `DRM protected` del cliente fallback `tv` ya no enmascaran el error real del cliente principal ni omiten directos públicos; los videos genuinos de miembros cortan los fallbacks al primer intento y registran el motivo exacto en el log.
- **Deadlock en descargas paralelas con mismo título**: `resolve_unique_stem()` ahora valida rutas reservadas en vuelo (`in_flight_targets`) además de disco, evitando bucles infinitos al 100% de CPU.
- **Fallback de audio optimizado**: en modo solo audio cambia el último recurso a `worst[acodec!=none]/best`, evitando descargar videos HD de varios GB cuando un fallback no ofrece audio separado.
- **Interfaz responsive y tema claro**:
  - `DownloadItemCard`: eliminado el texto gris repetido en lotes, contador limpio en azul (`Descargando X de Y (Z%)`), `✅ Descarga completada` a la derecha, salto de línea automático en ventanas estrechas y altura exacta por número de sub-tarjetas.
  - `VideoCard`: avatar circular `112×112` sin deformación para canales y altura vertical compactada.
  - Tema claro y barras de desplazamiento modernas (`ScrollArea` + `PlainTextEdit` de Fluent) corregidos en Historial, Papelera, Cola y Configuración.
- **Suite de pruebas ampliada a 102 tests unitarios** (nuevo módulo `tests/test_channel_catalog.py`).

## [1.1] - 2026-12-12

### Novedades y Mejoras
- **Minimizado inteligente a la bandeja del sistema (`^` de Windows)**:
  - Al cerrar la ventana mientras hay descargas activas, Downfry se oculta en la bandeja del sistema sin detener el proceso y notifica de forma nativa cuando finalizan todas las descargas.
  - Menú contextual en el ícono de bandeja con **Abrir Downfry** y **Salir y detener descargas**, además de restauración con clic o doble clic.
- **Filtro por rango de fechas en Playlists y Canales**:
  - Selector de periodo (`Todo`, `Última semana`, `Último mes`, `Último año` y `Personalizado` con calendarios `Desde` / `Hasta`) disponible exclusivamente para playlists y canales.
  - Búsqueda binaria `O(log N)` con atajo `O(1)` para pestañas fuera de rango y consulta ligera de fechas por HTML en canales grandes, evitando recorrer miles de videos uno por uno.
  - Pre-consulta paralela de fechas en playlists.
- **Descargas paralelas reales dentro de listas y canales (hasta 10 simultáneas)**:
  - Ejecución concurrente real con `ThreadPoolExecutor` dentro de playlists y canales (ampliado el máximo de `5` a `10` descargas simultáneas).
  - Nueva interfaz de sub-tarjetas en árbol estilo hilos dentro de cada colección, mostrando título, barra, porcentaje, velocidad, ETA, peso y estado de FFmpeg de forma independiente por video.
  - Vista **Descargas en Curso** simplificada: eliminado el panel redundante de colección y reubicado el botón **Cancelar descarga** en la cabecera superior.
- **Audio nativo inteligente (`M4A` por defecto) y bitrates reales de YouTube**:
  - `M4A` pasa a ser el formato predeterminado (orden: `M4A`, `MP3`, `OPUS`, `FLAC`, `WAV`).
  - Para `M4A`, `OPUS`, `FLAC` y `WAV` se oculta el selector de calidad y se copia el stream nativo (`preferredquality="0"`) sin recodificar con FFmpeg, reduciendo drásticamente el peso y el uso de CPU.
  - Para `MP3` se ajustan las calidades a estándares reales de YouTube (`192`, `160`, `128`, `96`, `64 kbps`, con `128 kbps` por defecto).
  - Detección del bitrate real (`abr`) en la etiqueta de nombre de archivo cuando se usa copia nativa.
- **Límite de velocidad fijo en kilobits por segundo (`kbps`)**:
  - Unidad fija en **`kbps`** (por ejemplo `24000 kbps = 3 MB/s`) tanto en Configuración como en Opciones de Descarga, sin selector de unidades y con migración automática de configuraciones previas en `config.json`.

### Correcciones y Estabilidad
- **Manejo limpio de videos protegidos con DRM y exclusivos para miembros**: detección de metadatos (`subscriber_only`, `premium_only`, `needs_auth`) y mensajes de error de YouTube tanto en inglés como en español, omitiéndolos sin ensuciar la cola ni detener el lote.
- **Mensajes de estado precisos en audio**: corregido el aviso de FFmpeg para indicar conversión/procesamiento de audio en lugar de unión de video.
- **Búsqueda binaria resiliente ante huecos sin fecha**: si un canal tiene videos sin fecha o solo para miembros en la frontera del rango, se conservan los límites ya acotados en lugar de volver a escanear toda la pestaña.
- **Seguridad entre hilos en `.temp`**: añadido bloqueo `_TEMP_DIR_LOCK` en creación y limpieza de carpetas temporales para evitar errores `[WinError 183]` en Windows con hasta 10 descargas simultáneas.
- **Suite de pruebas ampliada a 92 tests unitarios** (incluyendo nuevo módulo `tests/test_tray.py`).

## [1.0] - 2026-12-09

### Novedades y Mejoras
- **Configuración renovada estilo Windows 11**: Navegación con `BreadcrumbBar`, secciones dedicadas para **Descargas** y **Formato de nombres**, opciones limpias y metadatos/capítulos activados automáticamente en segundo plano.
- **Plantillas personalizables de nombres de archivo**:
  - Editor híbrido minimalista con estilos rápidos (presets), chips visuales arrastrables en `FlowLayout`, botones sueltos de variables desactivados en gris al estar en uso y campo de texto con validación y vista previa para Video y Audio.
  - Limpieza automática de corchetes/separadores vacíos cuando una variable no aplica y truncado inteligente respetando `MAX_PATH` de Windows.
  - Detección adaptativa de duplicados en disco compatible con plantillas personalizadas y formatos anteriores.
- **Opciones de Descarga simplificadas**: Pestañas **Video** / **Audio**, incrustación automática de subtítulos y carátula oficial, carpeta de destino por descarga sin sobrescribir la carpeta predeterminada y sincronización bidireccional del límite de velocidad.
- **Cola de descargas acotada y mejoras en UI**:
  - Límite configurable de descargas simultáneas (`1` por defecto, hasta `5`) en Configuración.
  - Botones **Reintentar** en tarjetas fallidas/canceladas y **Limpiar finalizadas** en la cola.
  - Buscador y filtro por modo (Todos / Video / Audio) en Historial, además de caché y debounce en Registro Antiduplicados y Papelera.
- **Empaquetado portable**:
  - Generación automatizada de `Downfry-v1.0-Windows-Portable.zip` con `README.md`, `LICENSE` y verificación `SHA256SUMS.txt`.

### Correcciones y Refactor
- **Calidades completas en YouTube (`4K`/`2K`/`1080p`/`720p`)**: Reordenado `CLIENT_FALLBACK_CHAIN` para priorizar el cliente `default` con formatos DASH completos evitando el límite progresivo de `360p`.
- **Crash al analizar un segundo enlace**: Corregido el ciclo de vida de `ImageLoaderThread` (`VideoCard`) y `AnalyzeThread` (`HomeView`) tras `deleteLater()`.
- Enfoque limpio como descargador dedicado (5 vistas principales: Inicio, Descargas, Historial, Papelera y Configuración).
- `ImageLoaderThread` emite `QImage` (thread-safe) y construye `QPixmap` únicamente en el hilo principal GUI.
- Corregido el manejo de `item_completed` en descargas por lotes, estado de `batch_cancel_btn` con múltiples lotes, limpieza de workers cancelados y cierre seguro en `closeEvent`.
- Corregida la URL individual en metadatos FFmpeg para lotes + `-movflags use_metadata_tags` en MP4.
- Sistema de logging rotativo en `%APPDATA%\Downfry\logs\downfry.log` con acceso directo desde Configuración.
- Arquitectura modular en núcleo (`ytdlp_client.py`, `download_engine.py`, `filename_template.py`), linting con Ruff en CI y suite de pruebas dividida por módulo con aislamiento de `%APPDATA%`.

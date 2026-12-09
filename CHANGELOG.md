# Changelog

Todos los cambios notables de **Downfry** se documentan en este archivo.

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

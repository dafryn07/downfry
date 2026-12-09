# Changelog

Todos los cambios notables de **Downfry** se documentan en este archivo.

## [0.1.0-beta.1] - 2026-12-09

### Novedades
- **Plantillas personalizables de nombres de archivo** en **Configuración**:
  - Editor híbrido con estilos rápidos (presets), chips visuales reordenables (`◀` / `▶` / `×`), paleta de variables clickeables y campo de texto editable con validación y vista previa en vivo para Video y Audio.
  - 14 variables disponibles: `{title}`, `{channel}`, `{quality}`, `{id}`, `{mode}`, `{playlist}`, `{index}`, `{duration}`, `{date}`, `{year}`, `{resolution}`, `{fps}`, `{vcodec}` y `{acodec}`.
  - Limpieza automática de corchetes/separadores vacíos cuando una variable no aplica y truncado inteligente respetando `MAX_PATH` de Windows.
  - Detección adaptativa de duplicados en disco compatible con plantillas personalizadas y formatos anteriores.
- **Cola de descargas acotada y mejoras en UI**:
  - Límite configurable de descargas simultáneas (`1` secuencial por defecto, hasta `5`) en Configuración.
  - Botones **Reintentar** en tarjetas fallidas/canceladas y **Limpiar finalizadas** en la cola.
  - Buscador y filtro por modo (Todos / Video / Audio) en Historial, además de caché y debounce en Registro Antiduplicados y Papelera.
- **Empaquetado portable beta**:
  - Generación automatizada de `Downfry-v0.1.0-beta.1-Windows-Portable.zip` con `README.md`, `LICENSE` y verificación `SHA256SUMS.txt`.
  - Soporte automático de Pre-release en GitHub Actions para tags `-beta`.

### Correcciones y Refactor
- Enfoque limpio como descargador dedicado (5 vistas principales: Inicio, Descargas, Historial, Papelera y Configuración).
- `ImageLoaderThread` ahora emite `QImage` (thread-safe) y construye `QPixmap` únicamente en el hilo principal GUI.
- Corregido el manejo de `item_completed` en descargas por lotes, estado de `batch_cancel_btn` con múltiples lotes, limpieza de workers cancelados y cierre seguro en `closeEvent`.
- Corregida la URL individual en metadatos FFmpeg para lotes + `-movflags use_metadata_tags` en MP4.
- Sistema de logging rotativo en `%APPDATA%\Downfry\logs\downfry.log` con acceso directo desde Configuración.
- Arquitectura modular en núcleo (`ytdlp_client.py`, `download_engine.py`, `filename_template.py`), linting con Ruff en CI y suite de pruebas dividida por módulo con aislamiento de `%APPDATA%`.

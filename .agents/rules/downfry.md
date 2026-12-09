# Reglas del proyecto Downfry

## Stack y arquitectura
- Aplicación de escritorio para Windows 10/11 construida con **PyQt6**, **PyQt6-Fluent-Widgets** y **yt-dlp**.
- Mantener la lógica de descarga/extracción pura en `downfry/core/` (sin acoplarla innecesariamente a widgets de UI) y las vistas/componentes en `downfry/ui/`.
- Vistas principales en `MainWindow`: Inicio (`home_view`), Descargas (`queue_view`), Historial (`history_view`), Papelera (`recycle_view`) y Configuración (`settings_view`).

## Seguridad de hilos Qt (PyQt6)
- **Prohibido** instanciar, escalar o cachear `QPixmap` o manipular widgets desde `QThread` secundarios.
- Los hilos de carga de imágenes deben usar `QImage` y emitir `QImage` por señal al hilo principal GUI, donde se convierte a `QPixmap.fromImage(...)`.
- Todo `QThread` debe manejar cancelación limpia y conectarse a `finished -> deleteLater` para evitar fugas o destrucción con el hilo activo.

## Logging y persistencia
- Usar el logger del proyecto (`from downfry.utils.logging_setup import get_logger`) en lugar de `print()`, ya que la versión empaquetada usa `console=False`.
- Las escrituras en `config.json` / `history.json` / `trash_index.json` deben seguir siendo atómicas (archivo temporal + `fsync` + `os.replace`) y no deben dispararse en cada pulsación de tecla en la UI.

## Pruebas y documentación
- **Obligatorio** aislar `CONFIG_FILE`, `CONFIG_FILE_BAK`, `HISTORY_FILE`, `HISTORY_FILE_BAK` y `ARCHIVE_TITLES_FILE` en tests para nunca modificar `%APPDATA%\Downfry` real.
- Tras cualquier cambio de código, ejecutar:
  - `ruff check downfry tests`
  - `python -m unittest discover -s tests -p "test_*.py" -v`
- Mantener `README.md` sincronizado con cualquier cambio de funcionalidad o estructura.
- **Flujo de Releases**: Nunca hacer `git commit`, crear tags, hacer `git push` ni publicar un Release público en GitHub hasta que el usuario pruebe los cambios en local y dé luz verde explícita.

import sys
import os
import ctypes
from pathlib import Path
from typing import Optional
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from downfry import __version__
from downfry.ui.main_window import MainWindow
from downfry.utils.logging_setup import setup_logging

WINDOWS_APP_ID = "Downfry"


def configure_windows_app_identity(
    app_id: str = WINDOWS_APP_ID,
    display_name: str = "Downfry",
    icon_path: Optional[Path] = None,
) -> None:
    """Registra el AppUserModelID y su DisplayName en Windows para notificaciones y barra de tareas."""
    if sys.platform != "win32":
        return

    try:
        import winreg

        key_path = rf"Software\Classes\AppUserModelId\{app_id}"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, display_name)
            if icon_path and icon_path.exists():
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon_path.resolve()))
    except Exception:
        pass

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def main():
    logger = setup_logging()
    logger.info("Iniciando Downfry v%s...", __version__)

    from PyQt6.QtGui import QIcon
    from downfry.config import get_resource_path

    icon_ico = get_resource_path("packaging/app_icon.ico")
    icon_png = get_resource_path("packaging/app_icon.png")
    reg_icon = icon_ico if icon_ico.exists() else (icon_png if icon_png.exists() else None)

    # 1. Configurar ID de aplicación en Windows 11 para notificaciones, icono y barra de tareas
    configure_windows_app_identity(WINDOWS_APP_ID, "Downfry", reg_icon)

    # 2. Habilitar escalado High DPI para pantallas 2K/4K en Windows 11
    os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "1"
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Downfry")
    app.setOrganizationName("Downfry")
    app.setQuitOnLastWindowClosed(False)

    if icon_png.exists():
        app.setWindowIcon(QIcon(str(icon_png)))

    # 3. Purgar papelera de reciclaje caducada
    try:
        from downfry.core.recycle_bin import RecycleBinManager
        RecycleBinManager.purge_expired()
    except Exception as e:
        logger.warning("No se pudo purgar la papelera caducada al iniciar: %s", e)

    # 4. Iniciar ventana principal
    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()

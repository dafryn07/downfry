import sys
import os
import ctypes
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from downfry import __version__
from downfry.ui.main_window import MainWindow
from downfry.utils.logging_setup import setup_logging


def main():
    logger = setup_logging()
    logger.info("Iniciando Downfry v%s...", __version__)

    # 1. Configurar ID de aplicación en Windows 11 para icono y barra de tareas
    try:
        myappid = f"Downfry.YouTubeDownloader.Windows11.{__version__}"
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
    except Exception:
        pass

    # 2. Habilitar escalado High DPI para pantallas 2K/4K en Windows 11
    os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "1"
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Downfry")
    app.setOrganizationName("Downfry")
    app.setQuitOnLastWindowClosed(False)

    from PyQt6.QtGui import QIcon
    from downfry.config import get_resource_path
    icon_path = get_resource_path("packaging/app_icon.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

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

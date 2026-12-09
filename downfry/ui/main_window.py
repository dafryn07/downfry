from PyQt6.QtGui import QIcon
from qfluentwidgets import (
    FluentWindow,
    NavigationItemPosition,
    FluentIcon as FIF,
    setTheme,
    Theme,
)
from downfry.config import config_manager
from downfry.ui.views.home_view import HomeView
from downfry.ui.views.queue_view import QueueView
from downfry.ui.views.history_view import HistoryView
from downfry.ui.views.recycle_bin_view import RecycleBinView
from downfry.ui.views.settings_view import SettingsView


class MainWindow(FluentWindow):
    """Ventana principal de Downfry para Windows 11 con efecto Mica y diseño Fluent 2."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Downfry - YouTube Media Downloader")
        self.resize(1020, 700)
        self.setMinimumSize(850, 580)

        # Configurar icono de la aplicación
        from downfry.config import get_resource_path
        icon_path = get_resource_path("packaging/app_icon.png")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        # Sincronizar automáticamente color de énfasis y tema con Windows 11
        from downfry.utils.formatting import get_windows_accent_color
        from qfluentwidgets import setThemeColor
        accent = get_windows_accent_color()
        if accent:
            setThemeColor(accent)

        # Aplicar tema guardado
        saved_theme = config_manager.get("theme", "Auto")
        if saved_theme == "Dark":
            setTheme(Theme.DARK)
        elif saved_theme == "Light":
            setTheme(Theme.LIGHT)
        else:
            setTheme(Theme.AUTO)

        self._init_sub_interfaces()
        self._init_navigation()

    def _init_sub_interfaces(self):
        self.home_view = HomeView(self)
        self.queue_view = QueueView(self)
        self.history_view = HistoryView(self)
        self.recycle_view = RecycleBinView(self)
        self.settings_view = SettingsView(self)

        # Conectar el inicio de descarga desde Home a la Cola
        self.home_view.start_download_requested.connect(self._on_start_download)
        self.queue_view.download_finished.connect(self.history_view.reload_history)

        # Sincronización cruzada de papelera e historial
        self.history_view.file_deleted.connect(self.recycle_view.reload_trash)
        self.history_view.file_deleted.connect(self.settings_view.refresh_trash_stats)
        self.recycle_view.item_restored.connect(self.history_view.reload_history)
        self.recycle_view.item_restored.connect(self.settings_view.refresh_trash_stats)
        self.settings_view.trash_emptied.connect(self.recycle_view.reload_trash)

    def _init_navigation(self):
        # 1. Inicio
        self.addSubInterface(
            self.home_view,
            FIF.HOME,
            "Inicio",
            NavigationItemPosition.TOP,
        )

        # 2. Descargas activas
        self.addSubInterface(
            self.queue_view,
            FIF.DOWNLOAD,
            "Descargas",
            NavigationItemPosition.TOP,
        )

        # 3. Historial
        self.addSubInterface(
            self.history_view,
            FIF.FOLDER,
            "Historial",
            NavigationItemPosition.TOP,
        )

        # 4. Papelera de reciclaje
        self.addSubInterface(
            self.recycle_view,
            FIF.DELETE,
            "Papelera",
            NavigationItemPosition.TOP,
        )

        # 5. Configuración (abajo)
        self.addSubInterface(
            self.settings_view,
            FIF.SETTING,
            "Configuración",
            NavigationItemPosition.BOTTOM,
        )

    def _on_start_download(self, url: str, info: dict, options: dict):
        """Pasa la descarga a la cola, sincroniza el límite de velocidad y cambia a descargas."""
        self.settings_view.refresh_speed_limit()
        self.queue_view.add_download(url, info, options)
        # Cambiar automáticamente a la vista de descargas para ver el progreso
        self.switchTo(self.queue_view)

    def closeEvent(self, event):
        """Previene el cierre abrupto si hay descargas activas o en cola."""
        active_count = (
            self.queue_view.has_active_or_pending()
            if hasattr(self.queue_view, "has_active_or_pending")
            else len([w for w in getattr(self.queue_view, "active_workers", []) if w.isRunning()])
        )
        if active_count > 0:
            from qfluentwidgets import MessageBox
            w = MessageBox(
                "¿Cancelar descargas y salir?",
                f"Hay {active_count} descarga(s) activa(s) o en cola.\n\nSi sales ahora se cancelarán las descargas incompletas.",
                self,
            )
            w.yesButton.setText("Sí, cancelar y salir")
            w.cancelButton.setText("Continuar descargando")
            if w.exec():
                if hasattr(self.queue_view, "cancel_all_and_wait"):
                    self.queue_view.cancel_all_and_wait(3000)
                else:
                    for worker in getattr(self.queue_view, "active_workers", []):
                        if worker.isRunning():
                            worker.cancel()
                            worker.wait(3000)
                event.accept()
            else:
                event.ignore()
        else:
            event.accept()

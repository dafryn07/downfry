from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon
from qfluentwidgets import (
    Action,
    FluentWindow,
    NavigationItemPosition,
    FluentIcon as FIF,
    SystemTrayMenu,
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

        self._force_quit = False
        self.tray_icon = None
        self.tray_menu = None

        self._init_sub_interfaces()
        self._init_navigation()
        self._init_tray()

    def _init_sub_interfaces(self):
        self.home_view = HomeView(self)
        self.queue_view = QueueView(self)
        self.history_view = HistoryView(self)
        self.recycle_view = RecycleBinView(self)
        self.settings_view = SettingsView(self)

        # Conectar el inicio de descarga desde Home a la Cola
        self.home_view.start_download_requested.connect(self._on_start_download)
        self.queue_view.download_finished.connect(self.history_view.reload_history)
        self.queue_view.download_finished.connect(self._on_queue_download_finished)

        # Sincronización cruzada de papelera e historial
        self.history_view.file_deleted.connect(self.recycle_view.reload_trash)
        self.history_view.file_deleted.connect(self.settings_view.refresh_trash_stats)
        self.recycle_view.item_restored.connect(self.history_view.reload_history)
        self.recycle_view.item_restored.connect(self.settings_view.refresh_trash_stats)
        self.settings_view.trash_emptied.connect(self.recycle_view.reload_trash)
        self.settings_view.concurrency_changed.connect(self.queue_view.on_concurrency_changed)
        self.settings_view.speed_limit_changed.connect(self.queue_view.on_speed_limit_changed)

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

    def _init_tray(self):
        """Inicializa el icono de bandeja del sistema si el entorno lo soporta."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = None
            self.tray_menu = None
            return

        from downfry.config import get_resource_path

        icon_path = get_resource_path("packaging/app_icon.png")
        tray_icon = QSystemTrayIcon(self)
        if icon_path.exists():
            tray_icon.setIcon(QIcon(str(icon_path)))
        else:
            tray_icon.setIcon(self.windowIcon())
        tray_icon.setToolTip("Downfry")

        menu = SystemTrayMenu(parent=self)
        open_action = Action(FIF.HOME, "Abrir Downfry", self)
        open_action.triggered.connect(self.restore_from_tray)
        quit_action = Action(FIF.CLOSE, "Cancelar descargas y salir", self)
        quit_action.triggered.connect(self._force_quit_from_tray)
        menu.addAction(open_action)
        menu.addSeparator()
        menu.addAction(quit_action)

        tray_icon.setContextMenu(menu)
        tray_icon.activated.connect(self._on_tray_activated)
        self.tray_menu = menu
        self.tray_icon = tray_icon

    def _on_tray_activated(self, reason):
        """Restaura la ventana al hacer clic o doble clic en el icono de bandeja."""
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.restore_from_tray()

    def restore_from_tray(self):
        """Restaura la ventana principal desde la bandeja del sistema."""
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if self.tray_icon is not None:
            self.tray_icon.hide()

    def _active_download_count(self) -> int:
        if hasattr(self.queue_view, "has_active_or_pending"):
            return self.queue_view.has_active_or_pending()
        return len([w for w in getattr(self.queue_view, "active_workers", []) if w.isRunning()])

    def _cancel_active_downloads(self):
        if hasattr(self.queue_view, "cancel_all_and_wait"):
            self.queue_view.cancel_all_and_wait(3000)
        else:
            for worker in getattr(self.queue_view, "active_workers", []):
                if worker.isRunning():
                    worker.cancel()
                    worker.wait(3000)

    def _quit_application(self):
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _on_queue_download_finished(self):
        """Notifica al finalizar descargas en segundo plano cuando la ventana está oculta."""
        if not self.isVisible() and self._active_download_count() == 0 and self.tray_icon is not None:
            self.tray_icon.setToolTip("Downfry")
            self.tray_icon.showMessage(
                "Descargas finalizadas",
                "Todas las descargas en segundo plano han terminado.",
                QSystemTrayIcon.MessageIcon.Information,
                5000,
            )

    def _force_quit_from_tray(self):
        """Cancela las descargas activas desde la bandeja y cierra la aplicación."""
        if self._active_download_count() > 0:
            self._cancel_active_downloads()
        self._force_quit = True
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self._quit_application()

    def _on_start_download(self, url: str, info: dict, options: dict):
        """Pasa la descarga a la cola, sincroniza el límite de velocidad y cambia a descargas."""
        self.settings_view.refresh_speed_limit()
        self.queue_view.on_speed_limit_changed(
            float(options.get("speed_limit_value", 0) or 0),
            str(options.get("speed_limit_unit", "kbps") or "kbps"),
        )
        self.queue_view.add_download(url, info, options)
        # Cambiar automáticamente a la vista de descargas para ver el progreso
        self.switchTo(self.queue_view)

    def closeEvent(self, event):
        """Minimiza a la bandeja si hay descargas activas o cierra la aplicación."""
        active_count = self._active_download_count()
        if self._force_quit or active_count == 0:
            if self.tray_icon is not None:
                self.tray_icon.hide()
            event.accept()
            self._quit_application()
            return

        if self.tray_icon is not None:
            event.ignore()
            self.hide()
            self.tray_icon.setToolTip(f"Downfry - {active_count} descarga(s) en curso")
            self.tray_icon.show()
            self.tray_icon.showMessage(
                "Downfry sigue descargando",
                "La aplicación se minimizó a la bandeja del sistema. Haz clic en el icono para abrirla.",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
            return

        from qfluentwidgets import MessageBox
        w = MessageBox(
            "¿Cancelar descargas y salir?",
            f"Hay {active_count} descarga(s) activa(s) o en cola.\n\nSi sales ahora se cancelarán las descargas incompletas.",
            self,
        )
        w.yesButton.setText("Sí, cancelar y salir")
        w.cancelButton.setText("Continuar descargando")
        if w.exec():
            self._cancel_active_downloads()
            event.accept()
            self._quit_application()
        else:
            event.ignore()

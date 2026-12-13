import subprocess
from pathlib import Path
from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    BreadcrumbBar,
    CaptionLabel,
    CardWidget,
    ComboBox,
    FluentIcon as FIF,
    IconWidget,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    MessageBox,
    PlainTextEdit,
    PushButton,
    ScrollArea,
    SubtitleLabel,
    SwitchButton,
    Theme,
    setFont,
    setTheme,
)
import yt_dlp
from downfry import __version__
from downfry.config import config_manager
from downfry.core.filename_template import DEFAULT_FILENAME_TEMPLATE
from downfry.ui.components.filename_template_editor import FilenameTemplateEditor
from downfry.utils.formatting import open_in_explorer
from downfry.utils.logging_setup import get_logs_dir


class UpdateYtDlpThread(QThread):
    finished_signal = pyqtSignal(bool, str)

    def run(self):
        import sys
        if getattr(sys, "frozen", False):
            self.finished_signal.emit(
                False,
                "En la versión ejecutable empaquetada, el motor yt-dlp viene integrado. Para actualizar, descarga la última versión de Downfry.",
            )
            return

        try:
            res = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if res.returncode == 0:
                self.finished_signal.emit(True, "yt-dlp se ha actualizado correctamente a la última versión.")
            else:
                self.finished_signal.emit(False, res.stderr or "Error durante la actualización.")
        except Exception as e:
            self.finished_signal.emit(False, str(e))


class _SettingsNavCard(CardWidget):
    """Tarjeta navegable estilo Configuración de Windows 11 con icono y flecha derecha."""

    def __init__(self, icon, title: str, description: str, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)

        self.icon_widget = IconWidget(icon, self)
        self.icon_widget.setFixedSize(20, 20)
        layout.addWidget(self.icon_widget)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)
        self.title_label = SubtitleLabel(title, self)
        self.desc_label = CaptionLabel(description, self)
        self.desc_label.setStyleSheet("color: #888888;")
        self.desc_label.setWordWrap(True)
        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.desc_label)
        layout.addLayout(text_layout, stretch=1)

        self.chevron_widget = IconWidget(FIF.CHEVRON_RIGHT, self)
        self.chevron_widget.setFixedSize(14, 14)
        layout.addWidget(self.chevron_widget)

    def set_description(self, text: str):
        self.desc_label.setText(text)


class SettingsView(QWidget):
    """Vista de configuración estilo Windows 11 con navegación por migas de pan (BreadcrumbBar)."""

    trash_emptied = pyqtSignal()
    concurrency_changed = pyqtSignal(int)
    speed_limit_changed = pyqtSignal(float, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsView")
        self.update_thread = None
        self._init_ui()

    @staticmethod
    def _wrap_in_scroll(parent_widget: QWidget) -> tuple[ScrollArea, QWidget, QVBoxLayout]:
        scroll = ScrollArea(parent_widget)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.enableTransparentBackground()

        container = QWidget(scroll)
        container.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(30, 8, 30, 24)
        layout.setSpacing(14)
        scroll.setWidget(container)
        return scroll, container, layout

    def _init_ui(self):
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # Cabecera fija con BreadcrumbBar estilo Windows 11
        header_box = QWidget(self)
        header_box.setStyleSheet("background: transparent;")
        hb_layout = QHBoxLayout(header_box)
        hb_layout.setContentsMargins(30, 22, 30, 10)
        hb_layout.setSpacing(8)

        self.breadcrumb = BreadcrumbBar(header_box)
        setFont(self.breadcrumb, 24, QFont.Weight.DemiBold)
        self.breadcrumb.addItem("root", "Configuración")
        self.breadcrumb.currentItemChanged.connect(self._on_breadcrumb_changed)
        hb_layout.addWidget(self.breadcrumb, stretch=1)

        outer_layout.addWidget(header_box)

        # Stack de subpáginas
        self.pages_stack = QStackedWidget(self)
        outer_layout.addWidget(self.pages_stack, stretch=1)

        self._init_root_page()
        self._init_downloads_page()
        self._init_naming_page()
        self._init_logs_page()

        self.pages_stack.setCurrentWidget(self.root_page)

    def _init_root_page(self):
        self.root_page, container, layout = self._wrap_in_scroll(self.pages_stack)

        # 1. Descargas (subpágina)
        self.downloads_nav_card = _SettingsNavCard(
            FIF.DOWNLOAD,
            "Descargas",
            "Carpeta de descargas, aviso de duplicados, límite de velocidad, descargas simultáneas y fecha de archivos",
            container,
        )
        self.downloads_nav_card.clicked.connect(lambda: self.navigate_to("downloads"))
        layout.addWidget(self.downloads_nav_card)

        # 2. Formato de nombres (subpágina)
        current_tpl = config_manager.get("filename_template", DEFAULT_FILENAME_TEMPLATE)
        self.naming_nav_card = _SettingsNavCard(
            FIF.EDIT,
            "Formato de nombres",
            f"Editar formato de nombres de archivo  •  Actual: {current_tpl}",
            container,
        )
        self.naming_nav_card.clicked.connect(lambda: self.navigate_to("naming"))
        layout.addWidget(self.naming_nav_card)

        # 3. Tema de la aplicación
        theme_card = CardWidget(container)
        tc_layout = QHBoxLayout(theme_card)
        tc_layout.setContentsMargins(16, 14, 16, 14)

        t_info = QVBoxLayout()
        tc_title = SubtitleLabel("Tema de la aplicación", theme_card)
        tc_desc = CaptionLabel("Personaliza la apariencia con Fluent Design para Windows 11.", theme_card)
        tc_desc.setStyleSheet("color: #888888;")
        t_info.addWidget(tc_title)
        t_info.addWidget(tc_desc)
        tc_layout.addLayout(t_info, stretch=1)

        self.theme_combo = ComboBox(theme_card)
        self.theme_combo.addItem("Tema Claro", userData="Light")
        self.theme_combo.addItem("Tema Oscuro", userData="Dark")
        self.theme_combo.addItem("Sincronizar con Windows", userData="Auto")

        saved_theme = config_manager.get("theme", "Auto")
        if saved_theme == "Dark":
            self.theme_combo.setCurrentIndex(1)
        elif saved_theme == "Light":
            self.theme_combo.setCurrentIndex(0)
        else:
            self.theme_combo.setCurrentIndex(2)

        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        tc_layout.addWidget(self.theme_combo)
        layout.addWidget(theme_card)

        # 4. Papelera de reciclaje y retención
        recycle_card = CardWidget(container)
        rc_layout = QVBoxLayout(recycle_card)
        rc_layout.setContentsMargins(16, 14, 16, 14)
        rc_layout.setSpacing(12)

        rc_top = QHBoxLayout()
        rc_info = QVBoxLayout()
        rc_title = SubtitleLabel("Papelera de reciclaje y retención", recycle_card)
        rc_desc = CaptionLabel(
            "Los videos eliminados del historial se conservan aquí antes de borrarse permanentemente del disco.",
            recycle_card,
        )
        rc_desc.setStyleSheet("color: #888888;")
        rc_info.addWidget(rc_title)
        rc_info.addWidget(rc_desc)
        rc_top.addLayout(rc_info, stretch=1)

        self.retention_combo = ComboBox(recycle_card)
        self.retention_combo.addItem("24 horas", userData="24h")
        self.retention_combo.addItem("3 días", userData="3d")
        self.retention_combo.addItem("1 semana", userData="7d")
        self.retention_combo.addItem("2 semanas", userData="14d")
        self.retention_combo.addItem("1 mes", userData="30d")
        self.retention_combo.addItem("2 meses", userData="60d")
        self.retention_combo.addItem("3 meses", userData="90d")
        self.retention_combo.addItem("Nunca eliminar automáticamente", userData="never")

        saved_retention = config_manager.get("recycle_bin_retention", "7d")
        idx = 2
        for i in range(self.retention_combo.count()):
            if self.retention_combo.itemData(i) == saved_retention:
                idx = i
                break
        self.retention_combo.setCurrentIndex(idx)
        self.retention_combo.currentIndexChanged.connect(self._on_retention_changed)
        rc_top.addWidget(self.retention_combo)
        rc_layout.addLayout(rc_top)

        rc_bot = QHBoxLayout()
        from downfry.core.recycle_bin import RecycleBinManager
        count, size_str = RecycleBinManager.get_trash_stats()
        self.trash_stats_label = CaptionLabel(
            f"Estado actual: {count} archivos  •  {size_str} en la papelera.",
            recycle_card,
        )
        self.trash_stats_label.setStyleSheet("color: #888888;")
        self.empty_trash_btn = PushButton(FIF.DELETE, "Vaciar papelera ahora", recycle_card)
        self.empty_trash_btn.setMinimumWidth(180)
        self.empty_trash_btn.clicked.connect(self._on_empty_trash)

        rc_bot.addWidget(self.trash_stats_label, stretch=1)
        rc_bot.addWidget(self.empty_trash_btn)
        rc_layout.addLayout(rc_bot)
        layout.addWidget(recycle_card)

        # 5. Registros de actividad (subpágina visor de logs en vivo)
        self.logs_nav_card = _SettingsNavCard(
            FIF.DOCUMENT,
            "Registros de actividad",
            "Ver el historial de descargas, omitidos y errores directamente dentro de la aplicación",
            container,
        )
        self.logs_nav_card.clicked.connect(lambda: self.navigate_to("logs"))
        layout.addWidget(self.logs_nav_card)

        # 6. Motor yt-dlp y Actualizador
        ytdlp_card = CardWidget(container)
        yd_layout = QHBoxLayout(ytdlp_card)
        yd_layout.setContentsMargins(16, 14, 16, 14)

        yd_info = QVBoxLayout()
        yd_title = SubtitleLabel("Motor yt-dlp y Diagnóstico", ytdlp_card)
        try:
            ver = yt_dlp.version.__version__
        except Exception:
            ver = "Instalado"
        self.ver_label = CaptionLabel(f"Downfry v{__version__}  •  yt-dlp: {ver}", ytdlp_card)
        self.ver_label.setStyleSheet("color: #888888;")
        yd_info.addWidget(yd_title)
        yd_info.addWidget(self.ver_label)
        yd_layout.addLayout(yd_info, stretch=1)

        self.open_logs_btn = PushButton(FIF.FOLDER, "Abrir logs", ytdlp_card)
        self.open_logs_btn.setMinimumWidth(120)
        self.open_logs_btn.clicked.connect(self._on_open_logs_folder)
        yd_layout.addWidget(self.open_logs_btn)

        self.update_btn = PushButton(FIF.SYNC, "Actualizar motor", ytdlp_card)
        self.update_btn.setMinimumWidth(155)
        self.update_btn.clicked.connect(self._on_update_ytdlp)
        yd_layout.addWidget(self.update_btn)

        layout.addWidget(ytdlp_card)
        layout.addStretch()

        self.pages_stack.addWidget(self.root_page)

    def _init_downloads_page(self):
        self.downloads_page, container, layout = self._wrap_in_scroll(self.pages_stack)

        # 1. Carpeta de descargas
        dir_card = CardWidget(container)
        dc_layout = QVBoxLayout(dir_card)
        dc_layout.setContentsMargins(16, 14, 16, 14)
        dc_layout.setSpacing(8)

        self.dir_title_label = SubtitleLabel("Carpeta de descargas", dir_card)
        dc_desc = CaptionLabel("Ubicación en tu disco donde se guardarán los videos, playlists y canales.", dir_card)
        dc_desc.setStyleSheet("color: #888888;")
        dc_layout.addWidget(self.dir_title_label)
        dc_layout.addWidget(dc_desc)

        path_box = QHBoxLayout()
        self.dir_input = LineEdit(dir_card)
        self.dir_input.setText(config_manager.get("download_dir", str(Path.home() / "Downloads" / "Downfry")))
        self.dir_input.setReadOnly(True)

        self.browse_btn = PushButton(FIF.FOLDER, "Examinar...", dir_card)
        self.browse_btn.setMinimumWidth(130)
        self.browse_btn.clicked.connect(self._on_browse_folder)

        path_box.addWidget(self.dir_input, stretch=1)
        path_box.addWidget(self.browse_btn)
        dc_layout.addLayout(path_box)
        layout.addWidget(dir_card)

        # 2. Aviso de videos duplicados
        dup_card = CardWidget(container)
        du_layout = QHBoxLayout(dup_card)
        du_layout.setContentsMargins(16, 14, 16, 14)

        du_info = QVBoxLayout()
        du_title = SubtitleLabel("Aviso de videos duplicados", dup_card)
        du_desc = CaptionLabel(
            "Preguntar antes de volver a descargar un video individual que ya existe en el disco o en el historial.",
            dup_card,
        )
        du_desc.setStyleSheet("color: #888888;")
        du_info.addWidget(du_title)
        du_info.addWidget(du_desc)
        du_layout.addLayout(du_info, stretch=1)

        self.dup_switch = SwitchButton(dup_card)
        self.dup_switch.setOnText("Activado")
        self.dup_switch.setOffText("Desactivado")
        self.dup_switch.setChecked(config_manager.get("check_duplicates", True))
        self.dup_switch.checkedChanged.connect(self._on_check_duplicates_changed)
        du_layout.addWidget(self.dup_switch)
        layout.addWidget(dup_card)

        # 3. Límite de velocidad de descarga
        speed_card = CardWidget(container)
        sc_layout = QHBoxLayout(speed_card)
        sc_layout.setContentsMargins(16, 14, 16, 14)

        sc_info = QVBoxLayout()
        sc_title = SubtitleLabel("Límite de velocidad de descarga", speed_card)
        sc_desc = CaptionLabel(
            "Limita la tasa de transferencia por video para no saturar tu conexión. Deja en 0 para velocidad ilimitada.",
            speed_card,
        )
        sc_desc.setStyleSheet("color: #888888;")
        sc_info.addWidget(sc_title)
        sc_info.addWidget(sc_desc)
        sc_layout.addLayout(sc_info, stretch=1)

        speed_box = QHBoxLayout()
        self.speed_input = LineEdit(speed_card)
        self.speed_input.setPlaceholderText("0")
        self.speed_input.setFixedWidth(120)
        curr_spd = config_manager.get("speed_limit_value", 0)
        self.speed_input.setText(self._format_speed_value(curr_spd))
        self.speed_input.editingFinished.connect(self._on_speed_limit_finished)

        self.speed_unit_label = BodyLabel("kbps", speed_card)
        self.speed_unit_label.setStyleSheet("color: #888888;")

        speed_box.addWidget(self.speed_input)
        speed_box.addWidget(self.speed_unit_label)
        sc_layout.addLayout(speed_box)
        layout.addWidget(speed_card)

        # 4. Descargas simultáneas máximas
        conc_card = CardWidget(container)
        cc_layout = QHBoxLayout(conc_card)
        cc_layout.setContentsMargins(16, 14, 16, 14)

        cc_info = QVBoxLayout()
        cc_title = SubtitleLabel("Descargas simultáneas máximas", conc_card)
        cc_desc = CaptionLabel(
            "Controla cuántas descargas corren a la vez en la cola. 1 secuencial es recomendado para evitar bloqueos.",
            conc_card,
        )
        cc_desc.setStyleSheet("color: #888888;")
        cc_info.addWidget(cc_title)
        cc_info.addWidget(cc_desc)
        cc_layout.addLayout(cc_info, stretch=1)

        self.concurrent_combo = ComboBox(conc_card)
        self.concurrent_combo.setFixedWidth(100)
        for n in range(1, 11):
            self.concurrent_combo.addItem(str(n), userData=n)
        curr_conc = int(config_manager.get("max_concurrent_downloads", 1) or 1)
        idx_c = self.concurrent_combo.findData(max(1, min(10, curr_conc)))
        if idx_c >= 0:
            self.concurrent_combo.setCurrentIndex(idx_c)
        self.concurrent_combo.currentIndexChanged.connect(self._on_concurrent_changed)
        cc_layout.addWidget(self.concurrent_combo)
        layout.addWidget(conc_card)

        # 5. Fecha de Publicación en Sistema de Archivos (al final de Descargas)
        pub_date_card = CardWidget(container)
        pd_layout = QHBoxLayout(pub_date_card)
        pd_layout.setContentsMargins(16, 14, 16, 14)

        pd_info = QVBoxLayout()
        pd_title = SubtitleLabel("Usar fecha de publicación como Fecha de Creación del archivo", pub_date_card)
        pd_desc = CaptionLabel(
            "Fija la fecha de creación y modificación del archivo en Windows y Linux con la fecha exacta de publicación del video.",
            pub_date_card,
        )
        pd_desc.setStyleSheet("color: #888888;")
        pd_info.addWidget(pd_title)
        pd_info.addWidget(pd_desc)
        pd_layout.addLayout(pd_info, stretch=1)

        self.pub_date_switch = SwitchButton(pub_date_card)
        self.pub_date_switch.setOnText("Activado")
        self.pub_date_switch.setOffText("Desactivado")
        self.pub_date_switch.setChecked(config_manager.get("preserve_publish_date", True))
        self.pub_date_switch.checkedChanged.connect(self._on_preserve_publish_date_changed)
        pd_layout.addWidget(self.pub_date_switch)
        layout.addWidget(pub_date_card)

        layout.addStretch()
        self.pages_stack.addWidget(self.downloads_page)

    def _init_naming_page(self):
        self.naming_page, container, layout = self._wrap_in_scroll(self.pages_stack)

        self.template_editor = FilenameTemplateEditor(container, show_header=False)
        self.template_editor.template_changed.connect(self._on_filename_template_changed)
        layout.addWidget(self.template_editor)
        layout.addStretch()

        self.pages_stack.addWidget(self.naming_page)

    def _init_logs_page(self):
        self.logs_page = QWidget(self.pages_stack)
        self.logs_page.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(self.logs_page)
        layout.setContentsMargins(30, 8, 30, 24)
        layout.setSpacing(12)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.logs_filter_combo = ComboBox(self.logs_page)
        self.logs_filter_combo.addItem("Todos los eventos", userData="all")
        self.logs_filter_combo.addItem("Errores y avisos", userData="errors")
        self.logs_filter_combo.addItem("Omitidos", userData="skipped")
        self.logs_filter_combo.currentIndexChanged.connect(lambda _idx: self.reload_logs())
        toolbar.addWidget(self.logs_filter_combo)

        toolbar.addStretch()

        self.logs_refresh_btn = PushButton(FIF.SYNC, "Actualizar", self.logs_page)
        self.logs_refresh_btn.clicked.connect(self.reload_logs)
        toolbar.addWidget(self.logs_refresh_btn)

        self.logs_copy_btn = PushButton(FIF.COPY, "Copiar", self.logs_page)
        self.logs_copy_btn.clicked.connect(self._on_copy_logs)
        toolbar.addWidget(self.logs_copy_btn)

        self.logs_folder_btn = PushButton(FIF.FOLDER, "Abrir carpeta", self.logs_page)
        self.logs_folder_btn.clicked.connect(self._on_open_logs_folder)
        toolbar.addWidget(self.logs_folder_btn)

        layout.addLayout(toolbar)

        self.logs_viewer = PlainTextEdit(self.logs_page)
        self.logs_viewer.setReadOnly(True)
        self.logs_viewer.setLineWrapMode(PlainTextEdit.LineWrapMode.NoWrap)
        mono = QFont("Consolas", 9)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.logs_viewer.setFont(mono)
        layout.addWidget(self.logs_viewer, stretch=1)

        self.logs_info_label = CaptionLabel("", self.logs_page)
        self.logs_info_label.setStyleSheet("color: #888888;")
        layout.addWidget(self.logs_info_label)

        self.pages_stack.addWidget(self.logs_page)

    def reload_logs(self):
        """Carga las últimas líneas de downfry.log aplicando el filtro activo."""
        log_file = get_logs_dir() / "downfry.log"
        if not log_file.exists():
            self.logs_viewer.setPlainText("Aún no se ha generado ningún archivo de registro.")
            self.logs_info_label.setText(f"Archivo: {log_file}")
            return
        try:
            all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception as exc:
            self.logs_viewer.setPlainText(f"No se pudo leer el archivo de log: {exc}")
            self.logs_info_label.setText(f"Archivo: {log_file}")
            return

        mode = self.logs_filter_combo.currentData() or "all"
        if mode == "errors":
            filtered = [ln for ln in all_lines if "[WARNING]" in ln or "[ERROR]" in ln or "Error " in ln]
        elif mode == "skipped":
            filtered = [ln for ln in all_lines if "Omitido" in ln or "protegido" in ln or "miembros" in ln]
        else:
            filtered = all_lines

        tail = filtered[-500:]
        self.logs_viewer.setPlainText("\n".join(tail) if tail else "No hay entradas para el filtro seleccionado.")
        sb = self.logs_viewer.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())
        self.logs_info_label.setText(f"Mostrando {len(tail)} de {len(filtered)} líneas  •  {log_file}")

    def _on_copy_logs(self):
        text = self.logs_viewer.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            InfoBar.success(
                title="Copiado",
                content="Registros copiados al portapapeles.",
                position=InfoBarPosition.TOP,
                duration=2000,
                parent=self.window(),
            )

    def navigate_to(self, route_key: str):
        if route_key == "root":
            self.breadcrumb.setCurrentItem("root")
            self.pages_stack.setCurrentWidget(self.root_page)
            return

        if self.breadcrumb.currentItem() and self.breadcrumb.currentItem().routeKey != "root":
            self.breadcrumb.setCurrentItem("root")

        labels = {
            "downloads": "Descargas",
            "naming": "Formato de nombres",
            "logs": "Registros de actividad",
        }
        pages = {
            "downloads": self.downloads_page,
            "naming": self.naming_page,
            "logs": self.logs_page,
        }
        if route_key in labels:
            self.breadcrumb.addItem(route_key, labels[route_key])
            if route_key == "logs":
                self.reload_logs()
            self.pages_stack.setCurrentWidget(pages[route_key])

    def _on_breadcrumb_changed(self, route_key: str):
        if route_key == "root":
            self.pages_stack.setCurrentWidget(self.root_page)
        elif route_key == "downloads":
            self.pages_stack.setCurrentWidget(self.downloads_page)
        elif route_key == "naming":
            self.pages_stack.setCurrentWidget(self.naming_page)
        elif route_key == "logs":
            self.reload_logs()
            self.pages_stack.setCurrentWidget(self.logs_page)

    def _on_filename_template_changed(self, template: str):
        config_manager.set("filename_template", template)
        self.naming_nav_card.set_description(f"Editar formato de nombres de archivo  •  Actual: {template}")

    def _on_speed_limit_finished(self):
        self._on_speed_limit_changed(self.speed_input.text())

    def _on_concurrent_changed(self, idx: int):
        val = int(self.concurrent_combo.currentData() or 1)
        config_manager.set("max_concurrent_downloads", val)
        self.concurrency_changed.emit(val)
        InfoBar.success(
            title="Ajuste guardado",
            content=f"Límite de descargas simultáneas actualizado a {val} (se aplica en vivo).",
            position=InfoBarPosition.TOP,
            duration=2500,
            parent=self.window(),
        )

    def _on_open_logs_folder(self):
        logs_dir = get_logs_dir()
        logs_dir.mkdir(parents=True, exist_ok=True)
        open_in_explorer(str(logs_dir))

    @staticmethod
    def _format_speed_value(val) -> str:
        try:
            num = float(val or 0)
        except (ValueError, TypeError):
            return ""
        if num <= 0:
            return ""
        return str(int(round(num))) if abs(num - round(num)) < 1e-6 else str(num)

    def _on_speed_limit_changed(self, text: str):
        try:
            val = float(text.strip().replace(",", ".")) if text.strip() else 0
            if val < 0:
                val = 0
        except ValueError:
            val = 0
        stored = int(round(val)) if abs(val - round(val)) < 1e-6 else val
        config_manager.set("speed_limit_value", stored)
        config_manager.set("speed_limit_unit", "kbps")
        self.speed_limit_changed.emit(float(stored), "kbps")

    def _on_browse_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Seleccionar carpeta de descargas", self.dir_input.text())
        if folder:
            self.dir_input.setText(folder)
            config_manager.set("download_dir", folder)
            InfoBar.success(
                title="Ajuste guardado",
                content="Carpeta de descargas actualizada.",
                position=InfoBarPosition.TOP,
                duration=3000,
                parent=self.window(),
            )

    def _on_theme_changed(self, idx: int):
        theme_val = self.theme_combo.currentData()
        config_manager.set("theme", theme_val)
        if theme_val == "Dark":
            setTheme(Theme.DARK)
        elif theme_val == "Light":
            setTheme(Theme.LIGHT)
        else:
            setTheme(Theme.AUTO)

    def _on_preserve_publish_date_changed(self, checked: bool):
        config_manager.set("preserve_publish_date", checked)
        st = "activada" if checked else "desactivada"
        InfoBar.success(
            title="Ajuste guardado",
            content=f"Sincronización de fecha de publicación en disco {st}.",
            position=InfoBarPosition.TOP,
            duration=2500,
            parent=self.window(),
        )

    def _on_check_duplicates_changed(self, checked: bool):
        config_manager.set("check_duplicates", checked)
        status_txt = "activada" if checked else "desactivada"
        InfoBar.success(
            title="Ajuste guardado",
            content=f"La verificación de duplicados ha sido {status_txt}.",
            position=InfoBarPosition.TOP,
            duration=2500,
            parent=self.window(),
        )

    def _on_retention_changed(self, idx: int):
        val = self.retention_combo.currentData()
        config_manager.set("recycle_bin_retention", val)
        InfoBar.success(
            title="Ajuste guardado",
            content="Tiempo de retención de papelera actualizado.",
            position=InfoBarPosition.TOP,
            duration=2500,
            parent=self.window(),
        )

    def _on_empty_trash(self):
        from downfry.core.recycle_bin import RecycleBinManager
        count, size_str = RecycleBinManager.get_trash_stats()
        if count == 0:
            InfoBar.info(
                title="Papelera vacía",
                content="No hay archivos en la papelera de reciclaje.",
                position=InfoBarPosition.TOP,
                duration=2500,
                parent=self.window(),
            )
            return

        w = MessageBox(
            "¿Vaciar papelera de reciclaje?",
            f"Se eliminarán permanentemente {count} archivos ({size_str}) del disco. Esta acción no se puede deshacer.",
            self.window(),
        )
        w.yesButton.setText("Sí, vaciar ahora")
        w.cancelButton.setText("Cancelar")
        if w.exec():
            c, _total_bytes = RecycleBinManager.empty_trash()
            self.refresh_trash_stats()
            self.trash_emptied.emit()
            InfoBar.success(
                title="Papelera vaciada",
                content=f"Se han eliminado permanentemente {c} archivos del disco.",
                position=InfoBarPosition.TOP,
                duration=3500,
                parent=self.window(),
            )

    def refresh_speed_limit(self):
        """Sincroniza el límite de velocidad en Configuración desde config_manager sin disparar alertas."""
        curr_spd = config_manager.get("speed_limit_value", 0)

        self.speed_input.blockSignals(True)
        self.speed_input.setText(self._format_speed_value(curr_spd))
        self.speed_input.blockSignals(False)

    def refresh_trash_stats(self):
        from downfry.core.recycle_bin import RecycleBinManager
        new_count, new_size = RecycleBinManager.get_trash_stats()
        self.trash_stats_label.setText(f"Estado actual: {new_count} archivos  •  {new_size} en la papelera.")

    def _on_update_ytdlp(self):
        self.update_btn.setEnabled(False)
        self.update_btn.setText("Actualizando...")
        self.update_thread = UpdateYtDlpThread(self)
        self.update_thread.finished_signal.connect(self._on_update_finished)
        self.update_thread.start()

    def _on_update_finished(self, success: bool, msg: str):
        self.update_btn.setEnabled(True)
        self.update_btn.setText("Actualizar motor")
        if success:
            InfoBar.success(
                title="Actualización completada",
                content=msg,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self.window(),
            )
            try:
                import importlib
                importlib.reload(yt_dlp.version)
                self.ver_label.setText(f"Downfry v{__version__}  •  yt-dlp: {yt_dlp.version.__version__}")
            except Exception:
                pass
        else:
            InfoBar.error(
                title="Error al actualizar",
                content=msg,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self.window(),
            )

from typing import Dict, Any, Optional, List
from PyQt6.QtCore import Qt, QRect, QRectF, QThread, pyqtSignal
from PyQt6.QtGui import QImage, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import (
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
)
from qfluentwidgets import (
    CardWidget,
    SubtitleLabel,
    BodyLabel,
    CaptionLabel,
    PrimaryPushButton,
    FluentIcon as FIF,
)
import requests
from downfry.utils.formatting import format_seconds, parse_iso_date


_PIXMAP_CACHE: Dict[str, QPixmap] = {}


class ImageLoaderThread(QThread):
    """Carga imágenes remotas como QImage (seguro en hilos secundarios; QPixmap solo en GUI)."""

    image_loaded = pyqtSignal(str, QImage)

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self.url = url
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        if not self.url or self._cancelled:
            return
        try:
            resp = requests.get(self.url, timeout=5)
            if self._cancelled:
                return
            if resp.status_code == 200:
                img = QImage()
                if img.loadFromData(resp.content) and not self._cancelled:
                    self.image_loaded.emit(self.url, img)
        except Exception:
            pass


class VideoCard(CardWidget):
    """Tarjeta interactiva para previsualizar el contenido antes de descargarlo."""

    configure_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loader_thread: Optional[ImageLoaderThread] = None
        self._retired_loaders: List[ImageLoaderThread] = []
        self._current_thumb_url: str = ""
        self._is_channel_avatar: bool = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._init_ui()

    def _init_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(18)

        # 1. Miniatura / Avatar
        self.thumb_label = QLabel(self)
        self.thumb_label.setFixedSize(200, 112)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setStyleSheet("border-radius: 8px; background-color: #2b2b2b;")
        layout.addWidget(self.thumb_label, alignment=Qt.AlignmentFlag.AlignVCenter)

        # 2. Detalles de texto
        details_layout = QVBoxLayout()
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(6)
        details_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        # Badge de tipo (Video, Short, Playlist, Canal)
        self.badge_label = CaptionLabel("Contenido", self)
        self.badge_label.setStyleSheet(
            "padding: 2px 8px; border-radius: 4px; background-color: #0078D4; color: white; font-weight: bold;"
        )
        details_layout.addWidget(self.badge_label, alignment=Qt.AlignmentFlag.AlignLeft)

        # Título
        self.title_label = SubtitleLabel("Título del video", self)
        self.title_label.setWordWrap(True)
        details_layout.addWidget(self.title_label)

        # Canal y Metadatos
        meta_layout = QHBoxLayout()
        self.channel_label = BodyLabel("Canal", self)
        self.channel_label.setStyleSheet("color: #888888; font-weight: 500;")
        meta_layout.addWidget(self.channel_label)

        self.info_label = CaptionLabel("", self)
        self.info_label.setStyleSheet("color: #888888;")
        meta_layout.addWidget(self.info_label)
        meta_layout.addStretch()

        details_layout.addLayout(meta_layout)
        layout.addLayout(details_layout, stretch=1)

        # 3. Botón de acción para configurar descarga
        self.download_btn = PrimaryPushButton(FIF.DOWNLOAD, "Descargar", self)
        self.download_btn.setFixedHeight(38)
        self.download_btn.clicked.connect(self.configure_requested.emit)
        layout.addWidget(self.download_btn, alignment=Qt.AlignmentFlag.AlignVCenter)

    def set_data(self, data: Dict[str, Any]):
        title = data.get("title", "Sin título")
        channel = data.get("channel", "YouTube")
        content_type = data.get("type", "video")
        thumbnail_url = data.get("thumbnail", "")
        duration = data.get("duration", 0)
        upload_date_raw = data.get("upload_date", "")
        is_playlist = data.get("is_playlist", False)
        item_count = data.get("item_count", 0)

        self.title_label.setText(title)
        self.channel_label.setText(f"👤 {channel}")

        chapters_count = data.get("chapters_count", 0)
        chapters_badge = f"  •  📑 {chapters_count} capítulos" if chapters_count > 0 else ""

        # Configurar tamaño de miniatura (avatar circular 1:1 para canales, 16:9 para videos/playlists)
        self._is_channel_avatar = content_type == "channel"
        if self._is_channel_avatar:
            self.thumb_label.setFixedSize(112, 112)
            self.thumb_label.setStyleSheet("border-radius: 56px; background-color: #2b2b2b;")
        else:
            self.thumb_label.setFixedSize(200, 112)
            self.thumb_label.setStyleSheet("border-radius: 8px; background-color: #2b2b2b;")

        # Configurar badges y metadatos
        if content_type == "short":
            self.badge_label.setText("⚡ Short")
            self.badge_label.setStyleSheet("padding: 2px 8px; border-radius: 4px; background-color: #D83B01; color: white; font-weight: bold;")
            self.info_label.setText(f"⏱️ {format_seconds(duration)}")
        elif content_type == "channel":
            self.badge_label.setText("📢 Canal Completo")
            self.badge_label.setStyleSheet("padding: 2px 8px; border-radius: 4px; background-color: #881798; color: white; font-weight: bold;")
            self.info_label.setText("Se organizará por Año / Mes / Categoría")
        elif is_playlist or content_type == "playlist":
            self.badge_label.setText("📑 Playlist")
            self.badge_label.setStyleSheet("padding: 2px 8px; border-radius: 4px; background-color: #107C41; color: white; font-weight: bold;")
            self.info_label.setText(f"📁 {item_count} videos")
        else:
            self.badge_label.setText("🎬 Video")
            self.badge_label.setStyleSheet("padding: 2px 8px; border-radius: 4px; background-color: #0078D4; color: white; font-weight: bold;")
            iso_date, _, _ = parse_iso_date(upload_date_raw)
            date_info = f"  •  📅 {iso_date}" if upload_date_raw else ""
            self.info_label.setText(f"⏱️ {format_seconds(duration)}{date_info}{chapters_badge}")

        # Cancelar cargador anterior de forma segura aunque ya se haya eliminado en Qt
        if self.loader_thread is not None:
            prev = self.loader_thread
            self.loader_thread = None
            try:
                if prev.isRunning():
                    prev.cancel()
                    try:
                        prev.image_loaded.disconnect()
                    except (TypeError, RuntimeError):
                        pass
                    self._retired_loaders.append(prev)
            except RuntimeError:
                pass

        # Cargar miniatura (caché de QPixmap siempre en hilo GUI)
        self._current_thumb_url = thumbnail_url
        self.thumb_label.clear()
        if not thumbnail_url:
            return

        if thumbnail_url in _PIXMAP_CACHE:
            self._apply_pixmap(_PIXMAP_CACHE[thumbnail_url])
            return

        thread = ImageLoaderThread(thumbnail_url, self)
        thread.finished.connect(lambda t=thread: self._on_loader_finished(t))
        thread.image_loaded.connect(self._on_image_loaded)
        self.loader_thread = thread
        thread.start()

    def _on_loader_finished(self, thread: ImageLoaderThread):
        if self.loader_thread is thread:
            self.loader_thread = None
        if thread in self._retired_loaders:
            self._retired_loaders.remove(thread)
        try:
            thread.deleteLater()
        except RuntimeError:
            pass

    def _apply_pixmap(self, pixmap: QPixmap):
        target = self.thumb_label.size()
        w, h = target.width(), target.height()
        scaled = pixmap.scaled(
            target,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        # Recorte centrado exacto sin estirar ni deformar la proporción original
        x = max(0, (scaled.width() - w) // 2)
        y = max(0, (scaled.height() - h) // 2)
        cropped = scaled.copy(QRect(x, y, w, h))

        rounded = QPixmap(w, h)
        rounded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(rounded)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        radius = min(w, h) / 2.0 if self._is_channel_avatar else 8.0
        path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, cropped)
        painter.end()

        self.thumb_label.setPixmap(rounded)

    def _on_image_loaded(self, url: str, image: QImage):
        if image.isNull():
            return
        pixmap = QPixmap.fromImage(image)
        if len(_PIXMAP_CACHE) > 50:
            _PIXMAP_CACHE.pop(next(iter(_PIXMAP_CACHE)))
        _PIXMAP_CACHE[url] = pixmap
        if url == self._current_thumb_url:
            self._apply_pixmap(pixmap)

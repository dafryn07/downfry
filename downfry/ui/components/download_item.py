from typing import Dict, Optional, Tuple
from PyQt6.QtCore import QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    FluentIcon as FIF,
    ProgressBar,
    PushButton,
    TransparentToolButton,
)


class _ThreadBranchWidget(QWidget):
    """Dibuja una línea vertical y flecha tipo hilo de comentarios conectada al sub-elemento."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_last: bool = False
        self.setFixedWidth(26)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

    def set_is_last(self, is_last: bool):
        if self.is_last != is_last:
            self.is_last = is_last
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        h = self.height()
        if h <= 4:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(136, 136, 136, 150)
        pen = QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        rail_x = 9.0
        mid_y = h / 2.0
        end_x = 20.0
        curve_r = 6.0

        # Línea vertical principal del hilo
        bottom_y = max(0.0, mid_y - curve_r) if self.is_last else float(h)
        painter.drawLine(QPointF(rail_x, 0.0), QPointF(rail_x, bottom_y))

        # Curva hacia la derecha hasta la punta de la flecha
        branch = QPainterPath()
        branch.moveTo(rail_x, max(0.0, mid_y - curve_r))
        branch.quadTo(rail_x, mid_y, rail_x + curve_r, mid_y)
        branch.lineTo(end_x, mid_y)
        painter.drawPath(branch)

        # Punta de flecha derecha apuntando a la sub-tarjeta
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        arrow = QPolygonF(
            [
                QPointF(end_x + 4.5, mid_y),
                QPointF(end_x - 0.5, mid_y - 3.2),
                QPointF(end_x - 0.5, mid_y + 3.2),
            ]
        )
        painter.drawPolygon(arrow)


class _BatchSubItemCard(QFrame):
    """Sub-tarjeta compacta para mostrar el progreso individual de un video dentro de un lote."""

    def __init__(self, title: str, detail_text: str = "", parent=None):
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setStyleSheet(
            "_BatchSubItemCard { "
            "border: 1px solid rgba(128, 128, 128, 0.28); "
            "border-radius: 6px; "
            "background-color: rgba(128, 128, 128, 0.06); "
            "}"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(4)

        self.title_label = CaptionLabel(title, self)
        self.title_label.setStyleSheet("font-weight: bold; background: transparent; border: none;")
        self.title_label.setWordWrap(True)
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.title_label)

        self.progress_bar = ProgressBar(self)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.detail_label = CaptionLabel(detail_text, self)
        self.detail_label.setStyleSheet("color: #0078D4; background: transparent; border: none;")
        self.detail_label.setWordWrap(True)
        self.detail_label.setMinimumWidth(0)
        self.detail_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.detail_label)


class DownloadItemCard(CardWidget):
    """Tarjeta individual que representa una descarga activa, en cola o finalizada."""

    cancel_requested = pyqtSignal()
    retry_requested = pyqtSignal()

    def __init__(self, title: str, target_dir: str = "", show_cancel_btn: bool = True, parent=None):
        super().__init__(parent)
        self.title = title
        self.target_dir = target_dir
        self._show_cancel_btn = show_cancel_btn
        self.last_filepath: Optional[str] = None
        self.state: str = "running"  # "queued" | "running" | "completed" | "error" | "cancelled"
        self._subitem_rows: Dict[str, Tuple[QWidget, _ThreadBranchWidget, _BatchSubItemCard]] = {}
        self._is_batch_mode: bool = not show_cancel_btn
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)

        top_layout = QHBoxLayout()
        self.title_label = BodyLabel(self.title, self)
        self.title_label.setStyleSheet("font-weight: bold;")
        self.title_label.setWordWrap(True)
        self.title_label.setMinimumWidth(0)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top_layout.addWidget(self.title_label, stretch=1)

        self.play_btn = PushButton(FIF.PLAY, "Abrir", self)
        self.play_btn.setVisible(False)
        self.play_btn.clicked.connect(self._on_open_file)
        top_layout.addWidget(self.play_btn)

        self.open_folder_btn = PushButton(FIF.FOLDER, "En Explorador", self)
        self.open_folder_btn.setVisible(False)
        self.open_folder_btn.clicked.connect(self._on_open_folder)
        top_layout.addWidget(self.open_folder_btn)

        self.retry_btn = PushButton(FIF.SYNC, "Reintentar", self)
        self.retry_btn.setVisible(False)
        self.retry_btn.clicked.connect(self.retry_requested.emit)
        top_layout.addWidget(self.retry_btn)

        self.cancel_btn = TransparentToolButton(FIF.CLOSE, self)
        self.cancel_btn.setToolTip("Cancelar descarga")
        self.cancel_btn.setVisible(self._show_cancel_btn)
        self.cancel_btn.clicked.connect(self.cancel_requested.emit)
        top_layout.addWidget(self.cancel_btn)

        layout.addLayout(top_layout)

        self.progress_bar = ProgressBar(self)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedHeight(6)
        layout.addWidget(self.progress_bar)

        bottom_layout = QHBoxLayout()
        bottom_layout.setSpacing(12)
        self.status_label = CaptionLabel("", self)
        self.status_label.setStyleSheet("color: #888888;")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumWidth(0)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.setVisible(False)
        bottom_layout.addWidget(self.status_label, stretch=1)

        self.stats_label = CaptionLabel("Iniciando descarga...", self)
        self.stats_label.setStyleSheet("color: #0078D4; font-weight: 500;")
        self.stats_label.setWordWrap(True)
        self.stats_label.setMinimumWidth(0)
        self.stats_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.stats_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bottom_layout.addWidget(self.stats_label)

        layout.addLayout(bottom_layout)

        # Contenedor anidado estilo hilo para sub-descargas paralelas en playlists y canales
        self.subitems_container = QWidget(self)
        self.subitems_container.setMinimumWidth(0)
        self.subitems_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.subitems_layout = QVBoxLayout(self.subitems_container)
        self.subitems_layout.setContentsMargins(6, 4, 0, 0)
        self.subitems_layout.setSpacing(6)
        self.subitems_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        self.subitems_container.setVisible(False)
        layout.addWidget(self.subitems_container)

    def _relayout_card(self):
        """Recalcula la altura exacta de la tarjeta y su contenedor padre sin dejar huecos vacíos."""
        self.subitems_container.updateGeometry()
        self.subitems_container.adjustSize()
        self.updateGeometry()
        self.adjustSize()
        parent = self.parentWidget()
        if parent is not None:
            parent.updateGeometry()

    def _refresh_branch_connectors(self):
        rows = list(self._subitem_rows.values())
        total = len(rows)
        for idx, (_row_w, branch_w, _card_w) in enumerate(rows):
            branch_w.set_is_last(idx == total - 1)

    def update_subitem(self, item_key: str, title: str, percent: float, detail_text: str, state: str):
        """Agrega, actualiza o retira una sub-tarjeta individual dentro de la descarga por lote."""
        if state in ("finished", "error", "cancelled"):
            entry = self._subitem_rows.pop(item_key, None)
            if entry is not None:
                row_w, _branch_w, _card_w = entry
                row_w.hide()
                self.subitems_layout.removeWidget(row_w)
                row_w.deleteLater()
            self._refresh_branch_connectors()
            if not self._subitem_rows:
                self.subitems_container.setVisible(False)
            self._relayout_card()
            return

        created_new = False
        if item_key not in self._subitem_rows:
            row_w = QWidget(self.subitems_container)
            row_w.setMinimumWidth(0)
            row_w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
            row_layout = QHBoxLayout(row_w)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(4)

            branch_w = _ThreadBranchWidget(row_w)
            card_w = _BatchSubItemCard(title, detail_text, row_w)
            row_layout.addWidget(branch_w)
            row_layout.addWidget(card_w, stretch=1)

            self._subitem_rows[item_key] = (row_w, branch_w, card_w)
            self.subitems_layout.addWidget(row_w)
            self.subitems_container.setVisible(True)
            self._refresh_branch_connectors()
            created_new = True

        _row_w, _branch_w, card_w = self._subitem_rows[item_key]
        if title:
            card_w.title_label.setText(title)
        if percent >= 0:
            card_w.progress_bar.setValue(int(max(0, min(100, percent))))
        card_w.detail_label.setText(detail_text)
        if created_new:
            self._relayout_card()

    def clear_subitems(self):
        for row_w, _branch_w, _card_w in list(self._subitem_rows.values()):
            row_w.hide()
            self.subitems_layout.removeWidget(row_w)
            row_w.deleteLater()
        self._subitem_rows.clear()
        self.subitems_container.setVisible(False)
        self._relayout_card()

    def _on_open_file(self):
        from downfry.utils.formatting import open_file
        if self.last_filepath:
            open_file(self.last_filepath)

    def _on_open_folder(self):
        from downfry.utils.formatting import open_in_explorer
        target = self.last_filepath or self.target_dir
        if target:
            open_in_explorer(target)

    def set_queued(self):
        self.state = "queued"
        self.progress_bar.setValue(0)
        self.status_label.setText("")
        self.status_label.setVisible(False)
        self.stats_label.setText("⏳ En cola · Esperando turno")
        self.stats_label.setStyleSheet("color: #888888; font-weight: 500;")
        self.cancel_btn.setVisible(self._show_cancel_btn)
        self.retry_btn.setVisible(False)
        self.play_btn.setVisible(False)
        self.open_folder_btn.setVisible(False)

    def set_running(self):
        self.state = "running"
        self.status_label.setText("")
        self.status_label.setVisible(False)
        self.stats_label.setText("Iniciando descarga...")
        self.stats_label.setStyleSheet("color: #0078D4; font-weight: 500;")
        self.cancel_btn.setVisible(self._show_cancel_btn)
        self.retry_btn.setVisible(False)

    def update_progress(self, percent: float, speed_str: str, eta_str: str, size_str: str):
        self.progress_bar.setValue(int(percent))
        self.status_label.setText("")
        self.status_label.setVisible(False)
        self.stats_label.setText(f"{percent:.1f}%  •  {speed_str}  •  ETA: {eta_str}  •  {size_str}")
        self.stats_label.setStyleSheet("color: #0078D4; font-weight: 500;")

    def update_batch_progress(self, current: int, total: int, title: str):
        self._is_batch_mode = True
        pct = int((current / total) * 100) if total > 0 else 0
        self.progress_bar.setValue(pct)
        self.status_label.setText("")
        self.status_label.setVisible(False)
        self.stats_label.setText(f"Descargando {current} de {total} ({pct}%)")
        self.stats_label.setStyleSheet("color: #0078D4; font-weight: 500;")

    def update_status(self, status: str):
        clean_status = str(status or "").strip()
        if not clean_status:
            return
        if self.state == "completed":
            if clean_status.startswith(("Finalizado:", "¡Completados", "Sin videos")):
                self.status_label.setText(clean_status)
                self.status_label.setStyleSheet("color: #0078D4; font-weight: 500;")
                self.status_label.setVisible(True)
                self._relayout_card()
            return
        if "Guardado en:" in clean_status:
            self.status_label.setText("")
            self.status_label.setVisible(False)
            self.stats_label.setText("✅ Descarga completada")
            self.stats_label.setStyleSheet("color: #107C41; font-weight: bold;")
            return
        if self._is_batch_mode and (clean_status.startswith("[") or clean_status.startswith("Descargando")):
            return
        if clean_status.startswith("Descargando"):
            self.status_label.setText("")
            self.status_label.setVisible(False)
            return
        self.stats_label.setText(clean_status)

    def set_completed(self, filepath: str):
        self.clear_subitems()
        self.state = "completed"
        self.last_filepath = filepath
        self.progress_bar.setValue(100)
        self.status_label.setText("")
        self.status_label.setVisible(False)
        self.stats_label.setText("✅ Descarga completada")
        self.stats_label.setStyleSheet("color: #107C41; font-weight: bold;")
        self.setToolTip(f"Ubicación: {filepath}")
        self.play_btn.setVisible(True)
        self.open_folder_btn.setVisible(True)
        self.cancel_btn.setVisible(False)
        self.retry_btn.setVisible(False)
        self._relayout_card()

    def set_error(self, err_msg: str):
        self.clear_subitems()
        self.state = "error"
        self.status_label.setText(err_msg)
        self.status_label.setStyleSheet("color: #D83B01; font-weight: 500;")
        self.status_label.setVisible(True)
        self.stats_label.setText("❌ Error en la descarga")
        self.stats_label.setStyleSheet("color: #D83B01; font-weight: bold;")
        self.cancel_btn.setVisible(False)
        self.retry_btn.setVisible(True)
        self._relayout_card()

    def set_cancelled(self):
        self.clear_subitems()
        self.state = "cancelled"
        self.status_label.setText("")
        self.status_label.setVisible(False)
        self.stats_label.setText("⏹️ Cancelada")
        self.stats_label.setStyleSheet("color: #888888; font-weight: bold;")
        self.cancel_btn.setVisible(False)
        self.retry_btn.setVisible(True)
        self._relayout_card()
        self.cancel_btn.setVisible(False)
        self.retry_btn.setVisible(True)

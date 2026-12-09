from typing import Dict, Any, List, Optional, Tuple
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QScrollArea,
)
from qfluentwidgets import (
    TitleLabel,
    SubtitleLabel,
    CaptionLabel,
    CardWidget,
    ProgressBar,
    PushButton,
    InfoBar,
    InfoBarPosition,
    FluentIcon as FIF,
)
from downfry.config import config_manager
from downfry.core.downloader import DownloadWorker
from downfry.ui.components.download_item import DownloadItemCard


class QueueView(QWidget):
    """Vista de cola y progreso de descargas en tiempo real con concurrencia acotada."""

    download_finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("QueueView")
        self.active_workers: List[DownloadWorker] = []
        self.pending_jobs: List[Tuple[DownloadWorker, DownloadItemCard, str, bool]] = []
        self.batch_workers: List[DownloadWorker] = []
        self.current_batch_worker: Optional[DownloadWorker] = None
        self.item_cards: List[DownloadItemCard] = []
        self._init_ui()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(30, 24, 30, 24)
        main_layout.setSpacing(16)

        header_row = QHBoxLayout()
        header = TitleLabel("Descargas en Curso", self)
        header_row.addWidget(header)
        header_row.addStretch()

        self.clear_finished_btn = PushButton(FIF.DELETE, "Limpiar finalizadas", self)
        self.clear_finished_btn.setEnabled(False)
        self.clear_finished_btn.clicked.connect(self.clear_finished)
        header_row.addWidget(self.clear_finished_btn)
        main_layout.addLayout(header_row)

        self.batch_card = CardWidget(self)
        self.batch_card.setVisible(False)
        bc_layout = QVBoxLayout(self.batch_card)
        bc_layout.setContentsMargins(16, 12, 16, 12)
        bc_layout.setSpacing(8)

        self.batch_title_label = SubtitleLabel("Progreso de Lista / Canal", self.batch_card)
        self.batch_title_label.setWordWrap(True)
        bc_layout.addWidget(self.batch_title_label)

        self.batch_progress_bar = ProgressBar(self.batch_card)
        self.batch_progress_bar.setValue(0)
        bc_layout.addWidget(self.batch_progress_bar)

        status_row = QHBoxLayout()
        self.batch_status_label = CaptionLabel("0 / 0 completados", self.batch_card)
        self.batch_status_label.setWordWrap(True)
        self.batch_status_label.setStyleSheet("color: #0078D4; font-weight: bold;")
        status_row.addWidget(self.batch_status_label, stretch=1)

        self.batch_cancel_btn = PushButton(FIF.CLOSE, "🛑 Detener / Cancelar Lista", self.batch_card)
        self.batch_cancel_btn.setStyleSheet(
            "background-color: #D83B01; color: white; font-weight: bold; border-radius: 6px; padding: 4px 12px;"
        )
        self.batch_cancel_btn.clicked.connect(self._on_cancel_batch)
        status_row.addWidget(self.batch_cancel_btn)

        bc_layout.addLayout(status_row)
        main_layout.addWidget(self.batch_card)

        self.empty_card = CardWidget(self)
        empty_layout = QVBoxLayout(self.empty_card)
        empty_layout.setContentsMargins(40, 40, 40, 40)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_label = SubtitleLabel("No hay descargas activas", self.empty_card)
        empty_sub = CaptionLabel(
            "Las descargas que inicies aparecerán aquí con su velocidad, ruta en disco y progreso.",
            self.empty_card,
        )
        empty_sub.setStyleSheet("color: #888888;")
        empty_layout.addWidget(empty_label, alignment=Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_sub, alignment=Qt.AlignmentFlag.AlignCenter)
        main_layout.addWidget(self.empty_card)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        self.items_container = QWidget()
        self.items_layout = QVBoxLayout(self.items_container)
        self.items_layout.setContentsMargins(0, 0, 0, 0)
        self.items_layout.setSpacing(12)
        self.items_layout.addStretch()

        self.scroll.setWidget(self.items_container)
        self.scroll.setVisible(False)
        main_layout.addWidget(self.scroll, stretch=1)

    @staticmethod
    def _get_max_concurrent() -> int:
        try:
            val = int(config_manager.get("max_concurrent_downloads", 1))
        except (ValueError, TypeError):
            val = 1
        return max(1, min(5, val))

    def _refresh_clear_button(self):
        has_finished = any(c.state in ("completed", "error", "cancelled") for c in self.item_cards)
        self.clear_finished_btn.setEnabled(has_finished)

    def add_download(self, url: str, info: Dict[str, Any], options: Dict[str, Any]):
        self.empty_card.setVisible(False)
        self.scroll.setVisible(True)

        title = info.get("title", "Descarga")
        target_dir = options.get("target_dir", "")
        is_batch = bool(info.get("is_playlist", False) or info.get("type") in ("playlist", "channel"))

        item_card = DownloadItemCard(title, target_dir=target_dir, parent=self.items_container)
        self.item_cards.insert(0, item_card)
        self.items_layout.insertWidget(0, item_card)

        worker = DownloadWorker(
            url=url,
            target_dir=target_dir,
            mode=options.get("mode", "video"),
            quality=options.get("quality", "best"),
            audio_format=options.get("audio_format", "mp3"),
            audio_bitrate=options.get("audio_bitrate", "320"),
            embed_subtitles=options.get("embed_subtitles", True),
            embed_thumbnail=options.get("embed_thumbnail", True),
            embed_metadata=options.get("embed_metadata", True),
            embed_chapters=options.get("embed_chapters", True),
            preserve_publish_date=options.get("preserve_publish_date", True),
            speed_limit_value=options.get("speed_limit_value", 0),
            speed_limit_unit=options.get("speed_limit_unit", "MB/s"),
            include_videos=options.get("include_videos", True),
            include_shorts=options.get("include_shorts", True),
            include_lives=options.get("include_lives", True),
            preloaded_info=info,
            parent=self,
        )

        worker.finished.connect(worker.deleteLater)
        worker.progress_changed.connect(item_card.update_progress)
        worker.status_changed.connect(item_card.update_status)

        if is_batch:
            worker.batch_progress.connect(item_card.update_batch_progress)
            worker.batch_progress.connect(self._on_batch_progress)

        # En lotes, item_completed solo actualiza last_filepath sin marcar completada la tarjeta global
        worker.item_completed.connect(lambda fp, c=item_card: setattr(c, "last_filepath", fp))
        worker.all_completed.connect(
            lambda dir_path, w=worker, c=item_card, t=title: self._on_download_finished(w, c, t, dir_path)
        )
        worker.error_occurred.connect(
            lambda err, w=worker, c=item_card: self._on_worker_error(w, c, err)
        )
        if hasattr(worker, "cancelled"):
            worker.cancelled.connect(
                lambda w=worker, c=item_card: self._on_worker_cancelled(w, c)
            )

        item_card.cancel_requested.connect(lambda w=worker, c=item_card: self._on_cancel_item(w, c))
        item_card.retry_requested.connect(
            lambda c=item_card, u=url, i=info, o=options: self._on_retry_item(c, u, i, o)
        )

        if len(self.active_workers) < self._get_max_concurrent():
            self._start_worker(worker, item_card, title, is_batch)
        else:
            item_card.set_queued()
            self.pending_jobs.append((worker, item_card, title, is_batch))

        self._refresh_clear_button()

    def _start_worker(self, worker: DownloadWorker, item_card: DownloadItemCard, title: str, is_batch: bool):
        item_card.set_running()
        self.active_workers.append(worker)
        if is_batch:
            self.batch_workers.append(worker)
            self.current_batch_worker = worker
            self.batch_progress_bar.setValue(0)
            self.batch_status_label.setText("0 / 0 completados")
            self.batch_status_label.setStyleSheet("color: #0078D4; font-weight: bold;")
            self.batch_title_label.setText(f"Descargando colección: {title}")
            self.batch_card.setVisible(True)
            self.batch_cancel_btn.setEnabled(True)
        worker.start()

    def _release_worker(self, worker: DownloadWorker):
        if worker in self.active_workers:
            self.active_workers.remove(worker)
        if worker in self.batch_workers:
            self.batch_workers.remove(worker)
            if self.batch_workers:
                self.current_batch_worker = self.batch_workers[-1]
                self.batch_card.setVisible(True)
                self.batch_cancel_btn.setEnabled(True)
            else:
                self.current_batch_worker = None
                self.batch_card.setVisible(False)
                self.batch_cancel_btn.setEnabled(False)

    def _drain_queue(self):
        limit = self._get_max_concurrent()
        while len(self.active_workers) < limit and self.pending_jobs:
            worker, item_card, title, is_batch = self.pending_jobs.pop(0)
            self._start_worker(worker, item_card, title, is_batch)

    def _on_cancel_item(self, worker: DownloadWorker, item_card: DownloadItemCard):
        for idx, (pw, _pc, _pt, _pb) in enumerate(self.pending_jobs):
            if pw is worker:
                self.pending_jobs.pop(idx)
                item_card.set_cancelled()
                worker.deleteLater()
                self._refresh_clear_button()
                return
        if worker in self.active_workers:
            worker.cancel()

    def _on_worker_cancelled(self, worker: DownloadWorker, item_card: DownloadItemCard):
        item_card.set_cancelled()
        self._release_worker(worker)
        self._refresh_clear_button()
        self._drain_queue()

    def _on_retry_item(self, old_card: DownloadItemCard, url: str, info: Dict[str, Any], options: Dict[str, Any]):
        if old_card in self.item_cards:
            self.item_cards.remove(old_card)
        self.items_layout.removeWidget(old_card)
        old_card.deleteLater()
        self.add_download(url, info, options)

    def _on_worker_error(self, worker: DownloadWorker, item_card: DownloadItemCard, err: str):
        self._release_worker(worker)
        item_card.set_error(err)
        self._refresh_clear_button()
        self._drain_queue()

        win = self.window()
        InfoBar.error(
            title="Error en la descarga",
            content=err,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=6000,
            parent=win if win is not None else self,
        )

    def _on_cancel_batch(self):
        if self.current_batch_worker:
            self.current_batch_worker.cancel()
            self.batch_status_label.setText("⏹️ Descarga de lista/canal detenida por el usuario")
            self.batch_status_label.setStyleSheet("color: #D83B01; font-weight: bold;")
            self.batch_cancel_btn.setEnabled(False)

    def _on_batch_progress(self, current: int, total: int, current_title: str):
        if total > 0:
            pct = int((current / total) * 100)
            self.batch_progress_bar.setValue(pct)
            self.batch_status_label.setText(f"[{current}/{total}] {current_title}")

    def _on_download_finished(self, worker: DownloadWorker, item_card: DownloadItemCard, title: str, dir_path: str):
        item_card.set_completed(item_card.last_filepath or dir_path)
        self._release_worker(worker)
        self._refresh_clear_button()
        self._drain_queue()
        self.download_finished.emit()

        win = self.window()
        InfoBar.success(
            title="Descarga Finalizada",
            content=f"'{title}' guardado en: {dir_path}",
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=5000,
            parent=win if win is not None else self,
        )

    def clear_finished(self):
        remaining = []
        for card in self.item_cards:
            if card.state in ("completed", "error", "cancelled"):
                self.items_layout.removeWidget(card)
                card.deleteLater()
            else:
                remaining.append(card)
        self.item_cards = remaining
        if not self.item_cards:
            self.scroll.setVisible(False)
            self.empty_card.setVisible(True)
        self._refresh_clear_button()

    def has_active_or_pending(self) -> int:
        running = sum(1 for w in self.active_workers if w.isRunning())
        return running + len(self.pending_jobs)

    def cancel_all_and_wait(self, timeout_ms: int = 3000):
        for worker, item_card, _t, _b in list(self.pending_jobs):
            item_card.set_cancelled()
            worker.deleteLater()
        self.pending_jobs.clear()

        for worker in list(self.active_workers):
            try:
                worker.cancel()
            except Exception:
                pass
        for worker in list(self.active_workers):
            try:
                if worker.isRunning():
                    worker.wait(timeout_ms)
            except Exception:
                pass

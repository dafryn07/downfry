from typing import Dict, Any, List, Optional, Tuple
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
)
from qfluentwidgets import (
    TitleLabel,
    SubtitleLabel,
    CaptionLabel,
    CardWidget,
    PushButton,
    ScrollArea,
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

        self.batch_cancel_btn = PushButton(FIF.CLOSE, "Cancelar descarga", self)
        self.batch_cancel_btn.setStyleSheet(
            "PushButton { background-color: #D83B01; color: white; font-weight: bold; "
            "border-radius: 6px; padding: 6px 14px 6px 34px; } "
            "PushButton:disabled { background-color: rgba(128, 128, 128, 0.25); "
            "color: rgba(255, 255, 255, 0.45); }"
        )
        self.batch_cancel_btn.setEnabled(False)
        self.batch_cancel_btn.clicked.connect(self._on_cancel_batch)
        header_row.addWidget(self.batch_cancel_btn)
        main_layout.addLayout(header_row)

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

        self.scroll = ScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.enableTransparentBackground()

        self.items_container = QWidget()
        self.items_container.setStyleSheet("background: transparent;")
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
        return max(1, min(10, val))

    def _refresh_cancel_button(self):
        has_active = bool(self.active_workers or self.pending_jobs or self.batch_workers)
        self.batch_cancel_btn.setEnabled(has_active)

    def add_download(self, url: str, info: Dict[str, Any], options: Dict[str, Any]):
        self.empty_card.setVisible(False)
        self.scroll.setVisible(True)

        title = info.get("title", "Descarga")
        target_dir = options.get("target_dir", "")
        is_batch = bool(info.get("is_playlist", False) or info.get("type") in ("playlist", "channel"))

        item_card = DownloadItemCard(
            title,
            target_dir=target_dir,
            show_cancel_btn=not is_batch,
            parent=self.items_container,
        )
        self.item_cards.insert(0, item_card)
        self.items_layout.insertWidget(0, item_card)

        worker = DownloadWorker(
            url=url,
            target_dir=target_dir,
            mode=options.get("mode", "video"),
            quality=options.get("quality", "best"),
            audio_format=options.get("audio_format", "m4a"),
            audio_bitrate=options.get("audio_bitrate", "128"),
            embed_subtitles=options.get("embed_subtitles", True),
            embed_thumbnail=options.get("embed_thumbnail", True),
            embed_metadata=options.get("embed_metadata", True),
            embed_chapters=options.get("embed_chapters", True),
            preserve_publish_date=options.get("preserve_publish_date", True),
            speed_limit_value=options.get("speed_limit_value", 0),
            speed_limit_unit=options.get("speed_limit_unit", "kbps"),
            include_videos=options.get("include_videos", True),
            include_shorts=options.get("include_shorts", True),
            include_lives=options.get("include_lives", True),
            date_from=options.get("date_from"),
            date_to=options.get("date_to"),
            preloaded_info=info,
            parent=self,
        )

        worker.finished.connect(worker.deleteLater)
        worker.status_changed.connect(item_card.update_status)

        if is_batch:
            worker.batch_progress.connect(item_card.update_batch_progress)
            worker.subitem_updated.connect(item_card.update_subitem)
        else:
            worker.progress_changed.connect(item_card.update_progress)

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

        self._refresh_cancel_button()

    def _start_worker(self, worker: DownloadWorker, item_card: DownloadItemCard, title: str, is_batch: bool):
        item_card.set_running()
        self.active_workers.append(worker)
        if is_batch:
            self.batch_workers.append(worker)
            self.current_batch_worker = worker
        self._refresh_cancel_button()
        worker.start()

    def _release_worker(self, worker: DownloadWorker):
        if worker in self.active_workers:
            self.active_workers.remove(worker)
        if worker in self.batch_workers:
            self.batch_workers.remove(worker)
            self.current_batch_worker = self.batch_workers[-1] if self.batch_workers else None

    def _drain_queue(self):
        limit = self._get_max_concurrent()
        while len(self.active_workers) < limit and self.pending_jobs:
            worker, item_card, title, is_batch = self.pending_jobs.pop(0)
            self._start_worker(worker, item_card, title, is_batch)

    def on_concurrency_changed(self, _new_limit: int = 1):
        """Aplica en vivo aumentos del límite de descargas simultáneas a la cola pendiente."""
        self._drain_queue()

    def on_speed_limit_changed(self, value: float, unit: str = "kbps"):
        """Aplica en vivo el nuevo límite de velocidad a todos los workers activos y pendientes."""
        for worker in list(self.active_workers):
            if hasattr(worker, "set_speed_limit"):
                worker.set_speed_limit(value, unit)
        for worker, _card, _title, _is_batch in list(self.pending_jobs):
            if hasattr(worker, "set_speed_limit"):
                worker.set_speed_limit(value, unit)

    def _on_cancel_item(self, worker: DownloadWorker, item_card: DownloadItemCard):
        for idx, (pw, _pc, _pt, _pb) in enumerate(self.pending_jobs):
            if pw is worker:
                self.pending_jobs.pop(idx)
                item_card.set_cancelled()
                worker.deleteLater()
                self._refresh_cancel_button()
                return
        if worker in self.active_workers:
            worker.cancel()

    def _on_worker_cancelled(self, worker: DownloadWorker, item_card: DownloadItemCard):
        item_card.set_cancelled()
        self._release_worker(worker)
        self._refresh_cancel_button()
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
        self._refresh_cancel_button()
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
        if self.current_batch_worker is not None:
            self.current_batch_worker.cancel()
        else:
            for worker, item_card, _t, _b in list(self.pending_jobs):
                item_card.set_cancelled()
                worker.deleteLater()
            self.pending_jobs.clear()
            for worker in list(self.active_workers):
                worker.cancel()
        self._refresh_cancel_button()

    def _on_download_finished(self, worker: DownloadWorker, item_card: DownloadItemCard, title: str, dir_path: str):
        item_card.set_completed(item_card.last_filepath or dir_path)
        self._release_worker(worker)
        self._refresh_cancel_button()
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
        self._refresh_cancel_button()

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

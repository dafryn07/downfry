import inspect
from unittest.mock import MagicMock, patch

from helpers import IsolatedConfigTestCase
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication, QWidget

from downfry.config import config_manager
from downfry.core.downloader import DownloadWorker
from downfry.ui.components.filename_template_editor import FilenameTemplateEditor
from downfry.ui.components.options_dialog import DownloadOptionsDialog
from downfry.ui.components.video_card import ImageLoaderThread
from downfry.ui.main_window import MainWindow
from downfry.ui.views.history_view import HistoryItemCard
from downfry.ui.views.queue_view import QueueView


class TestUI(IsolatedConfigTestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def test_main_window_clean_downloader_tabs(self):
        """Verifica que MainWindow tenga exclusivamente las 5 pestañas de descargador."""
        source_nav = inspect.getsource(MainWindow._init_navigation)
        source_sub = inspect.getsource(MainWindow._init_sub_interfaces)

        self.assertIn("self.home_view", source_nav)
        self.assertIn("self.queue_view", source_nav)
        self.assertIn("self.history_view", source_nav)
        self.assertIn("self.recycle_view", source_nav)
        self.assertIn("self.settings_view", source_nav)

        self.assertNotIn("library_view", source_nav)
        self.assertNotIn("player_view", source_nav)
        self.assertNotIn("library_view", source_sub)
        self.assertNotIn("player_view", source_sub)

    def test_history_item_card_clean_buttons(self):
        """Verifica que HistoryItemCard tenga los 3 botones limpios de descargador."""
        card = HistoryItemCard({"title": "Test Card", "filepath": "C:/fake.mp4"})
        try:
            self.assertTrue(hasattr(card, "play_btn"))
            self.assertEqual(card.play_btn.text(), "Abrir archivo")
            self.assertTrue(hasattr(card, "folder_btn"))
            self.assertTrue(hasattr(card, "delete_btn"))
            self.assertFalse(hasattr(card, "vlc_btn"))
            self.assertFalse(hasattr(card, "play_internal_requested"))
        finally:
            card.deleteLater()

    def test_video_card_image_loader_emits_qimage_not_qpixmap(self):
        """ImageLoaderThread debe emitir QImage (thread-safe) y no construir QPixmap fuera del hilo GUI."""
        img = QImage(10, 10, QImage.Format.Format_RGB32)
        img.fill(0xFF00AAFF)

        from PyQt6.QtCore import QBuffer, QIODevice
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        png_bytes = bytes(buf.data())

        fake_resp = MagicMock(status_code=200, content=png_bytes)
        emitted = []

        loader = ImageLoaderThread("https://example.com/thumb.png")
        loader.image_loaded.connect(lambda u, i: emitted.append((u, i)))
        with patch("downfry.ui.components.video_card.requests.get", return_value=fake_resp), \
             patch("downfry.ui.components.video_card.QPixmap.fromImage") as mock_from_image:
            loader.run()
            mock_from_image.assert_not_called()

        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0][0], "https://example.com/thumb.png")
        self.assertIsInstance(emitted[0][1], QImage)

    def test_queue_view_concurrency_limit_and_fifo_drain(self):
        """Con límite 1, la segunda descarga queda en cola y arranca al finalizar la primera."""
        config_manager.set("max_concurrent_downloads", 1)
        qv = QueueView()
        try:
            with patch.object(DownloadWorker, "start") as mock_start:
                qv.add_download("https://yt/1", {"title": "Video 1", "type": "video"}, {"target_dir": str(self._test_temp_dir)})
                qv.add_download("https://yt/2", {"title": "Video 2", "type": "video"}, {"target_dir": str(self._test_temp_dir)})

                self.assertEqual(len(qv.active_workers), 1)
                self.assertEqual(len(qv.pending_jobs), 1)
                self.assertEqual(mock_start.call_count, 1)

                w1 = qv.active_workers[0]
                w1.all_completed.emit(str(self._test_temp_dir))
                QApplication.processEvents()

                self.assertEqual(len(qv.active_workers), 1)
                self.assertEqual(len(qv.pending_jobs), 0)
                self.assertEqual(mock_start.call_count, 2)
        finally:
            qv.deleteLater()

    def test_queue_view_batch_item_completed_does_not_finish_card_early(self):
        """En lotes, item_completed no debe marcar la tarjeta al 100% ni ocultar cancelar antes de all_completed."""
        qv = QueueView()
        try:
            with patch.object(DownloadWorker, "start"):
                qv.add_download(
                    "https://yt/pl",
                    {"title": "Mi Playlist", "type": "playlist", "is_playlist": True},
                    {"target_dir": str(self._test_temp_dir)},
                )
                w = qv.active_workers[0]
                card = qv.item_cards[0]

                w.item_completed.emit(str(self._test_temp_dir / "ep1.mp4"))
                QApplication.processEvents()

                self.assertEqual(card.state, "running")
                self.assertTrue(card.cancel_btn.isVisibleTo(card) or not card.isHidden())
                self.assertFalse(card.play_btn.isVisible())

                w.all_completed.emit(str(self._test_temp_dir))
                QApplication.processEvents()

                self.assertEqual(card.state, "completed")
                self.assertFalse(card.cancel_btn.isVisible())
        finally:
            qv.deleteLater()

    def test_queue_view_batch_cancel_button_stays_enabled_with_second_batch(self):
        """Si hay 2 batches corriendo y termina 1, batch_cancel_btn debe seguir habilitado para el restante."""
        config_manager.set("max_concurrent_downloads", 2)
        qv = QueueView()
        try:
            with patch.object(DownloadWorker, "start"):
                qv.add_download(
                    "https://yt/pl1",
                    {"title": "Playlist 1", "type": "playlist", "is_playlist": True},
                    {"target_dir": str(self._test_temp_dir)},
                )
                qv.add_download(
                    "https://yt/pl2",
                    {"title": "Playlist 2", "type": "playlist", "is_playlist": True},
                    {"target_dir": str(self._test_temp_dir)},
                )
                self.assertEqual(len(qv.batch_workers), 2)
                w1 = qv.batch_workers[0]

                w1.all_completed.emit(str(self._test_temp_dir))
                QApplication.processEvents()

                self.assertEqual(len(qv.batch_workers), 1)
                self.assertTrue(qv.batch_cancel_btn.isEnabled())
        finally:
            qv.deleteLater()

    def test_queue_view_cancel_removes_worker_and_drains_next(self):
        """Al emitirse cancelled en un worker, se libera de active_workers y arranca el siguiente en cola."""
        config_manager.set("max_concurrent_downloads", 1)
        qv = QueueView()
        try:
            with patch.object(DownloadWorker, "start") as mock_start:
                qv.add_download("https://yt/1", {"title": "Video 1", "type": "video"}, {"target_dir": str(self._test_temp_dir)})
                qv.add_download("https://yt/2", {"title": "Video 2", "type": "video"}, {"target_dir": str(self._test_temp_dir)})

                w1 = qv.active_workers[0]
                w1.cancelled.emit()
                QApplication.processEvents()

                self.assertEqual(len(qv.active_workers), 1)
                self.assertEqual(len(qv.pending_jobs), 0)
                self.assertEqual(mock_start.call_count, 2)
        finally:
            qv.deleteLater()

    def test_options_dialog_get_options_has_no_config_side_effects(self):
        """get_options() no debe escribir en config_manager si el usuario aún no confirma save_preferences()."""
        config_manager.set("default_video_quality", "best")
        parent_w = QWidget()
        dlg = DownloadOptionsDialog(
            {"type": "video", "title": "Test", "resolutions": [1080, 720], "max_resolution": "1080p"},
            parent=parent_w,
        )
        try:
            idx_720 = dlg.res_combo.findData("720p")
            dlg.res_combo.setCurrentIndex(idx_720)
            opts = dlg.get_options()
            self.assertEqual(opts["quality"], "720p")
            self.assertEqual(config_manager.get("default_video_quality"), "best")

            dlg.save_preferences(opts)
            self.assertEqual(config_manager.get("default_video_quality"), "720p")
        finally:
            dlg.deleteLater()
            parent_w.deleteLater()

    def test_filename_template_editor_presets_tokens_reorder_and_preview(self):
        """Verifica presets, inserción, reordenamiento, eliminación, validación y vista previa en vivo."""
        editor = FilenameTemplateEditor()
        try:
            emitted = []
            editor.template_changed.connect(emitted.append)

            # 1. Cambiar a preset 'Compacto con ID'
            idx_compact = editor.preset_combo.findData("{title} [{id}] [{quality}]")
            self.assertGreaterEqual(idx_compact, 0)
            editor.preset_combo.setCurrentIndex(idx_compact)
            self.assertEqual(editor.get_template(), "{title} [{id}] [{quality}]")
            self.assertIn("{title} [{id}] [{quality}]", emitted)

            # 2. Insertar token 'duration'
            editor.insert_token("duration")
            self.assertIn("{duration}", editor.get_template())
            self.assertIn("12m34s", editor.video_preview_label.text())
            self.assertIn("12m34s", editor.audio_preview_label.text())

            # 3. Reordenar primeros dos tokens ({title} <-> {id})
            editor.move_token(0, 1)
            self.assertTrue(editor.get_template().startswith("{id}"))

            # 4. Quitar primer token ({id}) y limpiar corchetes vacíos
            editor.remove_token(0)
            self.assertNotIn("{id}", editor.get_template())
            self.assertNotIn("[]", editor.get_template())

            # 5. Validar token desconocido
            editor.template_input.setText("{invalido}")
            self.assertFalse(editor.is_valid())
            self.assertFalse(editor.validation_label.isHidden())
        finally:
            editor.deleteLater()

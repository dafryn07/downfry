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
from downfry.ui.views.settings_view import SettingsView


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
        """Verifica opciones simplificadas, envío automático de subs/miniatura y sin mutar carpeta predeterminada."""
        original_dir = str(self._test_temp_dir / "predeterminada")
        custom_dir = str(self._test_temp_dir / "otra_carpeta")
        config_manager.set("download_dir", original_dir)
        config_manager.set("default_video_quality", "best")
        parent_w = QWidget()
        dlg = DownloadOptionsDialog(
            {"type": "video", "title": "Test", "resolutions": [1080, 720], "max_resolution": "1080p"},
            parent=parent_w,
        )
        try:
            self.assertEqual(dlg.mode_segmented.widget("video").text(), "Video")
            self.assertEqual(dlg.mode_segmented.widget("audio").text(), "Audio")
            self.assertFalse(hasattr(dlg, "subtitles_check"))
            self.assertFalse(hasattr(dlg, "thumb_check"))
            self.assertEqual(dlg.speed_val_input.placeholderText(), "0")

            audio_texts = [dlg.audio_bitrate_combo.itemText(i) for i in range(dlg.audio_bitrate_combo.count())]
            self.assertEqual(audio_texts, ["320 kbps", "256 kbps", "192 kbps", "128 kbps"])

            res_texts = [dlg.res_combo.itemText(i) for i in range(dlg.res_combo.count())]
            self.assertIn("1080p · Full HD", res_texts)
            self.assertIn("720p · HD", res_texts)
            for rt in res_texts:
                self.assertNotIn("Hasta ", rt)

            idx_720 = dlg.res_combo.findData("720p")
            dlg.res_combo.setCurrentIndex(idx_720)
            opts = dlg.get_options()
            self.assertEqual(opts["quality"], "720p")
            self.assertTrue(opts["embed_thumbnail"])
            self.assertTrue(opts["embed_subtitles"])
            self.assertEqual(config_manager.get("default_video_quality"), "best")

            with patch("downfry.ui.components.options_dialog.QFileDialog.getExistingDirectory", return_value=custom_dir):
                dlg._on_browse_folder()
            self.assertEqual(dlg.dir_input.text(), custom_dir)
            self.assertEqual(config_manager.get("download_dir"), original_dir)

            dlg.save_preferences(dlg.get_options())
            self.assertEqual(config_manager.get("default_video_quality"), "720p")
            self.assertEqual(config_manager.get("download_dir"), original_dir)
        finally:
            dlg.deleteLater()
            parent_w.deleteLater()

    def test_second_video_analysis_after_thread_deletion_does_not_crash(self):
        """Analizar un segundo video tras eliminarse el primer hilo de imagen/análisis no debe lanzar RuntimeError."""
        from downfry.ui.components.video_card import VideoCard
        from downfry.ui.views.home_view import AnalyzeThread, HomeView

        card = VideoCard()
        hv = HomeView()
        try:
            with patch.object(ImageLoaderThread, "start"):
                card.set_data({"title": "Video 1", "thumbnail": "https://img.test/v1.jpg"})
                first_loader = card.loader_thread
                self.assertIsNotNone(first_loader)
                first_loader.finished.emit()
                QApplication.processEvents()
                # Simular segundo video después de deleteLater del primer hilo
                card.set_data({"title": "Video 2", "thumbnail": "https://img.test/v2.jpg"})
                self.assertIsNotNone(card.loader_thread)

            hv.url_input.setText("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            with patch.object(AnalyzeThread, "start"):
                hv._on_analyze_clicked()
                first_analyze = hv.analyze_thread
                self.assertIsNotNone(first_analyze)
                first_analyze.finished.emit()
                QApplication.processEvents()
                hv.url_input.setText("https://www.youtube.com/watch?v=9bZkp7q19f0")
                hv._on_analyze_clicked()
                self.assertIsNotNone(hv.analyze_thread)
        finally:
            card.deleteLater()
            hv.deleteLater()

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

    def test_filename_template_editor_chips_use_transparent_tool_buttons_with_icons(self):
        """Los chips usan FlowLayout sin scroll horizontal, Drag & Drop y un botón × TransparentToolButton."""
        from qfluentwidgets import FlowLayout, TransparentToolButton
        from downfry.ui.components.filename_template_editor import _DraggableTokenChip

        editor = FilenameTemplateEditor()
        try:
            self.assertFalse(hasattr(editor, "chips_scroll"))
            self.assertIsInstance(editor.chips_container.layout(), FlowLayout)
            self.assertIsInstance(editor.palette_container.layout(), FlowLayout)

            chips = editor.chips_container.findChildren(_DraggableTokenChip)
            self.assertEqual(len(chips), 3)

            btns = editor.chips_container.findChildren(TransparentToolButton)
            # 3 tokens por defecto ({title}, {quality}, {channel}) x 1 botón × = 3 botones
            self.assertEqual(len(btns), 3)
            for btn in btns:
                self.assertFalse(btn.icon().isNull())
                self.assertGreaterEqual(btn.width(), 24)

            # Reordenamiento no adyacente (como al arrastrar y soltar)
            editor.reorder_token(2, 0)
            self.assertTrue(editor.get_template().startswith("{channel}"))

            # Sin superposición visual cuando los chips ocupan múltiples filas
            from PyQt6.QtWidgets import QApplication
            editor.resize(520, 480)
            editor.show()
            QApplication.processEvents()
            editor.set_template("{date} - {title} - {channel} [{quality}] {mode} - {playlist} [{duration}]")
            QApplication.processEvents()
            multi_chips = editor.chips_container.chips
            self.assertEqual(len(multi_chips), 7)
            for i in range(len(multi_chips)):
                for j in range(i + 1, len(multi_chips)):
                    self.assertFalse(
                        multi_chips[i].geometry().intersects(multi_chips[j].geometry()),
                        f"Chips superpuestos: {multi_chips[i].token_key} ({multi_chips[i].geometry()}) y "
                        f"{multi_chips[j].token_key} ({multi_chips[j].geometry()})",
                    )
        finally:
            editor.deleteLater()

    def test_filename_template_editor_no_tech_and_no_duplicate_tokens(self):
        """Sin categorías encasilladas, sin Técnicos, y variables usadas en gris (desactivadas) hasta quitarlas."""
        from qfluentwidgets import CaptionLabel

        editor = FilenameTemplateEditor()
        try:
            for tech_key in ("resolution", "fps", "vcodec", "acodec", "year"):
                self.assertNotIn(tech_key, editor.palette_buttons)

            caption_texts = {lbl.text() for lbl in editor.findChildren(CaptionLabel)}
            for forbidden_cat in ("Básicos:", "Tiempo:", "Técnicos:"):
                self.assertNotIn(forbidden_cat, caption_texts)
            self.assertIn("Vista previa:", caption_texts)
            self.assertNotIn("Vista previa en vivo:", caption_texts)
            for text in caption_texts:
                self.assertNotIn("Los campos vacíos se limpian automáticamente.", text)

            # Orden vertical: Estilo rápido -> Vista previa -> Plantilla -> Orden visual -> Variables
            main_layout = editor.layout()
            order_indices = {}
            for i in range(main_layout.count()):
                item = main_layout.itemAt(i)
                w = item.widget()
                if w in (editor.preview_card, editor.chips_container, editor.palette_container):
                    order_indices[w] = i
                elif item.layout() is not None:
                    sub = item.layout()
                    for j in range(sub.count()):
                        sw = sub.itemAt(j).widget()
                        if sw in (editor.preset_combo, editor.template_input):
                            order_indices[sw] = i
            self.assertLess(order_indices[editor.preset_combo], order_indices[editor.preview_card])
            self.assertLess(order_indices[editor.preview_card], order_indices[editor.template_input])
            self.assertLess(order_indices[editor.template_input], order_indices[editor.chips_container])
            self.assertLess(order_indices[editor.chips_container], order_indices[editor.palette_container])

            # Por defecto: {title} [{quality}] - {channel} -> visibles pero desactivadas (en gris)
            self.assertFalse(editor.palette_buttons["title"].isHidden())
            self.assertFalse(editor.palette_buttons["title"].isEnabled())
            self.assertFalse(editor.palette_buttons["quality"].isEnabled())
            self.assertFalse(editor.palette_buttons["channel"].isEnabled())
            self.assertTrue(editor.palette_buttons["duration"].isEnabled())

            # Insertar title otra vez no debe duplicar {title}
            before = editor.get_template()
            editor.insert_token("title")
            self.assertEqual(editor.get_template(), before)

            # Insertar duration la desactiva (gris); quitarla la vuelve a activar
            editor.insert_token("duration")
            self.assertFalse(editor.palette_buttons["duration"].isHidden())
            self.assertFalse(editor.palette_buttons["duration"].isEnabled())
            idx_dur = [i for i, t in enumerate(["title", "quality", "channel", "duration"]) if t == "duration"][0]
            editor.remove_token(idx_dur)
            self.assertTrue(editor.palette_buttons["duration"].isEnabled())
        finally:
            editor.deleteLater()

    def test_settings_view_breadcrumb_navigation_and_clean_layout(self):
        """Verifica navegación estilo Windows 11, orden exacto de cards, sin InfoBar, sin paréntesis y metadatos ocultos."""
        sv = SettingsView()
        try:
            self.assertEqual(sv.pages_stack.currentWidget(), sv.root_page)
            self.assertEqual(sv.breadcrumb.currentItem().routeKey, "root")
            self.assertFalse(hasattr(sv, "meta_switch"))
            self.assertFalse(hasattr(sv, "chk_chapters"))

            # Orden en root_page: Descargas, Formato de nombres, Tema, Papelera, Motor yt-dlp
            root_layout = sv.root_page.widget().layout()
            cards = [root_layout.itemAt(i).widget() for i in range(root_layout.count()) if root_layout.itemAt(i).widget()]
            self.assertEqual(cards[0], sv.downloads_nav_card)
            self.assertEqual(cards[1], sv.naming_nav_card)
            self.assertIs(sv.theme_combo.parent(), cards[2])
            self.assertIs(sv.retention_combo.parent(), cards[3])
            self.assertIs(sv.update_btn.parent(), cards[4])

            # Sin paréntesis en combos de Tema, Papelera, Descargas simultáneas ni en Presets
            for combo in (sv.theme_combo, sv.retention_combo, sv.concurrent_combo, sv.template_editor.preset_combo):
                for i in range(combo.count()):
                    txt = combo.itemText(i)
                    self.assertNotIn("(", txt, f"Paréntesis inesperado en {txt}")
                    self.assertNotIn(")", txt, f"Paréntesis inesperado en {txt}")
            self.assertNotIn("(", sv.trash_stats_label.text())
            self.assertNotIn(")", sv.trash_stats_label.text())

            # Cambiar plantilla no debe lanzar InfoBar verde
            with patch("downfry.ui.views.settings_view.InfoBar.success") as mock_infobar:
                sv._on_filename_template_changed("{title} [{id}]")
                mock_infobar.assert_not_called()

            # Navegar a Descargas
            sv.navigate_to("downloads")
            self.assertEqual(sv.pages_stack.currentWidget(), sv.downloads_page)
            self.assertEqual(sv.breadcrumb.currentItem().routeKey, "downloads")
            self.assertEqual(sv.dir_title_label.text(), "Carpeta de descargas")
            self.assertNotIn("predeterminada", sv.dir_title_label.text().lower())
            self.assertTrue(hasattr(sv, "pub_date_switch"))

            # Descargas simultáneas solo muestra números, placeholder de velocidad es "0" y sincroniza
            conc_texts = [sv.concurrent_combo.itemText(i) for i in range(sv.concurrent_combo.count())]
            self.assertEqual(conc_texts, ["1", "2", "3", "4", "5"])
            self.assertEqual(sv.speed_input.placeholderText(), "0")

            config_manager.set("speed_limit_value", 5.5)
            config_manager.set("speed_limit_unit", "MiB/s")
            sv.refresh_speed_limit()
            self.assertEqual(sv.speed_input.text(), "5.5")
            self.assertEqual(sv.speed_unit_combo.currentData(), "MiB/s")

            # Regresar por breadcrumb a Configuración raíz
            sv.breadcrumb.setCurrentItem("root")
            self.assertEqual(sv.pages_stack.currentWidget(), sv.root_page)

            # Navegar a Formato de nombres
            sv.navigate_to("naming")
            self.assertEqual(sv.pages_stack.currentWidget(), sv.naming_page)
            self.assertEqual(sv.breadcrumb.currentItem().routeKey, "naming")
        finally:
            sv.deleteLater()

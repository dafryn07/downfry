from unittest.mock import MagicMock, patch

from helpers import IsolatedConfigTestCase
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from downfry.ui.main_window import MainWindow


class TestMainWindowTray(IsolatedConfigTestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self._windows = []

    def tearDown(self):
        for win in self._windows:
            orig_tray = getattr(win, "_orig_tray_icon", None)
            if orig_tray is not None:
                try:
                    orig_tray.hide()
                    orig_tray.deleteLater()
                except RuntimeError:
                    pass
            if getattr(win, "tray_menu", None) is not None:
                try:
                    win.tray_menu.close()
                    win.tray_menu.deleteLater()
                except RuntimeError:
                    pass
            try:
                win._force_quit = True
                win.hide()
                win.deleteLater()
            except RuntimeError:
                pass
        self._windows.clear()
        QApplication.processEvents()
        super().tearDown()

    def _create_window(self, tray_available: bool = True):
        with patch.object(
            QSystemTrayIcon,
            "isSystemTrayAvailable",
            return_value=tray_available,
        ):
            win = MainWindow()
        win._orig_tray_icon = win.tray_icon
        self._windows.append(win)
        return win

    def test_app_sets_quit_on_last_window_closed_false(self):
        import inspect
        import downfry.app as app_module

        source = inspect.getsource(app_module.main)
        self.assertIn("setQuitOnLastWindowClosed(False)", source)

    def test_init_tray_disabled_when_unavailable(self):
        win = self._create_window(tray_available=False)
        self.assertIsNone(win.tray_icon)
        self.assertIsNone(win.tray_menu)

    def test_init_tray_creates_menu_and_actions_when_available(self):
        win = self._create_window(tray_available=True)
        self.assertIsNotNone(win.tray_icon)
        self.assertIsNotNone(win.tray_menu)
        self.assertEqual(win.tray_icon.toolTip(), "Downfry")
        texts = [a.text() for a in win.tray_menu.actions() if a.text()]
        self.assertIn("Abrir Downfry", texts)
        self.assertIn("Cancelar descargas y salir", texts)

    def test_close_event_zero_active_accepts_and_quits(self):
        win = self._create_window(tray_available=True)
        win.queue_view.has_active_or_pending = MagicMock(return_value=0)
        event = QCloseEvent()

        with patch.object(win.tray_icon, "hide") as mock_hide, \
             patch.object(MainWindow, "_quit_application") as mock_quit:
            win.closeEvent(event)

        self.assertTrue(event.isAccepted())
        mock_hide.assert_called_once()
        mock_quit.assert_called_once()

    def test_close_event_active_downloads_minimizes_to_tray_and_notifies(self):
        win = self._create_window(tray_available=True)
        win.show()
        win.queue_view.has_active_or_pending = MagicMock(return_value=2)
        event = QCloseEvent()

        with patch.object(win.tray_icon, "setToolTip") as mock_tooltip, \
             patch.object(win.tray_icon, "show") as mock_show, \
             patch.object(win.tray_icon, "showMessage") as mock_msg, \
             patch.object(MainWindow, "_quit_application") as mock_quit:
            win.closeEvent(event)

        self.assertFalse(event.isAccepted())
        self.assertFalse(win.isVisible())
        mock_tooltip.assert_called_once_with("Downfry - 2 descarga(s) en curso")
        mock_show.assert_called_once()
        mock_msg.assert_called_once()
        self.assertEqual(mock_msg.call_args[0][0], "Downfry sigue descargando")
        mock_quit.assert_not_called()

    def test_on_queue_download_finished_notifies_when_hidden_and_idle(self):
        win = self._create_window(tray_available=True)
        win.hide()
        win.queue_view.has_active_or_pending = MagicMock(return_value=0)

        with patch.object(win.tray_icon, "showMessage") as mock_msg:
            win._on_queue_download_finished()

        mock_msg.assert_called_once()
        self.assertEqual(mock_msg.call_args[0][0], "Descargas finalizadas")

    def test_on_queue_download_finished_does_not_notify_when_visible_or_active(self):
        win = self._create_window(tray_available=True)

        with patch.object(win.tray_icon, "showMessage") as mock_msg:
            win.show()
            win.queue_view.has_active_or_pending = MagicMock(return_value=0)
            win._on_queue_download_finished()
            mock_msg.assert_not_called()

            win.hide()
            win.queue_view.has_active_or_pending = MagicMock(return_value=1)
            win._on_queue_download_finished()
            mock_msg.assert_not_called()

    def test_restore_from_tray_restores_visibility(self):
        win = self._create_window(tray_available=True)
        win.hide()
        self.assertFalse(win.isVisible())

        with patch.object(win.tray_icon, "hide") as mock_hide:
            win.restore_from_tray()
            self.assertTrue(win.isVisible())
            mock_hide.assert_called_once()

            win.hide()
            win._on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
            self.assertTrue(win.isVisible())

    def test_force_quit_from_tray_cancels_downloads_and_quits(self):
        win = self._create_window(tray_available=True)
        win.queue_view.has_active_or_pending = MagicMock(return_value=2)
        win.queue_view.cancel_all_and_wait = MagicMock()

        with patch.object(win.tray_icon, "hide") as mock_hide, \
             patch.object(MainWindow, "_quit_application") as mock_quit:
            win._force_quit_from_tray()

        win.queue_view.cancel_all_and_wait.assert_called_once_with(3000)
        self.assertTrue(win._force_quit)
        mock_hide.assert_called_once()
        mock_quit.assert_called_once()

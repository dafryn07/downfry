from pathlib import Path
import json
import time

from helpers import IsolatedConfigTestCase

import downfry.config as cfg
from downfry.config import (
    HistoryManager,
    config_manager,
    get_archive_title,
    get_resource_path,
    record_archive_title,
)
from downfry.core.organizer import unblock_archive_id
from downfry.core.recycle_bin import RecycleBinManager


class TestConfigAndRecycleBin(IsolatedConfigTestCase):
    def test_history_manager_atomic_and_repair(self):
        hm = HistoryManager()
        self.assertEqual(hm.history, [])

        hm.add_entry({"title": "Test 1", "filepath": "c:/test1.mp4", "quality": "1080p"})
        hm.add_entry({"title": "Test 2", "filepath": "c:/test2.mp4", "quality": "720p"})
        self.assertEqual(len(hm.history), 2)
        self.assertTrue(cfg.HISTORY_FILE.exists())
        self.assertTrue(cfg.HISTORY_FILE_BAK.exists())

        truncated_json = '[\n  {\n    "title": "Test 2",\n    "filepath": "c:/test2.mp4"\n  },\n  {\n    "title": "Corrupted'
        cfg.HISTORY_FILE.write_text(truncated_json, encoding="utf-8")

        hm2 = HistoryManager()
        self.assertGreaterEqual(len(hm2.history), 1)
        self.assertEqual(hm2.history[0]["title"], "Test 2")

    def test_history_sanitize_intermediate_dash_file(self):
        mp4_file = self._test_temp_dir / "Video [1080p].mp4"
        mp4_file.write_bytes(b"x" * 1024)

        fake_dash_path = str(self._test_temp_dir / "Video [1080p].f251.webm")
        entries = [{
            "title": "Video",
            "filepath": fake_dash_path,
            "size": 0,
            "mode": "video",
        }]

        hm = HistoryManager()
        sanitized = hm._sanitize_entries(entries)
        self.assertEqual(sanitized[0]["filepath"], str(mp4_file))
        self.assertEqual(sanitized[0]["size"], 1024)
        self.assertEqual(sanitized[0]["size_str"], "1.0 KB")

    def test_history_sanitize_fixes_disco_quality(self):
        hm = HistoryManager()
        raw_entries = [
            {
                "title": "Video de prueba",
                "filepath": str(Path("Descargas") / "2022-10-19 - Video [720p] - Canal.mp4"),
                "quality": "disco",
                "mode": "video",
            }
        ]
        sanitized = hm._sanitize_entries(raw_entries)
        self.assertEqual(sanitized[0]["quality"], "720p")

    def test_history_deduplication(self):
        hm = HistoryManager()
        hm.history = []

        hm.add_entry({"title": "Original", "filepath": "C:/video.mp4", "video_id": "V1", "mode": "video"})
        self.assertEqual(len(hm.history), 1)

        hm.add_entry({"title": "Updated Title", "filepath": "C:/video.mp4", "video_id": "V1", "mode": "video"})
        self.assertEqual(len(hm.history), 1)
        self.assertEqual(hm.history[0]["title"], "Updated Title")

        hm.add_entry({"title": "Third Title", "filepath": "C:/other.mp4", "video_id": "V1", "mode": "video"})
        self.assertEqual(len(hm.history), 1)
        self.assertEqual(hm.history[0]["title"], "Third Title")

        hm.add_entry({"title": "Third Title Audio", "filepath": "C:/audio.mp3", "video_id": "V1", "mode": "audio"})
        self.assertEqual(len(hm.history), 2)

    def test_history_manager_remove_entry_safe(self):
        hm = HistoryManager()
        hm.history = []
        hm.add_entry({"title": "Test 1", "filepath": "C:/fake/1.mp4", "video_id": "V1", "mode": "video"})
        hm.add_entry({"title": "Test 2", "filepath": "C:/fake/2.mp4", "video_id": "V2", "mode": "video"})
        self.assertEqual(len(hm.history), 2)

        hm.remove_entry("C:/fake/1.mp4")
        self.assertEqual(len(hm.history), 1)
        self.assertEqual(hm.history[0]["video_id"], "V2")

        hm.remove_entry("", video_id="V2")
        self.assertEqual(len(hm.history), 0)

    def test_archive_title_cache(self):
        record_archive_title("dQw4w9WgXcQ", "Rick Astley - Never Gonna Give You Up")
        self.assertEqual(get_archive_title("dQw4w9WgXcQ"), "Rick Astley - Never Gonna Give You Up")
        self.assertIsNone(get_archive_title("unknown_id"))

    def test_recycle_bin_lifecycle(self):
        config_manager.set("download_dir", str(self._test_temp_dir))
        config_manager.set("recycle_bin_retention", "24h")

        test_file = self._test_temp_dir / "Test Video [1080p].mp4"
        test_file.write_bytes(b"A" * 2048)

        moved = RecycleBinManager.move_to_trash(str(test_file), "Test Video")
        self.assertTrue(moved)
        self.assertFalse(test_file.exists())

        count, size_str = RecycleBinManager.get_trash_stats()
        self.assertEqual(count, 1)
        self.assertIn("2.0 KB", size_str)

        items = RecycleBinManager.get_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Test Video")

        restored = RecycleBinManager.restore_item(items[0]["trash_filename"])
        self.assertTrue(restored)
        self.assertTrue(test_file.exists())
        self.assertEqual(RecycleBinManager.get_trash_stats()[0], 0)

        RecycleBinManager.move_to_trash(str(test_file), "Test Video")
        self.assertEqual(RecycleBinManager.get_trash_stats()[0], 1)
        self.assertEqual(RecycleBinManager.purge_expired(), 0)

        idx_file = RecycleBinManager._get_index_file()
        idx_data = json.loads(idx_file.read_text(encoding="utf-8"))
        for k in idx_data:
            idx_data[k]["deleted_at"] = time.time() - (25 * 3600)
        idx_file.write_text(json.dumps(idx_data), encoding="utf-8")

        self.assertEqual(RecycleBinManager.purge_expired(), 1)
        self.assertEqual(RecycleBinManager.get_trash_stats()[0], 0)

        test_file2 = self._test_temp_dir / "Another [720p].mp4"
        test_file2.write_bytes(b"B" * 1024)
        RecycleBinManager.move_to_trash(str(test_file2), "Another")
        self.assertEqual(RecycleBinManager.get_trash_stats()[0], 1)

        items2 = RecycleBinManager.get_items()
        self.assertTrue(RecycleBinManager.delete_item(items2[0]["trash_filename"]))
        self.assertEqual(RecycleBinManager.get_trash_stats()[0], 0)

    def test_recycle_bin_metadata_preservation(self):
        config_manager.set("download_dir", str(self._test_temp_dir))

        test_file = self._test_temp_dir / "Video [1080p].mp4"
        test_file.write_bytes(b"data" * 512)

        meta = {
            "title": "Video Increible",
            "filepath": str(test_file),
            "video_id": "VID_PRESERVE",
            "quality": "1080p",
            "thumbnail": "https://i.ytimg.com/vi/VID_PRESERVE/hqdefault.jpg",
            "mode": "video",
            "url": "https://www.youtube.com/watch?v=VID_PRESERVE",
        }
        cfg.history_manager.add_entry(meta)

        self.assertTrue(RecycleBinManager.move_to_trash(str(test_file), "Video Increible", metadata=meta))
        items = RecycleBinManager.get_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["video_id"], "VID_PRESERVE")
        self.assertEqual(items[0]["quality"], "1080p")

        self.assertTrue(RecycleBinManager.restore_item(items[0]["trash_filename"]))
        self.assertEqual(len(cfg.history_manager.history), 1)
        restored_entry = cfg.history_manager.history[0]
        self.assertEqual(restored_entry["video_id"], "VID_PRESERVE")
        self.assertEqual(restored_entry["quality"], "1080p")

    def test_unblock_archive_id_safe(self):
        arch_file = self._test_temp_dir / "download_archive.txt"
        arch_file.write_text("youtube youtube\nyoutube yt\nyoutube VID123\nyoutube VID12345\n", encoding="utf-8")

        unblock_archive_id(str(self._test_temp_dir), "VID123")
        content = arch_file.read_text(encoding="utf-8")
        self.assertNotIn("VID123\n", content)
        self.assertIn("youtube youtube", content)
        self.assertIn("youtube yt", content)
        self.assertIn("youtube VID12345", content)

    def test_get_resource_path(self):
        icon_path = get_resource_path("packaging/app_icon.png")
        self.assertTrue(icon_path.exists())

    def test_check_duplicates_config_option(self):
        orig = config_manager.get("check_duplicates")
        config_manager.set("check_duplicates", False)
        self.assertFalse(config_manager.get("check_duplicates"))
        config_manager.set("check_duplicates", True)
        self.assertTrue(config_manager.get("check_duplicates"))
        config_manager.set("check_duplicates", orig if orig is not None else True)

    def test_tests_do_not_mutate_real_appdata_config(self):
        """Verifica que config_manager.set escribe en el directorio temporal y no en APPDATA_DIR real."""
        self.assertEqual(cfg.CONFIG_FILE.parent, self._test_temp_dir)
        config_manager.set("download_dir", str(self._test_temp_dir / "custom"))
        self.assertTrue(cfg.CONFIG_FILE.exists())
        self.assertNotEqual(cfg.CONFIG_FILE, cfg.APPDATA_DIR / "config.json")

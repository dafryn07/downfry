import os
from unittest.mock import patch

from helpers import IsolatedConfigTestCase

from downfry.core.classifier import UrlType, classify_youtube_url
from downfry.core.extractor import get_effective_resolution
from downfry.utils.formatting import (
    apply_publication_timestamps,
    compute_ratelimit_bytes,
    extract_publication_timestamp,
    open_in_explorer,
    parse_iso_date,
    sanitize_filename,
)


class TestClassifierAndFormatting(IsolatedConfigTestCase):
    def test_sanitize_filename(self):
        bad_name = 'Video: Cómo hacer palomitas? "Fácil & Rápido" <2025> | Guía*'
        clean = sanitize_filename(bad_name)
        for ch in [":", "?", '"', "<", ">", "|", "*"]:
            self.assertNotIn(ch, clean)
        self.assertTrue(len(clean) > 0)

    def test_parse_iso_date(self):
        iso, year, month_folder = parse_iso_date("20250928")
        self.assertEqual(iso, "2025-09-28")
        self.assertEqual(year, "2025")
        self.assertEqual(month_folder, "09 - Septiembre")

    def test_classifier_and_channel_tabs(self):
        t1, meta1 = classify_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(t1, UrlType.VIDEO)
        self.assertEqual(meta1["id"], "dQw4w9WgXcQ")

        t2, meta2 = classify_youtube_url("https://www.youtube.com/shorts/3f5G_wLp99s")
        self.assertEqual(t2, UrlType.SHORT)
        self.assertEqual(meta2["id"], "3f5G_wLp99s")

        t4, meta4 = classify_youtube_url("https://www.youtube.com/@mkbhd/shorts")
        self.assertEqual(t4, UrlType.CHANNEL)
        self.assertEqual(meta4["clean_url"], "https://www.youtube.com/@mkbhd")
        self.assertEqual(meta4["detected_tab"], "shorts")

    def test_effective_resolution_aspect_ratios(self):
        self.assertEqual(get_effective_resolution(1920, 1080), 1080)
        self.assertEqual(get_effective_resolution(1080, 1920), 1080)
        self.assertEqual(get_effective_resolution(2560, 1080), 1080)
        self.assertEqual(get_effective_resolution(1080, 1080), 1080)
        self.assertEqual(get_effective_resolution(1440, 1080), 1080)
        self.assertEqual(get_effective_resolution(1920, 1088), 1080)
        self.assertEqual(get_effective_resolution(3840, 2160), 2160)
        self.assertEqual(get_effective_resolution(2160, 3840), 2160)
        self.assertEqual(get_effective_resolution(720, 1280), 720)

    def test_compute_ratelimit_bytes(self):
        self.assertIsNone(compute_ratelimit_bytes(0, "MB/s"))
        self.assertIsNone(compute_ratelimit_bytes(-5, "MB/s"))
        self.assertIsNone(compute_ratelimit_bytes(None, "MB/s"))
        self.assertEqual(compute_ratelimit_bytes(5, "MB/s"), 5 * 1000 * 1000)
        self.assertEqual(compute_ratelimit_bytes(500, "KB/s"), 500 * 1000)
        self.assertEqual(compute_ratelimit_bytes(2, "MiB/s"), 2 * 1024 * 1024)
        self.assertEqual(compute_ratelimit_bytes(256, "KiB/s"), 256 * 1024)
        self.assertEqual(compute_ratelimit_bytes(24000, "kbps"), 3_000_000)
        self.assertEqual(compute_ratelimit_bytes(24000), 3_000_000)

    def test_private_system_playlist_classification(self):
        t_wl, meta_wl = classify_youtube_url("https://www.youtube.com/playlist?list=WL")
        self.assertEqual(t_wl, UrlType.PLAYLIST)
        self.assertTrue(meta_wl.get("is_private_system_playlist"))

        t_se, meta_se = classify_youtube_url("https://music.youtube.com/playlist?list=SE")
        self.assertEqual(t_se, UrlType.PLAYLIST)
        self.assertTrue(meta_se.get("is_private_system_playlist"))

        t_pub, meta_pub = classify_youtube_url("https://www.youtube.com/playlist?list=PLREtiHbSfSnH3yx22T")
        self.assertEqual(t_pub, UrlType.PLAYLIST)
        self.assertFalse(meta_pub.get("is_private_system_playlist"))

    def test_extract_and_apply_publication_timestamps(self):
        sample_info = {"upload_date": "20210515", "timestamp": 1621089000}
        ts = extract_publication_timestamp(sample_info)
        self.assertEqual(ts, 1621089000)

        temp_file = self._test_temp_dir / "test_file.mp4"
        temp_file.write_bytes(b"dummy video content")

        res = apply_publication_timestamps(temp_file, ts)
        self.assertTrue(res)

        stat = os.stat(temp_file)
        self.assertAlmostEqual(stat.st_mtime, 1621089000, delta=2)
        if os.name == "nt":
            self.assertAlmostEqual(stat.st_ctime, 1621089000, delta=2)

    def test_open_in_explorer_command(self):
        """Verifica que open_in_explorer pase el comando sin comillas en /select."""
        test_file = self._test_temp_dir / "Video Con Espacios En Nombre [1080p].mp4"
        test_file.write_bytes(b"dummy")

        with patch("subprocess.Popen") as mock_popen:
            success = open_in_explorer(str(test_file))
            self.assertTrue(success)
            mock_popen.assert_called_once()
            cmd = mock_popen.call_args[0][0]
            if isinstance(cmd, str):
                self.assertTrue(cmd.startswith('explorer.exe /select,"'))
                self.assertTrue(cmd.endswith('"'))
                self.assertNotIn('"/select,', cmd)

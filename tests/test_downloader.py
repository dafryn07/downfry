from pathlib import Path
from unittest.mock import patch

from helpers import IsolatedConfigTestCase

import downfry.config as cfg
from downfry.core.classifier import UrlType
from downfry.core.downloader import DownloadWorker, detect_actual_quality_tag
from downfry.core.extractor import CLIENT_FALLBACK_CHAIN, get_cookieless_client_args


class TestDownloader(IsolatedConfigTestCase):
    def test_detect_actual_quality_tag(self):
        mock_info = {
            "formats": [
                {"height": 360, "width": 640, "vcodec": "avc1"},
                {"height": 1080, "width": 1920, "vcodec": "avc1"},
                {"height": 2160, "width": 3840, "vcodec": "vp9"},
            ]
        }
        self.assertEqual(detect_actual_quality_tag(mock_info, "best", "video", "320"), "2160p")
        self.assertEqual(detect_actual_quality_tag(mock_info, "1080p", "video", "320"), "1080p")
        self.assertEqual(detect_actual_quality_tag(mock_info, "480p", "video", "320"), "360p")

    def test_detect_actual_quality_tag_shorts_vertical(self):
        mock_shorts_info = {
            "formats": [
                {"height": 1920, "width": 1080, "vcodec": "avc1"},
                {"height": 1280, "width": 720, "vcodec": "avc1"},
                {"height": 640, "width": 360, "vcodec": "avc1"},
            ]
        }
        self.assertEqual(detect_actual_quality_tag(mock_shorts_info, "best", "video", "320"), "1080p")
        self.assertEqual(detect_actual_quality_tag(mock_shorts_info, "720p", "video", "320"), "720p")

    def test_downloader_format_spec_strict_ceiling(self):
        spec_1080 = DownloadWorker.build_format_spec("1080p", "video")
        self.assertIn("height<=1080", spec_1080)
        self.assertIn("width<=1080", spec_1080)
        self.assertFalse(spec_1080.endswith("/bestvideo*+bestaudio/best"))

        spec_480 = DownloadWorker.build_format_spec("480p", "video")
        self.assertIn("height<=480", spec_480)
        self.assertIn("width<=480", spec_480)
        self.assertNotIn("height<=1080", spec_480)
        self.assertFalse(spec_480.endswith("/bestvideo*+bestaudio/best"))

    def test_cookieless_client_args(self):
        args = get_cookieless_client_args()
        clients = args["youtube"]["player_client"]
        self.assertTrue(len(clients) > 0)

    def test_hidden_temp_dir(self):
        temp_dir = DownloadWorker._ensure_hidden_temp_dir(self._test_temp_dir)
        self.assertTrue(temp_dir.exists())
        self.assertEqual(temp_dir.name, ".temp")
        dummy = temp_dir / "test.part"
        dummy.write_text("dummy")
        self.assertTrue(dummy.exists())
        DownloadWorker._purge_temp_dir(temp_dir)
        self.assertFalse(dummy.exists())
        self.assertTrue(temp_dir.exists())

    def test_worker_temp_dir_isolation(self):
        dir1 = DownloadWorker._ensure_hidden_temp_dir(self._test_temp_dir, "worker_1")
        dir2 = DownloadWorker._ensure_hidden_temp_dir(self._test_temp_dir, "worker_2")
        self.assertNotEqual(str(dir1), str(dir2))
        self.assertTrue(dir1.exists())
        self.assertTrue(dir2.exists())

        file1 = dir1 / "video.part"
        file2 = dir2 / "video.part"
        file1.write_text("w1")
        file2.write_text("w2")

        DownloadWorker._purge_temp_dir(dir1)
        self.assertFalse(file1.exists())
        self.assertTrue(file2.exists())

        DownloadWorker._purge_temp_dir(dir2)
        self.assertFalse(file2.exists())

    def test_client_fallback_chain_optimization(self):
        self.assertGreater(len(CLIENT_FALLBACK_CHAIN), 1)
        self.assertEqual(CLIENT_FALLBACK_CHAIN[0], ["default"])
        self.assertIn(["android_vr", "web_embedded"], CLIENT_FALLBACK_CHAIN)

    def test_extract_with_fallback_skips_360p_only_when_hd_available(self):
        from unittest.mock import MagicMock
        from downfry.core.ytdlp_client import extract_with_fallback

        ydl_360 = MagicMock()
        ydl_360.__enter__.return_value.extract_info.return_value = {
            "formats": [{"height": 360, "width": 640, "vcodec": "avc1", "acodec": "mp4a"}]
        }
        ydl_1080 = MagicMock()
        ydl_1080.__enter__.return_value.extract_info.return_value = {
            "formats": [{"height": 1080, "width": 1920, "vcodec": "avc1", "acodec": "none"}]
        }

        with patch("downfry.core.ytdlp_client.yt_dlp.YoutubeDL", side_effect=[ydl_360, ydl_1080]):
            info, err = extract_with_fallback(
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                {},
                require_formats=True,
                preferred_client=["android_vr", "web_embedded"],
            )
        self.assertIsNone(err)
        self.assertIsNotNone(info)
        self.assertEqual(info["_working_client"], ["default"])
        self.assertEqual(info["formats"][0]["height"], 1080)

    def test_subtitle_429_fallback_downloads_video(self):
        worker = DownloadWorker(
            url="https://www.youtube.com/watch?v=sUzqz6G4y8g",
            target_dir=str(self._test_temp_dir),
            embed_subtitles=True,
        )
        ydl_opts = worker._build_ydl_opts(outtmpl={"default": "test.%(ext)s"})

        calls_opts = []

        class FakeYDL:
            def __init__(self, opts):
                self.opts = opts
                calls_opts.append(opts)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def download(self, urls):
                if self.opts.get("writesubtitles"):
                    raise Exception("ERROR: Unable to download video subtitles for 'es': HTTP Error 429: Too Many Requests")
                return 0

        with patch("yt_dlp.YoutubeDL", FakeYDL):
            worker._execute_download_resilient("https://www.youtube.com/watch?v=sUzqz6G4y8g", ydl_opts)

        self.assertGreaterEqual(len(calls_opts), 2)
        self.assertTrue(calls_opts[0].get("writesubtitles"))
        self.assertFalse(calls_opts[1].get("writesubtitles"))
        self.assertNotIn("subtitleslangs", calls_opts[1])
        pps = [pp.get("key") for pp in calls_opts[1].get("postprocessors", [])]
        self.assertNotIn("FFmpegEmbedSubtitle", pps)

    def test_clone_ydl_opts_safe_with_qthread_hooks(self):
        worker = DownloadWorker(
            url="https://www.youtube.com/watch?v=sUzqz6G4y8g",
            target_dir=".",
            embed_subtitles=True,
        )
        opts = worker._build_ydl_opts(outtmpl={"default": "test.%(ext)s"})
        self.assertIn(worker._progress_hook, opts["progress_hooks"])

        cloned = DownloadWorker._clone_ydl_opts(opts)
        self.assertEqual(cloned["outtmpl"], opts["outtmpl"])
        self.assertIsNot(cloned["outtmpl"], opts["outtmpl"])
        self.assertIsNot(cloned["postprocessors"], opts["postprocessors"])
        self.assertEqual(cloned["progress_hooks"], opts["progress_hooks"])

    def test_download_single_reuses_preloaded_info(self):
        fake_preloaded = {
            "id": "sUzqz6G4y8g",
            "title": "Max Verstappen Qualifying",
            "thumbnail": "https://example.com/thumb.jpg",
            "_working_client": ["android_vr", "web_embedded"],
            "raw_info": {
                "id": "sUzqz6G4y8g",
                "title": "Max Verstappen Qualifying",
                "thumbnail": "https://example.com/thumb.jpg",
                "formats": [{"format_id": "18", "height": 360, "ext": "mp4"}],
            },
        }

        worker = DownloadWorker(
            url="https://www.youtube.com/watch?v=sUzqz6G4y8g",
            target_dir=str(self._test_temp_dir),
            preloaded_info=fake_preloaded,
        )

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            home = Path(ydl_opts.get("paths", {}).get("home", self._test_temp_dir))
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (home / out_name).write_bytes(b"dummy video data")

        with patch.object(worker, "_extract_video_metadata_resilient") as mock_extract, \
             patch.object(worker, "_execute_download_resilient", side_effect=fake_execute) as mock_exec:
            worker._download_single(UrlType.VIDEO, "https://www.youtube.com/watch?v=sUzqz6G4y8g")

            mock_extract.assert_not_called()
            mock_exec.assert_called_once()
            _, call_kwargs = mock_exec.call_args
            self.assertEqual(call_kwargs.get("preferred_client"), ["android_vr", "web_embedded"])

    def test_channel_disk_based_duplicate_skipping(self):
        channel_folder = self._test_temp_dir / "Mi Canal"
        channel_folder.mkdir(parents=True, exist_ok=True)

        existing_file = channel_folder / "2026-10-16 - Max Verstappen Qualifying [1080p] - Mi Canal.mp4"
        existing_file.write_bytes(b"dummy content 1080p")

        temp_sub = channel_folder / ".temp"
        temp_sub.mkdir(parents=True, exist_ok=True)
        (temp_sub / "in_temp.mp4").write_bytes(b"temporary")
        (channel_folder / "zero_bytes.mp4").write_bytes(b"")

        files = DownloadWorker._scan_disk_media_files(channel_folder)
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, existing_file.name)

        match1 = DownloadWorker._is_item_already_on_disk(
            entry_title="Max Verstappen Qualifying",
            entry_id="sUzqz6G4y8g",
            existing_files=files,
        )
        self.assertEqual(match1, existing_file)

        match2 = DownloadWorker._is_item_already_on_disk(
            entry_title="Video Borrado Por El Usuario",
            entry_id="DELETED123",
            existing_files=files,
        )
        self.assertIsNone(match2)

    def test_resolve_unique_stem_increments_counter(self):
        base_480 = "2026-10-16 - Max Verstappen Qualifying [480p] - GTWorld"
        self.assertEqual(DownloadWorker._resolve_unique_stem(self._test_temp_dir, base_480, "mp4"), base_480)

        (self._test_temp_dir / f"{base_480}.mp4").write_bytes(b"dummy 480p")
        self.assertEqual(DownloadWorker._resolve_unique_stem(self._test_temp_dir, base_480, "mp4"), f"{base_480} (2)")

        (self._test_temp_dir / f"{base_480} (2).mp4").write_bytes(b"dummy 480p copy 2")
        self.assertEqual(DownloadWorker._resolve_unique_stem(self._test_temp_dir, base_480, "mp4"), f"{base_480} (3)")

        base_720 = "2026-10-16 - Max Verstappen Qualifying [720p] - GTWorld"
        self.assertEqual(DownloadWorker._resolve_unique_stem(self._test_temp_dir, base_720, "mp4"), base_720)

    def test_single_download_does_not_pass_download_archive(self):
        fake_preloaded = {
            "id": "sUzqz6G4y8g",
            "title": "Max Verstappen Qualifying",
            "thumbnail": "https://example.com/thumb.jpg",
            "raw_info": {
                "id": "sUzqz6G4y8g",
                "title": "Max Verstappen Qualifying",
                "formats": [{"format_id": "18", "height": 360, "ext": "mp4"}],
            },
        }

        worker = DownloadWorker(
            url="https://www.youtube.com/watch?v=sUzqz6G4y8g",
            target_dir=str(self._test_temp_dir),
            preloaded_info=fake_preloaded,
        )

        executed_opts = []

        def fake_exec(url, opts, preferred_client=None):
            executed_opts.append(opts)
            out_name = opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (self._test_temp_dir / out_name).write_bytes(b"downloaded video")

        with patch.object(worker, "_execute_download_resilient", side_effect=fake_exec):
            worker._download_single(UrlType.VIDEO, "https://www.youtube.com/watch?v=sUzqz6G4y8g")

        self.assertEqual(len(executed_opts), 1)
        self.assertNotIn("download_archive", executed_opts[0])

    def test_ffmpeg_metadata_and_chapters_postprocessor(self):
        worker_v = DownloadWorker(
            url="https://www.youtube.com/watch?v=dummy",
            target_dir=str(self._test_temp_dir),
            mode="video",
            embed_metadata=True,
            embed_chapters=True,
        )
        dummy_info = {
            "title": "Prueba Video",
            "channel": "Canal Prueba",
            "id": "abc123xyz",
            "upload_date": "20230101",
        }
        opts_v = worker_v._build_ydl_opts("out.mp4", media_info=dummy_info)
        pps_v = opts_v.get("postprocessors", [])
        meta_pp_v = [p for p in pps_v if p.get("key") == "FFmpegMetadata"]
        self.assertEqual(len(meta_pp_v), 1)
        self.assertTrue(meta_pp_v[0].get("add_metadata"))
        self.assertTrue(meta_pp_v[0].get("add_chapters"))

        args_v = worker_v._build_ffmpeg_metadata_args(dummy_info, worker_v.url)
        self.assertIn("-metadata", args_v)
        self.assertTrue(any("artist=Canal Prueba" in a for a in args_v))
        self.assertTrue(any("downfry_video_id=abc123xyz" in a for a in args_v))
        self.assertTrue(any("date=2023-01-01" in a for a in args_v))

        worker_a = DownloadWorker(
            url="https://www.youtube.com/watch?v=dummy",
            target_dir=str(self._test_temp_dir),
            mode="audio",
            audio_format="mp3",
            embed_metadata=True,
            embed_chapters=True,
        )
        opts_a = worker_a._build_ydl_opts("out.mp3", media_info=dummy_info)
        pps_a = opts_a.get("postprocessors", [])
        meta_pp_a = [p for p in pps_a if p.get("key") == "FFmpegMetadata"]
        self.assertEqual(len(meta_pp_a), 1)
        self.assertTrue(meta_pp_a[0].get("add_metadata"))
        self.assertTrue(meta_pp_a[0].get("add_chapters"))

    def test_batch_metadata_uses_individual_entry_url_and_movflags(self):
        """En descargas batch, FFmpeg debe recibir entry_url del video y -movflags use_metadata_tags."""
        worker = DownloadWorker(
            url="https://www.youtube.com/playlist?list=PLTEST123",
            target_dir=str(self._test_temp_dir),
            mode="video",
            embed_metadata=True,
        )
        video_info = {
            "id": "VID_ITEM_01",
            "title": "Video Uno",
            "uploader": "Canal",
            "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
        }
        opts = worker._build_ydl_opts(
            outtmpl={"default": "Video Uno [720p] - Canal.%(ext)s"},
            media_info=video_info,
            media_url="https://www.youtube.com/watch?v=VID_ITEM_01",
        )
        pp_args = opts["postprocessor_args"]["FFmpegMetadata"]
        self.assertEqual(pp_args[:2], ["-movflags", "use_metadata_tags"])
        self.assertTrue(any("purl=https://www.youtube.com/watch?v=VID_ITEM_01" in a for a in pp_args))
        self.assertFalse(any("PLTEST123" in a for a in pp_args))

    def test_episodic_channel_titles_not_false_positive(self):
        ep1_file = Path("Downloads") / "2024-01-01 - Curso de Python Desde Cero - Episodio 1 [1080p] - Profe.mp4"
        existing = [ep1_file]

        self.assertIsNotNone(
            DownloadWorker._is_item_already_on_disk("Curso de Python Desde Cero - Episodio 1", "ID_EP1", existing)
        )
        self.assertIsNone(
            DownloadWorker._is_item_already_on_disk("Curso de Python Desde Cero - Episodio 2", "ID_EP2", existing)
        )

    def test_claimed_disk_files_prevents_false_skips(self):
        ep1_file = Path("Downloads") / "2024-01-01 - Curso - Episodio 1 [1080p] - Canal.mp4"
        existing = [ep1_file]
        claimed = set()

        match1 = DownloadWorker._is_item_already_on_disk("Curso - Episodio 1", "ID1", existing, claimed_files=claimed)
        self.assertEqual(match1, ep1_file)
        claimed.add(str(match1))

        match2 = DownloadWorker._is_item_already_on_disk("Curso - Episodio 1", "ID2", existing, claimed_files=claimed)
        self.assertIsNone(match2)

    def test_duplicate_detection_new_and_legacy_formats(self):
        new_file = Path("Downloads") / "Curso Python [1080p] - Canal.mp4"
        old_file = Path("Downloads") / "2024-05-10 - Curso Docker [1080p] - Canal.mp4"
        files = [new_file, old_file]

        self.assertEqual(DownloadWorker._is_item_already_on_disk("Curso Python", None, files), new_file)
        self.assertEqual(DownloadWorker._is_item_already_on_disk("Curso Docker", None, files), old_file)

    def test_record_history_saves_description(self):
        cfg.history_manager.history = []
        worker = DownloadWorker(url="https://youtube.com/watch?v=123", target_dir=str(self._test_temp_dir), mode="video")
        worker._record_history(
            title="Video con descripcion",
            filepath=str(self._test_temp_dir / "dummy.mp4"),
            thumbnail="",
            quality_tag="1080p",
            video_id="123",
            media_info={"description": "Esta es la descripcion completa del video de prueba."},
        )
        self.assertEqual(len(cfg.history_manager.history), 1)
        self.assertEqual(
            cfg.history_manager.history[0].get("description"),
            "Esta es la descripcion completa del video de prueba.",
        )

    def test_record_history_truncates_long_description(self):
        cfg.history_manager.history = []
        worker = DownloadWorker(url="https://youtube.com/watch?v=123", target_dir=str(self._test_temp_dir), mode="video")
        long_desc = "A" * 3000
        worker._record_history(
            title="Video largo",
            filepath=str(self._test_temp_dir / "dummy.mp4"),
            thumbnail="",
            quality_tag="1080p",
            video_id="123",
            media_info={"description": long_desc},
        )
        self.assertEqual(len(cfg.history_manager.history[0].get("description", "")), 1500)

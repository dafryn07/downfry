from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from helpers import IsolatedConfigTestCase

import downfry.config as cfg
from downfry.core.classifier import UrlType
from downfry.core.download_engine import (
    DownloadEngine,
    evaluate_date_filter,
    extract_entry_date,
    fetch_video_publish_date,
    is_protected_entry,
    is_protected_or_members_error,
)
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

    def test_progress_hook_ffmpeg_status_audio_vs_video(self):
        audio_statuses = []
        audio_engine = DownloadEngine(
            url="https://www.youtube.com/watch?v=123",
            target_dir=str(self._test_temp_dir),
            mode="audio",
            on_status=audio_statuses.append,
        )
        audio_engine.progress_hook({"status": "finished", "filename": "audio.webm"})
        self.assertEqual(audio_statuses[-1], "Procesando y convirtiendo audio con FFmpeg...")

        video_statuses = []
        video_engine = DownloadEngine(
            url="https://www.youtube.com/watch?v=123",
            target_dir=str(self._test_temp_dir),
            mode="video",
            on_status=video_statuses.append,
        )
        video_engine.progress_hook({"status": "finished", "filename": "video.mp4"})
        self.assertEqual(video_statuses[-1], "Uniendo video y audio en máxima calidad con FFmpeg...")

    def test_extract_entry_date_and_evaluate_date_filter(self):
        self.assertEqual(extract_entry_date({"upload_date": "20260315"}), date(2026, 3, 15))
        self.assertEqual(extract_entry_date({"upload_date": "2026-03-15"}), date(2026, 3, 15))
        ts_rel = datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(extract_entry_date({"release_timestamp": ts_rel}), date(2026, 4, 1))
        ts_pub = datetime(2026, 2, 10, 12, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(extract_entry_date({"timestamp": ts_pub}), date(2026, 2, 10))
        self.assertIsNone(extract_entry_date({}))
        self.assertIsNone(extract_entry_date({"upload_date": "not-a-date"}))

        d_from = date(2026, 3, 1)
        d_to = date(2026, 3, 31)
        self.assertEqual(evaluate_date_filter(None, d_from, d_to), "missing")
        self.assertEqual(evaluate_date_filter(date(2026, 2, 28), d_from, d_to), "before")
        self.assertEqual(evaluate_date_filter(date(2026, 4, 1), d_from, d_to), "after")
        self.assertEqual(evaluate_date_filter(date(2026, 3, 1), d_from, d_to), "in_range")
        self.assertEqual(evaluate_date_filter(date(2026, 3, 15), d_from, d_to), "in_range")
        self.assertEqual(evaluate_date_filter(date(2026, 3, 31), d_from, d_to), "in_range")

    def test_download_batch_channel_date_filtering_early_stop(self):
        tab_items = [
            ("Videos", {"id": "PINNED_OLD_1", "title": "Pinned Old", "upload_date": "20250101"}),
            ("Videos", {"id": "IN_RANGE_1", "title": "Recent Video"}),
            ("Videos", {"id": "MISSING_DATE_1", "title": "No Date Video"}),
            ("Videos", {"id": "OLD_1", "title": "Old 1", "upload_date": "20251201"}),
            ("Videos", {"id": "OLD_2", "title": "Old 2", "upload_date": "20251101"}),
            ("Videos", {"id": "OLD_3", "title": "Old 3", "upload_date": "20251001"}),
            ("Videos", {"id": "AFTER_EXHAUST", "title": "Should Never Scan", "upload_date": "20260310"}),
            ("Shorts", {"id": "SHORT_IN_RANGE", "title": "Short In Range", "upload_date": "20260320"}),
        ]

        extracted_urls = []
        downloaded_urls = []
        completed_dirs = []

        def fake_extract(video_url):
            extracted_urls.append(video_url)
            if "IN_RANGE_1" in video_url:
                return {
                    "id": "IN_RANGE_1",
                    "title": "Recent Video",
                    "channel": "Mi Canal",
                    "upload_date": "20260315",
                    "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
                }
            if "MISSING_DATE_1" in video_url:
                return {
                    "id": "MISSING_DATE_1",
                    "title": "No Date Video",
                    "channel": "Mi Canal",
                }
            if "SHORT_IN_RANGE" in video_url:
                return {
                    "id": "SHORT_IN_RANGE",
                    "title": "Short In Range",
                    "channel": "Mi Canal",
                    "upload_date": "20260320",
                    "formats": [{"height": 1280, "width": 720, "vcodec": "avc1"}],
                }
            return None

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            downloaded_urls.append(target_url)
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (home / out_name).write_bytes(b"video bytes")

        engine = DownloadEngine(
            url="https://www.youtube.com/@micanal",
            target_dir=str(self._test_temp_dir),
            date_from="2026-03-01",
            date_to="2026-03-31",
            on_all_completed=completed_dirs.append,
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *args, **kwargs: None,
        )

        with patch.object(engine, "_collect_channel_tabs_entries", return_value=("Mi Canal", tab_items)):
            engine.download_batch(UrlType.CHANNEL)

        self.assertEqual(
            downloaded_urls,
            [
                "https://www.youtube.com/watch?v=IN_RANGE_1",
                "https://www.youtube.com/watch?v=SHORT_IN_RANGE",
            ],
        )
        self.assertNotIn("https://www.youtube.com/watch?v=PINNED_OLD_1", extracted_urls)
        self.assertNotIn("https://www.youtube.com/watch?v=OLD_1", extracted_urls)
        self.assertNotIn("https://www.youtube.com/watch?v=AFTER_EXHAUST", extracted_urls)
        self.assertEqual(len(completed_dirs), 1)

    def test_download_batch_playlist_full_scan_without_early_stop(self):
        pl_info = {
            "title": "Mi Playlist",
            "entries": [
                {"id": "PL_OLD_1", "title": "Old 1", "upload_date": "20240101"},
                {"id": "PL_OLD_2", "title": "Old 2", "upload_date": "20240102"},
                {"id": "PL_OLD_3", "title": "Old 3", "upload_date": "20240103"},
                {"id": "PL_AFTER", "title": "Future", "upload_date": "20260501"},
                {"id": "PL_VALID", "title": "Valid End", "upload_date": "20260318"},
            ],
        }
        downloaded_urls = []

        def fake_extract(video_url):
            return {
                "id": "PL_VALID",
                "title": "Valid End",
                "channel": "Autor",
                "upload_date": "20260318",
                "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            downloaded_urls.append(target_url)
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (home / out_name).write_bytes(b"video bytes")

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PLTEST",
            target_dir=str(self._test_temp_dir),
            date_from="2026-03-01",
            date_to="2026-03-31",
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *args, **kwargs: None,
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        self.assertEqual(downloaded_urls, ["https://www.youtube.com/watch?v=PL_VALID"])

    def test_download_batch_all_filtered_out_completes_gracefully(self):
        pl_info = {
            "title": "Playlist Vacía Por Fecha",
            "entries": [
                {"id": "OLD_ONLY", "title": "Old", "upload_date": "20240101"},
                {"id": "NO_DATE_ONLY", "title": "Missing"},
            ],
        }
        statuses = []
        completed_dirs = []

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PLTEST",
            target_dir=str(self._test_temp_dir),
            date_from="2026-03-01",
            date_to="2026-03-31",
            on_status=statuses.append,
            on_all_completed=completed_dirs.append,
            extract_metadata_fn=lambda u: {"id": "NO_DATE_ONLY", "title": "Missing"},
            execute_download_fn=lambda *a, **kw: None,
            record_history_fn=lambda *a, **kw: None,
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        self.assertEqual(len(completed_dirs), 1)
        self.assertIn("Sin videos dentro del rango de fechas seleccionado (2 omitidos por fecha).", statuses)

    def test_fetch_video_publish_date_parses_html(self):
        mock_session = MagicMock()
        mock_session.get.side_effect = [
            MagicMock(status_code=200, text='<script>{"uploadDate":"2021-07-19"}</script>'),
            MagicMock(status_code=200, text='<meta itemprop="datePublished" content="2020-02-29">'),
            MagicMock(status_code=404, text="Not Found"),
        ]
        self.assertEqual(fetch_video_publish_date("https://yt/1", session=mock_session), date(2021, 7, 19))
        self.assertEqual(fetch_video_publish_date("https://yt/2", session=mock_session), date(2020, 2, 29))
        self.assertIsNone(fetch_video_publish_date("https://yt/3", session=mock_session))

    def test_download_batch_large_channel_binary_search_log_n(self):
        base_day = date(2026, 12, 10)
        total = 4000
        tab_items = []
        dates_by_url = {}
        expected_urls = []
        d_from = date(2020, 6, 1)
        d_to = date(2020, 6, 10)

        for i in range(total):
            vid_id = f"VID_{i:04d}"
            vid_date = base_day - timedelta(days=i)
            url = f"https://www.youtube.com/watch?v={vid_id}"
            tab_items.append(("Videos", {"id": vid_id, "title": f"Video {i}"}))
            dates_by_url[url] = vid_date
            if d_from <= vid_date <= d_to:
                expected_urls.append(url)

        probe_calls = []
        extract_calls = []
        downloaded_urls = []

        def fake_fetch_date(video_url):
            probe_calls.append(video_url)
            return dates_by_url.get(video_url)

        def fake_extract(video_url):
            extract_calls.append(video_url)
            vid_id = video_url.split("v=")[-1]
            return {
                "id": vid_id,
                "title": vid_id,
                "channel": "Gran Canal",
                "upload_date": dates_by_url[video_url].strftime("%Y%m%d"),
                "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            downloaded_urls.append(target_url)
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (home / out_name).write_bytes(b"video bytes")

        engine = DownloadEngine(
            url="https://www.youtube.com/@grancanal",
            target_dir=str(self._test_temp_dir),
            date_from="2020-06-01",
            date_to="2020-06-10",
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *a, **kw: None,
            fetch_date_fn=fake_fetch_date,
        )

        with patch.object(engine, "_collect_channel_tabs_entries", return_value=("Gran Canal", tab_items)):
            engine.download_batch(UrlType.CHANNEL)

        self.assertEqual(downloaded_urls, expected_urls)
        self.assertEqual(len(downloaded_urls), 10)
        self.assertEqual(len(extract_calls), 10)
        self.assertLess(len(probe_calls), 50)

    def test_download_batch_runs_items_concurrently_up_to_limit(self):
        import threading
        import time

        pl_info = {
            "title": "Playlist Paralela",
            "entries": [{"id": f"PAR_{i}", "title": f"Video Paralelo {i}"} for i in range(6)],
        }
        lock = threading.Lock()
        active_now = 0
        max_active_seen = 0
        downloaded_urls = []
        temp_dirs = []
        recorded_titles = []

        def fake_extract(video_url):
            vid_id = video_url.split("v=")[-1]
            return {
                "id": vid_id,
                "title": f"Titulo {vid_id}",
                "channel": "Canal Paralelo",
                "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            nonlocal active_now, max_active_seen
            with lock:
                active_now += 1
                if active_now > max_active_seen:
                    max_active_seen = active_now
                temp_dirs.append(ydl_opts["paths"]["temp"])
            time.sleep(0.06)
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (home / out_name).write_bytes(b"video bytes")
            with lock:
                active_now -= 1
                downloaded_urls.append(target_url)

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PLPAR",
            target_dir=str(self._test_temp_dir),
            max_concurrent=3,
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda title, *a, **kw: recorded_titles.append(title),
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        self.assertEqual(len(downloaded_urls), 6)
        self.assertEqual(len(recorded_titles), 6)
        self.assertEqual(len(set(temp_dirs)), 6)
        self.assertGreaterEqual(max_active_seen, 2)
        self.assertLessEqual(max_active_seen, 3)

    def test_download_batch_emits_subitem_updates_without_parent_progress(self):
        pl_info = {
            "title": "Playlist Subcards",
            "entries": [{"id": f"SUB_{i}", "title": f"Audio {i}"} for i in range(2)],
        }
        parent_progress = []
        subitem_events = []

        def fake_extract(video_url):
            vid_id = video_url.split("v=")[-1]
            return {
                "id": vid_id,
                "title": f"Track {vid_id}",
                "channel": "Canal Audio",
                "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            hook = ydl_opts["progress_hooks"][0]
            hook({"status": "downloading", "downloaded_bytes": 500, "total_bytes": 1000, "speed": 250000, "eta": 2})
            hook({"status": "finished", "filename": "track.m4a"})
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "m4a")
            (home / out_name).write_bytes(b"audio bytes")

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PLSUB",
            target_dir=str(self._test_temp_dir),
            mode="audio",
            max_concurrent=2,
            on_progress=lambda *args: parent_progress.append(args),
            on_subitem_update=lambda *args: subitem_events.append(args),
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *a, **kw: None,
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        self.assertEqual(parent_progress, [])
        keys = {ev[0] for ev in subitem_events}
        self.assertEqual(len(keys), 2)
        self.assertTrue(any("50.0%" in ev[3] and ev[4] == "active" for ev in subitem_events))
        self.assertTrue(any("Procesando y convirtiendo audio con FFmpeg..." in ev[3] for ev in subitem_events))
        self.assertEqual(sum(1 for ev in subitem_events if ev[4] == "finished"), 2)

    def test_protected_drm_and_members_only_skipped_cleanly(self):
        self.assertTrue(is_protected_entry({"availability": "subscriber_only"}))
        self.assertTrue(is_protected_entry({"availability": "premium_only"}))
        self.assertFalse(is_protected_entry({"availability": "public"}))
        self.assertTrue(is_protected_or_members_error("ERROR: [youtube] rUm4u0ISFfA: This video is DRM protected"))
        self.assertTrue(is_protected_or_members_error("Join this channel to get access to members-only content"))
        self.assertFalse(is_protected_or_members_error("HTTP Error 503: Service Unavailable"))

        pl_info = {
            "title": "Canal Con Miembros",
            "entries": [
                {"id": "MEM_1", "title": "Solo Miembros", "availability": "subscriber_only"},
                {"id": "DRM_2", "title": "Video DRM"},
                {"id": "PUB_3", "title": "Video Normal"},
            ],
        }
        statuses = []
        downloaded_urls = []

        def fake_extract(video_url):
            vid_id = video_url.split("v=")[-1]
            return {
                "id": vid_id,
                "title": vid_id,
                "channel": "Creador",
                "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            if "DRM_2" in target_url:
                raise RuntimeError("ERROR: [youtube] DRM_2: This video is DRM protected")
            downloaded_urls.append(target_url)
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (home / out_name).write_bytes(b"video bytes")

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PLDRM",
            target_dir=str(self._test_temp_dir),
            on_status=statuses.append,
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *a, **kw: None,
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        self.assertEqual(downloaded_urls, ["https://www.youtube.com/watch?v=PUB_3"])
        final_status = statuses[-1]
        self.assertIn("2 protegidos o solo miembros omitidos", final_status)
        self.assertNotIn("fallaron", final_status)
        self.assertNotIn("DRM protected", final_status)

    def test_audio_native_format_selection_for_m4a_and_opus(self):
        eng_m4a = DownloadEngine(url="https://yt/1", target_dir=str(self._test_temp_dir), mode="audio", audio_format="m4a")
        self.assertEqual(eng_m4a.audio_bitrate, "128")
        opts_m4a = eng_m4a.build_ydl_opts("out.%(ext)s")
        self.assertEqual(opts_m4a["format"], "bestaudio[ext=m4a]/bestaudio/worst[acodec!=none]/best")
        self.assertEqual(opts_m4a["postprocessors"][0]["preferredquality"], "0")
        self.assertEqual(detect_actual_quality_tag({"abr": 128}, "best", "audio", "0"), "128k")

        eng_opus = DownloadEngine(url="https://yt/2", target_dir=str(self._test_temp_dir), mode="audio", audio_format="opus")
        opts_opus = eng_opus.build_ydl_opts("out.%(ext)s")
        self.assertEqual(opts_opus["format"], "bestaudio[acodec^=opus]/bestaudio/worst[acodec!=none]/best")
        self.assertEqual(opts_opus["postprocessors"][0]["preferredquality"], "0")

        eng_mp3 = DownloadEngine(url="https://yt/3", target_dir=str(self._test_temp_dir), mode="audio", audio_format="mp3")
        opts_mp3 = eng_mp3.build_ydl_opts("out.%(ext)s")
        self.assertEqual(opts_mp3["postprocessors"][0]["preferredquality"], "128")

    def test_narrow_channel_tab_all_newer_or_undated_boundary_does_not_fallback_to_full_scan(self):
        from datetime import date, timedelta

        # 500 Shorts todos de 2023-2026 (más nuevos que date_to=2021-12-31), con un hueco sin fecha al final
        base = date(2026, 12, 12)
        entries = [("Shorts", {"id": f"sh_{i:04d}", "title": f"Short {i}"}) for i in range(500)]
        probes = []

        def fake_fetch(url):
            probes.append(url)
            idx = int(url.split("sh_")[-1])
            if idx == 499:
                return None  # último elemento sin fecha (ej. solo miembros)
            return base - timedelta(days=idx * 2)  # todos >= 2024

        eng = DownloadEngine(
            url="https://www.youtube.com/@demo",
            target_dir=str(self._test_temp_dir),
            date_from="2021-01-01",
            date_to="2021-12-31",
            fetch_date_fn=fake_fetch,
        )
        narrowed, skipped, _ = eng._narrow_channel_entries_by_date(entries)
        self.assertLessEqual(len(narrowed), 5)
        self.assertGreaterEqual(skipped, 495)
        self.assertLessEqual(len(probes), 5)

        # Caso 2: hueco sin fecha justo en el límite de búsqueda binaria conserva lo/hi en vez de devolver los 500
        probes2 = []

        def fake_fetch_boundary(url):
            probes2.append(url)
            idx = int(url.split("sh_")[-1])
            if 240 <= idx <= 260:
                return None  # bloque de 21 videos sin fecha en la frontera
            return date(2026, 1, 1) - timedelta(days=idx * 8)

        eng2 = DownloadEngine(
            url="https://www.youtube.com/@demo",
            target_dir=str(self._test_temp_dir),
            date_from="2020-01-01",
            date_to="2020-12-31",
            fetch_date_fn=fake_fetch_boundary,
        )
        narrowed2, skipped2, _ = eng2._narrow_channel_entries_by_date(entries)
        self.assertLess(len(narrowed2), 260)
        self.assertGreater(skipped2, 200)

    def test_spanish_members_only_errors_detected(self):
        self.assertTrue(
            is_protected_or_members_error(
                "ERROR: [youtube] jTEzpCW6tCE: Hazte miembro de este canal para acceder a contenido exclusivo"
            )
        )
        self.assertTrue(
            is_protected_or_members_error(
                "ERROR: [youtube] Ff18-x1YCqM: Este vídeo solo está disponible para los miembros del nivel Compa Sargento"
            )
        )

    def test_tv_fallback_drm_error_does_not_mask_primary_error(self):
        attempts = []

        class FakeYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def download(self, urls):
                yt_args = (self.opts.get("extractor_args") or {}).get("youtube") or {}
                client = yt_args.get("player_client", ["default"])
                attempts.append(client)
                if client == ["default"]:
                    raise RuntimeError("ERROR: unable to download video data: HTTP Error 403: Forbidden")
                if "tv" in client:
                    raise RuntimeError("ERROR: [youtube] KnFQCiu5frI: This video is DRM protected")
                raise RuntimeError("ERROR: [youtube] KnFQCiu5frI: Requested format is not available")

        eng = DownloadEngine(url="https://www.youtube.com/watch?v=KnFQCiu5frI", target_dir=str(self._test_temp_dir))
        with patch("downfry.core.download_engine.yt_dlp.YoutubeDL", FakeYDL):
            with self.assertRaises(RuntimeError) as ctx:
                eng.execute_download_resilient("https://www.youtube.com/watch?v=KnFQCiu5frI", {})

        self.assertIn("HTTP Error 403", str(ctx.exception))
        self.assertFalse(is_protected_or_members_error(ctx.exception))
        self.assertEqual(len(attempts), 4)

    def test_members_only_error_short_circuits_fallback_chain(self):
        attempts = []

        class FakeYDL:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def download(self, urls):
                yt_args = (self.opts.get("extractor_args") or {}).get("youtube") or {}
                attempts.append(yt_args.get("player_client", ["default"]))
                raise RuntimeError("ERROR: [youtube] jTEzpCW6tCE: Hazte miembro de este canal para acceder a contenido exclusivo")

        eng = DownloadEngine(url="https://www.youtube.com/watch?v=jTEzpCW6tCE", target_dir=str(self._test_temp_dir))
        with patch("downfry.core.download_engine.yt_dlp.YoutubeDL", FakeYDL):
            with self.assertRaises(RuntimeError) as ctx:
                eng.execute_download_resilient("https://www.youtube.com/watch?v=jTEzpCW6tCE", {})

        self.assertTrue(is_protected_or_members_error(ctx.exception))
        self.assertEqual(attempts, [["default"]])

    def test_concurrent_same_title_downloads_do_not_deadlock(self):
        import threading

        barrier = threading.Barrier(2, timeout=5)
        pl_info = {
            "title": "Canal Duplicados",
            "entries": [
                {"id": "DUP_A", "title": "SESIÓN EXTRA DE PREGUNTAS"},
                {"id": "DUP_B", "title": "SESIÓN EXTRA DE PREGUNTAS"},
            ],
        }
        written_files = []

        def fake_extract(video_url):
            vid_id = video_url.split("v=")[-1]
            return {
                "id": vid_id,
                "title": "SESIÓN EXTRA DE PREGUNTAS",
                "channel": "EL TEMACH",
                "upload_date": "20251201",
                "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            # Ambos hilos reservan su ruta antes de escribir el archivo en disco
            barrier.wait()
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "m4a")
            out_path = home / out_name
            out_path.write_bytes(b"audio bytes")
            written_files.append(out_path.name)

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PLDUP",
            target_dir=str(self._test_temp_dir),
            mode="audio",
            audio_format="m4a",
            max_concurrent=4,
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *a, **kw: None,
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        self.assertEqual(len(written_files), 2)
        self.assertEqual(len(set(written_files)), 2)
        self.assertTrue(any("(2)" in name for name in written_files))

    def test_live_dynamic_concurrency_change_mid_batch(self):
        import threading
        import time
        from downfry.config import config_manager

        config_manager.set("max_concurrent_downloads", 1)
        pl_info = {
            "title": "Lote Dinamico",
            "entries": [{"id": f"DYN_{i}", "title": f"Video {i}"} for i in range(5)],
        }
        lock = threading.Lock()
        active_now = [0]
        peak_active = [0]
        started = [0]

        def fake_extract(video_url):
            vid_id = video_url.split("v=")[-1]
            return {
                "id": vid_id,
                "title": vid_id,
                "channel": "Demo",
                "formats": [{"height": 720, "width": 1280, "vcodec": "avc1"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            with lock:
                started[0] += 1
                active_now[0] += 1
                if active_now[0] > peak_active[0]:
                    peak_active[0] = active_now[0]
                # Al iniciar el primero, subimos el límite en vivo de 1 a 3
                if started[0] == 1:
                    config_manager.set("max_concurrent_downloads", 3)
            time.sleep(0.35)
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "mp4")
            (home / out_name).write_bytes(b"video bytes")
            with lock:
                active_now[0] -= 1

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PLDYN",
            target_dir=str(self._test_temp_dir),
            max_concurrent=None,  # Usa el valor dinámico de config_manager
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *a, **kw: None,
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        self.assertGreaterEqual(peak_active[0], 2)
        self.assertLessEqual(peak_active[0], 3)

    def test_live_speed_limit_updates_active_ydl_params(self):
        observed_params = []

        class FakeYDL:
            def __init__(self, opts):
                self.params = dict(opts)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def download(self, urls):
                observed_params.append(self.params.get("ratelimit"))
                # Cambiar límite en vivo mientras yt-dlp está descargando (8000 kbps = 1_000_000 B/s)
                eng.set_speed_limit(8000, "kbps")
                observed_params.append(self.params.get("ratelimit"))
                # Quitar límite en vivo (0 = sin límite)
                eng.set_speed_limit(0, "kbps")
                observed_params.append(self.params.get("ratelimit"))
                return 0

        eng = DownloadEngine(
            url="https://www.youtube.com/watch?v=SPEED1",
            target_dir=str(self._test_temp_dir),
            speed_limit_value=16000,
            speed_limit_unit="kbps",
        )
        with patch("downfry.core.download_engine.yt_dlp.YoutubeDL", FakeYDL):
            eng.execute_download_resilient("https://www.youtube.com/watch?v=SPEED1", {})

        self.assertEqual(observed_params, [2000000, 1000000, None])

    def test_global_speed_limit_rebalances_across_concurrent_ydls(self):
        class DummyYDL:
            def __init__(self):
                self.params = {}

        eng = DownloadEngine(
            url="https://www.youtube.com/watch?v=SPEED2",
            target_dir=str(self._test_temp_dir),
            speed_limit_value=15000,  # 15 Mbps = 1_875_000 B/s global
            speed_limit_unit="kbps",
        )
        ydls = [DummyYDL() for _ in range(5)]
        with eng._active_ydls_lock:
            for y in ydls:
                eng._active_ydls.add(y)
        eng._sync_active_ratelimits()

        # Con 5 descargas activas, cada una recibe 1_875_000 // 5 = 375_000 B/s (3 Mbps c/u = 15 Mbps total)
        for y in ydls:
            self.assertEqual(y.params.get("ratelimit"), 375000)

        # Al terminar una descarga, las 4 restantes se rebalancean automáticamente a 468_750 B/s
        with eng._active_ydls_lock:
            eng._active_ydls.discard(ydls.pop())
        eng._sync_active_ratelimits()
        for y in ydls:
            self.assertEqual(y.params.get("ratelimit"), 468750)

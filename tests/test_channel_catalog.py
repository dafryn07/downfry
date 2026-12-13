import ctypes
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests.helpers import IsolatedConfigTestCase
from downfry.core.channel_catalog import CATALOG_FILENAME, ChannelCatalog, sync_channel_collections
from downfry.core.classifier import UrlType
from downfry.core.download_engine import DownloadEngine


class TestChannelCatalog(IsolatedConfigTestCase):
    def test_collections_numbering_podcast_precedence_and_persistence(self):
        ch_root = self._test_temp_dir / "EL TEMACH"
        cat = ChannelCatalog(ch_root)
        cat.update_channel_info(name="EL TEMACH", channel_id="UC123", url="https://www.youtube.com/@ELTEMACH")

        n1 = cat.register_collection("PL_MMG", "Martes de Modo Guerra", kind="playlist", video_ids=["VID_1", "VID_2"])
        n2 = cat.register_collection("PL_JDC", "Jueves de Compas", kind="podcast", video_ids=["VID_2", "VID_3"])
        # Registrar la misma colección PL_JDC como playlist no debe duplicar ni perder kind="podcast"
        n2_again = cat.register_collection("PL_JDC", "Jueves de Compas", kind="playlist", video_ids=["VID_2", "VID_3"])

        self.assertEqual(n1, 1)
        self.assertEqual(n2, 2)
        self.assertEqual(n2_again, 2)

        cat.upsert_video(
            "VID_2",
            info={"title": "Live Ejemplo", "duration": 3600, "upload_date": "20250115", "tags": ["temach"]},
            category="Directos",
            local_path=str(ch_root / "2025" / "01 - Enero" / "Directos" / "Live Ejemplo.m4a"),
            mode="audio",
            quality="128k",
        )
        saved = cat.save()
        self.assertTrue(saved)

        catalog_file = ch_root / CATALOG_FILENAME
        self.assertTrue(catalog_file.exists())

        if sys.platform == "win32":
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(catalog_file))
            self.assertTrue(bool(attrs & 0x02), "El archivo .downfry_catalog.json debe estar oculto en Windows")

        # Recargar desde disco y verificar estructura
        cat2 = ChannelCatalog(ch_root)
        pl_names, pod_names = cat2.get_video_collection_names("VID_2")
        self.assertEqual(pl_names, ["Martes de Modo Guerra"])
        self.assertEqual(pod_names, ["Jueves de Compas"])

        raw = json.loads(catalog_file.read_text(encoding="utf-8"))
        self.assertEqual(raw["collections"]["2"]["kind"], "podcast")
        self.assertEqual(raw["videos"]["VID_2"]["playlists"], [1])
        self.assertEqual(raw["videos"]["VID_2"]["podcasts"], [2])
        self.assertEqual(raw["videos"]["VID_2"]["local_path"], "2025/01 - Enero/Directos/Live Ejemplo.m4a")

    def test_sync_channel_collections_reads_podcasts_and_playlists(self):
        ch_root = self._test_temp_dir / "CanalDemo"
        cat = ChannelCatalog(ch_root)

        def fake_extract(url, opts, require_formats=False):
            if url.endswith("/podcasts"):
                return (
                    {
                        "channel": "CanalDemo",
                        "channel_id": "UC_DEMO",
                        "entries": [
                            {"id": "PL_POD_1", "title": "Podcast Principal", "url": "https://www.youtube.com/playlist?list=PL_POD_1"},
                        ],
                    },
                    None,
                )
            if url.endswith("/playlists"):
                return (
                    {
                        "channel": "CanalDemo",
                        "entries": [
                            {"id": "PL_POD_1", "title": "Podcast Principal", "url": "https://www.youtube.com/playlist?list=PL_POD_1"},
                            {"id": "PL_LIST_2", "title": "Lunes de Live Sorpresa", "url": "https://www.youtube.com/playlist?list=PL_LIST_2"},
                        ],
                    },
                    None,
                )
            if "PL_POD_1" in url:
                return ({"entries": [{"id": "V1"}, {"id": "V2"}]}, None)
            if "PL_LIST_2" in url:
                return ({"entries": [{"id": "V2"}, {"id": "V3"}]}, None)
            return None, None

        with patch("downfry.core.channel_catalog.extract_with_fallback", side_effect=fake_extract):
            synced = sync_channel_collections(cat, "https://www.youtube.com/@CanalDemo")

        self.assertEqual(synced, 2)
        pl_names, pod_names = cat.get_video_collection_names("V2")
        self.assertEqual(pl_names, ["Lunes de Live Sorpresa"])
        self.assertEqual(pod_names, ["Podcast Principal"])

    def test_download_batch_populates_catalog_for_existing_and_new_files_and_ffmpeg_tags(self):
        ch_root = self._test_temp_dir / "CanalMix"
        existing_dir = ch_root / "2025" / "01 - Enero" / "Videos"
        existing_dir.mkdir(parents=True, exist_ok=True)
        existing_file = existing_dir / "Video Ya Descargado - CanalMix.m4a"
        existing_file.write_bytes(b"existing audio bytes")

        captured_ffmpeg_args = []

        def fake_extract(video_url):
            vid = video_url.split("v=")[-1]
            return {
                "id": vid,
                "title": "Video Nuevo" if vid == "NEW_1" else "Video Ya Descargado",
                "channel": "CanalMix",
                "upload_date": "20250110",
                "duration": 600,
                "formats": [{"abr": 128, "acodec": "mp4a.40.2"}],
            }

        def fake_execute(target_url, ydl_opts, preferred_client=None):
            pp_args = (ydl_opts.get("postprocessor_args") or {}).get("FFmpegMetadata") or []
            captured_ffmpeg_args.extend(pp_args)
            home = Path(ydl_opts["paths"]["home"])
            out_name = ydl_opts["outtmpl"]["default"].replace("%(ext)s", "m4a")
            (home / out_name).write_bytes(b"new audio bytes")

        pl_info = {
            "id": "PL_MIX_1",
            "title": "CanalMix",
            "entries": [
                {"id": "OLD_1", "title": "Video Ya Descargado", "upload_date": "20250110"},
                {"id": "NEW_1", "title": "Video Nuevo", "upload_date": "20250110"},
            ],
        }

        engine = DownloadEngine(
            url="https://www.youtube.com/playlist?list=PL_MIX_1",
            target_dir=str(self._test_temp_dir),
            mode="audio",
            audio_format="m4a",
            max_concurrent=1,
            extract_metadata_fn=fake_extract,
            execute_download_fn=fake_execute,
            record_history_fn=lambda *a, **kw: None,
        )

        with patch("downfry.core.download_engine.extract_with_fallback", return_value=(pl_info, None)):
            engine.download_batch(UrlType.PLAYLIST)

        catalog_file = ch_root / CATALOG_FILENAME
        self.assertTrue(catalog_file.exists())
        data = json.loads(catalog_file.read_text(encoding="utf-8"))
        self.assertIn("OLD_1", data["videos"])
        self.assertIn("NEW_1", data["videos"])
        self.assertEqual(data["videos"]["OLD_1"]["playlists"], [1])
        self.assertEqual(data["videos"]["NEW_1"]["playlists"], [1])
        self.assertTrue(data["videos"]["OLD_1"]["local_path"].endswith("Video Ya Descargado - CanalMix.m4a"))
        self.assertIn("downfry_playlists=CanalMix", captured_ffmpeg_args)
        self.assertIn("downfry_category=Videos", captured_ffmpeg_args)


if __name__ == "__main__":
    unittest.main()

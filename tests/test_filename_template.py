from pathlib import Path

from helpers import IsolatedConfigTestCase

from downfry.config import config_manager
from downfry.core.downloader import DownloadWorker
from downfry.core.filename_template import (
    AVAILABLE_TOKENS,
    DEFAULT_FILENAME_TEMPLATE,
    FILENAME_PRESETS,
    build_token_context,
    format_duration_token,
    render_filename_stem,
    render_preview,
    validate_template,
)
from downfry.core.organizer import PathOrganizer, find_existing_download


class TestFilenameTemplate(IsolatedConfigTestCase):
    def test_all_14_tokens_rendered_and_ntfs_safe(self):
        info = {
            "id": "dQw4w9WgXcQ",
            "title": "Gran Premio de Mónaco - Análisis",
            "uploader": "F1 Oficial",
            "upload_date": "20250518",
            "duration": 3930,
            "playlist_title": "Temporada 2025",
            "formats": [
                {
                    "width": 1920,
                    "height": 1080,
                    "fps": 60,
                    "vcodec": "avc1.64002a",
                    "acodec": "mp4a.40.2",
                }
            ],
        }
        ctx = build_token_context(
            info,
            quality_tag="1080p",
            mode="video",
            playlist_title="Temporada 2025",
            playlist_index=3,
            include_channel_in_template=True,
        )
        template = (
            "{index} - {date} ({year}) [{duration}] {title} "
            "[{quality} {resolution} {fps} {vcodec} {acodec}] [{mode}] [{id}] - {channel} ({playlist})"
        )
        stem = render_filename_stem(template, ctx)

        self.assertIn("03", stem)
        self.assertIn("2025-05-18", stem)
        self.assertIn("(2025)", stem)
        self.assertIn("1h05m30s", stem)
        self.assertIn("Gran Premio de Mónaco - Análisis", stem)
        self.assertIn("1080p", stem)
        self.assertIn("1920x1080", stem)
        self.assertIn("60fps", stem)
        self.assertIn("H264", stem)
        self.assertIn("AAC", stem)
        self.assertIn("[Video]", stem)
        self.assertIn("[dQw4w9WgXcQ]", stem)
        self.assertIn("F1 Oficial", stem)
        self.assertIn("(Temporada 2025)", stem)
        self.assertNotIn(":", stem)

    def test_duration_token_formatting(self):
        self.assertEqual(format_duration_token(45), "45s")
        self.assertEqual(format_duration_token(754), "12m34s")
        self.assertEqual(format_duration_token(3930), "1h05m30s")
        self.assertEqual(format_duration_token(0), "")
        self.assertEqual(format_duration_token(None), "")

    def test_empty_tokens_and_separators_cleaned_for_audio_and_single(self):
        info = {
            "id": "abc123xyz00",
            "title": "Tema Musical",
            "uploader": "Artista",
            "duration": 210,
            "acodec": "mp3",
        }
        ctx = build_token_context(
            info,
            quality_tag="320k",
            mode="audio",
            audio_format="mp3",
            playlist_index=None,
        )
        tpl = "{index} - {title} [{resolution} {fps} {vcodec}] [{quality} {acodec}] - {channel} ({playlist})"
        stem = render_filename_stem(tpl, ctx)

        self.assertEqual(stem, "Tema Musical [320k MP3] - Artista")
        self.assertNotIn("[]", stem)
        self.assertNotIn("()", stem)

    def test_validate_template_rules(self):
        self.assertTrue(validate_template(DEFAULT_FILENAME_TEMPLATE)[0])
        self.assertFalse(validate_template("")[0])
        self.assertFalse(validate_template("Solo texto sin variables")[0])
        self.assertFalse(validate_template("{title")[0])
        self.assertFalse(validate_template("title}")[0])
        self.assertFalse(validate_template("{{title}}")[0])
        self.assertFalse(validate_template("{title} {no_existe}")[0])

    def test_max_path_truncation_preserves_id_and_quality(self):
        long_title = "Titulo muy largo de prueba para comprobar truncado inteligente " * 5
        info = {
            "id": "VID_KEEP_ID",
            "title": long_title,
            "uploader": "Canal Largo De Prueba",
            "upload_date": "20261201",
        }
        target_dir, stem, _ = PathOrganizer.get_output_paths(
            "C:/Users/Usuario/Downloads/Downfry",
            info,
            download_type="channel",
            quality_tag="1080p",
            filename_template="{title} [{id}] [{quality}] - {channel}",
        )
        full_path = str(target_dir / f"{stem}.mp4.part")
        self.assertLessEqual(len(full_path), 240)
        self.assertIn("VID_KEEP_ID", stem)
        self.assertIn("1080p", stem)

    def test_organizer_uses_config_filename_template(self):
        config_manager.set("filename_template", "[{duration}] {title} [{id}]")
        info = {
            "id": "xYz987AbC12",
            "title": "Resumen Carrera",
            "uploader": "Motorsport",
            "duration": 125,
        }
        _, stem, _ = PathOrganizer.get_output_paths(
            self._test_temp_dir,
            info,
            download_type="video",
            quality_tag="720p",
        )
        self.assertEqual(stem, "[2m05s] Resumen Carrera [xYz987AbC12]")

    def test_adaptive_duplicate_detection_with_custom_templates(self):
        custom_file = self._test_temp_dir / "[12m34s] Tutorial PyQt6 [720p] - Dev.mp4"
        custom_file.write_bytes(b"video bytes")
        indexed_file = self._test_temp_dir / "04 - Clase Cuatro [1080p] - Profe.mp4"
        indexed_file.write_bytes(b"video bytes 2")

        self.assertIsNotNone(find_existing_download("NO_ID_1", "Tutorial PyQt6", str(self._test_temp_dir)))
        self.assertIsNotNone(find_existing_download("NO_ID_2", "Clase Cuatro", str(self._test_temp_dir)))

        # Episodio diferente NO debe dar falso positivo con prefijo numérico o de duración
        ep1 = Path(r"C:\Downloads\01 - Curso Python - Episodio 1 [1080p] - Profe.mp4")
        self.assertIsNone(
            DownloadWorker._is_item_already_on_disk("Curso Python - Episodio 2", "OTHER_ID", [ep1])
        )

    def test_preview_and_preset_labels(self):
        v_prev, a_prev = render_preview("{title} [{vcodec} {quality} {acodec}]")
        self.assertTrue(v_prev.endswith(".mp4"))
        self.assertTrue(a_prev.endswith(".mp3"))
        self.assertIn("H264", v_prev)
        self.assertNotIn("H264", a_prev)

        preset_map = {pid: (label, tpl) for pid, label, tpl in FILENAME_PRESETS}
        self.assertEqual(preset_map["compact_id"][0], "Compacto con ID")
        self.assertEqual(preset_map["compact_id"][1], "{title} [{id}] [{quality}]")
        self.assertGreaterEqual(len(AVAILABLE_TOKENS), 14)

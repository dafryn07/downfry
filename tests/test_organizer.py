from pathlib import Path

from helpers import IsolatedConfigTestCase

from downfry.core.organizer import PathOrganizer, find_existing_download, unblock_archive_id
from downfry.utils.formatting import sanitize_filename


class TestOrganizer(IsolatedConfigTestCase):
    def test_path_organizer_archive_paths(self):
        _, _, arch_single = PathOrganizer.get_output_paths(
            "C:/Downloads/Downfry",
            {"title": "Single Video", "uploader": "Canal"},
            download_type="video",
        )
        self.assertIsNotNone(arch_single)
        self.assertEqual(str(arch_single), str(Path("C:/Downloads/Downfry/download_archive.txt")))

        _, _, arch_chan = PathOrganizer.get_output_paths(
            "C:/Downloads/Downfry",
            {"title": "Chan Video", "uploader": "Canal"},
            download_type="channel",
        )
        self.assertIsNotNone(arch_chan)
        self.assertEqual(str(arch_chan), str(Path("C:/Downloads/Downfry/Canal/download_archive.txt")))

    def test_find_existing_download_and_unblock(self):
        temp_dir = self._test_temp_dir

        vid_file = temp_dir / "2026-01-01 - Mi Video Increible [1080p] - Canal.mp4"
        vid_file.write_bytes(b"dummy video data")

        arch_file = temp_dir / "download_archive.txt"
        arch_file.write_text("youtube VID123\nyoutube VID456\n", encoding="utf-8")

        res_disco = find_existing_download("VID999", "Mi Video Increible", str(temp_dir))
        self.assertIsNotNone(res_disco)
        self.assertEqual(res_disco[0], "Archivo en Disco")
        self.assertIn("Mi Video Increible", res_disco[1])

        res_arch = find_existing_download("VID123", "Otro Titulo Distinto", str(temp_dir))
        self.assertIsNotNone(res_arch)
        self.assertEqual(res_arch[0], "Registro Antiduplicados")
        self.assertIn("VID123", res_arch[1])

        res_none = find_existing_download("VID777", "Titulo Que Nunca Ha Existido", str(temp_dir))
        self.assertIsNone(res_none)

        unblock_archive_id(str(temp_dir), "VID123")
        res_unblocked = find_existing_download("VID123", "Otro Titulo Distinto", str(temp_dir))
        self.assertIsNone(res_unblocked)
        self.assertIn("VID456", arch_file.read_text(encoding="utf-8"))

    def test_find_existing_download_episodic_no_false_positive(self):
        """Episodio 2 no debe considerarse duplicado de Episodio 1 aunque comparta palabras iniciales."""
        temp_dir = self._test_temp_dir
        ep1 = temp_dir / "Curso Completo de Python Moderno - Episodio 1 [1080p] - Profe.mp4"
        ep1.write_bytes(b"episode 1")

        self.assertIsNotNone(
            find_existing_download("ID_EP1", "Curso Completo de Python Moderno - Episodio 1", str(temp_dir))
        )
        self.assertIsNone(
            find_existing_download("ID_EP2", "Curso Completo de Python Moderno - Episodio 2", str(temp_dir))
        )

    def test_windows_reserved_names_and_path_truncation(self):
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertEqual(sanitize_filename("aux.mp4"), "_aux.mp4")
        self.assertEqual(sanitize_filename("NUL"), "_NUL")
        self.assertEqual(sanitize_filename("com1"), "_com1")

        long_title = "Este es un titulo extremadamente largo que contiene muchas palabras " * 4
        long_uploader = "Canal Con Nombre Muy Extenso Y Descriptivo " * 2
        info = {"title": long_title, "uploader": long_uploader, "upload_date": "20261016"}
        target_dir, file_stem, _ = PathOrganizer.get_output_paths(
            "C:/Users/Usuario/Downloads/Downfry",
            info,
            download_type="channel",
            quality_tag="1080p",
        )
        full_path = str(target_dir / f"{file_stem}.mp4.part")
        self.assertLessEqual(len(full_path), 240)

    def test_clean_file_stem_without_date_prefix(self):
        """Verifica que el nombre de archivo ya no lleve el prefijo YYYY-MM-DD -."""
        info = {
            "title": "Mi Video Asombroso",
            "uploader": "Mi Canal",
            "upload_date": "20261022",
        }
        _, file_stem, _ = PathOrganizer.get_output_paths(
            "C:/Downloads/Downfry",
            info,
            download_type="video",
            quality_tag="1080p",
        )
        self.assertEqual(file_stem, "Mi Video Asombroso [1080p] - Mi Canal")
        self.assertFalse(file_stem.startswith("2026-10-22"))

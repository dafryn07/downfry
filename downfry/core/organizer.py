import os
import re
from pathlib import Path
from typing import Optional, Dict, Any, Tuple
from downfry.utils.formatting import sanitize_filename, parse_iso_date
from downfry.config import config_manager, history_manager
from downfry.core.filename_template import (
    DEFAULT_FILENAME_TEMPLATE,
    build_token_context,
    render_filename_stem,
)


def titles_match_filename(
    entry_title: str,
    filename_stem: str,
    expected_stem: Optional[str] = None,
) -> bool:
    """Comprueba con precisión si un título coincide con el nombre base de un archivo en disco.

    Soporta coincidencia directa contra el nombre esperado por la plantilla activa,
    el formato estándar ("Título [Calidad] - Canal", "Título - Canal", "Título"),
    plantillas con prefijos estructurados ([duración], índice, fecha, ID) y el formato
    histórico ("YYYY-MM-DD - Título [Calidad] - Canal"), evitando falsos positivos episódicos.
    """
    if not filename_stem:
        return False

    f_stem = filename_stem.lower().replace("_", " ").strip()
    if expected_stem and f_stem == expected_stem.lower().replace("_", " ").strip():
        return True

    clean_title = sanitize_filename(entry_title).lower().strip()
    if not clean_title:
        return False

    norm_title = (
        clean_title.replace("“", "")
        .replace("”", "")
        .replace('"', "")
        .replace("'", "")
        .replace("_", " ")
        .strip()
    )
    if not norm_title:
        return False

    def _matches_core(candidate: str) -> bool:
        return (
            candidate.startswith(f"{norm_title} [")
            or candidate.startswith(f"{norm_title} - ")
            or norm_title == candidate
        )

    if _matches_core(f_stem):
        return True

    if f" - {norm_title} [" in f_stem or f" - {norm_title} - " in f_stem:
        return True

    match = re.search(r"^\d{4}-\d{2}-\d{2}\s*-\s*(.+?)\s*\[", f_stem)
    if match and match.group(1).strip() == norm_title:
        return True

    match_plain = re.search(r"^\d{4}-\d{2}-\d{2}\s*-\s*(.+)$", f_stem)
    if match_plain and match_plain.group(1).strip() == norm_title:
        return True

    # Prefijos estructurados comunes de plantillas custom: [12m34s], 01 -, 2025-05-18 -
    stripped_prefixes = re.sub(
        r"^(?:\[[^\]]+\]\s*|\(\s*[^)]+\s*\)\s*|\d{4}-\d{2}-\d{2}\s*-\s*|\d{1,4}\s*-\s*)+",
        "",
        f_stem,
    ).strip()
    if stripped_prefixes and stripped_prefixes != f_stem and _matches_core(stripped_prefixes):
        return True

    return False


class PathOrganizer:
    """Gestiona la jerarquía de directorios y nombres de archivos para Downfry.

    Formato de nombre limpio: Título [Calidad] - Canal.
    La fecha de publicación se conserva en los timestamps NTFS/metadatos y en la
    jerarquía Canal / Año / Mes / [Videos | Shorts | Directos] para canales.
    """

    @staticmethod
    def determine_video_category(info: Dict[str, Any]) -> str:
        """Determina si un video de canal es 'Videos', 'Shorts' o 'Directos'."""
        # 1. Directo / Transmisión en vivo
        if info.get("was_live") or info.get("is_live") or info.get("live_status") in ["was_live", "is_live"]:
            return "Directos"

        # 2. Short (URL contiene /shorts/, o duración <= 60s y aspecto vertical)
        webpage_url = info.get("webpage_url", "")
        original_url = info.get("original_url", "")
        duration = info.get("duration") or 0
        width = info.get("width") or 0
        height = info.get("height") or 0

        if "/shorts/" in webpage_url or "/shorts/" in original_url:
            return "Shorts"

        # Si dura 60s o menos y el alto supera al ancho, o está etiquetado como vertical
        if 0 < duration <= 62 and height > 0 and width > 0 and height >= width:
            return "Shorts"

        # 3. Video estándar / largo
        return "Videos"

    @classmethod
    def get_output_paths(
        cls,
        base_dir: str | Path,
        info: Dict[str, Any],
        download_type: str = "video",  # "video", "short", "playlist", "channel"
        playlist_title: Optional[str] = None,
        channel_name: Optional[str] = None,
        separate_channel_categories: bool = True,
        quality_tag: Optional[str] = None,
        forced_category: Optional[str] = None,
        filename_template: Optional[str] = None,
        mode: str = "video",
        playlist_index: Optional[int] = None,
        audio_format: Optional[str] = None,
    ) -> tuple[Path, str, Path]:
        """Calcula la carpeta de destino y el nombre de archivo final según la plantilla activa.

        Retorna: (target_directory, filename_without_ext, full_archive_path_or_none)
        """
        base_path = Path(base_dir)

        uploader = (
            info.get("uploader")
            or info.get("channel")
            or channel_name
            or "YouTube"
        )
        from downfry.utils.formatting import extract_publication_timestamp
        upload_date_raw = info.get("upload_date") or info.get("release_date")
        if not upload_date_raw and isinstance(info.get("raw_info"), dict):
            raw_d = info["raw_info"]
            upload_date_raw = raw_d.get("upload_date") or raw_d.get("release_date")
        if not upload_date_raw:
            pub_ts = extract_publication_timestamp(info)
            if pub_ts and pub_ts > 0:
                from datetime import datetime, timezone
                dt_utc = datetime.fromtimestamp(pub_ts, timezone.utc)
                upload_date_raw = dt_utc.strftime("%Y%m%d")

        _iso_date, year, month_folder = parse_iso_date(upload_date_raw)

        # 2. Organización según tipo de descarga
        archive_path = None
        if download_type == "channel":
            # Jerarquía: Base / Canal / Año / Mes / [Videos | Shorts | Directos]
            channel_dir_name = sanitize_filename(channel_name or uploader)
            channel_root = base_path / channel_dir_name
            archive_path = channel_root / "download_archive.txt"

            if not separate_channel_categories:
                category = ""
            elif forced_category:
                category = forced_category
            else:
                category = cls.determine_video_category(info)

            if category:
                target_dir = channel_root / year / month_folder / category
            else:
                target_dir = channel_root / year / month_folder

        elif download_type == "playlist":
            # Jerarquía: Base / PlaylistTitle /
            pl_dir_name = sanitize_filename(playlist_title or info.get("playlist_title") or "Playlist")
            target_dir = base_path / pl_dir_name
            archive_path = target_dir / "download_archive.txt"

        else:
            # Video o Short individual: directo en base_dir
            target_dir = base_path
            archive_path = base_path / "download_archive.txt"

        # 3. Renderizado de nombre de archivo con plantilla activa y truncado seguro MAX_PATH
        template = (
            filename_template
            if filename_template is not None
            else config_manager.get("filename_template", DEFAULT_FILENAME_TEMPLATE)
        )
        context = build_token_context(
            info,
            quality_tag=quality_tag,
            mode=mode,
            channel_name=channel_name,
            playlist_title=playlist_title,
            playlist_index=playlist_index,
            audio_format=audio_format,
            include_channel_in_template="{channel}" in str(template or DEFAULT_FILENAME_TEMPLATE),
        )
        file_stem = render_filename_stem(template, context, target_dir=target_dir, max_full_path=240)

        return target_dir, file_stem, archive_path


def find_existing_download(vid_id: str, title: str, download_dir: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """
    Comprueba exhaustivamente si un video ya fue descargado previamente o existe en disco.
    Retorna (tipo_coincidencia, ubicacion_o_detalle) o None si no existe duplicado.
    """
    if not download_dir:
        download_dir = config_manager.get("download_dir", str(Path.home() / "Downloads" / "Downfry"))
    target_path = Path(download_dir)

    # 1. Comprobar en el historial activo
    for item in history_manager.history:
        h_vid = item.get("video_id")
        h_fp = item.get("filepath", "")
        h_title = item.get("title", "")
        h_thumb = item.get("thumbnail", "")
        if vid_id and (h_vid == vid_id or (vid_id in h_fp) or (vid_id in h_thumb)):
            if h_fp and os.path.exists(h_fp):
                return ("Historial y Disco", h_fp)
            return ("Historial", h_fp or h_title)
        if title and h_title and title.lower().strip() == h_title.lower().strip():
            if h_fp and os.path.exists(h_fp):
                return ("Historial y Disco", h_fp)

    # 2. Comprobar en archivos download_archive.txt (coincidencia exacta de token)
    if target_path.exists() and vid_id:
        target_vid = vid_id.strip()
        for arch_file in target_path.glob("**/download_archive.txt"):
            try:
                for line in arch_file.read_text(encoding="utf-8").splitlines():
                    parts = line.strip().split()
                    if parts and parts[-1] == target_vid:
                        return ("Registro Antiduplicados", f"{arch_file.name} [{vid_id}]")
            except Exception:
                pass

    # 3. Comprobar archivos físicos en el directorio de descargas y subcarpetas (excluyendo .temp y papelera)
    if target_path.exists():
        scanned = 0
        valid_exts = (".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".opus", ".flac", ".wav")
        try:
            for f in target_path.rglob("*"):
                scanned += 1
                if scanned > 2000:
                    break
                if any(part.startswith(".") or part.lower() in ("papelera", ".temp") for part in f.parts):
                    continue
                if not f.is_file():
                    continue
                if f.suffix.lower() not in valid_exts:
                    continue

                if vid_id and len(vid_id.strip()) >= 6 and vid_id.strip() in f.name:
                    return ("Archivo en Disco", str(f))

                if title and titles_match_filename(title, f.stem):
                    return ("Archivo en Disco", str(f))
        except Exception:
            pass

    return None


def unblock_archive_id(download_dir: str, vid_id: str):
    """Elimina vid_id de todos los download_archive.txt para permitir re-descargar."""
    if not download_dir or not vid_id:
        return
    target_path = Path(download_dir)
    if not target_path.exists():
        return
    target_vid = vid_id.strip()
    for arch_file in target_path.glob("**/download_archive.txt"):
        try:
            lines = arch_file.read_text(encoding="utf-8").splitlines()
            new_lines = []
            changed = False
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    continue
                parts = stripped.split()
                if (len(parts) >= 2 and parts[-1] == target_vid) or (len(parts) == 1 and parts[0] == target_vid):
                    changed = True
                else:
                    new_lines.append(stripped)
            if changed:
                arch_file.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")
        except Exception:
            pass

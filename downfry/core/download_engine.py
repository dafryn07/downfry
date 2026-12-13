from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait as wait_futures
import os
import re
import shutil
import threading
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import requests
import yt_dlp

from downfry.config import config_manager, history_manager, record_archive_title
from downfry.core.channel_catalog import ChannelCatalog, sync_channel_collections
from downfry.core.classifier import UrlType, classify_youtube_url, normalize_channel_base_url
from downfry.core.extractor import get_effective_resolution
from downfry.core.organizer import PathOrganizer, titles_match_filename
from downfry.core.ytdlp_client import (
    CLIENT_FALLBACK_CHAIN,
    _SilentYdlLogger,
    clean_ansi,
    extract_with_fallback,
)
from downfry.utils.formatting import (
    apply_publication_timestamps,
    compute_ratelimit_bytes,
    extract_publication_timestamp,
    format_bytes,
    format_seconds,
    format_speed,
    parse_iso_date,
    sanitize_filename,
)
from downfry.utils.logging_setup import get_logger

logger = get_logger("download_engine")


def locate_ffmpeg() -> Optional[str]:
    import sys
    if hasattr(sys, "_MEIPASS"):
        meipass_ffmpeg = Path(sys._MEIPASS) / "ffmpeg.exe"
        if meipass_ffmpeg.exists():
            return str(meipass_ffmpeg)
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    local_appdata = Path(os.getenv("LOCALAPPDATA", ""))
    for c in [
        local_appdata / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
        Path.home() / "scoop" / "shims" / "ffmpeg.exe",
        Path("C:/ProgramData/chocolatey/bin/ffmpeg.exe"),
    ]:
        if c.exists():
            return str(c)
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:
        pass
    return None


_HTML_DATE_PATTERNS = (
    re.compile(r'"(?:uploadDate|publishDate)"\s*:\s*"(\d{4}-\d{2}-\d{2})'),
    re.compile(r'itemprop="datePublished"\s+content="(\d{4}-\d{2}-\d{2})'),
)


def fetch_video_publish_date(url: str, session: Optional[requests.Session] = None) -> Optional[date]:
    """Obtiene rápidamente la fecha de publicación desde el HTML de YouTube sin resolver formatos."""
    if not url:
        return None
    try:
        client = session or requests
        resp = client.get(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"},
            timeout=8,
        )
        if getattr(resp, "status_code", 0) != 200 or not getattr(resp, "text", ""):
            return None
        html = resp.text
        for pattern in _HTML_DATE_PATTERNS:
            match = pattern.search(html)
            if match:
                return date.fromisoformat(match.group(1))
    except Exception:
        pass
    return None


_PROTECTED_AVAILABILITY = {"subscriber_only", "premium_only", "needs_auth"}
_DRM_ERROR_MARKERS = (
    "drm protected",
    "this video is drm",
)
_MEMBERS_ERROR_MARKERS = (
    "members-only",
    "members only",
    "join this channel",
    "subscriber_only",
    "channel's members",
    "available to this channel",
    "hazte miembro",
    "solo está disponible para los miembros",
    "solo esta disponible para los miembros",
    "contenido exclusivo para miembros",
    "únete a este canal",
    "unete a este canal",
)
_PROTECTED_ERROR_MARKERS = _DRM_ERROR_MARKERS + _MEMBERS_ERROR_MARKERS


def is_protected_entry(info: Optional[Dict[str, Any]]) -> bool:
    """Detecta metadatos de videos exclusivos para miembros o protegidos."""
    if not info or not isinstance(info, dict):
        return False
    avail = str(info.get("availability") or "").strip().lower()
    return avail in _PROTECTED_AVAILABILITY


def is_drm_error(err: Any) -> bool:
    """Detecta errores de yt-dlp específicos de protección DRM."""
    msg = clean_ansi(err).lower()
    return any(marker in msg for marker in _DRM_ERROR_MARKERS)


def is_members_only_error(err: Any) -> bool:
    """Detecta errores de yt-dlp específicos de videos exclusivos para miembros."""
    msg = clean_ansi(err).lower()
    return any(marker in msg for marker in _MEMBERS_ERROR_MARKERS)


def is_protected_or_members_error(err: Any) -> bool:
    """Detecta errores de yt-dlp por DRM o contenido exclusivo para miembros."""
    msg = clean_ansi(err).lower()
    return any(marker in msg for marker in _PROTECTED_ERROR_MARKERS)


def _parse_filter_date(value: Optional[Union[str, date]]) -> Optional[date]:
    """Convierte un string ISO YYYY-MM-DD (o date) en datetime.date, o None si es vacío/inválido."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d").date()
        except ValueError:
            return None


def extract_entry_date(info: Optional[Dict[str, Any]]) -> Optional[date]:
    """Extrae la fecha de publicación (datetime.date) desde metadatos yt-dlp sin caer en la fecha actual."""
    if not info or not isinstance(info, dict):
        return None

    for key in ("upload_date", "release_date"):
        raw = info.get(key)
        if raw:
            text = str(raw).strip()
            cleaned = text.replace("-", "")
            if len(cleaned) == 8 and cleaned.isdigit():
                try:
                    iso, _, _ = parse_iso_date(text)
                    return date.fromisoformat(iso)
                except ValueError:
                    pass
            elif len(text) >= 10 and text[4] == "-" and text[7] == "-":
                try:
                    return date.fromisoformat(text[:10])
                except ValueError:
                    pass

    for key in ("release_timestamp", "timestamp"):
        ts = info.get(key)
        if ts is not None and not isinstance(ts, bool):
            try:
                ts_val = float(ts)
                if ts_val > 0:
                    return datetime.fromtimestamp(ts_val, timezone.utc).date()
            except (TypeError, ValueError, OSError, OverflowError):
                pass

    return None


def evaluate_date_filter(
    pub_date: Optional[date],
    date_from: Optional[date],
    date_to: Optional[date],
) -> str:
    """Evalúa si pub_date está dentro de [date_from, date_to]: 'in_range', 'before', 'after' o 'missing'."""
    if pub_date is None:
        return "missing"
    if date_from is not None and pub_date < date_from:
        return "before"
    if date_to is not None and pub_date > date_to:
        return "after"
    return "in_range"


def detect_actual_quality_tag(info: Dict[str, Any], requested_quality: str, mode: str, audio_bitrate: str) -> str:
    if mode == "audio":
        if str(audio_bitrate or "").strip().lower() in ("0", "", "native", "original"):
            abr = info.get("abr")
            if not abr:
                abrs = [
                    float(f.get("abr") or 0)
                    for f in (info.get("formats") or [])
                    if f.get("acodec") not in (None, "none") and f.get("vcodec") in (None, "none") and f.get("abr")
                ]
                abr = max(abrs) if abrs else None
            if abr and float(abr) > 0:
                return f"{int(round(float(abr)))}k"
            return "Audio"
        return f"{audio_bitrate}k"
    formats = info.get("formats") or []
    resolutions = sorted(
        {
            get_effective_resolution(f.get("width"), f.get("height"))
            for f in formats
            if (f.get("height") or f.get("width")) and f.get("vcodec") != "none"
        } - {None},
        reverse=True,
    )
    if requested_quality != "best":
        req_res_str = requested_quality.replace("p", "").strip()
        if req_res_str.isdigit() and resolutions:
            req_res = int(req_res_str)
            matching = [r for r in resolutions if r <= req_res]
            if matching:
                return f"{matching[0]}p"
        return requested_quality
    if resolutions:
        return f"{resolutions[0]}p"
    eff = get_effective_resolution(info.get("width"), info.get("height"))
    if eff:
        return f"{eff}p"
    return "1080p"


def build_format_spec(quality: str = "best", mode: str = "video") -> str:
    """Selector flexible con techo estricto para horizontal y vertical (Shorts, 21:9, 1:1, etc.)."""
    if mode == "audio":
        return "bestaudio/worst[acodec!=none]/best"
    if quality == "best":
        return "bestvideo*+bestaudio/best"
    target_res = quality.replace("p", "").strip()
    if target_res.isdigit():
        t = int(target_res)
        return (
            f"bestvideo*[height<={t}]+bestaudio/"
            f"bestvideo*[width<={t}]+bestaudio/"
            f"best[height<={t}]/"
            f"best[width<={t}]"
        )
    return "bestvideo*+bestaudio/best"


_TEMP_DIR_LOCK = threading.Lock()


def ensure_hidden_temp_dir(base_dir: Path, worker_id: Optional[str] = None) -> Path:
    with _TEMP_DIR_LOCK:
        temp_root = base_dir / ".temp"
        temp_root.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            try:
                import ctypes
                FILE_ATTRIBUTE_HIDDEN = 0x02
                ctypes.windll.kernel32.SetFileAttributesW(str(temp_root), FILE_ATTRIBUTE_HIDDEN)
            except Exception:
                pass
        if worker_id:
            worker_dir = temp_root / f"job_{worker_id}"
            worker_dir.mkdir(parents=True, exist_ok=True)
            return worker_dir
        return temp_root


def purge_temp_dir(temp_dir: Path):
    with _TEMP_DIR_LOCK:
        try:
            if temp_dir.exists():
                for item in temp_dir.iterdir():
                    try:
                        if item.is_file() or item.is_symlink():
                            item.unlink(missing_ok=True)
                        elif item.is_dir():
                            shutil.rmtree(item, ignore_errors=True)
                    except Exception:
                        pass
                if temp_dir.name != ".temp":
                    try:
                        temp_dir.rmdir()
                    except Exception:
                        pass
                    parent = temp_dir.parent
                    if parent.name == ".temp":
                        try:
                            if not any(parent.iterdir()):
                                parent.rmdir()
                        except Exception:
                            pass
        except Exception:
            pass


def clone_ydl_opts(opts: Dict[str, Any]) -> Dict[str, Any]:
    cloned = dict(opts)
    for key in ("outtmpl", "paths", "extractor_args"):
        if isinstance(cloned.get(key), dict):
            cloned[key] = dict(cloned[key])
    for key in ("format_sort", "subtitleslangs", "progress_hooks", "postprocessor_hooks"):
        if isinstance(cloned.get(key), list):
            cloned[key] = list(cloned[key])
    if isinstance(cloned.get("postprocessors"), list):
        cloned["postprocessors"] = [dict(pp) for pp in cloned["postprocessors"]]
    return cloned


def resolve_unique_stem(
    target_dir: Path,
    base_stem: str,
    ext: str,
    reserved_paths: Optional[Any] = None,
) -> str:
    """Si ya existe un archivo con el mismo nombre en disco o reservado en vuelo, añade sufijo (2), (3)..."""
    reserved_norm = {os.path.normcase(str(p)) for p in reserved_paths} if reserved_paths else set()

    def _is_taken(path: Path) -> bool:
        return path.exists() or os.path.normcase(str(path)) in reserved_norm

    candidate = target_dir / f"{base_stem}.{ext}"
    if not _is_taken(candidate):
        return base_stem

    counter = 2
    while True:
        suffix = f" ({counter})"
        if len(base_stem) + len(suffix) > 230:
            truncated_base = base_stem[:230 - len(suffix)].rstrip(". ")
            stem_cand = f"{truncated_base}{suffix}"
        else:
            stem_cand = f"{base_stem}{suffix}"
        candidate = target_dir / f"{stem_cand}.{ext}"
        if not _is_taken(candidate):
            return stem_cand
        counter += 1


def scan_disk_media_files(root: Path) -> List[Path]:
    """Escanea todos los archivos multimedia existentes en la carpeta (excluyendo .temp y papelera)."""
    valid_exts = {".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".opus", ".flac", ".wav"}
    media_files: List[Path] = []
    if not root.exists():
        return media_files
    try:
        for p in root.rglob("*"):
            if p.is_file() and p.suffix.lower() in valid_exts:
                if not any(part.startswith(".") or part.lower() in ("papelera", ".temp") for part in p.parts):
                    try:
                        if p.stat().st_size > 0:
                            media_files.append(p)
                    except Exception:
                        pass
    except Exception:
        pass
    return media_files


def is_item_already_on_disk(
    entry_title: str,
    entry_id: Optional[str],
    existing_files: List[Path],
    claimed_files: Optional[set] = None,
    expected_stem: Optional[str] = None,
) -> Optional[Path]:
    """Comprueba con precisión si un video ya existe físicamente en disco."""
    if not existing_files:
        return None

    if entry_id:
        entry_id_clean = entry_id.strip()
        if len(entry_id_clean) >= 6:
            for f in existing_files:
                if claimed_files and str(f) in claimed_files:
                    continue
                if entry_id_clean in f.name:
                    return f

    for f in existing_files:
        if claimed_files and str(f) in claimed_files:
            continue
        if titles_match_filename(entry_title, f.stem, expected_stem=expected_stem):
            return f

    return None


class DownloadEngine:
    """Motor puro Python para descargas individuales, playlists y canales sin dependencia de Qt."""

    def __init__(
        self,
        url: str,
        target_dir: str,
        mode: str = "video",
        quality: str = "best",
        audio_format: str = "m4a",
        audio_bitrate: str = "128",
        embed_subtitles: bool = True,
        embed_thumbnail: bool = True,
        include_videos: bool = True,
        include_shorts: bool = True,
        include_lives: bool = True,
        preloaded_info: Optional[Dict[str, Any]] = None,
        embed_metadata: Optional[bool] = None,
        embed_chapters: Optional[bool] = None,
        preserve_publish_date: Optional[bool] = None,
        speed_limit_value: Optional[float] = None,
        speed_limit_unit: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        worker_id: Optional[str] = None,
        on_progress: Optional[Callable[[float, str, str, str], None]] = None,
        on_status: Optional[Callable[[str], None]] = None,
        on_task_started: Optional[Callable[[str, str], None]] = None,
        on_batch_progress: Optional[Callable[[int, int, str], None]] = None,
        on_item_completed: Optional[Callable[[str], None]] = None,
        on_all_completed: Optional[Callable[[str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        extract_metadata_fn: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
        execute_download_fn: Optional[Callable[..., None]] = None,
        build_ydl_opts_fn: Optional[Callable[..., Dict[str, Any]]] = None,
        record_history_fn: Optional[Callable[..., None]] = None,
        fetch_date_fn: Optional[Callable[[str], Optional[date]]] = None,
        max_concurrent: Optional[int] = None,
        on_subitem_update: Optional[Callable[[str, str, float, str, str], None]] = None,
        sync_collections: Optional[bool] = None,
    ):
        self.url = url.strip()
        self.target_dir = Path(target_dir)
        self.mode = mode
        self.quality = quality
        self.audio_format = audio_format
        self.audio_bitrate = audio_bitrate
        self.embed_subtitles = embed_subtitles
        self.embed_thumbnail = embed_thumbnail
        self.include_videos = include_videos
        self.include_shorts = include_shorts
        self.include_lives = include_lives
        self.preloaded_info = preloaded_info

        self.embed_metadata = config_manager.get("embed_metadata", True) if embed_metadata is None else bool(embed_metadata)
        self.embed_chapters = config_manager.get("embed_chapters", True) if embed_chapters is None else bool(embed_chapters)
        self.preserve_publish_date = config_manager.get("preserve_publish_date", True) if preserve_publish_date is None else bool(preserve_publish_date)
        self.speed_limit_value = config_manager.get("speed_limit_value", 0) if speed_limit_value is None else speed_limit_value
        self.speed_limit_unit = config_manager.get("speed_limit_unit", "kbps") if speed_limit_unit is None else speed_limit_unit
        self.date_from: Optional[date] = _parse_filter_date(date_from)
        self.date_to: Optional[date] = _parse_filter_date(date_to)
        self.max_concurrent: Optional[int] = max_concurrent

        self._worker_id = worker_id or f"{os.getpid()}_{id(self)}"
        self._last_downloaded_file: Optional[str] = None
        self._local_cancelled = False

        self._on_progress = on_progress or (lambda *_: None)
        self._on_status = on_status or (lambda *_: None)
        self._on_task_started = on_task_started or (lambda *_: None)
        self._on_batch_progress = on_batch_progress or (lambda *_: None)
        self._on_subitem_update = on_subitem_update
        self._on_item_completed = on_item_completed or (lambda *_: None)
        self._on_all_completed = on_all_completed or (lambda *_: None)
        self._is_cancelled_cb = is_cancelled

        self._extract_metadata_fn = extract_metadata_fn or self.extract_video_metadata_resilient
        self._execute_download_fn = execute_download_fn or self.execute_download_resilient
        self._build_ydl_opts_fn = build_ydl_opts_fn or self.build_ydl_opts
        self._record_history_fn = record_history_fn or self.record_history
        self._http_local = threading.local()
        self._active_ydls_lock = threading.Lock()
        self._active_ydls: set = set()
        self._metadata_cache: Dict[str, Dict[str, Any]] = {}
        self._uses_custom_extract_only = fetch_date_fn is None and extract_metadata_fn is not None
        self._sync_collections = (
            bool(sync_collections)
            if sync_collections is not None
            else (extract_metadata_fn is None and execute_download_fn is None)
        )
        if fetch_date_fn is not None:
            self._fetch_date_fn = fetch_date_fn
        elif extract_metadata_fn is not None:
            self._fetch_date_fn = self._fetch_date_via_extract
        else:
            self._fetch_date_fn = self._default_fetch_date

    @staticmethod
    def _entry_target_url(entry: Dict[str, Any]) -> str:
        entry_id = entry.get("id")
        if entry_id:
            return f"https://www.youtube.com/watch?v={entry_id}"
        return entry.get("webpage_url") or entry.get("url") or ""

    def _fetch_date_via_extract(self, video_url: str) -> Optional[date]:
        info = self._extract_metadata_fn(video_url) or {}
        if isinstance(info, dict) and info:
            self._metadata_cache[video_url] = info
        return extract_entry_date(info)

    def _resolve_max_concurrent(self) -> int:
        raw = self.max_concurrent if self.max_concurrent is not None else config_manager.get("max_concurrent_downloads", 1)
        try:
            val = int(raw or 1)
        except (ValueError, TypeError):
            val = 1
        return max(1, min(10, val))

    def _sync_active_ratelimits(self) -> Optional[int]:
        """Reparte el límite global de velocidad en vivo entre todas las descargas activas."""
        total_rl = compute_ratelimit_bytes(self.speed_limit_value, self.speed_limit_unit)
        with self._active_ydls_lock:
            active_list = list(self._active_ydls)
            active_count = max(1, len(active_list))
            per_ydl_rl = max(1024, total_rl // active_count) if (total_rl and total_rl > 0) else None
            for ydl in active_list:
                params = getattr(ydl, "params", None)
                if isinstance(params, dict):
                    if per_ydl_rl is not None:
                        params["ratelimit"] = per_ydl_rl
                    else:
                        params.pop("ratelimit", None)
        return total_rl

    def set_speed_limit(self, value: float, unit: str = "kbps") -> Optional[int]:
        """Actualiza el límite global de velocidad en vivo para descargas activas y futuras."""
        self.speed_limit_value = value
        self.speed_limit_unit = unit or "kbps"
        return self._sync_active_ratelimits()

    def _build_item_hooks(
        self,
        item_state: Dict[str, Optional[str]],
        batch_state: Optional[Dict[str, Any]] = None,
        state_lock: Optional[threading.Lock] = None,
        concurrency: int = 1,
        item_key: Optional[str] = None,
        item_title_ref: Optional[List[str]] = None,
    ) -> Tuple[Callable[[Dict[str, Any]], None], Callable[[Dict[str, Any]], None]]:
        def _progress(d: Dict[str, Any]):
            if self.is_cancelled():
                raise Exception("Descarga cancelada por el usuario.")
            status = d.get("status")
            if status == "downloading":
                total_bytes = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                speed = d.get("speed") or 0
                eta = d.get("eta") or 0
                percent = (downloaded / total_bytes) * 100.0 if total_bytes > 0 else 0.0
                speed_str = format_speed(speed)
                eta_str = format_seconds(eta)
                size_str = f"{format_bytes(downloaded)} / {format_bytes(total_bytes)}"
                if self._on_subitem_update is not None and item_key is not None:
                    title_txt = item_title_ref[0] if item_title_ref else "Descarga"
                    detail_txt = f"{percent:.1f}%  •  {speed_str}  •  ETA: {eta_str}  •  {size_str}"
                    self._on_subitem_update(item_key, title_txt, percent, detail_txt, "active")
                    return
                self._on_progress(percent, speed_str, eta_str, size_str)
                if concurrency > 1 and batch_state is not None and state_lock is not None:
                    with state_lock:
                        active_n = max(1, batch_state.get("active_now", 1))
                    self._on_status(f"Descargando ({active_n} en paralelo): {percent:.1f}% ({speed_str})")
                else:
                    self._on_status(f"Descargando: {percent:.1f}% ({speed_str})")
            elif status == "finished":
                filename = d.get("filename")
                if filename:
                    item_state["last_file"] = str(filename)
                    self._last_downloaded_file = str(filename)
                ffmpeg_msg = (
                    "Procesando y convirtiendo audio con FFmpeg..."
                    if self.mode == "audio"
                    else "Uniendo video y audio en máxima calidad con FFmpeg..."
                )
                if self._on_subitem_update is not None and item_key is not None:
                    title_txt = item_title_ref[0] if item_title_ref else "Descarga"
                    self._on_subitem_update(item_key, title_txt, 100.0, ffmpeg_msg, "active")
                else:
                    self._on_status(ffmpeg_msg)

        def _postprocessor(d: Dict[str, Any]):
            if d.get("status") == "finished":
                info = d.get("info_dict") or {}
                fp = info.get("filepath") or d.get("filepath")
                if fp and os.path.exists(fp):
                    item_state["last_file"] = str(fp)
                    self._last_downloaded_file = str(fp)

        return _progress, _postprocessor

    def _call_build_ydl_opts(
        self,
        outtmpl: Any,
        temp_dir: Path,
        home_dir: Path,
        media_info: Dict[str, Any],
        media_url: str,
        progress_hook: Optional[Callable[[Dict[str, Any]], None]] = None,
        postprocessor_hook: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {
            "archive_path": None,
            "temp_dir": temp_dir,
            "home_dir": home_dir,
            "media_info": media_info,
            "media_url": media_url,
        }
        if progress_hook is not None and postprocessor_hook is not None:
            try:
                return self._build_ydl_opts_fn(
                    outtmpl,
                    progress_hooks=[progress_hook],
                    postprocessor_hooks=[postprocessor_hook],
                    **kwargs,
                )
            except TypeError:
                pass
        return self._build_ydl_opts_fn(outtmpl, **kwargs)

    def _default_fetch_date(self, video_url: str) -> Optional[date]:
        session = getattr(self._http_local, "session", None)
        if session is None:
            session = requests.Session()
            self._http_local.session = session
        pub = fetch_video_publish_date(video_url, session=session)
        if pub is not None:
            return pub
        return self._fetch_date_via_extract(video_url)

    def cancel(self):
        self._local_cancelled = True

    def is_cancelled(self) -> bool:
        if self._is_cancelled_cb is not None:
            return bool(self._is_cancelled_cb())
        return self._local_cancelled

    def progress_hook(self, d: Dict[str, Any]):
        if self.is_cancelled():
            raise Exception("Descarga cancelada por el usuario.")
        status = d.get("status")
        if status == "downloading":
            total_bytes = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            speed = d.get("speed") or 0
            eta = d.get("eta") or 0
            percent = (downloaded / total_bytes) * 100.0 if total_bytes > 0 else 0.0
            speed_str = format_speed(speed)
            eta_str = format_seconds(eta)
            size_str = f"{format_bytes(downloaded)} / {format_bytes(total_bytes)}"
            self._on_progress(percent, speed_str, eta_str, size_str)
            self._on_status(f"Descargando: {percent:.1f}% ({speed_str})")
        elif status == "finished":
            filename = d.get("filename")
            if filename:
                self._last_downloaded_file = str(filename)
            if self.mode == "audio":
                self._on_status("Procesando y convirtiendo audio con FFmpeg...")
            else:
                self._on_status("Uniendo video y audio en máxima calidad con FFmpeg...")

    def postprocessor_hook(self, d: Dict[str, Any]):
        if d.get("status") == "finished":
            info = d.get("info_dict") or {}
            fp = info.get("filepath") or d.get("filepath")
            if fp and os.path.exists(fp):
                self._last_downloaded_file = str(fp)

    def build_ffmpeg_metadata_args(
        self,
        info: Optional[Dict[str, Any]],
        url: str,
        quality_tag: Optional[str] = None,
    ) -> List[str]:
        """Construye argumentos -metadata para FFmpeg reconocidos por VLC, Windows Explorer y Downfry."""
        if not info or not isinstance(info, dict):
            return []

        channel = (
            info.get("channel")
            or info.get("uploader")
            or info.get("creator")
            or "YouTube"
        )
        title = info.get("title") or ""
        vid_id = info.get("id") or ""
        channel_id = info.get("channel_id") or info.get("uploader_id") or ""
        channel_url = info.get("channel_url") or info.get("uploader_url") or ""
        description = info.get("description") or ""

        pub_ts = extract_publication_timestamp(info)
        if pub_ts and pub_ts > 0:
            dt_utc = datetime.fromtimestamp(pub_ts, timezone.utc)
            iso_date = dt_utc.strftime("%Y-%m-%d")
            creation_time_str = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            raw_date = str(info.get("upload_date") or "").strip()
            iso_date, _, _ = parse_iso_date(raw_date)
            creation_time_str = f"{iso_date}T12:00:00Z"

        categories = info.get("categories") or []
        genre = categories[0] if categories else "YouTube"
        q_tag = quality_tag or str(self.quality)

        meta_pairs = [
            ("artist", channel),
            ("album_artist", channel),
            ("author", channel),
            ("composer", channel),
            ("album", channel),
            ("title", title),
            ("date", iso_date),
            ("creation_time", creation_time_str),
            ("comment", f"{url} | ID: {vid_id}" if vid_id else url),
            ("purl", url),
            ("description", description[:1000] if description else ""),
            ("synopsis", description[:1000] if description else ""),
            ("genre", genre),
            ("downfry_video_id", vid_id),
            ("downfry_channel_id", channel_id),
            ("downfry_channel_url", channel_url),
            ("downfry_published_ts", str(int(pub_ts)) if pub_ts else ""),
            ("downfry_quality", q_tag),
            ("downfry_category", str(info.get("_downfry_category") or "")),
            ("downfry_playlists", str(info.get("_downfry_playlists") or "")),
            ("downfry_podcasts", str(info.get("_downfry_podcasts") or "")),
        ]

        args: List[str] = []
        for k, v in meta_pairs:
            if v:
                args.extend(["-metadata", f"{k}={v}"])
        return args

    def extract_video_metadata_resilient(self, video_url: str) -> Optional[Dict[str, Any]]:
        """Obtiene metadatos en español probando clientes inmunes al bloqueo de bot."""
        base_opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "skip_download": True,
            "ignore_no_formats_error": True,
            "extractor_args": {"youtube": {"lang": ["es"]}},
        }
        info, _ = extract_with_fallback(video_url, base_opts, require_formats=True)
        if not info:
            return None

        winning_clients = info.get("_working_client")
        if not extract_publication_timestamp(info):
            for sup_client in (["web"], ["tv"], ["ios"]):
                if sup_client == winning_clients:
                    continue
                s_info, _ = extract_with_fallback(
                    video_url,
                    base_opts,
                    require_formats=False,
                    preferred_client=sup_client,
                )
                if s_info:
                    for k in ("upload_date", "release_date", "timestamp", "release_timestamp"):
                        if s_info.get(k) and not info.get(k):
                            info[k] = s_info[k]
                    if extract_publication_timestamp(info):
                        break
        return info

    def execute_download_resilient(
        self,
        target_url: str,
        ydl_opts: Dict[str, Any],
        preferred_client: Optional[List[str]] = None,
    ):
        """Descarga probando la cadena de clientes; si falla solo por subtítulos (HTTP 429), reintenta sin subtítulos."""
        last_err: Optional[Exception] = None
        primary_non_drm_err: Optional[Exception] = None

        chain = list(CLIENT_FALLBACK_CHAIN)
        if preferred_client and preferred_client in chain:
            chain.remove(preferred_client)
            chain.insert(0, preferred_client)

        for clients in chain:
            if self.is_cancelled():
                raise Exception("Descarga cancelada por el usuario.")

            try_opts = clone_ydl_opts(ydl_opts)
            try_opts["logger"] = _SilentYdlLogger()
            if clients != ["default"]:
                try_opts["extractor_args"] = {
                    "youtube": {
                        "lang": ["es"],
                        "player_client": clients,
                    }
                }
            else:
                try_opts["extractor_args"] = {"youtube": {"lang": ["es"]}}

            try:
                cur_rl = compute_ratelimit_bytes(self.speed_limit_value, self.speed_limit_unit)
                if cur_rl and cur_rl > 0:
                    try_opts["ratelimit"] = cur_rl
                else:
                    try_opts.pop("ratelimit", None)
                with yt_dlp.YoutubeDL(try_opts) as ydl:
                    with self._active_ydls_lock:
                        self._active_ydls.add(ydl)
                    self._sync_active_ratelimits()
                    try:
                        ret = ydl.download([target_url])
                    finally:
                        with self._active_ydls_lock:
                            self._active_ydls.discard(ydl)
                        self._sync_active_ratelimits()
                if ret == 0:
                    return
                err_obj = Exception(f"No se pudo completar la descarga con el cliente {clients} (código {ret}).")
                if primary_non_drm_err is None:
                    primary_non_drm_err = err_obj
                last_err = err_obj
            except Exception as e:
                err_str = clean_ansi(str(e)).lower()
                if self.is_cancelled() or "cancelada" in err_str:
                    raise e

                if is_members_only_error(e):
                    raise e

                is_sub_err = (
                    "subtitles" in err_str
                    or "timedtext" in err_str
                    or ("429" in err_str and try_opts.get("writesubtitles"))
                    or ("too many requests" in err_str and try_opts.get("writesubtitles"))
                )
                if is_sub_err:
                    self._on_status("Subtítulos limitados por YouTube (HTTP 429). Descargando video sin subtítulos...")
                    no_sub_opts = clone_ydl_opts(try_opts)
                    no_sub_opts["writesubtitles"] = False
                    no_sub_opts["writeautomaticsub"] = False
                    no_sub_opts.pop("subtitleslangs", None)
                    if "postprocessors" in no_sub_opts:
                        no_sub_opts["postprocessors"] = [
                            pp for pp in no_sub_opts["postprocessors"]
                            if pp.get("key") != "FFmpegEmbedSubtitle"
                        ]
                    try:
                        cur_rl2 = compute_ratelimit_bytes(self.speed_limit_value, self.speed_limit_unit)
                        if cur_rl2 and cur_rl2 > 0:
                            no_sub_opts["ratelimit"] = cur_rl2
                        else:
                            no_sub_opts.pop("ratelimit", None)
                        with yt_dlp.YoutubeDL(no_sub_opts) as ydl_nosub:
                            with self._active_ydls_lock:
                                self._active_ydls.add(ydl_nosub)
                            self._sync_active_ratelimits()
                            try:
                                ret2 = ydl_nosub.download([target_url])
                            finally:
                                with self._active_ydls_lock:
                                    self._active_ydls.discard(ydl_nosub)
                                self._sync_active_ratelimits()
                        if ret2 == 0:
                            return
                    except Exception as e2:
                        if self.is_cancelled() or "cancelada" in str(e2).lower():
                            raise e2
                        if is_members_only_error(e2):
                            raise e2
                        if not is_drm_error(e2) and primary_non_drm_err is None:
                            primary_non_drm_err = e2
                        last_err = e2
                        continue

                if not is_drm_error(e) and primary_non_drm_err is None:
                    primary_non_drm_err = e
                last_err = e
                continue

        if last_err:
            # Evitar que un falso positivo "This video is DRM protected" del cliente fallback tv
            # enmascare el error real (ej. HTTP 403 o formato) que devolvió el cliente principal.
            if is_drm_error(last_err) and primary_non_drm_err is not None:
                raise primary_non_drm_err
            raise last_err

    def run_download(self):
        self._on_status("Analizando enlace y preparando descarga...")
        url_type, meta = classify_youtube_url(self.url)
        if url_type in (UrlType.CHANNEL, UrlType.PLAYLIST):
            self.download_batch(url_type)
        else:
            clean_single_url = meta.get("clean_url", self.url)
            self.download_single(url_type, clean_single_url)

    def download_single(self, url_type: UrlType, target_url: str):
        info = None
        if self.preloaded_info:
            p_raw = self.preloaded_info.get("raw_info")
            if p_raw and (p_raw.get("formats") or p_raw.get("url")):
                info = p_raw
            elif self.preloaded_info.get("formats") or self.preloaded_info.get("url"):
                info = self.preloaded_info

        if not info:
            info = self._extract_metadata_fn(target_url)

        if not info:
            raise ValueError("No se pudo obtener información del video.")

        title = info.get("title", "Video")
        thumbnail = info.get("thumbnail", "")
        vid_id = info.get("id")
        if vid_id and title:
            record_archive_title(vid_id, title)
        self._on_task_started(title, thumbnail)

        preferred_client = info.get("_working_client") or (self.preloaded_info.get("_working_client") if self.preloaded_info else None)

        quality_tag = detect_actual_quality_tag(info, self.quality, self.mode, self.audio_bitrate)
        target_dir, base_file_stem, default_archive = PathOrganizer.get_output_paths(
            self.target_dir,
            info,
            download_type=url_type.value,
            quality_tag=quality_tag,
            mode=self.mode,
            audio_format=self.audio_format,
        )
        target_dir.mkdir(parents=True, exist_ok=True)
        temp_dir = ensure_hidden_temp_dir(self.target_dir, self._worker_id)

        ext = "mp4" if self.mode == "video" else self.audio_format
        file_stem = resolve_unique_stem(target_dir, base_file_stem, ext)

        outtmpl = {
            "default": f"{file_stem}.%(ext)s",
            "subtitle": str(temp_dir / f"{file_stem}.%(ext)s"),
            "thumbnail": str(temp_dir / f"{file_stem}.%(ext)s"),
        }
        ydl_opts = self._build_ydl_opts_fn(
            outtmpl,
            archive_path=None,
            temp_dir=temp_dir,
            home_dir=target_dir,
            media_info=info,
            media_url=target_url,
        )

        try:
            self._execute_download_fn(target_url, ydl_opts, preferred_client=preferred_client)
        finally:
            purge_temp_dir(temp_dir)

        if self.is_cancelled():
            return

        candidate_file = target_dir / f"{file_stem}.{ext}"
        final_path = None
        if self._last_downloaded_file and os.path.exists(self._last_downloaded_file) and not str(self._last_downloaded_file).startswith(str(temp_dir)) and os.path.getsize(self._last_downloaded_file) > 0:
            final_path = str(self._last_downloaded_file)
        elif candidate_file.exists() and candidate_file.stat().st_size > 0:
            final_path = str(candidate_file)

        if not final_path or not os.path.exists(final_path) or os.path.getsize(final_path) == 0:
            raise ValueError(f"No se pudo completar la descarga del archivo para '{title}'.")

        if self.preserve_publish_date:
            pub_ts = extract_publication_timestamp(info)
            if pub_ts:
                apply_publication_timestamps(final_path, pub_ts)

        if config_manager.get("use_archive", True) and default_archive and vid_id:
            try:
                default_archive.parent.mkdir(parents=True, exist_ok=True)
                lines = default_archive.read_text(encoding="utf-8").splitlines() if default_archive.exists() else []
                if not any(line.strip().split()[-1] == vid_id for line in lines if line.strip().split()):
                    with open(default_archive, "a", encoding="utf-8") as f:
                        f.write(f"youtube {vid_id}\n")
            except Exception:
                pass

        self._record_history_fn(
            title,
            final_path,
            thumbnail,
            quality_tag,
            video_id=vid_id,
            url=target_url,
            media_info=info,
        )
        try:
            ch_name = info.get("channel") or info.get("uploader") or info.get("creator") or ""
            if ch_name and vid_id:
                ch_root = self.target_dir / sanitize_filename(str(ch_name))
                if ch_root.exists():
                    cat = ChannelCatalog(ch_root)
                    cat.upsert_video(
                        video_id=vid_id,
                        info=info,
                        category="Directos" if (info.get("is_live") or info.get("was_live")) else None,
                        local_path=final_path,
                        mode=self.mode,
                        quality=quality_tag,
                    )
                    cat.save()
        except Exception:
            pass
        self._on_item_completed(final_path)
        self._on_all_completed(str(target_dir))
        self._on_status(f"¡Guardado en: {final_path}!")

    def _collect_channel_tabs_entries(self, base_channel_url: str) -> Tuple[str, List[Tuple[str, Dict[str, Any]]]]:
        selected_tabs: List[Tuple[str, str]] = []
        if self.include_videos:
            selected_tabs.append(("Videos", f"{base_channel_url}/videos"))
        if self.include_shorts:
            selected_tabs.append(("Shorts", f"{base_channel_url}/shorts"))
        if self.include_lives:
            selected_tabs.append(("Directos", f"{base_channel_url}/streams"))

        channel_title = "Canal"
        items_to_download: List[Tuple[str, Dict[str, Any]]] = []
        seen_ids = set()

        extract_opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "extract_flat": "in_playlist",
            "skip_download": True,
            "extractor_args": {"youtube": {"lang": ["es"]}},
        }

        for cat_name, tab_url in selected_tabs:
            if self.is_cancelled():
                break
            self._on_status(f"Explorando pestaña '{cat_name}' del canal...")
            tab_info, _ = extract_with_fallback(tab_url, extract_opts, require_formats=False)

            try:
                if not tab_info:
                    continue

                raw_title = tab_info.get("channel") or tab_info.get("uploader") or tab_info.get("title") or channel_title
                for suffix in (" - Videos", " - Shorts", " - Live", " - Streams", " - Directos", " - Vídeos"):
                    if raw_title.endswith(suffix):
                        raw_title = raw_title[:-len(suffix)].strip()
                if raw_title:
                    channel_title = raw_title

                for entry in (tab_info.get("entries") or []):
                    if not entry:
                        continue
                    if entry.get("_type") == "playlist" or "entries" in entry:
                        for sub in (entry.get("entries") or []):
                            if sub and sub.get("id") not in seen_ids:
                                seen_ids.add(sub.get("id"))
                                items_to_download.append((cat_name, sub))
                    else:
                        vid_id = entry.get("id")
                        if vid_id and vid_id in seen_ids:
                            continue
                        if vid_id:
                            seen_ids.add(vid_id)
                        items_to_download.append((cat_name, entry))
            except Exception as e:
                logger.info("[Downfry] Pestaña %s omitida o vacía: %s", cat_name, clean_ansi(e))
                continue

        return channel_title, items_to_download

    @staticmethod
    def _update_channel_date_streak(
        verdict: str,
        url_type: UrlType,
        forced_cat: str,
        older_streak_by_cat: Dict[str, int],
        exhausted_cats: set,
    ):
        if url_type != UrlType.CHANNEL:
            return
        if verdict == "before":
            streak = older_streak_by_cat.get(forced_cat, 0) + 1
            older_streak_by_cat[forced_cat] = streak
            if streak >= 3:
                exhausted_cats.add(forced_cat)
        elif verdict in ("in_range", "after"):
            older_streak_by_cat[forced_cat] = 0

    def _narrow_channel_entries_by_date(
        self,
        items_to_download: List[Tuple[str, Dict[str, Any]]],
    ) -> Tuple[List[Tuple[str, Dict[str, Any]]], int, Dict[str, Optional[date]]]:
        """Acota las pestañas grandes de un canal por búsqueda binaria (O(log N)) preservando videos fijados."""
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        cat_order: List[str] = []
        for cat_name, entry in items_to_download:
            if cat_name not in grouped:
                grouped[cat_name] = []
                cat_order.append(cat_name)
            grouped[cat_name].append(entry)

        narrowed: List[Tuple[str, Dict[str, Any]]] = []
        skipped_count = 0
        probed_dates: Dict[str, Optional[date]] = {}
        probe_cache: Dict[str, Optional[date]] = {}

        def get_entry_date(entry_obj: Dict[str, Any]) -> Optional[date]:
            d = extract_entry_date(entry_obj)
            if d is not None:
                return d
            url = self._entry_target_url(entry_obj)
            if not url:
                return None
            if url not in probe_cache:
                probe_cache[url] = self._fetch_date_fn(url)
                probed_dates[url] = probe_cache[url]
            return probe_cache[url]

        for cat_name in cat_order:
            tab_entries = grouped[cat_name]
            n = len(tab_entries)
            if n <= 20:
                narrowed.extend((cat_name, e) for e in tab_entries)
                continue

            if self.is_cancelled():
                break

            self._on_status(f"Ubicando rango de fechas en '{cat_name}' ({n} elementos)...")
            pinned = min(3, n)

            def probe_near(idx: int, lo_b: int, hi_b: int, entries=tab_entries) -> Optional[Tuple[int, date]]:
                d = get_entry_date(entries[idx])
                if d is not None:
                    return idx, d
                for offset in (1, 2, 3, 4, 6, 10, 16, 28, 48):
                    for cand in (idx + offset, idx - offset):
                        if lo_b <= cand < hi_b:
                            dc = get_entry_date(entries[cand])
                            if dc is not None:
                                return cand, dc
                return None

            # Atajo O(1): si el más antiguo de la pestaña sigue siendo posterior a date_to,
            # o el más reciente sigue siendo anterior a date_from, descartamos toda la pestaña no fijada.
            if self.date_to is not None and pinned < n:
                oldest_probe = probe_near(n - 1, pinned, n)
                if oldest_probe is not None and oldest_probe[1] > self.date_to:
                    kept_slice = tab_entries[:pinned]
                    skipped_count += max(0, n - len(kept_slice))
                    narrowed.extend((cat_name, e) for e in kept_slice)
                    continue

            if self.date_from is not None and pinned < n:
                newest_probe = probe_near(pinned, pinned, n)
                if newest_probe is not None and newest_probe[1] < self.date_from:
                    kept_slice = tab_entries[:pinned]
                    skipped_count += max(0, n - len(kept_slice))
                    narrowed.extend((cat_name, e) for e in kept_slice)
                    continue

            start_idx = pinned
            cancelled = False
            if self.date_to is not None:
                lo, hi = pinned, n
                while lo < hi:
                    if self.is_cancelled():
                        cancelled = True
                        break
                    mid = (lo + hi) // 2
                    found = probe_near(mid, lo, hi)
                    if found is None:
                        # Conserva el límite inferior ya demostrado (todo índice < lo es > date_to)
                        break
                    near_idx, near_date = found
                    if near_date > self.date_to:
                        lo = near_idx + 1
                    else:
                        hi = near_idx
                if not cancelled:
                    start_idx = max(pinned, lo - 2)

            if cancelled:
                narrowed.extend((cat_name, e) for e in tab_entries)
                continue

            end_idx = n
            if self.date_from is not None and start_idx < n:
                lo, hi = start_idx, n
                while lo < hi:
                    if self.is_cancelled():
                        cancelled = True
                        break
                    mid = (lo + hi) // 2
                    found = probe_near(mid, lo, hi)
                    if found is None:
                        # Conserva el límite superior ya demostrado (todo índice >= hi es < date_from)
                        break
                    near_idx, near_date = found
                    if near_date >= self.date_from:
                        lo = near_idx + 1
                    else:
                        hi = near_idx
                if not cancelled:
                    end_idx = min(n, hi + 3)

            if cancelled:
                kept_slice = tab_entries[:pinned] + tab_entries[start_idx:]
            else:
                kept_slice = tab_entries[:pinned] + (tab_entries[start_idx:end_idx] if start_idx < end_idx else [])
            skipped_count += max(0, n - len(kept_slice))
            narrowed.extend((cat_name, e) for e in kept_slice)

        return narrowed, skipped_count, probed_dates

    def _preprobe_playlist_dates(
        self,
        items_to_download: List[Tuple[str, Dict[str, Any]]],
    ) -> Dict[str, Optional[date]]:
        """Pre-consulta fechas faltantes en playlists usando hilos paralelos ligeros."""
        undated_urls: List[str] = []
        seen_urls = set()
        for _cat, entry in items_to_download:
            if extract_entry_date(entry) is not None:
                continue
            url = self._entry_target_url(entry)
            if url and url not in seen_urls:
                seen_urls.add(url)
                undated_urls.append(url)

        if len(undated_urls) <= 3:
            return {}

        self._on_status(f"Consultando fechas de la playlist ({len(undated_urls)} elementos)...")
        probed: Dict[str, Optional[date]] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(self._fetch_date_fn, u): u for u in undated_urls}
            for fut in as_completed(futures):
                if self.is_cancelled():
                    break
                url = futures[fut]
                try:
                    probed[url] = fut.result()
                except Exception:
                    probed[url] = None
        return probed

    def download_batch(self, url_type: UrlType):
        items_to_download: List[Tuple[str, Dict[str, Any]]] = []

        if url_type == UrlType.CHANNEL:
            if not (self.include_videos or self.include_shorts or self.include_lives):
                raise ValueError("Debes seleccionar al menos una pestaña (Videos, Shorts o Directos).")
            base_channel_url, _ = normalize_channel_base_url(self.url)
            container_title, items_to_download = self._collect_channel_tabs_entries(base_channel_url)
        else:
            self._on_status("Recopilando lista de reproducción...")
            extract_opts = {
                "quiet": True,
                "no_warnings": True,
                "no_color": True,
                "extract_flat": "in_playlist",
                "skip_download": True,
                "extractor_args": {"youtube": {"lang": ["es"]}},
            }
            container_info, pl_last_err = extract_with_fallback(self.url, extract_opts, require_formats=False)

            if not container_info:
                raise ValueError(clean_ansi(pl_last_err or "No se pudo obtener información de la playlist."))

            container_title = container_info.get("title") or container_info.get("channel") or "Playlist"
            for item in (container_info.get("entries") or []):
                if item:
                    items_to_download.append(("Videos", item))

        clean_container_name = sanitize_filename(container_title)
        channel_root = self.target_dir / clean_container_name
        channel_root.mkdir(parents=True, exist_ok=True)

        channel_catalog = ChannelCatalog(channel_root)
        if url_type == UrlType.CHANNEL:
            channel_catalog.update_channel_info(name=container_title, url=base_channel_url)
            if self._sync_collections:
                sync_channel_collections(
                    channel_catalog,
                    base_channel_url,
                    on_status=self._on_status,
                    is_cancelled=self.is_cancelled,
                )
        elif url_type == UrlType.PLAYLIST:
            pl_id = str(container_info.get("id") or "").strip()
            if pl_id:
                pl_vids = [
                    str(it.get("id")).strip()
                    for _, it in items_to_download
                    if isinstance(it, dict) and it.get("id")
                ]
                channel_catalog.register_collection(
                    collection_id=pl_id,
                    title=container_title,
                    kind="playlist",
                    url=self.url,
                    video_ids=pl_vids,
                )

        existing_disk_files = scan_disk_media_files(channel_root)

        total_items = len(items_to_download)
        if total_items == 0:
            raise ValueError("No se encontraron videos en las pestañas seleccionadas.")

        filtered_out_count = 0

        date_filter_active = self.date_from is not None or self.date_to is not None
        probed_dates_by_url: Dict[str, Optional[date]] = {}
        if date_filter_active and url_type == UrlType.CHANNEL:
            items_to_download, binary_skipped, probed_dates_by_url = self._narrow_channel_entries_by_date(
                items_to_download
            )
            filtered_out_count += binary_skipped
            total_items = len(items_to_download)
        elif date_filter_active and url_type == UrlType.PLAYLIST:
            probed_dates_by_url = self._preprobe_playlist_dates(items_to_download)

        if total_items == 0 and filtered_out_count > 0:
            self._on_all_completed(str(channel_root))
            self._on_status(
                f"Sin videos dentro del rango de fechas seleccionado ({filtered_out_count} omitidos por fecha)."
            )
            return

        concurrency = self._resolve_max_concurrent()
        use_dynamic_pool = not (self.max_concurrent is not None and self.max_concurrent <= 1)
        if concurrency > 1:
            self._on_status(f"Descargando {total_items} elementos ({concurrency} en paralelo) en '{channel_root}'...")
        else:
            self._on_status(f"Descargando {total_items} elementos en '{channel_root}'...")

        state_lock = threading.Lock()
        batch_state: Dict[str, Any] = {
            "claimed_disk_files": set(),
            "in_flight_targets": set(),
            "existing_disk_files": existing_disk_files,
            "downloaded_count": 0,
            "skipped_count": 0,
            "failed_count": 0,
            "filtered_out_count": filtered_out_count,
            "protected_skipped_count": 0,
            "processed_count": 0,
            "active_now": 0,
            "last_error_msg": "",
            "older_streak_by_cat": {},
            "exhausted_cats": set(),
        }

        def _process_batch_entry(idx: int, forced_cat: str, entry: Dict[str, Any]):
            if self.is_cancelled():
                return

            with state_lock:
                if date_filter_active and url_type == UrlType.CHANNEL and forced_cat in batch_state["exhausted_cats"]:
                    return

            entry_id = entry.get("id")
            if entry_id:
                entry_url = f"https://www.youtube.com/watch?v={entry_id}"
            else:
                entry_url = entry.get("webpage_url") or entry.get("url") or ""

            if not entry_url:
                return

            entry_title = entry.get("title", f"Elemento #{idx}")
            if is_protected_entry(entry):
                with state_lock:
                    batch_state["protected_skipped_count"] += 1
                    batch_state["processed_count"] += 1
                    done_n = idx if concurrency == 1 else batch_state["processed_count"]
                self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {entry_title} · Omitido protegido")
                self._on_status(f"[{done_n}/{total_items}] Omitido · Protegido / Solo miembros: {entry_title}")
                return

            flat_date: Optional[date] = None
            pre_checked_missing = False
            if date_filter_active:
                flat_date = extract_entry_date(entry)
                if flat_date is None and entry_url in probed_dates_by_url:
                    flat_date = probed_dates_by_url[entry_url]
                    if flat_date is None:
                        pre_checked_missing = True
                elif flat_date is None and not self._uses_custom_extract_only:
                    flat_date = self._fetch_date_fn(entry_url)
                    with state_lock:
                        probed_dates_by_url[entry_url] = flat_date
                    if flat_date is None:
                        pre_checked_missing = True

                if pre_checked_missing:
                    with state_lock:
                        batch_state["filtered_out_count"] += 1
                        batch_state["processed_count"] += 1
                        done_n = idx if concurrency == 1 else batch_state["processed_count"]
                    self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {entry_title} (Omitido por fecha)")
                    self._on_status(f"[{done_n}/{total_items}] Omitiendo (sin fecha de publicación): {entry_title}")
                    return

                if flat_date is not None:
                    flat_verdict = evaluate_date_filter(flat_date, self.date_from, self.date_to)
                    if flat_verdict in ("before", "after"):
                        with state_lock:
                            batch_state["filtered_out_count"] += 1
                            batch_state["processed_count"] += 1
                            done_n = idx if concurrency == 1 else batch_state["processed_count"]
                            self._update_channel_date_streak(
                                flat_verdict,
                                url_type,
                                forced_cat,
                                batch_state["older_streak_by_cat"],
                                batch_state["exhausted_cats"],
                            )
                        self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {entry_title} (Omitido por fecha)")
                        self._on_status(
                            f"[{done_n}/{total_items}] Omitiendo por fecha ({flat_date.isoformat()}): {entry_title}"
                        )
                        return
                    with state_lock:
                        self._update_channel_date_streak(
                            flat_verdict,
                            url_type,
                            forced_cat,
                            batch_state["older_streak_by_cat"],
                            batch_state["exhausted_cats"],
                        )

            if not date_filter_active or flat_date is not None:
                pre_quality = self.quality if self.mode == "video" else f"{self.audio_bitrate}k"
                _, expected_entry_stem, _ = PathOrganizer.get_output_paths(
                    self.target_dir,
                    entry if isinstance(entry, dict) else {"title": entry_title},
                    download_type=url_type.value,
                    playlist_title=container_title if url_type == UrlType.PLAYLIST else None,
                    channel_name=container_title if url_type == UrlType.CHANNEL else None,
                    quality_tag=pre_quality,
                    forced_category=forced_cat if url_type == UrlType.CHANNEL else None,
                    mode=self.mode,
                    playlist_index=idx if url_type == UrlType.PLAYLIST else None,
                    audio_format=self.audio_format,
                )

                skip_file: Optional[Path] = None
                with state_lock:
                    matched_disk_file = is_item_already_on_disk(
                        entry_title,
                        entry_id,
                        batch_state["existing_disk_files"],
                        claimed_files=batch_state["claimed_disk_files"],
                        expected_stem=expected_entry_stem,
                    )
                    if matched_disk_file and matched_disk_file.exists() and matched_disk_file.stat().st_size > 0:
                        batch_state["claimed_disk_files"].add(str(matched_disk_file))
                        batch_state["skipped_count"] += 1
                        batch_state["processed_count"] += 1
                        done_n = idx if concurrency == 1 else batch_state["processed_count"]
                        skip_file = matched_disk_file
                if skip_file is not None:
                    self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {entry_title} (Ya en disco)")
                    self._on_status(f"[{done_n}/{total_items}] Omitiendo (ya existe en disco): {entry_title}")
                    q_match = re.search(r"\[(\d+p|\d+kbps|best)\]", skip_file.stem, re.IGNORECASE)
                    disk_quality = q_match.group(1) if q_match else str(self.quality)
                    with state_lock:
                        self._record_history_fn(
                            entry_title,
                            str(skip_file),
                            entry.get("thumbnail") or "",
                            disk_quality,
                            video_id=entry_id,
                            url=entry_url,
                            media_info=entry,
                        )
                    channel_catalog.upsert_video(
                        video_id=entry_id,
                        info=entry if isinstance(entry, dict) else {"title": entry_title},
                        category=forced_cat,
                        local_path=str(skip_file),
                        mode=self.mode,
                        quality=disk_quality,
                    )
                    if done_n % 25 == 0:
                        channel_catalog.save()
                    return

            if concurrency == 1:
                self._on_batch_progress(idx, total_items, f"[{forced_cat}] {entry_title}")
                self._on_status(f"[{idx}/{total_items}] Analizando: {entry_title}")

            with state_lock:
                cached_info = self._metadata_cache.pop(entry_url, None)
            video_info = cached_info or self._extract_metadata_fn(entry_url) or entry
            item_title = video_info.get("title") or entry_title
            item_thumbnail = video_info.get("thumbnail") or entry.get("thumbnail") or ""
            target_vid_id = video_info.get("id") or entry_id

            if is_protected_entry(video_info):
                with state_lock:
                    batch_state["protected_skipped_count"] += 1
                    batch_state["processed_count"] += 1
                    done_n = idx if concurrency == 1 else batch_state["processed_count"]
                self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {item_title} · Omitido protegido")
                self._on_status(f"[{done_n}/{total_items}] Omitido · Protegido / Solo miembros: {item_title}")
                return

            if date_filter_active and flat_date is None:
                pub_date = extract_entry_date(video_info)
                verdict = evaluate_date_filter(pub_date, self.date_from, self.date_to)
                if verdict != "in_range":
                    with state_lock:
                        batch_state["filtered_out_count"] += 1
                        batch_state["processed_count"] += 1
                        done_n = idx if concurrency == 1 else batch_state["processed_count"]
                        self._update_channel_date_streak(
                            verdict,
                            url_type,
                            forced_cat,
                            batch_state["older_streak_by_cat"],
                            batch_state["exhausted_cats"],
                        )
                    self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {item_title} (Omitido por fecha)")
                    if verdict == "missing" or pub_date is None:
                        self._on_status(f"[{done_n}/{total_items}] Omitiendo (sin fecha de publicación): {item_title}")
                    else:
                        self._on_status(
                            f"[{done_n}/{total_items}] Omitiendo por fecha ({pub_date.isoformat()}): {item_title}"
                        )
                    return
                with state_lock:
                    self._update_channel_date_streak(
                        verdict,
                        url_type,
                        forced_cat,
                        batch_state["older_streak_by_cat"],
                        batch_state["exhausted_cats"],
                    )

            if target_vid_id and item_title:
                with state_lock:
                    record_archive_title(target_vid_id, item_title)

            quality_tag = detect_actual_quality_tag(video_info, self.quality, self.mode, self.audio_bitrate)
            target_folder, file_stem, _ = PathOrganizer.get_output_paths(
                self.target_dir,
                video_info,
                download_type=url_type.value,
                playlist_title=container_title if url_type == UrlType.PLAYLIST else None,
                channel_name=container_title if url_type == UrlType.CHANNEL else None,
                quality_tag=quality_tag,
                forced_category=forced_cat if url_type == UrlType.CHANNEL else None,
                mode=self.mode,
                playlist_index=idx if url_type == UrlType.PLAYLIST else None,
                audio_format=self.audio_format,
            )
            target_folder.mkdir(parents=True, exist_ok=True)

            ext = "mp4" if self.mode == "video" else self.audio_format
            candidate_file = target_folder / f"{file_stem}.{ext}"
            claimed_target_str: Optional[str] = None
            skip_existing_file: Optional[Path] = None

            with state_lock:
                reserved = batch_state["in_flight_targets"] | batch_state["claimed_disk_files"]
                if candidate_file.exists() and candidate_file.stat().st_size > 0:
                    if str(candidate_file) in batch_state["claimed_disk_files"]:
                        file_stem = resolve_unique_stem(target_folder, file_stem, ext, reserved_paths=reserved)
                        candidate_file = target_folder / f"{file_stem}.{ext}"
                    else:
                        batch_state["claimed_disk_files"].add(str(candidate_file))
                        batch_state["skipped_count"] += 1
                        batch_state["processed_count"] += 1
                        done_n = idx if concurrency == 1 else batch_state["processed_count"]
                        skip_existing_file = candidate_file
                if skip_existing_file is None:
                    if (
                        str(candidate_file) in batch_state["in_flight_targets"]
                        or str(candidate_file) in batch_state["claimed_disk_files"]
                    ):
                        file_stem = resolve_unique_stem(target_folder, file_stem, ext, reserved_paths=reserved)
                        candidate_file = target_folder / f"{file_stem}.{ext}"
                    claimed_target_str = str(candidate_file)
                    batch_state["in_flight_targets"].add(claimed_target_str)

            if skip_existing_file is not None:
                self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {item_title} (Ya en disco)")
                self._on_status(f"[{done_n}/{total_items}] Omitiendo (ya existe en disco): {item_title}")
                with state_lock:
                    self._record_history_fn(
                        item_title,
                        str(skip_existing_file),
                        item_thumbnail,
                        quality_tag,
                        video_id=target_vid_id,
                        url=entry_url,
                        media_info=video_info,
                    )
                channel_catalog.upsert_video(
                    video_id=target_vid_id,
                    info=video_info,
                    category=forced_cat,
                    local_path=str(skip_existing_file),
                    mode=self.mode,
                    quality=quality_tag,
                )
                if done_n % 25 == 0:
                    channel_catalog.save()
                return

            item_temp_id = self._worker_id if not use_dynamic_pool else f"{self._worker_id}_item_{idx}"
            item_temp_dir = ensure_hidden_temp_dir(self.target_dir, item_temp_id)
            outtmpl = {
                "default": f"{file_stem}.%(ext)s",
                "subtitle": str(item_temp_dir / f"{file_stem}.%(ext)s"),
                "thumbnail": str(item_temp_dir / f"{file_stem}.%(ext)s"),
            }

            item_key = f"item_{idx}_{target_vid_id or id(entry)}"
            title_ref = [item_title]
            use_item_hooks = use_dynamic_pool or self._on_subitem_update is not None

            item_state: Dict[str, Optional[str]] = {"last_file": None}
            p_hook, pp_hook = self._build_item_hooks(
                item_state,
                batch_state=batch_state,
                state_lock=state_lock,
                concurrency=2 if use_dynamic_pool else 1,
                item_key=item_key,
                item_title_ref=title_ref,
            )
            meta_info_for_ffmpeg = dict(video_info) if isinstance(video_info, dict) else {}
            pl_names, pod_names = channel_catalog.get_video_collection_names(target_vid_id)
            if forced_cat:
                meta_info_for_ffmpeg["_downfry_category"] = forced_cat
            if pl_names:
                meta_info_for_ffmpeg["_downfry_playlists"] = " | ".join(pl_names)
            if pod_names:
                meta_info_for_ffmpeg["_downfry_podcasts"] = " | ".join(pod_names)

            ydl_opts = self._call_build_ydl_opts(
                outtmpl,
                temp_dir=item_temp_dir,
                home_dir=target_folder,
                media_info=meta_info_for_ffmpeg,
                media_url=entry_url,
                progress_hook=p_hook if use_item_hooks else None,
                postprocessor_hook=pp_hook if use_item_hooks else None,
            )

            active_incremented = False
            subitem_opened = False
            subitem_final_state = "finished"
            try:
                if not use_dynamic_pool:
                    self._last_downloaded_file = None
                else:
                    with state_lock:
                        batch_state["active_now"] += 1
                        active_incremented = True

                if self._on_subitem_update is not None:
                    subitem_opened = True
                    self._on_subitem_update(item_key, title_ref[0], 0.0, "Iniciando descarga...", "active")

                preferred_client = video_info.get("_working_client") if isinstance(video_info, dict) else None
                self._execute_download_fn(entry_url, ydl_opts, preferred_client=preferred_client)
                final_f = None
                last_item_file = item_state["last_file"] or (self._last_downloaded_file if not use_dynamic_pool else None)
                if candidate_file.exists() and candidate_file.stat().st_size > 0:
                    final_f = str(candidate_file)
                elif (
                    last_item_file
                    and os.path.exists(last_item_file)
                    and not str(last_item_file).startswith(str(item_temp_dir))
                    and os.path.getsize(last_item_file) > 0
                ):
                    final_f = str(last_item_file)
                else:
                    recent = [
                        p
                        for p in target_folder.glob(f"*{file_stem[:20]}*.{ext}")
                        if p.is_file() and p.stat().st_size > 0
                    ]
                    if recent:
                        final_f = str(sorted(recent, key=lambda p: p.stat().st_mtime, reverse=True)[0])

                if not final_f or not os.path.exists(final_f) or os.path.getsize(final_f) == 0:
                    raise ValueError("No se generó el archivo de video/audio en disco.")

                if self.preserve_publish_date:
                    pub_ts = extract_publication_timestamp(video_info)
                    if pub_ts:
                        apply_publication_timestamps(final_f, pub_ts)

                with state_lock:
                    batch_state["downloaded_count"] += 1
                    batch_state["processed_count"] += 1
                    done_n = idx if concurrency == 1 else batch_state["processed_count"]
                    batch_state["claimed_disk_files"].add(str(final_f))
                    batch_state["existing_disk_files"].append(Path(final_f))
                    self._record_history_fn(
                        item_title,
                        final_f,
                        item_thumbnail,
                        quality_tag,
                        video_id=target_vid_id,
                        url=entry_url,
                        media_info=video_info,
                    )
                channel_catalog.upsert_video(
                    video_id=target_vid_id,
                    info=video_info,
                    category=forced_cat,
                    local_path=final_f,
                    mode=self.mode,
                    quality=quality_tag,
                )
                if done_n % 25 == 0:
                    channel_catalog.save()
                self._on_item_completed(final_f)
                if use_dynamic_pool:
                    self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {item_title}")
            except Exception as item_err:
                if self.is_cancelled():
                    subitem_final_state = "cancelled"
                    return
                if is_protected_or_members_error(item_err):
                    subitem_final_state = "finished"
                    with state_lock:
                        batch_state["protected_skipped_count"] += 1
                        batch_state["processed_count"] += 1
                        done_n = idx if concurrency == 1 else batch_state["processed_count"]
                    self._on_batch_progress(done_n, total_items, f"[{forced_cat}] {item_title} · Omitido protegido")
                    self._on_status(f"[{done_n}/{total_items}] Omitido · Protegido / Solo miembros: {item_title}")
                    logger.info(
                        "[Downfry] Omitido elemento %d (%s): protegido por DRM o solo miembros (%s)",
                        idx,
                        item_title,
                        clean_ansi(str(item_err)),
                    )
                    return
                subitem_final_state = "error"
                with state_lock:
                    batch_state["failed_count"] += 1
                    batch_state["processed_count"] += 1
                    batch_state["last_error_msg"] = clean_ansi(str(item_err))
                logger.warning("[Downfry] Error descargando elemento %d (%s): %s", idx, item_title, batch_state["last_error_msg"])
            finally:
                if subitem_opened and self._on_subitem_update is not None:
                    self._on_subitem_update(item_key, title_ref[0], 100.0, "", subitem_final_state)
                with state_lock:
                    if active_incremented:
                        batch_state["active_now"] = max(0, batch_state["active_now"] - 1)
                    if claimed_target_str:
                        batch_state["in_flight_targets"].discard(claimed_target_str)
                purge_temp_dir(item_temp_dir)

        if not use_dynamic_pool:
            for idx, (forced_cat, entry) in enumerate(items_to_download, 1):
                if self.is_cancelled():
                    break
                _process_batch_entry(idx, forced_cat, entry)
        else:
            pool_capacity = max(10, concurrency)
            pending_iter = iter(enumerate(items_to_download, 1))
            has_more = True
            active_futures = set()
            with ThreadPoolExecutor(max_workers=pool_capacity) as pool:
                while not self.is_cancelled() and (has_more or active_futures):
                    live_limit = self._resolve_max_concurrent()
                    while has_more and len(active_futures) < live_limit and not self.is_cancelled():
                        try:
                            idx, (forced_cat, entry) = next(pending_iter)
                        except StopIteration:
                            has_more = False
                            break
                        active_futures.add(pool.submit(_process_batch_entry, idx, forced_cat, entry))

                    if not active_futures:
                        break

                    done, active_futures = wait_futures(
                        active_futures,
                        timeout=0.25,
                        return_when=FIRST_COMPLETED,
                    )
                    for fut in done:
                        try:
                            fut.result()
                        except Exception as exc:
                            logger.warning("[Downfry] Error inesperado en tarea paralela: %s", clean_ansi(exc))

        channel_catalog.save()

        downloaded_count = batch_state["downloaded_count"]
        skipped_count = batch_state["skipped_count"]
        failed_count = batch_state["failed_count"]
        filtered_out_count = batch_state["filtered_out_count"]
        protected_skipped_count = batch_state["protected_skipped_count"]
        last_error_msg = batch_state["last_error_msg"]
        total_done = downloaded_count + skipped_count
        if self.is_cancelled():
            self._on_status("Descarga de la lista/canal detenida por el usuario.")
        elif total_done == 0 and failed_count == 0 and filtered_out_count > 0 and protected_skipped_count == 0:
            self._on_all_completed(str(channel_root))
            self._on_status(f"Sin videos dentro del rango de fechas seleccionado ({filtered_out_count} omitidos por fecha).")
        elif total_done == 0 and failed_count == 0 and protected_skipped_count > 0:
            self._on_all_completed(str(channel_root))
            self._on_status(
                f"Sin videos descargables · {protected_skipped_count} protegidos o solo miembros omitidos."
            )
        elif total_done == 0 and failed_count > 0:
            raise ValueError(f"No se pudo descargar ningún video (0/{total_items}). Último error: {last_error_msg}")
        else:
            self._on_all_completed(str(channel_root))
            if failed_count == 0:
                extras = []
                if filtered_out_count > 0:
                    extras.append(f"{filtered_out_count} omitidos por fecha")
                if protected_skipped_count > 0:
                    extras.append(f"{protected_skipped_count} protegidos o solo miembros omitidos")
                if extras:
                    extra_txt = ", ".join(extras)
                    self._on_status(
                        f"¡Completados {total_done} de {total_items} ({downloaded_count} nuevos, {skipped_count} ya en disco, {extra_txt})!"
                    )
                else:
                    self._on_status(f"¡Completados {total_items} de {total_items} ({downloaded_count} nuevos, {skipped_count} ya en disco)!")
            else:
                prot_suffix = f", {protected_skipped_count} protegidos omitidos" if protected_skipped_count > 0 else ""
                self._on_status(
                    f"Finalizado: {total_done}/{total_items} listos ({failed_count} fallaron{prot_suffix}: {last_error_msg})"
                )

    def build_ydl_opts(
        self,
        outtmpl: Any,
        archive_path: Optional[Path] = None,
        temp_dir: Optional[Path] = None,
        home_dir: Optional[Path] = None,
        media_info: Optional[Dict[str, Any]] = None,
        media_url: Optional[str] = None,
        progress_hooks: Optional[List[Callable[[Dict[str, Any]], None]]] = None,
        postprocessor_hooks: Optional[List[Callable[[Dict[str, Any]], None]]] = None,
    ) -> Dict[str, Any]:
        ydl_opts: Dict[str, Any] = {
            "outtmpl": outtmpl,
            "format": build_format_spec(self.quality, self.mode),
            "progress_hooks": progress_hooks if progress_hooks is not None else [self.progress_hook],
            "postprocessor_hooks": postprocessor_hooks if postprocessor_hooks is not None else [self.postprocessor_hook],
            "quiet": True,
            "no_warnings": True,
            "no_color": True,
            "windowsfilenames": True,
            "concurrent_fragment_downloads": 4,
            "retries": 10,
            "fragment_retries": 10,
            "ignoreerrors": False,
        }

        ratelimit = compute_ratelimit_bytes(self.speed_limit_value, self.speed_limit_unit)
        if ratelimit and ratelimit > 0:
            ydl_opts["ratelimit"] = ratelimit

        if temp_dir:
            paths_dict = {"temp": str(temp_dir)}
            if home_dir:
                paths_dict["home"] = str(home_dir)
            ydl_opts["paths"] = paths_dict

        ffmpeg_exe = locate_ffmpeg()
        if ffmpeg_exe:
            ydl_opts["ffmpeg_location"] = ffmpeg_exe

        if self.mode == "video":
            if self.quality == "best":
                ydl_opts["format_sort"] = [
                    "res",
                    "vcodec:h264,vp9,av01",
                    "acodec:m4a,aac,mp3,opus",
                    "ext:mp4:m4a",
                ]
            else:
                h_str = self.quality.replace("p", "").strip()
                if h_str.isdigit():
                    ydl_opts["format_sort"] = [
                        f"res:{h_str}",
                        "vcodec:h264,vp9,av01",
                        "acodec:m4a,aac,mp3,opus",
                        "ext:mp4:m4a",
                    ]

        if archive_path:
            ydl_opts["download_archive"] = str(archive_path)

        postprocessors: List[Dict[str, Any]] = []

        if self.mode == "audio":
            if self.audio_format == "m4a":
                ydl_opts["format"] = "bestaudio[ext=m4a]/bestaudio/worst[acodec!=none]/best"
            elif self.audio_format == "opus":
                ydl_opts["format"] = "bestaudio[acodec^=opus]/bestaudio/worst[acodec!=none]/best"
            effective_quality = self.audio_bitrate if self.audio_format == "mp3" else "0"
            postprocessors.append({
                "key": "FFmpegExtractAudio",
                "preferredcodec": self.audio_format,
                "preferredquality": effective_quality,
            })
        else:
            ydl_opts["merge_output_format"] = "mp4"

        if self.embed_metadata or self.embed_chapters:
            postprocessors.append({
                "key": "FFmpegMetadata",
                "add_metadata": bool(self.embed_metadata),
                "add_chapters": bool(self.embed_chapters),
                "add_infojson": False,
            })
            if self.embed_metadata and media_info:
                meta_args = self.build_ffmpeg_metadata_args(media_info, media_url or self.url)
                if meta_args:
                    if self.mode == "video":
                        meta_args = ["-movflags", "use_metadata_tags", *meta_args]
                    ydl_opts["postprocessor_args"] = {
                        "ffmpegmetadata": meta_args,
                        "FFmpegMetadata": meta_args,
                    }

        if self.embed_subtitles and self.mode == "video":
            ydl_opts["writesubtitles"] = True
            ydl_opts["writeautomaticsub"] = False
            ydl_opts["subtitleslangs"] = ["es.*", "en.*"]
            postprocessors.append({"key": "FFmpegEmbedSubtitle"})

        if self.embed_thumbnail or self.mode == "audio":
            ydl_opts["writethumbnail"] = True
            postprocessors.append({
                "key": "FFmpegThumbnailsConvertor",
                "format": "jpg",
            })
            postprocessors.append({"key": "EmbedThumbnail"})

        ydl_opts["postprocessors"] = postprocessors
        return ydl_opts

    def record_history(
        self,
        title: str,
        filepath: str,
        thumbnail: str,
        quality_tag: str,
        video_id: Optional[str] = None,
        url: Optional[str] = None,
        media_info: Optional[Dict[str, Any]] = None,
    ):
        try:
            size_bytes = os.path.getsize(filepath) if (filepath and os.path.exists(filepath)) else 0
        except Exception:
            size_bytes = 0

        mode_str = str(self.mode) if self.mode in ("video", "audio") else "video"

        pub_ts = extract_publication_timestamp(media_info) if media_info else None
        chapters = media_info.get("chapters") or [] if media_info else []
        duration = media_info.get("duration") or 0 if media_info else 0
        uploader = (
            (media_info.get("uploader") or media_info.get("channel") or "")
            if media_info else ""
        )
        upload_date = (media_info.get("upload_date") or "") if media_info else ""
        description = ((media_info.get("description") or "")[:1500]) if media_info else ""

        history_manager.add_entry({
            "title": str(title),
            "filepath": str(filepath),
            "thumbnail": str(thumbnail or ""),
            "size": size_bytes,
            "size_str": format_bytes(size_bytes),
            "date": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mode": mode_str,
            "quality": str(quality_tag if mode_str == "video" else f"{self.audio_bitrate}k ({self.audio_format})"),
            "video_id": str(video_id or ""),
            "url": str(url or self.url or ""),
            "uploader": str(uploader),
            "upload_date": str(upload_date),
            "published_ts": pub_ts,
            "duration": duration,
            "chapters": chapters,
            "description": str(description),
        })

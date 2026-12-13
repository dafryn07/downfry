import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from PyQt6.QtCore import QThread, pyqtSignal

from downfry.core.classifier import UrlType
from downfry.core.download_engine import (
    DownloadEngine,
    build_format_spec,
    clone_ydl_opts,
    detect_actual_quality_tag,
    ensure_hidden_temp_dir,
    evaluate_date_filter,
    extract_entry_date,
    is_item_already_on_disk,
    locate_ffmpeg,
    purge_temp_dir,
    resolve_unique_stem,
    scan_disk_media_files,
)
from downfry.core.ytdlp_client import clean_ansi
from downfry.utils.logging_setup import get_logger

logger = get_logger("downloader")

__all__ = [
    "DownloadWorker",
    "DownloadEngine",
    "locate_ffmpeg",
    "detect_actual_quality_tag",
    "extract_entry_date",
    "evaluate_date_filter",
]


class DownloadWorker(QThread):
    """Adaptador QThread ligero que expone señales Qt para DownloadEngine."""

    progress_changed = pyqtSignal(float, str, str, str)
    status_changed = pyqtSignal(str)
    task_started = pyqtSignal(str, str)
    batch_progress = pyqtSignal(int, int, str)
    subitem_updated = pyqtSignal(str, str, float, str, str)
    item_completed = pyqtSignal(str)
    all_completed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    cancelled = pyqtSignal()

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
        parent=None,
    ):
        super().__init__(parent)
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

        self._is_cancelled = False
        self._worker_id = f"{os.getpid()}_{id(self)}"

        self.engine = DownloadEngine(
            url=url,
            target_dir=target_dir,
            mode=mode,
            quality=quality,
            audio_format=audio_format,
            audio_bitrate=audio_bitrate,
            embed_subtitles=embed_subtitles,
            embed_thumbnail=embed_thumbnail,
            include_videos=include_videos,
            include_shorts=include_shorts,
            include_lives=include_lives,
            preloaded_info=preloaded_info,
            embed_metadata=embed_metadata,
            embed_chapters=embed_chapters,
            preserve_publish_date=preserve_publish_date,
            speed_limit_value=speed_limit_value,
            speed_limit_unit=speed_limit_unit,
            date_from=date_from,
            date_to=date_to,
            worker_id=self._worker_id,
            on_progress=self.progress_changed.emit,
            on_status=self.status_changed.emit,
            on_task_started=self.task_started.emit,
            on_batch_progress=self.batch_progress.emit,
            on_subitem_update=self.subitem_updated.emit,
            on_item_completed=self.item_completed.emit,
            on_all_completed=self.all_completed.emit,
            is_cancelled=lambda: self._is_cancelled,
            extract_metadata_fn=lambda u: self._extract_video_metadata_resilient(u),
            execute_download_fn=lambda u, o, preferred_client=None: self._execute_download_resilient(
                u, o, preferred_client=preferred_client
            ),
            build_ydl_opts_fn=self._build_ydl_opts,
            record_history_fn=self._record_history,
            sync_collections=True,
        )
        self.date_from = self.engine.date_from
        self.date_to = self.engine.date_to

    @property
    def _last_downloaded_file(self) -> Optional[str]:
        return self.engine._last_downloaded_file

    @_last_downloaded_file.setter
    def _last_downloaded_file(self, value: Optional[str]):
        self.engine._last_downloaded_file = value

    def cancel(self):
        self._is_cancelled = True
        self.engine.cancel()

    def set_speed_limit(self, value: float, unit: str = "kbps"):
        """Actualiza el límite de velocidad en vivo para este worker."""
        self.engine.set_speed_limit(value, unit)
        self.status_changed.emit("Cancelando descarga...")

    @staticmethod
    def _ensure_hidden_temp_dir(base_dir: Path, worker_id: Optional[str] = None) -> Path:
        return ensure_hidden_temp_dir(base_dir, worker_id)

    @staticmethod
    def _purge_temp_dir(temp_dir: Path):
        purge_temp_dir(temp_dir)

    @staticmethod
    def build_format_spec(quality: str = "best", mode: str = "video") -> str:
        return build_format_spec(quality, mode)

    @staticmethod
    def _clone_ydl_opts(opts: Dict[str, Any]) -> Dict[str, Any]:
        return clone_ydl_opts(opts)

    @staticmethod
    def _resolve_unique_stem(target_dir: Path, base_stem: str, ext: str) -> str:
        return resolve_unique_stem(target_dir, base_stem, ext)

    @staticmethod
    def _scan_disk_media_files(root: Path) -> List[Path]:
        return scan_disk_media_files(root)

    @staticmethod
    def _is_item_already_on_disk(
        entry_title: str,
        entry_id: Optional[str],
        existing_files: List[Path],
        claimed_files: Optional[set] = None,
    ) -> Optional[Path]:
        return is_item_already_on_disk(entry_title, entry_id, existing_files, claimed_files=claimed_files)

    def _progress_hook(self, d: Dict[str, Any]):
        self.engine.progress_hook(d)

    def _postprocessor_hook(self, d: Dict[str, Any]):
        self.engine.postprocessor_hook(d)

    def _build_ffmpeg_metadata_args(
        self,
        info: Optional[Dict[str, Any]],
        url: str,
        quality_tag: Optional[str] = None,
    ) -> List[str]:
        return self.engine.build_ffmpeg_metadata_args(info, url, quality_tag=quality_tag)

    def _extract_video_metadata_resilient(self, video_url: str) -> Optional[Dict[str, Any]]:
        return self.engine.extract_video_metadata_resilient(video_url)

    def _execute_download_resilient(
        self,
        target_url: str,
        ydl_opts: Dict[str, Any],
        preferred_client: Optional[List[str]] = None,
    ):
        return self.engine.execute_download_resilient(target_url, ydl_opts, preferred_client=preferred_client)

    def _download_single(self, url_type: UrlType, target_url: str):
        return self.engine.download_single(url_type, target_url)

    def _download_batch(self, url_type: UrlType):
        return self.engine.download_batch(url_type)

    def _build_ydl_opts(
        self,
        outtmpl: Any,
        archive_path: Optional[Path] = None,
        temp_dir: Optional[Path] = None,
        home_dir: Optional[Path] = None,
        media_info: Optional[Dict[str, Any]] = None,
        media_url: Optional[str] = None,
        progress_hooks: Optional[List[Any]] = None,
        postprocessor_hooks: Optional[List[Any]] = None,
    ) -> Dict[str, Any]:
        return self.engine.build_ydl_opts(
            outtmpl,
            archive_path=archive_path,
            temp_dir=temp_dir,
            home_dir=home_dir,
            media_info=media_info,
            media_url=media_url,
            progress_hooks=progress_hooks if progress_hooks is not None else [self._progress_hook],
            postprocessor_hooks=postprocessor_hooks if postprocessor_hooks is not None else [self._postprocessor_hook],
        )

    def _record_history(
        self,
        title: str,
        filepath: str,
        thumbnail: str,
        quality_tag: str,
        video_id: Optional[str] = None,
        url: Optional[str] = None,
        media_info: Optional[Dict[str, Any]] = None,
    ):
        self.engine.record_history(
            title,
            filepath,
            thumbnail,
            quality_tag,
            video_id=video_id,
            url=url,
            media_info=media_info,
        )

    def run(self):
        try:
            self.engine.run_download()
            if self._is_cancelled:
                self.status_changed.emit("Descarga cancelada.")
                self.cancelled.emit()
        except Exception as e:
            err_msg = clean_ansi(str(e))
            if self._is_cancelled or "cancelada" in err_msg.lower():
                self.status_changed.emit("Descarga cancelada.")
                self.cancelled.emit()
            else:
                logger.error("Error durante la descarga (%s): %s", self.url, err_msg)
                self.error_occurred.emit(f"Error durante la descarga: {err_msg}")

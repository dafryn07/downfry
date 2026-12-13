"""Catálogo oculto de metadatos por canal (`.downfry_catalog.json`).

Almacena la información del canal, sus playlists y podcasts numerados, y los
metadatos completos de cada video (incluyendo a qué playlists/podcasts pertenece
y su ruta local relativa) para que aplicaciones futuras como Downfry Video Player
puedan reconstruir el canal localmente sin volver a consultar YouTube.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from downfry.core.ytdlp_client import clean_ansi, extract_with_fallback
from downfry.utils.formatting import extract_publication_timestamp
from downfry.utils.logging_setup import get_logger

logger = get_logger("channel_catalog")

CATALOG_FILENAME = ".downfry_catalog.json"
CATALOG_SCHEMA_VERSION = 1
_FILE_ATTRIBUTE_HIDDEN = 0x02


def _set_windows_hidden(path: Path) -> None:
    """Marca un archivo como oculto en Windows sin fallar en otros SO."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.kernel32.SetFileAttributesW(str(path), _FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass


def _pick_best_thumbnail(info: Dict[str, Any]) -> str:
    thumb = info.get("thumbnail")
    if isinstance(thumb, str) and thumb.strip():
        return thumb.strip()
    thumbs = info.get("thumbnails")
    if isinstance(thumbs, list) and thumbs:
        for item in reversed(thumbs):
            if isinstance(item, dict) and item.get("url"):
                return str(item["url"]).strip()
    return ""


def _safe_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def _rel_path_str(channel_root: Path, file_path: Optional[str]) -> str:
    if not file_path:
        return ""
    try:
        rel = Path(file_path).resolve().relative_to(channel_root.resolve())
        return rel.as_posix()
    except Exception:
        return str(file_path)


class ChannelCatalog:
    """Gestiona la lectura, fusión thread-safe y guardado atómico de `.downfry_catalog.json`."""

    def __init__(self, channel_root: Path):
        self.channel_root = Path(channel_root)
        self.catalog_path = self.channel_root / CATALOG_FILENAME
        self._lock = threading.Lock()
        self._dirty = False
        self._data: Dict[str, Any] = self._load_or_init()
        # Índices en memoria: playlist_id -> num, video_id -> {"playlists": [nums], "podcasts": [nums]}
        self._col_id_to_num: Dict[str, int] = {}
        self._video_memberships: Dict[str, Dict[str, List[int]]] = {}
        self._rebuild_indexes_unlocked()

    def _default_data(self) -> Dict[str, Any]:
        return {
            "schema_version": CATALOG_SCHEMA_VERSION,
            "updated_at": "",
            "channel": {},
            "collections": {},
            "videos": {},
        }

    def _load_or_init(self) -> Dict[str, Any]:
        if self.catalog_path.exists():
            try:
                raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data = self._default_data()
                    data["channel"] = raw.get("channel") if isinstance(raw.get("channel"), dict) else {}
                    data["collections"] = raw.get("collections") if isinstance(raw.get("collections"), dict) else {}
                    data["videos"] = raw.get("videos") if isinstance(raw.get("videos"), dict) else {}
                    data["updated_at"] = str(raw.get("updated_at") or "")
                    return data
            except Exception as exc:
                logger.warning("[Downfry] No se pudo leer %s (%s); se regenerará.", self.catalog_path, exc)
        return self._default_data()

    def _rebuild_indexes_unlocked(self) -> None:
        self._col_id_to_num.clear()
        self._video_memberships.clear()
        for key, col in self._data.get("collections", {}).items():
            if not isinstance(col, dict):
                continue
            num = _safe_int(col.get("num")) or _safe_int(key)
            col_id = str(col.get("id") or "").strip()
            kind = str(col.get("kind") or "playlist").strip().lower()
            if num is None:
                continue
            if col_id:
                self._col_id_to_num[col_id] = num
            bucket = "podcasts" if kind == "podcast" else "playlists"
            for vid in col.get("video_ids") or []:
                vid_str = str(vid or "").strip()
                if not vid_str:
                    continue
                entry = self._video_memberships.setdefault(vid_str, {"playlists": [], "podcasts": []})
                if num not in entry[bucket]:
                    entry[bucket].append(num)
        for mem in self._video_memberships.values():
            mem["playlists"].sort()
            mem["podcasts"].sort()

    def _next_collection_num_unlocked(self) -> int:
        max_num = 0
        for key, col in self._data.get("collections", {}).items():
            n = _safe_int(col.get("num") if isinstance(col, dict) else None) or _safe_int(key) or 0
            if n > max_num:
                max_num = n
        return max_num + 1

    def update_channel_info(
        self,
        name: Optional[str] = None,
        channel_id: Optional[str] = None,
        url: Optional[str] = None,
        handle: Optional[str] = None,
        description: Optional[str] = None,
        avatar: Optional[str] = None,
    ) -> None:
        with self._lock:
            ch = self._data.setdefault("channel", {})
            updates = {
                "name": name,
                "id": channel_id,
                "url": url,
                "handle": handle,
                "description": description,
                "avatar": avatar,
            }
            for k, v in updates.items():
                if v and str(v).strip():
                    ch[k] = str(v).strip()
                    self._dirty = True

    def register_collection(
        self,
        collection_id: str,
        title: str,
        kind: str = "playlist",
        url: str = "",
        thumbnail: str = "",
        video_ids: Optional[List[str]] = None,
    ) -> int:
        """Registra o actualiza una playlist/podcast manteniendo su número estable."""
        col_id = str(collection_id or "").strip()
        if not col_id:
            return 0
        norm_kind = "podcast" if str(kind).strip().lower() == "podcast" else "playlist"
        clean_vids: List[str] = []
        seen = set()
        for vid in video_ids or []:
            v = str(vid or "").strip()
            if v and v not in seen:
                seen.add(v)
                clean_vids.append(v)

        with self._lock:
            num = self._col_id_to_num.get(col_id)
            if num is None:
                num = self._next_collection_num_unlocked()
            key = str(num)
            existing = self._data["collections"].get(key)
            if not isinstance(existing, dict):
                existing = {}

            # Si ya estaba marcada como podcast, conservar kind="podcast"
            final_kind = "podcast" if (existing.get("kind") == "podcast" or norm_kind == "podcast") else "playlist"
            merged_vids = clean_vids if clean_vids else list(existing.get("video_ids") or [])

            self._data["collections"][key] = {
                "num": num,
                "kind": final_kind,
                "id": col_id,
                "title": str(title or existing.get("title") or col_id).strip(),
                "url": str(url or existing.get("url") or f"https://www.youtube.com/playlist?list={col_id}").strip(),
                "thumbnail": str(thumbnail or existing.get("thumbnail") or "").strip(),
                "video_ids": merged_vids,
            }
            self._rebuild_indexes_unlocked()
            # Sincronizar pertenencia en videos ya registrados
            for vid in merged_vids:
                if vid in self._data["videos"]:
                    mem = self._video_memberships.get(vid, {"playlists": [], "podcasts": []})
                    self._data["videos"][vid]["playlists"] = list(mem["playlists"])
                    self._data["videos"][vid]["podcasts"] = list(mem["podcasts"])
            self._dirty = True
            return num

    def get_video_collection_names(self, video_id: Optional[str]) -> Tuple[List[str], List[str]]:
        """Retorna (nombres_playlists, nombres_podcasts) para un video_id dado."""
        vid = str(video_id or "").strip()
        if not vid:
            return [], []
        with self._lock:
            mem = self._video_memberships.get(vid)
            if not mem:
                return [], []
            pl_names: List[str] = []
            pod_names: List[str] = []
            cols = self._data.get("collections", {})
            for num in mem.get("playlists", []):
                c = cols.get(str(num))
                if isinstance(c, dict) and c.get("title"):
                    pl_names.append(str(c["title"]))
            for num in mem.get("podcasts", []):
                c = cols.get(str(num))
                if isinstance(c, dict) and c.get("title"):
                    pod_names.append(str(c["title"]))
            return pl_names, pod_names

    def upsert_video(
        self,
        video_id: Optional[str],
        info: Optional[Dict[str, Any]] = None,
        category: Optional[str] = None,
        local_path: Optional[str] = None,
        mode: Optional[str] = None,
        quality: Optional[str] = None,
    ) -> None:
        """Agrega o actualiza los metadatos de un video sin perder datos previos más ricos."""
        info = info if isinstance(info, dict) else {}
        vid = str(video_id or info.get("id") or "").strip()
        if not vid:
            return

        with self._lock:
            videos = self._data.setdefault("videos", {})
            rec = videos.get(vid)
            if not isinstance(rec, dict):
                rec = {"id": vid}
                videos[vid] = rec

            title = str(info.get("title") or "").strip()
            if title and (not rec.get("title") or not title.startswith("Elemento #")):
                rec["title"] = title
            rec.setdefault("url", f"https://www.youtube.com/watch?v={vid}")

            if category:
                rec["category"] = str(category)

            mem = self._video_memberships.get(vid, {"playlists": [], "podcasts": []})
            rec["playlists"] = list(mem["playlists"])
            rec["podcasts"] = list(mem["podcasts"])

            upload_date = str(info.get("upload_date") or info.get("release_date") or "").strip()
            if upload_date:
                rec["upload_date"] = upload_date

            pub_ts = extract_publication_timestamp(info)
            if pub_ts:
                rec["published_ts"] = int(pub_ts)

            duration = _safe_int(info.get("duration"))
            if duration is not None and duration > 0:
                rec["duration"] = duration

            for int_field in ("view_count", "like_count", "comment_count"):
                val = _safe_int(info.get(int_field))
                if val is not None:
                    rec[int_field] = val

            thumb = _pick_best_thumbnail(info)
            if thumb:
                rec["thumbnail"] = thumb

            desc = info.get("description")
            if isinstance(desc, str) and desc.strip():
                rec["description"] = desc.strip()

            tags = info.get("tags")
            if isinstance(tags, list) and tags:
                rec["tags"] = [str(t) for t in tags if t]

            cats = info.get("categories")
            if isinstance(cats, list) and cats:
                rec["categories"] = [str(c) for c in cats if c]

            chapters = info.get("chapters")
            if isinstance(chapters, list) and chapters:
                rec["chapters"] = [
                    {
                        "title": str(ch.get("title") or ""),
                        "start_time": ch.get("start_time"),
                        "end_time": ch.get("end_time"),
                    }
                    for ch in chapters
                    if isinstance(ch, dict)
                ]

            if local_path:
                rec["local_path"] = _rel_path_str(self.channel_root, local_path)
            if mode:
                rec["mode"] = str(mode)
            if quality:
                rec["quality"] = str(quality)

            # Enriquecer datos del canal si vienen en info
            ch = self._data.setdefault("channel", {})
            if not ch.get("id") and (info.get("channel_id") or info.get("uploader_id")):
                ch["id"] = str(info.get("channel_id") or info.get("uploader_id"))
            if not ch.get("name") and (info.get("channel") or info.get("uploader")):
                ch["name"] = str(info.get("channel") or info.get("uploader"))
            if not ch.get("url") and (info.get("channel_url") or info.get("uploader_url")):
                ch["url"] = str(info.get("channel_url") or info.get("uploader_url"))

            self._dirty = True

    def save(self, force: bool = False) -> bool:
        """Guarda atómicamente `.downfry_catalog.json` con atributo oculto en Windows."""
        with self._lock:
            if not self._dirty and not force:
                return False
            self._data["schema_version"] = CATALOG_SCHEMA_VERSION
            self._data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            payload = json.dumps(self._data, ensure_ascii=False, indent=2)
            self._dirty = False

        try:
            self.channel_root.mkdir(parents=True, exist_ok=True)
            tmp_path = self.channel_root / f"{CATALOG_FILENAME}.tmp"
            tmp_path.write_text(payload, encoding="utf-8")
            os.replace(tmp_path, self.catalog_path)
            _set_windows_hidden(self.catalog_path)
            return True
        except Exception as exc:
            logger.warning("[Downfry] No se pudo guardar el catálogo oculto en %s: %s", self.catalog_path, exc)
            return False


def sync_channel_collections(
    catalog: ChannelCatalog,
    base_channel_url: str,
    on_status: Optional[Callable[[str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
    max_workers: int = 6,
) -> int:
    """Escanea `/playlists` y `/podcasts` del canal en paralelo y actualiza `catalog`.

    Usa `extract_flat=True` para obtener rápidamente la lista de colecciones y los
    IDs de videos de cada una sin descargar contenido multimedia.
    """
    if not base_channel_url:
        return 0

    flat_opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "extract_flat": True,
        "skip_download": True,
        "ignoreerrors": True,
        "extractor_args": {"youtube": {"lang": ["es"]}},
    }

    if on_status:
        on_status("Indexando playlists y podcasts del canal para metadatos...")

    discovered: List[Tuple[str, Dict[str, Any]]] = []
    seen_ids = set()

    # Consultar podcasts primero para que si un ID aparece en ambas pestañas conserve kind="podcast"
    for kind, tab_suffix in (("podcast", "podcasts"), ("playlist", "playlists")):
        if is_cancelled and is_cancelled():
            return 0
        tab_url = f"{base_channel_url.rstrip('/')}/{tab_suffix}"
        try:
            tab_info, _ = extract_with_fallback(tab_url, flat_opts, require_formats=False)
        except Exception:
            tab_info = None
        if not tab_info or not isinstance(tab_info, dict):
            continue

        catalog.update_channel_info(
            name=tab_info.get("channel") or tab_info.get("uploader"),
            channel_id=tab_info.get("channel_id") or tab_info.get("uploader_id"),
            url=base_channel_url,
            description=tab_info.get("description"),
            avatar=_pick_best_thumbnail(tab_info),
        )

        for entry in tab_info.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            col_id = str(entry.get("id") or "").strip()
            if not col_id or col_id in seen_ids:
                continue
            seen_ids.add(col_id)
            discovered.append((kind, entry))

    if not discovered:
        return 0

    def _fetch_collection_videos(kind: str, entry: Dict[str, Any]) -> Tuple[str, Dict[str, Any], List[str]]:
        if is_cancelled and is_cancelled():
            return kind, entry, []
        col_id = str(entry.get("id") or "").strip()
        col_url = str(entry.get("url") or f"https://www.youtube.com/playlist?list={col_id}")
        try:
            col_info, _ = extract_with_fallback(col_url, flat_opts, require_formats=False)
        except Exception:
            col_info = None
        vids: List[str] = []
        if isinstance(col_info, dict):
            for ve in col_info.get("entries") or []:
                if isinstance(ve, dict) and ve.get("id"):
                    vids.append(str(ve["id"]).strip())
        return kind, entry, vids

    synced = 0
    workers = max(1, min(max_workers, len(discovered)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_fetch_collection_videos, kind, entry) for kind, entry in discovered]
        for fut in as_completed(futs):
            if is_cancelled and is_cancelled():
                break
            try:
                kind, entry, vids = fut.result()
                col_id = str(entry.get("id") or "").strip()
                col_title = str(entry.get("title") or col_id).strip()
                col_url = str(entry.get("url") or f"https://www.youtube.com/playlist?list={col_id}").strip()
                col_thumb = _pick_best_thumbnail(entry)
                catalog.register_collection(
                    collection_id=col_id,
                    title=col_title,
                    kind=kind,
                    url=col_url,
                    thumbnail=col_thumb,
                    video_ids=vids,
                )
                synced += 1
            except Exception as exc:
                logger.debug("[Downfry] Error indexando colección del canal: %s", clean_ansi(exc))

    catalog.save()
    logger.info("[Downfry] Catálogo del canal actualizado: %d playlists/podcasts indexados.", synced)
    return synced

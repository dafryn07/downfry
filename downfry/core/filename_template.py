import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from downfry.core.extractor import get_effective_resolution
from downfry.utils.formatting import extract_publication_timestamp, parse_iso_date, sanitize_filename

DEFAULT_FILENAME_TEMPLATE = "{title} [{quality}] - {channel}"

AVAILABLE_TOKENS: List[Dict[str, str]] = [
    {"key": "title", "label": "Título", "category": "basic", "example": "Análisis Gran Premio de Mónaco"},
    {"key": "channel", "label": "Canal", "category": "basic", "example": "F1"},
    {"key": "quality", "label": "Calidad", "category": "basic", "example": "1080p"},
    {"key": "id", "label": "ID", "category": "basic", "example": "dQw4w9WgXcQ"},
    {"key": "mode", "label": "Modo", "category": "basic", "example": "Video"},
    {"key": "playlist", "label": "Playlist", "category": "basic", "example": "Temporada 2025"},
    {"key": "index", "label": "Índice", "category": "basic", "example": "01"},
    {"key": "duration", "label": "Duración", "category": "time", "example": "12m34s"},
    {"key": "date", "label": "Fecha", "category": "time", "example": "2025-05-18"},
    {"key": "year", "label": "Año", "category": "time", "example": "2025"},
    {"key": "resolution", "label": "Resolución", "category": "tech", "example": "1920x1080"},
    {"key": "fps", "label": "FPS", "category": "tech", "example": "60fps"},
    {"key": "vcodec", "label": "Códec Video", "category": "tech", "example": "H264"},
    {"key": "acodec", "label": "Códec Audio", "category": "tech", "example": "AAC"},
]

VALID_TOKEN_KEYS = {t["key"] for t in AVAILABLE_TOKENS}
TOKEN_LABELS: Dict[str, str] = {t["key"]: t["label"] for t in AVAILABLE_TOKENS}

FILENAME_PRESETS: List[Tuple[str, str, str]] = [
    ("default", "Estándar Downfry (Por defecto)", "{title} [{quality}] - {channel}"),
    ("chronological", "Cronológico (Fecha al inicio)", "{date} - {title} [{quality}] - {channel}"),
    ("compact_id", "Compacto con ID", "{title} [{id}] [{quality}]"),
    ("detailed", "Detallado (Duración, Calidad e ID)", "[{duration}] {title} [{quality}] [{id}] - {channel}"),
    ("playlist_numbered", "Playlist numerada", "{index} - {title} [{quality}] - {channel}"),
    ("technical", "Técnico (Resolución, FPS y Códec)", "{title} [{resolution} {fps} {vcodec}] [{id}]"),
]

_TOKEN_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def format_duration_token(seconds: Optional[float]) -> str:
    """Formatea segundos a texto compacto seguro para NTFS (ej. 12m34s, 1h05m30s)."""
    if seconds is None:
        return ""
    try:
        total = int(float(seconds))
    except (ValueError, TypeError):
        return ""
    if total <= 0:
        return ""

    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours > 0:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    if minutes > 0:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def normalize_vcodec(vcodec: Optional[str]) -> str:
    if not vcodec:
        return ""
    v = str(vcodec).strip().lower()
    if not v or v == "none":
        return ""
    if v.startswith("avc") or "h264" in v:
        return "H264"
    if v.startswith("vp09") or v.startswith("vp9"):
        return "VP9"
    if v.startswith("vp08") or v.startswith("vp8"):
        return "VP8"
    if v.startswith("av01") or "av1" in v:
        return "AV1"
    if v.startswith("hev") or v.startswith("hvc") or "265" in v:
        return "HEVC"
    return sanitize_filename(v.split(".")[0].upper(), max_length=16)


def normalize_acodec(acodec: Optional[str]) -> str:
    if not acodec:
        return ""
    a = str(acodec).strip().lower()
    if not a or a == "none":
        return ""
    if a.startswith("mp4a") or "aac" in a:
        return "AAC"
    if "opus" in a:
        return "OPUS"
    if "mp3" in a:
        return "MP3"
    if "flac" in a:
        return "FLAC"
    if "vorbis" in a:
        return "OGG"
    if "pcm" in a or "wav" in a:
        return "WAV"
    return sanitize_filename(a.split(".")[0].upper(), max_length=16)


def extract_media_technical_fields(
    info: Optional[Dict[str, Any]],
    requested_quality: str = "best",
    mode: str = "video",
    audio_format: Optional[str] = None,
) -> Dict[str, str]:
    """Extrae resolution, fps, vcodec y acodec reales desde info_dict de yt-dlp."""
    if not info or not isinstance(info, dict):
        return {
            "resolution": "",
            "fps": "",
            "vcodec": "",
            "acodec": (audio_format or "").upper() if mode == "audio" else "",
        }

    if mode == "audio":
        a_codec = (audio_format or "").strip().upper() or normalize_acodec(info.get("acodec")) or "MP3"
        return {
            "resolution": "",
            "fps": "",
            "vcodec": "",
            "acodec": a_codec,
        }

    formats = info.get("formats") or []
    req_ceiling: Optional[int] = None
    if requested_quality and requested_quality != "best":
        digits = str(requested_quality).replace("p", "").strip()
        if digits.isdigit():
            req_ceiling = int(digits)

    chosen_video: Optional[Dict[str, Any]] = None
    best_audio_fmt: Optional[Dict[str, Any]] = None

    video_candidates: List[Tuple[int, float, float, Dict[str, Any]]] = []
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        vc = fmt.get("vcodec")
        ac = fmt.get("acodec")
        if vc in (None, "none") and ac not in (None, "none"):
            if best_audio_fmt is None or (fmt.get("abr") or fmt.get("tbr") or 0) > (
                best_audio_fmt.get("abr") or best_audio_fmt.get("tbr") or 0
            ):
                best_audio_fmt = fmt
            continue

        if vc and vc != "none":
            eff = get_effective_resolution(fmt.get("width"), fmt.get("height"))
            if eff is None:
                continue
            if req_ceiling is not None and eff > req_ceiling:
                continue
            fps_val = float(fmt.get("fps") or 0)
            tbr_val = float(fmt.get("tbr") or 0)
            video_candidates.append((eff, fps_val, tbr_val, fmt))

    if video_candidates:
        video_candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        chosen_video = video_candidates[0][3]

    w = (chosen_video or info).get("width")
    h = (chosen_video or info).get("height")
    resolution = f"{int(w)}x{int(h)}" if w and h else ""

    fps_raw = (chosen_video or info).get("fps")
    fps_str = ""
    if fps_raw:
        try:
            fps_num = int(round(float(fps_raw)))
            if fps_num > 0:
                fps_str = f"{fps_num}fps"
        except (ValueError, TypeError):
            pass

    vcodec_str = normalize_vcodec((chosen_video or info).get("vcodec"))
    acodec_raw = (chosen_video or {}).get("acodec")
    if not acodec_raw or str(acodec_raw).lower() == "none":
        acodec_raw = (best_audio_fmt or info).get("acodec")
    acodec_str = normalize_acodec(acodec_raw)

    return {
        "resolution": resolution,
        "fps": fps_str,
        "vcodec": vcodec_str,
        "acodec": acodec_str,
    }


def extract_template_tokens(template: str) -> List[str]:
    """Devuelve los tokens válidos presentes en la plantilla en orden de aparición."""
    if not template:
        return []
    return [m.group(1) for m in _TOKEN_RE.finditer(template) if m.group(1) in VALID_TOKEN_KEYS]


def validate_template(template: str) -> Tuple[bool, str]:
    """Valida sintaxis de llaves y existencia de tokens en la plantilla."""
    if not template or not str(template).strip():
        return False, "La plantilla no puede estar vacía."

    tpl = str(template)
    depth = 0
    for ch in tpl:
        if ch == "{":
            if depth > 0:
                return False, "No se permiten llaves anidadas '{{...}}'."
            depth += 1
        elif ch == "}":
            if depth == 0:
                return False, "Hay una llave '}' sin apertura '{'."
            depth -= 1
    if depth != 0:
        return False, "Hay una llave '{' sin cerrar '}'."

    raw_tokens = re.findall(r"\{([^{}]*)\}", tpl)
    if not raw_tokens:
        return False, "Incluye al menos una variable (por ejemplo {title})."

    for tok in raw_tokens:
        if not tok.strip():
            return False, "Hay llaves vacías '{}' en la plantilla."
        if tok not in VALID_TOKEN_KEYS:
            return False, f"Variable desconocida: {{{tok}}}."

    return True, ""


def clean_rendered_filename(raw: str) -> str:
    """Limpia corchetes vacíos, separadores redundantes y sanitiza para Windows NTFS."""
    s = str(raw or "")
    # Quitar espacios justo dentro de corchetes/paréntesis
    s = re.sub(r"\[\s+", "[", s)
    s = re.sub(r"\s+\]", "]", s)
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)

    # Eliminar corchetes o paréntesis vacíos o con solo separadores en bucle
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"\[\s*[-_|•·]*\s*\]", "", s)
        s = re.sub(r"\(\s*[-_|•·]*\s*\)", "", s)

    # Colapsar separadores repetidos y espacios múltiples
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"(?:\s+-\s+){2,}", " - ", s)
    s = re.sub(r"(?:\s+\|\s+){2,}", " | ", s)
    s = re.sub(r"^[\s\-_|.]+", "", s)
    s = re.sub(r"[\s\-_|.]+$", "", s)
    s = re.sub(r"\[\s+", "[", s)
    s = re.sub(r"\s+\]", "]", s)
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)

    return sanitize_filename(s, max_length=220)


def build_token_context(
    info: Optional[Dict[str, Any]],
    quality_tag: Optional[str] = None,
    mode: str = "video",
    channel_name: Optional[str] = None,
    playlist_title: Optional[str] = None,
    playlist_index: Optional[int] = None,
    audio_format: Optional[str] = None,
    include_channel_in_template: bool = True,
) -> Dict[str, str]:
    """Construye el diccionario completo de valores seguros para todos los tokens."""
    info = info or {}
    raw_title = info.get("title") or "Video_Sin_Titulo"
    uploader = (
        info.get("uploader")
        or info.get("channel")
        or channel_name
        or "YouTube"
    )

    upload_date_raw = info.get("upload_date") or info.get("release_date")
    if not upload_date_raw and isinstance(info.get("raw_info"), dict):
        raw_d = info["raw_info"]
        upload_date_raw = raw_d.get("upload_date") or raw_d.get("release_date")
    if not upload_date_raw:
        pub_ts = extract_publication_timestamp(info)
        if pub_ts and pub_ts > 0:
            from datetime import datetime, timezone
            upload_date_raw = datetime.fromtimestamp(pub_ts, timezone.utc).strftime("%Y%m%d")

    iso_date, year, _ = parse_iso_date(upload_date_raw)

    clean_title = sanitize_filename(raw_title, max_length=150)
    clean_uploader = sanitize_filename(uploader, max_length=90)

    if include_channel_in_template:
        for sep in [" - ", " | ", " -- ", " : "]:
            suffix = f"{sep}{clean_uploader}".lower()
            if clean_title.lower().endswith(suffix):
                clean_title = clean_title[:-len(suffix)].strip()
                break

    pl_raw = playlist_title or info.get("playlist_title") or ""
    clean_playlist = sanitize_filename(pl_raw, max_length=80) if pl_raw else ""

    q_val = sanitize_filename(str(quality_tag), max_length=24) if quality_tag else ""
    vid_id = sanitize_filename(str(info.get("id") or ""), max_length=32) if info.get("id") else ""
    duration_str = format_duration_token(info.get("duration"))
    mode_str = "Audio" if mode == "audio" else "Video"
    index_str = f"{int(playlist_index):02d}" if playlist_index is not None and int(playlist_index) > 0 else ""

    tech = extract_media_technical_fields(
        info,
        requested_quality=str(quality_tag or "best"),
        mode=mode,
        audio_format=audio_format,
    )

    return {
        "title": clean_title,
        "channel": clean_uploader,
        "quality": q_val,
        "id": vid_id,
        "duration": duration_str,
        "date": iso_date,
        "year": year,
        "mode": mode_str,
        "index": index_str,
        "resolution": tech["resolution"],
        "fps": tech["fps"],
        "vcodec": tech["vcodec"],
        "acodec": tech["acodec"],
        "playlist": clean_playlist,
    }


def _substitute_template(template: str, context: Dict[str, str]) -> str:
    raw = _TOKEN_RE.sub(lambda m: context.get(m.group(1), ""), template)
    return clean_rendered_filename(raw)


def render_filename_stem(
    template: Optional[str],
    context: Dict[str, str],
    target_dir: Optional[Path] = None,
    max_full_path: int = 240,
) -> str:
    """Renderiza el nombre base final respetando límites de ruta de Windows (MAX_PATH)."""
    tpl = str(template or "").strip()
    ok, _ = validate_template(tpl)
    if not ok:
        tpl = DEFAULT_FILENAME_TEMPLATE

    working_ctx = dict(context)
    stem = _substitute_template(tpl, working_ctx)
    if not stem:
        stem = sanitize_filename(working_ctx.get("title") or "Video_Sin_Titulo")

    if target_dir is not None:
        candidate = str(target_dir / f"{stem}.mp4.part")
        if len(candidate) > max_full_path:
            excess = len(candidate) - max_full_path

            # 1. Recortar título primero manteniendo mínimo 15 caracteres
            title_val = working_ctx.get("title", "")
            if title_val and len(title_val) > 15:
                reducible = len(title_val) - 15
                cut = min(excess, reducible)
                working_ctx["title"] = title_val[: len(title_val) - cut].rstrip(". ")
                stem = _substitute_template(tpl, working_ctx)

            # 2. Si aún excede, recortar canal
            candidate = str(target_dir / f"{stem}.mp4.part")
            if len(candidate) > max_full_path and working_ctx.get("channel"):
                excess = len(candidate) - max_full_path
                ch_val = working_ctx["channel"]
                if len(ch_val) > 10:
                    cut = min(excess, len(ch_val) - 10)
                    working_ctx["channel"] = ch_val[: len(ch_val) - cut].rstrip(". ")
                    stem = _substitute_template(tpl, working_ctx)

            # 3. Si aún excede, recortar nombre de playlist
            candidate = str(target_dir / f"{stem}.mp4.part")
            if len(candidate) > max_full_path and working_ctx.get("playlist"):
                excess = len(candidate) - max_full_path
                pl_val = working_ctx["playlist"]
                if len(pl_val) > 10:
                    cut = min(excess, len(pl_val) - 10)
                    working_ctx["playlist"] = pl_val[: len(pl_val) - cut].rstrip(". ")
                    stem = _substitute_template(tpl, working_ctx)

            # 4. Último recurso: truncar stem completo sin pasarse de max_full_path
            candidate = str(target_dir / f"{stem}.mp4.part")
            if len(candidate) > max_full_path:
                excess = len(candidate) - max_full_path
                keep = max(12, len(stem) - excess)
                stem = sanitize_filename(stem[:keep], max_length=keep)

    return stem


def render_preview(template: str) -> Tuple[str, str]:
    """Genera ejemplos realistas en vivo para Video y Audio a partir de la plantilla."""
    sample_video_info = {
        "id": "dQw4w9WgXcQ",
        "title": "Análisis Gran Premio de Mónaco",
        "uploader": "F1",
        "upload_date": "20250518",
        "duration": 754,
        "width": 1920,
        "height": 1080,
        "fps": 60,
        "vcodec": "avc1.64002a",
        "acodec": "mp4a.40.2",
        "playlist_title": "Temporada 2025",
    }
    sample_audio_info = {
        "id": "dQw4w9WgXcQ",
        "title": "Análisis Gran Premio de Mónaco",
        "uploader": "F1",
        "upload_date": "20250518",
        "duration": 754,
        "acodec": "mp3",
        "playlist_title": "Temporada 2025",
    }

    has_ch = "{channel}" in (template or "")
    v_ctx = build_token_context(
        sample_video_info,
        quality_tag="1080p",
        mode="video",
        playlist_title="Temporada 2025",
        playlist_index=1,
        include_channel_in_template=has_ch,
    )
    a_ctx = build_token_context(
        sample_audio_info,
        quality_tag="320k",
        mode="audio",
        audio_format="mp3",
        playlist_title="Temporada 2025",
        playlist_index=1,
        include_channel_in_template=has_ch,
    )

    v_stem = render_filename_stem(template, v_ctx)
    a_stem = render_filename_stem(template, a_ctx)
    return f"{v_stem}.mp4", f"{a_stem}.mp3"

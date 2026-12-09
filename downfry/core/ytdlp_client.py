import re
from typing import Any, Dict, List, Optional, Tuple
import yt_dlp

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def clean_ansi(text: Any) -> str:
    return ANSI_RE.sub("", str(text)).strip()


# Clientes optimizados: default entrega catálogo completo (4K/1080p DASH) y los demás actúan como respaldo anti-bot
CLIENT_FALLBACK_CHAIN: List[List[str]] = [
    ["default"],
    ["android_vr", "web_embedded"],
    ["ios", "web_embedded"],
    ["tv", "web_embedded"],
]


class _SilentYdlLogger:
    """Logger para YoutubeDL que silencia mensajes de depuración/advertencia durante fallbacks."""

    def __init__(self):
        self.messages: List[str] = []

    def debug(self, msg: str):
        pass

    def info(self, msg: str):
        pass

    def warning(self, msg: str):
        pass

    def error(self, msg: str):
        self.messages.append(str(msg))


def get_cookieless_client_args() -> Dict[str, Any]:
    """Argumentos de extractor por defecto para solicitudes sin cookies."""
    return {"youtube": {"player_client": CLIENT_FALLBACK_CHAIN[0]}}


def _clone_extract_opts(base_opts: Dict[str, Any], clients: List[str]) -> Dict[str, Any]:
    opts = dict(base_opts)
    ext_args = dict(opts.get("extractor_args") or {})
    yt_args = dict(ext_args.get("youtube") or {})
    yt_args.setdefault("lang", ["es"])
    if clients != ["default"]:
        yt_args["player_client"] = clients
    else:
        yt_args.pop("player_client", None)
    ext_args["youtube"] = yt_args
    opts["extractor_args"] = ext_args
    opts["logger"] = _SilentYdlLogger()
    return opts


def _has_hd_or_dash_formats(info: Dict[str, Any]) -> bool:
    """Verifica si los formatos incluyen resolución HD (>=720p) o streams DASH de video separados."""
    for fmt in info.get("formats") or []:
        if not isinstance(fmt, dict):
            continue
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        width = fmt.get("width") or 0
        height = fmt.get("height") or 0
        try:
            eff_res = min(int(width), int(height)) if (width and height) else int(height or width or 0)
        except (ValueError, TypeError):
            eff_res = 0
        if eff_res >= 720:
            return True
        if vcodec and vcodec != "none" and (not acodec or acodec == "none"):
            return True
    return False


def extract_with_fallback(
    url: str,
    base_opts: Dict[str, Any],
    require_formats: bool = False,
    preferred_client: Optional[List[str]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[Exception]]:
    """Extrae metadatos con yt-dlp recorriendo CLIENT_FALLBACK_CHAIN sin duplicar lógica."""
    chain = list(CLIENT_FALLBACK_CHAIN)
    if preferred_client and preferred_client in chain:
        chain.remove(preferred_client)
        chain.insert(0, preferred_client)

    last_err: Optional[Exception] = None
    fallback_cand: Optional[Dict[str, Any]] = None
    for clients in chain:
        try_opts = _clone_extract_opts(base_opts, clients)
        try:
            with yt_dlp.YoutubeDL(try_opts) as ydl:
                cand = ydl.extract_info(url, download=False)
            if cand and (not require_formats or cand.get("formats") or cand.get("url")):
                cand["_working_client"] = clients
                if not require_formats or _has_hd_or_dash_formats(cand):
                    return cand, None
                if fallback_cand is None:
                    fallback_cand = cand
        except Exception as exc:
            last_err = exc
            continue

    if fallback_cand is not None:
        return fallback_cand, None

    return None, last_err

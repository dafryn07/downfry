import re
from typing import Any, Dict, List, Optional, Tuple
import yt_dlp

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def clean_ansi(text: Any) -> str:
    return ANSI_RE.sub("", str(text)).strip()


# Clientes optimizados inmunes al bloqueo anti-bot sin cookies y con soporte completo DASH (1080p, 4K, etc.)
CLIENT_FALLBACK_CHAIN: List[List[str]] = [
    ["android_vr", "web_embedded"],
    ["ios", "web_embedded"],
    ["tv", "web_embedded"],
    ["default"],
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
    for clients in chain:
        try_opts = _clone_extract_opts(base_opts, clients)
        try:
            with yt_dlp.YoutubeDL(try_opts) as ydl:
                cand = ydl.extract_info(url, download=False)
            if cand and (not require_formats or cand.get("formats") or cand.get("url")):
                cand["_working_client"] = clients
                return cand, None
        except Exception as exc:
            last_err = exc
            continue

    return None, last_err

# -*- coding: utf-8 -*-
"""
Text, label, URL, and error sanitization helpers (pure Python, no xbmc* imports).

Protects Kodi's UI and logs from:
1. Broken emoji/glyph tofu boxes on standard Kodi fonts (Estuary/CoreELEC).
2. Kodi label markup / $INFO[...] injection from untrusted third-party JSON.
3. Sensitive tokens/API keys leaking into logs or user-facing error dialogs.
"""
import re
from urllib.parse import urlsplit, urlunsplit

# Kodi label formatting tags and skin info labels neutralized by escape_label().
_LABEL_TAG_RE = re.compile(
    r"\[/?(?:B|I|COLOR[^\]]*|CR|UPPERCASE|LOWERCASE|CAPITALIZE|LIGHT|TABS)\]",
    re.IGNORECASE,
)
_LABEL_INFO_RE = re.compile(
    r"\$(INFO|LOCALIZE|VAR|ESCINFO|ESCVAR|ADDON|NUMBER)\[",
    re.IGNORECASE,
)

# BMP symbols/dingbats + zero-width chars + variation selector-16 + all astral plane (>= U+10000).
_JUNK_RE = re.compile(
    "["
    "\u200b-\u200d"
    "\u2600-\u27bf"
    "\ufe0f"
    "\U00010000-\U0010ffff"
    "]"
)
_WHITESPACE_RE = re.compile(r"\s+")
_MAX_TEXT_LEN = 4000


def escape_label(text):
    """Strip Kodi ListItem/skin label markup and $INFO[...] expressions from untrusted text."""
    if not isinstance(text, str):
        return "" if text is None else str(text)
    if len(text) > _MAX_TEXT_LEN:
        text = text[:_MAX_TEXT_LEN]
    while True:
        cleaned = _LABEL_TAG_RE.sub("", text)
        cleaned = _LABEL_INFO_RE.sub(lambda m: m.group(0)[1:], cleaned)
        if cleaned == text:
            return cleaned
        text = cleaned


def clean_text(text, max_len=_MAX_TEXT_LEN):
    """Strip emojis/unsupported glyphs Kodi fonts cannot render and collapse whitespace."""
    if not isinstance(text, str):
        return "" if text is None else str(text)
    if len(text) > max_len:
        text = text[:max_len]
    cleaned = _JUNK_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def clean_label(text, max_len=_MAX_TEXT_LEN):
    """Strip both unsupported emojis/glyphs and Kodi markup injection from external text."""
    return escape_label(clean_text(text, max_len=max_len))


def safe_url_for_log(url):
    """Return 'scheme://host[:port]' for logging without leaking query tokens, keys, or userinfo."""
    if not url or not isinstance(url, str):
        return "<invalid-url>"
    try:
        parts = urlsplit(url.strip())
        hostname = parts.hostname
        if not parts.scheme or not hostname:
            return "<invalid-url>"
        host = f"[{hostname}]" if ":" in hostname else hostname
        try:
            port = parts.port
        except ValueError:
            return "<invalid-url>"
        netloc = f"{host}:{port}" if port is not None else host
        return f"{parts.scheme.lower()}://{netloc}"
    except Exception:
        return "<invalid-url>"


def validate_http_url(url):
    """Validate and normalize an http(s) URL, rejecting credentials and fragments."""
    if not url or not isinstance(url, str):
        raise ValueError("URL vacia o invalida")
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError("Esquema de URL no soportado")
    if parts.username or parts.password:
        raise ValueError("La URL no debe contener credenciales")
    if parts.fragment:
        raise ValueError("La URL no debe contener fragmentos")
    hostname = parts.hostname
    if not hostname:
        raise ValueError("La URL no tiene host")
    port = parts.port
    host = f"[{hostname.lower()}]" if ":" in hostname else hostname.lower()
    netloc = f"{host}:{port}" if port is not None else host
    return urlunsplit((scheme, netloc, parts.path, parts.query, ""))


def sanitize_user_error(exc, fallback="Error de conexion. Intentalo de nuevo."):
    """Turn an internal exception into a short, safe Spanish message without raw traces or URLs."""
    if exc is None:
        return fallback
    name = type(exc).__name__.lower()
    msg = str(exc).lower()

    if "timeout" in name or "timed out" in msg:
        return "Tiempo de espera agotado al conectar con el servidor."
    if "ssl" in name or "certificate" in msg:
        return "Error de certificado seguro (HTTPS) al conectar."
    if "401" in msg or "403" in msg or "unauthorized" in msg or "forbidden" in msg:
        return "Acceso denegado. Revisa tu clave o sesion en Ajustes."
    if "404" in msg:
        return "Recurso no encontrado en el proveedor."
    if "connection" in name or "name or service not known" in msg or "nodename" in msg or "refused" in msg:
        return "No se pudo conectar con el servicio. Comprueba tu red."
    if "json" in name or "decode" in msg:
        return "Respuesta invalida del proveedor."
    return fallback

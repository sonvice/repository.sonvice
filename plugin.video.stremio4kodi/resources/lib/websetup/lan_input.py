# -*- coding: utf-8 -*-
"""
Ephemereal LAN QR text input helper for 10-foot Kodi UX.

Allows pasting long Stremio manifest URLs or typing search queries from a
mobile phone over the local Wi-Fi network without typing with a TV remote.
"""
import hmac
import html
import json
import os
import secrets
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import xbmcgui

from resources.lib import compat
from resources.lib.logger import log
from resources.lib.textutil import clean_text
from resources.lib.websetup.qr import generate_qr_png
from resources.lib.websetup.server import lan_ip

MAX_BODY_BYTES = 16 * 1024
MAX_AUTH_FAILURES = 20


def _build_html(title, prompt_label, placeholder, initial, token):
    safe_title = html.escape(clean_text(title) or "Enviar texto a Kodi")
    safe_prompt = html.escape(clean_text(prompt_label) or "Introduce el texto o URL y pulsa Enviar:")
    safe_ph = html.escape(clean_text(placeholder))
    safe_val = html.escape(initial or "")
    safe_tok = html.escape(token)
    return (
        "<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{safe_title}</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#11161d;color:#eef2f7;"
        "margin:0;padding:24px;display:flex;justify-content:center;}"
        ".card{width:100%;max-width:480px;background:#1a222d;border:1px solid #2b3848;"
        "border-radius:14px;padding:22px;box-sizing:border-box;}"
        "h1{font-size:1.2rem;margin:0 0 8px 0;color:#7dd3fc;}"
        "p{font-size:.95rem;color:#b8c4d4;margin:0 0 16px 0;}"
        "input[type=text]{width:100%;padding:12px;font-size:1rem;border-radius:10px;"
        "border:1px solid #38495e;background:#0e1319;color:#fff;box-sizing:border-box;}"
        "button{margin-top:14px;width:100%;padding:12px;font-size:1rem;font-weight:600;"
        "border:0;border-radius:10px;background:#0ea5e9;color:#fff;cursor:pointer;}"
        ".ok{margin-top:14px;padding:12px;border-radius:10px;background:#123828;color:#6ee7b7;display:none;}"
        "</style></head><body><div class='card'>"
        f"<h1>{safe_title}</h1><p>{safe_prompt}</p>"
        f"<form id='f'><input id='t' type='text' value='{safe_val}' placeholder='{safe_ph}' autofocus required>"
        "<button type='submit'>Enviar a Kodi</button></form>"
        "<div id='ok' class='ok'>Enviado correctamente a Kodi. Puedes cerrar esta ventana.</div>"
        "</div><script>"
        f"const tok={json.dumps(safe_tok)};"
        "document.getElementById('f').addEventListener('submit', async (e)=>{"
        "e.preventDefault();const v=document.getElementById('t').value.trim();if(!v)return;"
        "const r=await fetch('/submit?k='+encodeURIComponent(tok),"
        "{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:v})});"
        "if(r.ok){document.getElementById('ok').style.display='block';}});"
        "</script></body></html>"
    ).encode("utf-8")


class _LanInputHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _check_token(self):
        if self.server.auth_failures >= MAX_AUTH_FAILURES:
            self.send_error(403, "Locked")
            return False
        qs = parse_qs(urlsplit(self.path).query)
        provided = qs.get("k", [""])[0]
        if not hmac.compare_digest(provided, self.server.session_token):
            self.server.auth_failures += 1
            self.send_error(403, "Forbidden")
            return False
        return True

    def do_GET(self):
        if not self._check_token():
            return
        body = _build_html(
            self.server.title,
            self.server.prompt_label,
            self.server.placeholder,
            self.server.initial,
            self.server.session_token,
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self._check_token():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400, "Invalid Content-Length")
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self.send_error(413, "Payload size invalid")
            return

        raw = self.rfile.read(length)
        text = ""
        try:
            payload = json.loads(raw.decode("utf-8"))
            text = str(payload.get("text", "")).strip()
        except Exception:
            form = parse_qs(raw.decode("utf-8", errors="ignore"))
            text = str(form.get("text", [""])[0]).strip()

        if not text:
            self.send_error(400, "Empty text")
            return

        self.server.submitted_text = text
        self.server.is_saved = True
        owner = getattr(self.server, "owner", None)
        if owner is not None:
            owner._submitted_text = text
            owner._is_saved = True
        self.server.done_event.set()

        resp = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


class LanInputServer:
    """Short-lived localhost/LAN HTTP server to capture a single string from mobile."""

    def __init__(self, title="", prompt_label="", placeholder="", initial=""):
        self.title = title
        self.prompt_label = prompt_label
        self.placeholder = placeholder
        self.initial = initial
        self.session_token = secrets.token_urlsafe(12)
        self.httpd = None
        self._thread = None
        self.port = 0
        self.host = lan_ip()
        self._submitted_text = None
        self._is_saved = False

    @property
    def is_saved(self):
        return bool(self._is_saved or (self.httpd and self.httpd.is_saved))

    @property
    def submitted_text(self):
        if self._submitted_text is not None:
            return self._submitted_text
        return self.httpd.submitted_text if self.httpd else None

    @property
    def client_connected(self):
        return bool(self.is_saved or (self.httpd and self.httpd.auth_failures == 0 and self.httpd.is_saved))

    def start(self):
        self.httpd = ThreadingHTTPServer(("0.0.0.0", 0), _LanInputHandler)
        self.httpd.owner = self
        self.httpd.session_token = self.session_token
        self.httpd.title = self.title
        self.httpd.prompt_label = self.prompt_label
        self.httpd.placeholder = self.placeholder
        self.httpd.initial = self.initial
        self.httpd.auth_failures = 0
        self.httpd.submitted_text = None
        self.httpd.is_saved = False
        self.httpd.done_event = threading.Event()
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="s4k-lan-input", daemon=True)
        self._thread.start()
        return self.get_url()

    def get_url(self):
        return f"http://{self.host}:{self.port}/?k={self.session_token}"

    def wait(self, timeout=None):
        if not self.httpd:
            return False
        return self.httpd.done_event.wait(timeout=timeout)

    def stop(self):
        httpd = self.httpd
        if httpd is not None:
            if httpd.submitted_text is not None:
                self._submitted_text = httpd.submitted_text
            if httpd.is_saved:
                self._is_saved = True
            self.httpd = None
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass


def prompt_text_via_qr(title, prompt_label="", placeholder="", initial="", timeout=300):
    """Display a QR code and wait for text submitted from a phone on the LAN."""
    host = lan_ip()
    if host.startswith("127."):
        xbmcgui.Dialog().ok(
            clean_text(title) or "Entrada QR",
            "Este dispositivo no esta conectado a una red Wi-Fi o LAN.\n"
            "Conectalo a la misma red que tu movil e intentalo de nuevo.",
        )
        return None

    server = LanInputServer(
        title=title,
        prompt_label=prompt_label,
        placeholder=placeholder,
        initial=initial,
    )
    try:
        setup_url = server.start()
    except Exception as e:
        log(f"LanInputServer error: {e}", level="error")
        xbmcgui.Dialog().ok("Error de red local", "No se pudo abrir el puerto para el QR.")
        return None

    qr_path = ""
    try:
        profile_dir = compat.addon_profile_dir()
        fd, qr_path = tempfile.mkstemp(prefix="qr_input_", suffix=".png", dir=profile_dir)
        os.close(fd)
        generate_qr_png(setup_url, qr_path, box_size=8, border=3)
    except Exception as e:
        log(f"QR generation error: {e}", level="warning")
        qr_path = ""

    dlg = None
    try:
        try:
            from resources.lib.websetup.dialog import QRSetupWindow

            dlg = QRSetupWindow(
                "stremio4kodi_qr_setup.xml",
                compat.addon_path(),
                "Default",
                "1080i",
                qr_path=qr_path,
                setup_url=setup_url,
                server=server,
            )
            dlg.show()
            deadline = time.monotonic() + max(10, int(timeout))
            while not dlg.cancelled and not server.is_saved and time.monotonic() < deadline:
                if compat.wait_for_abort(0.25):
                    break
        except Exception:
            prog = xbmcgui.DialogProgress()
            prog.create(
                clean_text(title) or "Enviar desde el movil",
                f"Abre en tu movil:\n{setup_url}\nEsperando texto...",
            )
            try:
                deadline = time.monotonic() + max(10, int(timeout))
                while not server.is_saved and time.monotonic() < deadline:
                    if prog.iscanceled() or compat.wait_for_abort(0.25):
                        break
            finally:
                prog.close()
    finally:
        result_text = server.submitted_text
        if dlg is not None:
            try:
                dlg.close()
            except Exception:
                pass
        server.stop()
        if qr_path and os.path.exists(qr_path):
            try:
                os.remove(qr_path)
            except Exception:
                pass

    if result_text:
        compat.wait_for_abort(0.15)
    return result_text

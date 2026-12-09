# -*- coding: utf-8 -*-
"""Telegram transport and bounded delivery of Cloud error records."""

import os
import time
import uuid
import mimetypes
import collections
import threading
import tempfile
import queue
import urllib.request
import urllib.parse

from lib import log_utils
from lib import device_utils
from lib import crypto_utils
from lib import log_records


# ------------------------------
# Constantes (preferente: constants.py)
# ------------------------------
from lib.constants import TG_TOKEN_B64, TG_CHATID


# ------------------------------
# Credenciales (token cifrado)
# ------------------------------
def _tg_get_plain_credentials():
    """
    Devuelve (bot_token:str, chat_id:str) o ("","") si no hay credenciales.
    """
    try:
        if not TG_TOKEN_B64 or not TG_CHATID:
            return "", ""

        key = device_utils.get_key_from_authorized_keys()
        if not key:
            return "", ""

        token_bytes = crypto_utils.decrypt(TG_TOKEN_B64, key)
        if not token_bytes:
            return "", ""

        if isinstance(token_bytes, str):
            token_bytes = token_bytes.encode("utf-8", "replace")

        token = token_bytes.decode("utf-8", errors="ignore").strip()
        chat_id = str(TG_CHATID).strip()
        if not token or not chat_id:
            return "", ""

        return token, chat_id

    except Exception:
        return "", ""


# ------------------------------
# Multipart helpers (document upload)
# ------------------------------
def _multipart_formdata(fields, files):
    """
    fields: dict[str,str]
    files: list of tuples: (fieldname, filename, content_bytes, content_type)
    """
    boundary = "----KodiELECFormBoundary" + uuid.uuid4().hex
    body = bytearray()

    def add_line(s):
        body.extend(s.encode("utf-8"))

    for k, v in (fields or {}).items():
        add_line("--{}\r\n".format(boundary))
        add_line('Content-Disposition: form-data; name="{}"\r\n\r\n'.format(k))
        add_line(str(v))
        add_line("\r\n")

    for (fieldname, filename, content, content_type) in (files or []):
        add_line("--{}\r\n".format(boundary))
        add_line(
            'Content-Disposition: form-data; name="{}"; filename="{}"\r\n'.format(
                fieldname, filename
            )
        )
        add_line("Content-Type: {}\r\n\r\n".format(content_type or "application/octet-stream"))
        body.extend(content or b"")
        add_line("\r\n")

    add_line("--{}--\r\n".format(boundary))
    return boundary, bytes(body)


# ------------------------------
# Telegram API: sendMessage + sendDocument
# ------------------------------
def telegram_send_message_encrypted(text, timeout=10.0):
    """
    Envía un mensaje usando token cifrado (ZIP original style).
    """
    try:
        bot_token, chat_id = _tg_get_plain_credentials()
        if not bot_token or not chat_id:
            return False

        url = "https://api.telegram.org/bot{}/sendMessage".format(bot_token)
        data = urllib.parse.urlencode({
            "chat_id": str(chat_id),
            "text": text,
            "disable_web_page_preview": "true",
        }).encode("utf-8")

        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=float(timeout)) as r:
            status = getattr(r, "status", 0) or 0
            return 200 <= int(status) < 300

    except Exception:
        return False


def telegram_send_document_encrypted(file_path, filename, caption="", timeout=20.0):
    """
    Adjunta un fichero como documento (multipart/form-data) usando token cifrado.
    """
    try:
        bot_token, chat_id = _tg_get_plain_credentials()
        if not bot_token or not chat_id:
            return False

        if not os.path.exists(file_path):
            return False

        with open(file_path, "rb") as f:
            content = f.read() or b""

        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        url = "https://api.telegram.org/bot{}/sendDocument".format(bot_token)

        fields = {
            "chat_id": str(chat_id),
        }
        if caption:
            fields["caption"] = caption

        boundary, body = _multipart_formdata(
            fields=fields,
            files=[("document", filename, content, ctype)],
        )

        headers = {
            "Content-Type": "multipart/form-data; boundary={}".format(boundary),
            "Content-Length": str(len(body)),
        }

        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=float(timeout)) as r:
            status = getattr(r, "status", 0) or 0
            return 200 <= int(status) < 300

    except Exception:
        return False


# This interval is independent of task cooldown and does not change task retries.
_REPEAT_SECONDS = 3600
_GROUP_SECONDS = 2
_MAX_PENDING = 32
_MAX_CAUSES = 128
_MAX_BATCH = 8


def _send_records(records, snapshot, context, filename="service.log"):
    lines = ["Cloud masQelec · Error", log_records.sanitize(context, 180)]
    for event in records:
        lines.append(f"{event.timestamp} · {event.module} · ERROR: {event.message}")
    summary = "\n".join(line for line in lines if line)
    ok_msg = telegram_send_message_encrypted(summary)
    ok_doc = telegram_send_document_encrypted(snapshot, filename, caption="Registro de Cloud adjunto")
    return bool(ok_msg and ok_doc)


class ErrorAlerts:
    """One bounded queue and daemon for the current Cloud service session."""

    def __init__(self, context):
        self.context = context
        self._queue = queue.Queue(maxsize=_MAX_PENDING)
        self._causes = collections.OrderedDict()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cloud-telegram", daemon=True)
        self.dropped = 0

    def start(self):
        self._thread.start()

    def close(self):
        self._stop.set()

    def offer(self, event, incident=None):
        if event.level != "ERROR" or event.module == "TELEGRAM" or self._stop.is_set():
            return
        key = (event.module, incident, event.message)
        now = time.monotonic()
        with self._lock:
            if key in self._causes and now - self._causes[key] < _REPEAT_SECONDS:
                return
            try:
                self._queue.put_nowait(event)
            except queue.Full:
                self.dropped += 1
                return
            self._causes[key] = now
            self._causes.move_to_end(key)
            if len(self._causes) > _MAX_CAUSES:
                self._causes.popitem(last=False)

    def resolve(self, module, incident):
        with self._lock:
            for key in list(self._causes):
                if key[:2] == (module, incident):
                    del self._causes[key]

    def _run(self):
        while not self._stop.is_set() or not self._queue.empty():
            try:
                first = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            self._stop.wait(_GROUP_SECONDS)
            records = [first]
            while len(records) < _MAX_BATCH:
                try:
                    records.append(self._queue.get_nowait())
                except queue.Empty:
                    break
            self._deliver(records)

    def _deliver(self, records):
        snapshot = None
        try:
            snapshot = log_utils.create_log_snapshot(alert_records=records)
            sent = snapshot is not None and _send_records(records, snapshot, self.context)
            if sent:
                log_utils.write_log("Alerta con registro enviado.", module="TELEGRAM")
            else:
                log_utils.write_log("No se pudo completar el envío de la alerta.", "WARNING", module="TELEGRAM")
        except Exception:
            log_utils.exception("No se pudo preparar la alerta.", level="WARNING", module="TELEGRAM")
        finally:
            if snapshot is not None:
                try:
                    os.unlink(snapshot)
                except OSError:
                    pass
            with self._lock:
                dropped, self.dropped = self.dropped, 0
            if dropped:
                log_utils.write_log(f"Cola llena: {dropped} errores conservados solo en el registro.",
                                    "WARNING", module="TELEGRAM")


def telegram_send_log_with_summary_if_problem(
    log_path, filename, network_info_text, max_problem_lines=30,
):
    """Compatibility entry point for callers with pre-2.3.28 logs."""
    if max_problem_lines < 1:
        return False
    snapshot = None
    try:
        # Limits and sanitization apply even to input from an older release.
        lines = log_utils._log_lines(log_path)
        records = [log_records.parse(line) for line in lines]
        errors = [event for event in records if event is not None and event.level == "ERROR"]
        if not errors:
            return False
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".log", delete=False) as target:
            snapshot = target.name
            target.write("\n".join(lines) + "\n")
        return _send_records(errors[-min(max_problem_lines, _MAX_BATCH):], snapshot,
                             "", "service.log")
    except (OSError, ValueError):
        return False
    finally:
        if snapshot is not None:
            try:
                os.unlink(snapshot)
            except OSError:
                pass

# -*- coding: utf-8 -*-
"""
service.py — Flujo por fases + control de hilos (Kodi 20/21 Omega compatible)

Fase 1: reconciliación de almacenamiento en trabajador independiente.
Fase 2 (secuencial): mantenimiento inicial de biblioteca y configuracion
Tareas periódicas:
  - Firmware: gestion exclusiva del director Cloud.
  - UpdateLibrary (silencioso) cada X horas si inactivo, con red y montajes OK.
  - CleanLibrary  (silencioso) cada Y horas si inactivo, con red y montajes OK.

Parada limpia: xbmc.Monitor.waitForAbort()
"""
import os
from pathlib import Path
import errno
import sys
import subprocess
import threading
import traceback
import json
import time

import xbmc
import xbmcgui

import urllib.request
import urllib.parse

# Resolver cloud antes de importar consumidores.
from lib import constants
from lib import cloud_version_routes as cloud_routes
try:
    cloud_routes.initialize_runtime_route(
        constants,
        getattr(xbmc, "executeJSONRPC", None),
    )
except cloud_routes.CloudVersionError as exc:
    from lib import early_log, log_records

    event = log_records.record(f"Inicio bloqueado: {exc}", "ERROR", "CLOUD")
    xbmc.log(f"[Cloud masQelec] [{event.module}] {event.message}", xbmc.LOGERROR)
    early_log.emit(event.message, event.level, module=event.module, journal=False)
    raise SystemExit(1)

from lib import fuse_probe, quiesce, storage_observation, storage_retry
from lib import backend_owner, cloud_daemon, persistent_scheduler
from lib import log_utils
from lib import jsonrpc_utils
from lib import rclone_utils
from lib.cloud_storage import storage_layout_gate, prepare_cloud_storage, start_cloud_storage
from lib import firmware_service, pvr_monitor
from lib.update_pvr import update_pvr
from lib.jsonrpc_utils import get_library_stats, get_installed_addons_filtered, format_addons_for_log
from lib.fix_settings import fix_skin_home_menu_visibility_and_reload
from lib import utils
from lib import device_utils
from lib import telegram_utils
from lib import tvheadend_platform
from lib import core_catalog
from lib import rclone_token_sync
from lib import rclone_two_mount_rollout
from lib import rclone_two_mount_health
from lib import rclone_two_mount_startup_stage
from lib import rclone_two_mount_boot_guard
from lib import rclone_two_mount_autostart
from lib import rclone_two_mount_writer_fence
from lib import rclone_two_mount_master_runtime
from lib import rclone_two_mount_client_worker
from lib import rclone_two_mount_kodi_idle

# ---- Config constante ----
SLEEP_INTERVAL_SECS = 10
RETRY_BACKOFF_SECS = 30
CHECK_TICK_SECS    = 60  # cada cuánto evaluar condiciones

REQUIRED_RCLONE_MOUNTS = [
    ("users_library_1:tvshows", "/storage/.mnt/tvshows/1"),
    ("users_library_1:movies",  "/storage/.mnt/videos/1"),
    ("users_library_2:tvshows", "/storage/.mnt/tvshows/2"),
    ("users_library_2:movies",  "/storage/.mnt/videos/2"),
]

LIST_TIMEOUT = 2.0  # segundos

LOG_FILE = log_utils.LOG_FILE

# ---- Estado global de planificación ----
_schedule = None
_backend = backend_owner.ADDON
_backend_mount_recheck = None
_clean_pending    = False
_clean_probe_context = None
_clean_storage_failures = 0
_clean_sample_start = {"movies": 0, "episodes": 0}
_last_pvr_convergence = None
_PVR_RETRY_SECS = 300
_last_iptv_limit_attempt_ts = None
_pvr_startup_finished_ts = None

_LIBRARY_LOCK = threading.Lock()
_PVR_LOCK     = threading.Lock()

# ---------- Circuit breaker / cooldown por tarea ----------
_TASK_FAILS = {"pvr": 0, "update": 0, "clean": 0}
_TASK_COOLDOWN_UNTIL = {"pvr": 0.0, "update": 0.0, "clean": 0.0}

_TASK_FAIL_THRESHOLD = 3          # fallos consecutivos antes de enfriar
_TASK_COOLDOWN_SECS  = 60 * 60    # 60 min de enfriamiento
_TASK_MODULE = {"pvr": "PVR", "update": "LIBRARY", "clean": "LIBRARY"}

def _task_is_in_cooldown(name: str) -> bool:
    until = float(_TASK_COOLDOWN_UNTIL.get(name, 0.0) or 0.0)
    return time.time() < until

def _task_mark_success(name: str):
    _TASK_FAILS[name] = 0
    _TASK_COOLDOWN_UNTIL[name] = 0.0
    log_utils.resolved(_TASK_MODULE[name], name)

def _task_mark_failure(name: str, where: str, exc_text: str, *, log_error=True):
    _TASK_FAILS[name] = int(_TASK_FAILS.get(name, 0) or 0) + 1
    fails = _TASK_FAILS[name]
    reason = exc_text.rstrip().splitlines()[-1] if exc_text.strip() else "sin detalle"
    if log_error:
        log_utils.write_log(f"{where}: {reason}", "ERROR", module=_TASK_MODULE[name], incident=name)
    if exc_text:
        log_utils.write_log(exc_text, "DEBUG", module=_TASK_MODULE[name])

    if fails >= _TASK_FAIL_THRESHOLD:
        _TASK_COOLDOWN_UNTIL[name] = time.time() + _TASK_COOLDOWN_SECS
        log(
            f"Tarea '{name}' entra en cooldown {int(_TASK_COOLDOWN_SECS/60)} min tras {fails} fallos consecutivos.",
            "WARNING",
            module="CLOUD",
        )

def _log_metrics_snapshot() -> None:
    """Vuelca un resumen corto de métricas (sin spam)."""
    try:
        tasks = ["cloud_storage", "updater", "catalog", "library", "pvr", "clean"]
        parts = []
        for t in tasks:
            m = utils.metrics_get(t)
            if not m:
                continue
            lr = m.get("last_result")
            dt = m.get("last_duration_sec")
            ts = m.get("last_run_ts")
            if ts:
                ago = int(time.time() - int(ts))
                parts.append(f"{t}={lr} ({ago}s, {dt:.1f}s)" if isinstance(dt,(int,float)) else f"{t}={lr} ({ago}s)")
            else:
                parts.append(f"{t}={lr}")
        if parts:
            log_utils.write_log("Estado tareas: " + " | ".join(parts), "DEBUG", module="CLOUD")
    except Exception:
        return

class StoppableWorker(threading.Thread):
    """Hilo que ejecuta una función y respeta abortRequested()."""
    def __init__(self, name, target, monitor, interval=0, run_once=False, on_close=None, on_stop=None):
        super().__init__(name=name, daemon=True)
        self._target_fn = target
        self._on_close = on_close
        self._on_stop = on_stop
        self._monitor   = monitor
        self._interval  = max(0, int(interval))
        self._run_once  = bool(run_once)
        self.first_tick_done = threading.Event()
        self._stop_requested = threading.Event()

    def stop(self):
        self._stop_requested.set()
        if self._on_stop is not None:
            self._on_stop()

    def _wait(self, seconds):
        deadline = time.monotonic() + seconds
        while not self._monitor.abortRequested():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if self._stop_requested.wait(min(remaining, 0.25)):
                break
        return True

    def run(self):
        log(
            f"Hilo '{self.name}' iniciado "
            f"(run_once={self._run_once}, intervalo={self._interval}s)",
            "DEBUG",
            module="CLOUD",
        )
        try:
            while not self._stop_requested.is_set() and not self._monitor.abortRequested():
                try:
                    try:
                        quiesce.run(self._target_fn, lambda: self._stop_requested.is_set()
                                     or self._monitor.abortRequested(), worker=self.name)
                    finally:
                        self.first_tick_done.set()
                except Exception:
                    log_utils.exception(f"Falló el trabajador {self.name}.", module="CLOUD")
                    if self._wait(RETRY_BACKOFF_SECS):
                        break

                if self._run_once:
                    break

                if self._interval > 0 and self._wait(self._interval):
                    break
        finally:
            if self._on_close is not None:
                self._on_close()
            log(f"Hilo '{self.name}' finalizado", "DEBUG", module="CLOUD")

def log(msg, level="INFO", *, module="CLOUD"):
    log_utils.write_log(msg, level, module=module)

def view_log():
    """Abre el log en un cuadro de texto."""
    if not os.path.exists(LOG_FILE):
        xbmcgui.Dialog().ok(utils.ADDON_NAME, "No hay log disponible")
        return
    try:
        contenido = log_utils.read_log_preview()
        xbmcgui.Dialog().textviewer(utils.addon.getLocalizedString(30007), contenido)
    except Exception as e:
        xbmcgui.Dialog().ok(utils.ADDON_NAME, f"Error al abrir log: {e}")

# ---------- Lectura segura de ajustes ----------
def _get_bool_setting(key: str, default: bool) -> bool:
    fn = getattr(utils, "get_bool", None)
    if callable(fn):
        try:
            return bool(fn(key, default))
        except Exception as e:
            log_utils.write_log(f"Excepción ignorada en service.py: {e}", "DEBUG", module="CLOUD")
    try:
        import xbmcaddon
        addon = xbmcaddon.Addon()
        return addon.getSettingBool(key)
    except Exception:
        return default

def _get_int_setting(key: str, default: int) -> int:
    fn = getattr(utils, "get_int", None)
    if callable(fn):
        try:
            return int(fn(key, default))
        except Exception as e:
            log_utils.write_log(f"Excepción ignorada en service.py: {e}", "DEBUG", module="CLOUD")
    try:
        import xbmcaddon
        addon = xbmcaddon.Addon()
        val = addon.getSetting(key)
        return int(val) if str(val).isdigit() else default
    except Exception:
        return default

def _hours_to_secs(h: int) -> int:
    try:
        h = max(0, int(h))
    except Exception:
        h = 0
    return h * 3600

def _load_pvr_prefs() -> dict:
    return {
        "update_enabled":      _get_bool_setting("pvr_update_enabled", True),
        "update_period_hours": max(0, _get_int_setting("pvr_update_period_hours", 12)),
    }

def _load_library_prefs() -> dict:
    """
    Ajustes relevantes (con defaults):
      - update_library (bool maestro)
      - lib_update_on_start (bool)
      - lib_update_period_hours (0–24)
      - lib_clean_enabled (bool)
      - lib_clean_period_hours (0–24)
    """
    return {
        "update_enabled":       _get_bool_setting("update_library", True),
        "update_on_start":      _get_bool_setting("lib_update_on_start", True),
        "update_period_hours":  max(0, _get_int_setting("lib_update_period_hours", 6)),
        "clean_enabled":        _get_bool_setting("lib_clean_enabled", True),
        "clean_period_hours":   max(0, _get_int_setting("lib_clean_period_hours", 12)),
    }

def _safe_listdir(path: str, timeout: float = LIST_TIMEOUT):
    return fuse_probe.run({"action": "list", "path": path}, timeout)


def _unescape_mount(s: str) -> str:
    """
    /proc/mounts escapa algunos caracteres (espacio, tab, newline, backslash).
    """
    if not isinstance(s, str):
        return s
    return (
        s.replace("\\040", " ")
         .replace("\\011", "\t")
         .replace("\\012", "\n")
         .replace("\\134", "\\")
    )

def _two_mounts_ready() -> bool:
    """Valida la nueva arquitectura sin exigir 4 FUSE en rutas legacy."""
    try:
        with open("/proc/self/mountinfo", "r", encoding="utf-8") as stream:
            entries = stream.read(1024 * 1024 + 1)
        if len(entries) > 1024 * 1024:
            return False
        if not rclone_two_mount_health.check_two_fuse_four_bind(entries):
            issue = rclone_two_mount_health.explain_two_mount_failure(entries)
            log_utils.state("rclone-mounts", "Topología de almacenamiento incompleta. " + issue,
                            "WARNING", module="RCLONE")
            return False
        log_utils.state("rclone-mounts", "Topología de montajes verificada: 2 FUSE y 4 bind.",
                        module="RCLONE")
        # MASTER/CLIENTES: no enumerar OneDrive para comprobar montaje.
        # check_two_fuse_four_bind valida las seis entradas y fsroot exacto
        # usando solo información del kernel, sin os.listdir/FUSE I/O.
        return True
    except Exception:
        log("_two_mounts_ready: fallo leyendo mountinfo", "WARNING", module="RCLONE")
        return False


def _mounts_ready() -> bool:
    """
    Verifica las rutas rclone usando la tabla de montajes del kernel.

    No hace os.listdir/stat sobre OneDrive: en CLIENTES la biblioteca usa
    los STRM locales y los remotos sólo se leen al reproducir. Mountinfo
    acredita estructura montada, NO salud de red ni contenido disponible.
    """
    if rclone_two_mount_boot_guard.recovery_required(
            feature_allowed=getattr(
                constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED", False)):
        log("_mounts_ready: transición interrumpida; escaneo remoto/local bloqueado",
            "ERROR", module="RCLONE")
        return False
    mode = rclone_two_mount_rollout.mode(
        getattr(constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED", False)
    )
    if mode == "unsafe":
        log("_mounts_ready: marcador de migración inválido o no autorizado",
            "ERROR", module="RCLONE")
        return False
    if mode == "active":
        return _two_mounts_ready()

    try:
        try:
            with open("/proc/mounts", "r") as f:
                lines = f.readlines()
        except Exception as e:
            log_utils.exception("No se pudo leer el estado de los montajes.", module="RCLONE")
            return False

        rclone_mounts = []
        for line in lines:
            if "fuse.rclone" not in line:
                continue
            parts = line.split()
            if len(parts) < 3:
                continue

            src = _unescape_mount(parts[0])
            target = _unescape_mount(parts[1])
            fstype = parts[2]

            if fstype == "fuse.rclone":
                rclone_mounts.append((src, target))

        if not rclone_mounts:
            log_utils.state("rclone-mounts", "No hay montajes FUSE activos.", "WARNING", module="RCLONE")
            return False

        required_targets = {t for _, t in REQUIRED_RCLONE_MOUNTS}
        mounted_targets  = {t for _, t in rclone_mounts}

        missing = required_targets - mounted_targets
        if missing:
            mount_names = ("series de la cuenta 1", "películas de la cuenta 1",
                           "series de la cuenta 2", "películas de la cuenta 2")
            labels = [label for label, (_, target) in zip(mount_names, REQUIRED_RCLONE_MOUNTS) if target in missing]
            log_utils.state("rclone-mounts", "Montajes FUSE pendientes de " + ", ".join(labels) + ".",
                            "WARNING", module="RCLONE")
            return False

        # Sin listados remotos (4 rutas por comprobación). El sistema
        # declarará montado un FUSE aunque una lectura remota falle:
        # pruebas de red/contenido son responsabilidad de sondas explícitas.
        return True

    except Exception as e:
        log_utils.exception("Falló la comprobación de los montajes.", module="RCLONE")
        return False

# ------------- Tareas silenciosas JSON-RPC -------------
class _LibraryCleanMonitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.started = False
        self.finished = False
        self.result = None

    def onNotification(self, sender, method, data):
        if sender != "xbmc":
            return
        if method == "VideoLibrary.OnCleanStarted":
            self.started = True
        elif self.started and method == "VideoLibrary.OnCleanResult":
            try:
                self.result = json.loads(data).get("status")
            except (TypeError, ValueError, AttributeError):
                self.result = "unknown"
        elif self.started and method == "VideoLibrary.OnCleanFinished":
            self.finished = True
            if self.result is None:
                self.result = "unknown"


def _library_available():
    try:
        return not any(xbmc.getCondVisibility(condition) for condition in (
            "Player.Playing", "Player.Paused", "Library.IsCleaningVideo", "Library.IsScanningVideo",
        )) and not xbmc.Player().isPlaying()
    except Exception:
        return False



def _library_priority_status(cancel=False):
    try:
        request = {"jsonrpc": "2.0", "id": "r31-library", "method":
                   "VideoLibrary.MasqelecMaintenance", "params": {"cancel": cancel}}
        reply = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
        result = reply["result"]
        if (reply.get("id") != request["id"] or reply.get("jsonrpc") != "2.0"
                or "error" in reply or type(result["version"]) is not int
                or result["version"] != 1 or type(result["pending"]) is not bool):
            return None
        return result["pending"]
    except Exception:
        return None


def _library_priority_demote(pending):
    record = quiesce.read_state(pending.parent, pending.name)
    if record is not None and record.get("cooperative") is True:
        record["cooperative"] = False
        quiesce.write_state(pending.parent, pending.name, record)


def _library_priority_wait(mon, pending, kind, started, timeout_start, timeout_total):
    interrupted = False
    while not mon.abortRequested():
        interrupted = interrupted or quiesce.closed(quiesce.ROOT)
        state = _library_priority_status(cancel=interrupted)
        interrupted = interrupted or quiesce.closed(quiesce.ROOT)
        elapsed = time.monotonic() - started
        if state is False:
            if interrupted:
                pending.unlink(missing_ok=True)
                return "deferred"
            if mon.started and mon.finished:
                pending.unlink(missing_ok=True)
                return (mon.result or "unknown") if kind == "clean" else "completed"
            if elapsed >= min(timeout_start, timeout_total):
                pending.unlink(missing_ok=True)
                return "unknown"
        if elapsed >= timeout_total:
            return "unknown"
        if mon.waitForAbort(.25):
            break
    return "deferred"


def _library_priority_execute(kind, mon, directory, timeout_start, timeout_total):
    if mon.abortRequested() or quiesce.closed(quiesce.ROOT):
        return "deferred"
    pending = quiesce.kodi_job(kind, cooperative=True)
    try:
        # The intent record exists before the RPC can enqueue a job.
        if mon.abortRequested() or quiesce.closed(quiesce.ROOT):
            pending.unlink(missing_ok=True)
            return "deferred"
        params = {"showdialogs": False}
        if directory is not None:
            params["directory"] = directory
        started = time.monotonic()
        method = "VideoLibrary.Clean" if kind == "clean" else "VideoLibrary.Scan"
        if jsonrpc_utils.jsonrpc_call(method, params) != "OK":
            return "failed"
        return _library_priority_wait(mon, pending, kind, started, timeout_start, timeout_total)
    finally:
        # A leftover intent is not cooperative once its supervisor has left.
        _library_priority_demote(pending)

def clean_library_silent(timeout_start=5, timeout_total=30*30, *, directory=None):
    mon = _LibraryCleanMonitor()
    if (mon.abortRequested() or quiesce.closed(quiesce.ROOT)
            or not _library_available()):
        log_utils.state("clean", "Limpieza aplazada por reproducción u otra operación de biblioteca.",
                        module="LIBRARY")
        return "deferred"

    native = _library_priority_status()
    if native is True:
        return "deferred"
    if native is False:
        return _library_priority_execute("clean", mon, directory, timeout_start, timeout_total)

    started = time.monotonic()
    pending = quiesce.kodi_job("clean", cooperative=False)
    try:
        params = {"showdialogs": False}
        if directory is not None:
            params["directory"] = directory
        if jsonrpc_utils.jsonrpc_call("VideoLibrary.Clean", params) != "OK":
            return "failed"
    except Exception:
        log_utils.exception("Falló la solicitud de limpieza.", level="DEBUG", module="LIBRARY")
        return "failed"

    log("Solicitud de limpieza aceptada.", module="LIBRARY")
    deadline = started + timeout_start
    while not mon.started and time.monotonic() < deadline:
        if mon.waitForAbort(.25):
            return "deferred"
    if not mon.started:
        return "unknown"

    log("Limpieza iniciada.", module="LIBRARY")
    while not mon.finished and time.monotonic() - started < timeout_total:
        if mon.waitForAbort(.25):
            return "deferred"
    if not mon.finished or xbmc.getCondVisibility("Library.IsCleaningVideo"):
        return "unknown"
    pending.unlink(missing_ok=True)
    if mon.result == "completed":
        log(f"Limpieza finalizada en {time.monotonic() - started:.1f} s.", module="LIBRARY")
    return mon.result or "unknown"


def _sample_master_library():
    paths = []
    for key, method in (("movies", "GetMovies"), ("episodes", "GetEpisodes")):
        start = _clean_sample_start[key]
        reply = jsonrpc_utils.jsonrpc_call(
            "VideoLibrary." + method, {"properties": ["file"], "limits": {"start": start, "end": start + 8}}
        )
        limits = reply["limits"]
        _clean_sample_start[key] = limits["end"] if limits["end"] < limits["total"] else 0
        paths.extend(row["file"] for row in reply.get(key, []) if row.get("file"))
    return paths


def _check_clean_storage(sample, monitor):
    global _clean_probe_context
    if monitor.abortRequested():
        return None
    roots = tuple(target for _, target in REQUIRED_RCLONE_MOUNTS)
    _clean_probe_context = ("", "sonda aislada", None)
    result = fuse_probe.run({"action": "clean", "roots": roots, "sample": sample}, LIST_TIMEOUT)
    try:
        storage_observation.report(quiesce.ROOT, "mount-health-v1", {
            "mount_health": "READABLE_AT_PROBE" if isinstance(result, bool) else "UNVERIFIED",
        }, max_age=60)
    except (OSError, ValueError):
        pass
    return result


def _run_library_clean(monitor, client):
    global _clean_pending, _clean_storage_failures

    if client and not _client_catalog_ready():
        return False

    if monitor.abortRequested() or not _library_available():
        log_utils.state("clean", "Limpieza aplazada por reproducción u otra operación de biblioteca.",
                        module="LIBRARY")
        return False
    if _task_is_in_cooldown("clean"):
        return False

    if client:
        # Kodi's global Clean also covers unrelated sources. Only clean known local
        # STRM directories, after verifying the local inventory and database delta.
        try:
            delta = core_catalog.verify_catalog_db_vs_fs(strict=True)
            if not delta["total"]["extra"]:
                _clean_pending = False
                return True
            scopes = [root for prefix, root in (("videos/", core_catalog.MOVIES_DIR),
                                               ("tvshows/", core_catalog.TV_DIR))
                      if any(path.startswith(prefix) for path in delta["extra_samples"])]
            if not scopes:
                return False
            _clean_pending = True
            for directory in scopes:
                if monitor.abortRequested() or clean_library_silent(directory=directory) != "completed":
                    return False
            if core_catalog.verify_catalog_db_vs_fs(strict=True)["total"]["extra"]:
                return False
            _clean_pending = False
            _task_mark_success("clean")
            return True
        except (OSError, RuntimeError, TypeError, ValueError, KeyError):
            log_utils.state("clean", "Limpieza aplazada: catálogo local sin verificar.",
                            "WARNING", module="LIBRARY")
            return False

    sample = [] if _clean_pending else _sample_master_library()
    missing = _check_clean_storage(sample, monitor)
    if missing is None:
        if not monitor.abortRequested():
            _clean_storage_failures += 1
            index, operation, error = _clean_probe_context or (None, None, None)
            mounts = ("series de la cuenta 1", "películas de la cuenta 1",
                      "series de la cuenta 2", "películas de la cuenta 2")
            mount = mounts[index - 1] if index else "montaje por identificar"
            reason = errno.errorcode.get(error, "error de lectura") if error else "tiempo de espera agotado"
            duration = "persiste" if _clean_storage_failures >= 3 else "temporal"
            log_utils.state("clean", f"Limpieza aplazada por fallo de acceso {duration} en {mount}. "
                            f"{operation or 'comprobación de acceso'} ({reason}).",
                            "WARNING" if _clean_storage_failures >= 3 else "INFO", module="LIBRARY")
        return False
    _clean_storage_failures = 0
    if monitor.abortRequested():
        return False

    if not (_clean_pending or missing):
        log_utils.state("clean", "Limpieza omitida: no se detectaron entradas sobrantes.", module="LIBRARY")
        return True

    _clean_pending = True
    log_utils.state("clean", "Limpieza pendiente por entradas sobrantes.", module="LIBRARY")
    result = clean_library_silent()
    if result == "completed":
        _clean_pending = False
        log_utils.clear_state("clean")
        _task_mark_success("clean")
        return True
    if result == "failed":
        _task_mark_failure("clean", "Limpieza de biblioteca", "Kodi rechazó la solicitud o la limpieza falló.")
    elif result != "deferred":
        log_utils.state("clean", "Resultado de limpieza sin confirmar. Se comprobará de nuevo.",
                        "WARNING", module="LIBRARY")
    return False


class _LibraryScanMonitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.started = False
        self.finished = False

    def onNotification(self, sender, method, data):
        if sender != "xbmc":
            return
        if method == "VideoLibrary.OnScanStarted":
            self.started = True
        elif self.started and method == "VideoLibrary.OnScanFinished":
            self.finished = True


def update_library_silent(timeout_start=5, timeout_total=30*30, *, directory=None):
    if utils.is_client():
        if not _client_catalog_ready():
            return False
        roots = (core_catalog.MOVIES_DIR, core_catalog.TV_DIR)
        if directory is None:
            return all(update_library_silent(timeout_start, timeout_total, directory=root)
                       for root in roots)
        if directory not in roots:
            return False

    if quiesce.closed(quiesce.ROOT) or not _library_available():
        return False
    mon = _LibraryScanMonitor()
    if mon.abortRequested():
        return False
    native = _library_priority_status()
    if native is True:
        return False
    if native is False:
        return _library_priority_execute(
            "scan", mon, directory, timeout_start, timeout_total) == "completed"
    payload = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "VideoLibrary.Scan",
        "params": {"showdialogs": False}
    }
    if directory is not None:
        payload["params"]["directory"] = directory

    pending = quiesce.kodi_job("scan", cooperative=False)
    try:
        raw = xbmc.executeJSONRPC(json.dumps(payload))
        resp = json.loads(raw) if raw else {}
    except Exception as e:
        log_utils.exception("No se pudo solicitar el escaneo de biblioteca.", module="LIBRARY")
        return False

    if isinstance(resp, dict) and resp.get("error"):
        pending.unlink(missing_ok=True)
        log("Kodi rechazó la solicitud de escaneo.", "ERROR", module="LIBRARY")
        return False

    if not isinstance(resp, dict) or resp.get("result") != "OK":
        return False
    started = time.monotonic()
    while not mon.started and time.monotonic() - started < timeout_start:
        if mon.waitForAbort(.25):
            return False
    if not mon.started:
        return False
    while time.monotonic() - started < timeout_total:
        if mon.abortRequested():
            return False
        if mon.finished and not xbmc.getCondVisibility("Library.IsScanningVideo"):
            pending.unlink(missing_ok=True)
            return not quiesce.closed(quiesce.ROOT)
        if mon.waitForAbort(.25):
            return False
    return False


def _upload_log():
    snapshot = None
    try:
        log("Subiendo informe de arranque.", module="REPORT")
        snapshot = log_utils.create_log_snapshot(startup_summary=True)
        if snapshot is None:
            log("Informe no disponible.", module="REPORT")
            return

        report_identity = log_utils.report_identity()
        destination_filename = report_identity.filename()
        if destination_filename is None:
            log("No se pudo identificar una interfaz física para enviar el informe.", "WARNING", module="REPORT")
            return
        log_utils.archive_report(snapshot, report_identity)
        ok = rclone_utils.copy_to_tmp_then_move_remote(
            snapshot,
            "log",
            f"masqelec/log/{destination_filename}",
        )
        if ok:
            log("Informe enviado correctamente.", module="REPORT")
            log_utils.resolved("REPORT", "subida")
        return ok is True
    except Exception:
        log_utils.exception("No se pudo enviar el informe de arranque.",
                            module="REPORT", incident="subida")
    finally:
        if snapshot is not None:
            try:
                os.unlink(snapshot)
            except OSError:
                pass

# Primera ejecución y reintento diferido cuando Kodi está reproduciendo.
# Hasta activar los gates de release, tick devuelve DISABLED sin IO.
_rclone_v2_autostart_last = None



def _serialized_storage_worker(operation, *, recovery=False):
    """Single outer fence for a complete storage worker."""

    result = rclone_two_mount_writer_fence.run_serialized(
        operation,
        recovery=recovery,
        feature_allowed=getattr(
            constants,
            "RCLONE_TWO_MOUNT_FEATURE_ALLOWED",
            False
        ) is True
    )

    messages = {
        "DEFERRED_WRITER_BUSY":
            "Almacenamiento ocupado; mantenimiento aplazado.",
        "BLOCKED_WRITER_FENCE":
            "No se pudo garantizar la exclusividad del almacenamiento.",
        "BLOCKED_NORMALIZATION_PENDING":
            "Normalización de montajes pendiente de recuperación.",
        "BLOCKED_CLIENT_RECOVERY":
            "Recuperación de credenciales del cliente pendiente.",
        "BLOCKED_LEGACY_RECOVERY":
            "Recuperación del almacenamiento anterior pendiente.",
        "BLOCKED_STORAGE_RECOVERY":
            "Recuperación de almacenamiento pendiente.",
    }

    if result in messages:
        log_utils.state(
            "rclone-writer-fence",
            messages[result],
            "INFO" if result == "DEFERRED_WRITER_BUSY" else "WARNING",
            module="RCLONE"
        )

    return result



_storage_startup = storage_retry.Retry()



def _rclone_normalization_worker():

    from lib import rclone_two_mount_normalization_guards as normalizer

    result = normalizer.run_scheduled(
        headless=False,
        rpc_call=xbmc.executeJSONRPC,
        condition=xbmc.getCondVisibility
    )

    if result in ("DISABLED", "NO_PENDING"):
        return result

    if result == "NORMALIZATION_ARCHIVED":
        _save_checkpoint("mount_normalization", result)
        log_utils.state(
            "rclone-normalization",
            "Normalización de montajes completada.",
            "INFO",
            module="RCLONE"
        )

    elif result.startswith("DEFERRED_"):

        log_utils.state(
            "rclone-normalization",
            "Normalización de montajes aplazada por actividad.",
            "WARNING",
            module="RCLONE"
        )

    else:

        log_utils.state(
            "rclone-normalization",
            "Normalización de montajes pendiente de recuperación.",
            "WARNING",
            module="RCLONE"
        )

    return result


def _retry_storage_startup(monitor, checkpoint=None, *, observed_route=None):
    """Run at most one recovery attempt, leaving failures pending."""
    if monitor.abortRequested():
        return "ABORTED"

    def initialize():
        result, staged = prepare_cloud_storage()
        if result.code in ("FETCHED", "DNS_UNAVAILABLE", "HTTPS_UNAVAILABLE", "HTTPS_DEADLINE",
                           "HTTP_429", "HTTP_503", "HTTPS_REJECTED", "INVALID_REMOTE_DATA"):
            storage_observation.report(quiesce.ROOT, "config-network-v1", storage_observation.transport(result))
        if monitor.abortRequested():
            return storage_retry.Result("ABORTED")
        if result.code not in ("FETCHED", "EXTERNAL_ACTIVE", "PRESERVED_LIVE"):
            return result
        if (result.code in ("EXTERNAL_ACTIVE", "PRESERVED_LIVE") and staged is None
                and getattr(constants, "RCLONE_TWO_MOUNT_STAGING_ENABLED", False) is not True):
            # prepare_cloud_storage has already checked the live layout and
            # recovery guards. No mutation is required; avoid the writer fence.
            return result
        observed = []

        def commit():
            observed.append(_phase1_cloud_storage_blocking(monitor, staged))

        fenced = _serialized_storage_worker(commit)
        return observed[0] if observed else storage_retry.Result(fenced)

    link = storage_retry.link_available() if observed_route is None else observed_route
    if checkpoint is None:
        return _storage_startup.tick(link, initialize)
    return _storage_startup.tick(link, initialize, checkpoint=checkpoint)


def _rclone_v2_autostart_worker():
    global _rclone_v2_autostart_last
    try:
        status = rclone_two_mount_autostart.tick(xbmc.executeJSONRPC)
        # Only after the v2 engine proved 2 FUSE + 4 binds and retired
        # legacy, strip duplicate OneDrive sections from rclone.conf.
        # account1/2.conf remain the ONLY active OneDrive token writers.
        if status in ("ACTIVE_VERIFIED_LEGACY_RETIRED",
                      "ACTIVE_CLEAN_ALREADY"):
            from lib import rclone_two_mount_config_split as split
            compact = split.retire_once(
                authorized=True, health_verified=True)
            if compact not in ("CLEANED", "ALREADY_CLEAN"):
                log_utils.mount_status("rclone-config", "Configuración de montajes", compact)
            elif compact == "CLEANED":
                log_utils.mount_status("rclone-config", "Configuración de montajes", "ONEDRIVE_ISOLATED")
        # Lista cerrada para no volcar tokens/errores de procesos externos.
        if status not in rclone_two_mount_autostart._STATUSES:
            status = "BLOCKED_LOCAL_ERROR"
        if status != _rclone_v2_autostart_last:
            _rclone_v2_autostart_last = status
            if status not in ("DISABLED", "ACTIVE_CLEAN_ALREADY"):
                log_utils.mount_status("rclone-arranque", "Montajes", status)
    except Exception:
        if _rclone_v2_autostart_last != "BLOCKED_LOCAL_ERROR":
            _rclone_v2_autostart_last = "BLOCKED_LOCAL_ERROR"
            log_utils.mount_status("rclone-arranque", "Montajes", "BLOCKED_LOCAL_ERROR")


def _rclone_runtime_worker(monitor):
    from lib import firmware_activity, gaming_slot3_runtime, gaming_slot3_sync, rclone_runtime_update
    from lib import status_messages, tvheadend_activity
    from lib.pvr_http import _tvh_api_get_json

    runtime = rclone_runtime_update

    def normal():
        return (not monitor.abortRequested()
                and not quiesce.closed(quiesce.ROOT)
                and cloud_daemon.operating_mode(quiesce.ROOT, _schedule.boot) == "NORMAL")

    def kodi_idle():
        return (normal() and not quiesce.has_kodi_jobs(quiesce.ROOT)
                and _catalog_apply_idle())

    def idle():
        return (kodi_idle()
                and tvheadend_activity.check_activity(xbmc.executeJSONRPC, _tvh_api_get_json).allowed is True
                and kodi_idle())

    def result(task, status):
        topic = "GamingCloud" if task == "gaming-slot3" else "Mantenimiento de rclone"
        level = ("WARNING" if status.startswith("BLOCKED") or status in
                 ("DEFERRED_MEDIA_TOPOLOGY", "DEFERRED_MEDIA_BIND_SOURCE") else "INFO")
        log_utils.state(task, f"{topic}. {status_messages.describe(status)}", level, module="RCLONE")
        if status.startswith(("DEFERRED", "BLOCKED")):
            return persistent_scheduler.Deferred(status.lower())
        return True

    def cycle():
        # Only the shared runtime transaction can affect all three mounts and TV recordings.
        status = "DEFERRED_MAINTENANCE"
        def operate():
            nonlocal status
            # A new CLIENT may need the reader profile to enable the runtime itself.
            # Preserve the initial provisioning path before waiting for an active binary.
            role = device_utils.get_device_role()
            if (_backend == backend_owner.ADDON and role == "CLIENT" and rclone_two_mount_rollout.mode(True) == "active"
                    and runtime.state(runtime.ROOT) in (None, "active")
                    and not runtime.read_flag(runtime.ROOT / "rollback", b"NG\n")
                    and not runtime.read_flag(gaming_slot3_runtime.PROFILE / "disable", b"NG\n")
                    and not runtime.read_flag(gaming_slot3_runtime.PROFILE / "enable", b"NG\n")):
                gaming_slot3_sync.enable_client(
                    gaming_slot3_runtime.fingerprint, gaming_slot3_runtime.media_configs())
            status = runtime.tick(idle, stop_gaming=gaming_slot3_runtime.stop)
        try:
            with firmware_activity.maintenance_exclusion(_LIBRARY_LOCK, _PVR_LOCK) as admission:
                if admission.allowed:
                    dispatch = _serialized_storage_worker(operate)
                    if dispatch != "EXECUTED":
                        status = dispatch
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError):
            gaming_slot3_sync.close()
            status = "BLOCKED_RUNTIME_MAINTENANCE"
        return result("rclone-runtime", status)

    if _schedule is not None and runtime.qualified_ng():
        if _schedule.path is None:
            log_utils.state("rclone-runtime", status_messages.describe("BLOCKED_SCHEDULER"),
                            "WARNING", module="RCLONE")
            return
        _plan("rclone_runtime", 300, (runtime.CANDIDATE, "domain-v1"), cycle,
              cooldown=0, independent=True)
        if _backend == backend_owner.ADDON:
            from lib import backend_slot3
            slot = backend_slot3.SlotMaintenance(
                normal, device_utils.get_device_role, storage_retry.link_available,
                report=lambda status: result("gaming-slot3", status))
            slot.tick(_schedule)


def _rclone_v2_oauth_cycle():
    """Account-scoped v2 sync only after the local layout is ACTIVE."""
    if (getattr(constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED", False)
            is not True):
        return
    if rclone_two_mount_rollout.mode(True) != "active":
        return
    try:
        role = device_utils.get_device_role()
        if (role == "MASTER"
                and getattr(constants,
                            "RCLONE_TWO_MOUNT_MASTER_SYNC_ENABLED",
                            False) is True):
            details = []
            result = rclone_two_mount_master_runtime.run_once(
                release_authorized=True, report=details.append)
            log_utils.mqc2_status(result, details[0] if details else None)
            return result
        elif (role == "CLIENT"
                and getattr(constants,
                            "RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED",
                            False) is True):
            def observe(result):
                observation = storage_observation.oauth(result)
                if observation is not None:
                    try:
                        storage_observation.report(quiesce.ROOT, "oauth-network-v1", observation)
                    except (OSError, ValueError):
                        pass

            result = rclone_two_mount_client_worker.tick(
                xbmc.executeJSONRPC, authorized=True, role=role, observe=observe)
            log_utils.mount_status("rclone-oauth-cliente", "Credenciales del cliente", result)
            return result
    except Exception:
        log_utils.mount_status("rclone-oauth", "Credenciales de almacenamiento", "BLOCKED_WORKER_ERROR")


def _rclone_v2_oauth_worker():
    from lib import backend_oauth

    def cycle():
        result = _rclone_v2_oauth_cycle()
        return True if result in backend_oauth.SUCCESS else persistent_scheduler.Deferred("oauth_pending")

    if _schedule is not None and _schedule.path is not None:
        backend_oauth.schedule_tick(_schedule, cycle)
    else:
        _rclone_v2_oauth_cycle()


# ------------- FASES -------------
def _phase1_cloud_storage_blocking(monitor: xbmc.Monitor, staged):
    if monitor.abortRequested():
        return storage_retry.Result("ABORTED")
    result = (start_cloud_storage(staged) if staged is not None
              else storage_retry.Result("PRESERVED_LIVE"))
    if getattr(constants, "RCLONE_TWO_MOUNT_STAGING_ENABLED", False) is True:
        try:
            stage_result = rclone_two_mount_startup_stage.stage_on_startup(staging_enabled=True)
            if stage_result != "disabled":
                log_utils.mount_status("rclone-preparación", "Preparación de montajes", stage_result)
        except Exception:
            log_utils.mount_status("rclone-preparación", "Preparación de montajes", "BLOCKED_LOCAL_ERROR")
            return storage_retry.Result("STAGING_PENDING")
    return result

# ---------- WRAPPERS ONE-SHOT (FASE 2) ----------
def _fix_settings_wrapper():
    try:
        fix_skin_home_menu_visibility_and_reload(log_summary=True)
    except Exception:
        log_utils.exception("No se pudieron aplicar los ajustes opcionales.", level="WARNING", module="SYSTEM")


def _run_pvr_cycle(*, limit_only=False):

    global _last_pvr_convergence, _last_iptv_limit_attempt_ts

    if not _PVR_LOCK.acquire(blocking=False):
        return

    attempted = False

    try:

        limit_only = limit_only or _task_is_in_cooldown("pvr")
        if limit_only:
            if (_last_iptv_limit_attempt_ts is not None
                    and time.monotonic() - _last_iptv_limit_attempt_ts < _PVR_RETRY_SECS):
                return
            attempted = True
            update_pvr(limit_only=True)
            return

        attempted = True
        result = update_pvr()
        steps = result.get("steps", {})
        if "convergence" in steps or "playlist" in steps:
            _last_pvr_convergence = steps.get("convergence")

        status = result.get("status")

        if status == "OK":

            _task_mark_success("pvr")
            return True

        elif status != "DEFERRED":

            _task_mark_failure(
                "pvr",
                "Mantenimiento PVR",
                "" if result.get("failures") else "sin detalle",
                log_error=not result.get("failures"),
            )

    except Exception as error:

        _task_mark_failure(
            "pvr",
            "Mantenimiento PVR",
            type(error).__name__,
        )

    finally:

        if attempted:
            _last_iptv_limit_attempt_ts = time.monotonic()

        _PVR_LOCK.release()


def _update_pvr_wrapper():

    global _pvr_startup_finished_ts

    try:

        prefs = _load_pvr_prefs()
        if not _get_bool_setting("update_pvr", True):
            if prefs["update_enabled"] and prefs["update_period_hours"] > 0:
                _scheduled_pvr(prefs)
            _run_pvr_cycle(limit_only=True)
        else:
            _scheduled_pvr(prefs)

    finally:

        _pvr_startup_finished_ts = time.monotonic()


CATALOG_RECOVERY_INTERVAL = 300


def _catalog_apply_idle():

    try:

        monitor = xbmc.Monitor()

        if monitor.abortRequested():
            return False

        conditions = (
            "Player.Playing",
            "Player.Paused",
            "Library.IsScanningVideo",
            "Library.IsScanningMusic",
            "Library.IsCleaningVideo",
            "Library.IsCleaningMusic",
        )

        def idle():

            return (
                all(
                    xbmc.getCondVisibility(name) is False
                    for name in conditions
                )
                and xbmc.Player().isPlaying() is False
            )

        return (
            idle()
            and rclone_two_mount_kodi_idle.is_playback_idle(
                xbmc.executeJSONRPC
            )
            and not monitor.abortRequested()
            and idle()
        )

    except Exception:

        return False


def _legacy_recovery_worker(monitor):
    # Acquire the existing library lock first; transaction.execute owns the
    # storage fence itself. Do not nest the common storage fence.
    if not getattr(constants, "RCLONE_LEGACY_RECOVERY_AUTO_ENABLED", False):
        return
    if monitor.abortRequested() or not _LIBRARY_LOCK.acquire(blocking=False):
        return
    try:
        from lib import rclone_legacy_recovery_adapter as recovery
        status = recovery.tick(idle=_catalog_apply_idle)
        if status in ("DISABLED", "NOT_CLIENT", "NOT_LEGACY", "LEGACY_HEALTHY", "DEFERRED_COOLDOWN", "NO_PENDING"):
            return
        if status == "RECOVERY_COMPLETED":
            _save_checkpoint("legacy_mount_recovery", status)
        messages = {
            "RECOVERY_COMPLETED": "Almacenamiento anterior recuperado y verificado.",
            "NO_CONFIRMED_AUTH_FAILURE": "No se detectó un fallo de autenticación recuperable.",
            "DEFERRED_ACTIVITY": "Recuperación de almacenamiento aplazada por actividad.",
            "DEFERRED_MEDIA_VERIFICATION": "Recuperación pendiente de verificar el acceso a medios.",
            "DEFERRED_PARTIAL_MOUNTS": "Recuperación aplazada: montajes parciales.",
            "DEFERRED_OAUTH_UNAVAILABLE": "Recuperación aplazada: servicio de autenticación no disponible.",
            "BLOCKED_NATIVE_WRITERS": "Recuperación aplazada: escritores de almacenamiento sin verificar.",
            "DEFERRED_WRITER_BUSY": "Recuperación aplazada: almacenamiento ocupado.",
            "BLOCKED_CANDIDATE": "Recuperación aplazada: configuración alternativa sin verificar.",
        }
        log_utils.state("legacy-recovery", messages.get(status, "Recuperación de almacenamiento pendiente de revisión."),
                        "INFO" if status == "RECOVERY_COMPLETED" else "WARNING", module="RCLONE")
    except Exception:
        log_utils.state("legacy-recovery", "Recuperación de almacenamiento pendiente de revisión.", "WARNING", module="RCLONE")
    finally:
        _LIBRARY_LOCK.release()


def _catalog_online_idle():
    # The CLIENT downloads and applies STRM locally from GitHub, not OneDrive.
    try:
        return utils.is_online() and _catalog_apply_idle()
    except Exception:
        return False


def _client_catalog_ready():

    try:

        if core_catalog.bootstrap_needed():

            log_utils.state(
                "catalog-library-gate",
                "Biblioteca aplazada: recuperación del catálogo local pendiente.",
                module="CATALOG"
            )

            return False

        log_utils.clear_state("catalog-library-gate")

        return True

    except Exception:

        log_utils.state(
            "catalog-library-gate",
            "Biblioteca aplazada: catálogo local sin verificar.",
            "WARNING",
            module="CATALOG"
        )

        return False


def _sync_client_catalog(report_success=None):
    """Called under the existing library lock."""
    if not _catalog_online_idle():
        return False

    bootstrap = core_catalog.bootstrap_needed() and not core_catalog.bootstrap_pending()
    return core_catalog.sync_catalog_https(
        bootstrap=bootstrap,
        can_apply=_catalog_apply_idle if bootstrap else _catalog_online_idle,
        report_success=report_success,
    )


def _catalog_bootstrap_worker(monitor, *, reconcile=False):

    try:

        if (
            monitor.abortRequested()
            or device_utils.get_device_role() != "CLIENT"
            or not utils.is_client()
        ):
            return

        if not _LIBRARY_LOCK.acquire(blocking=False):
            return

        try:

            if (
                monitor.abortRequested()
                or not core_catalog.bootstrap_needed()
                or not _catalog_apply_idle()
                or not utils.is_online()
            ):
                return

            def bootstrap():
                verified = []
                normal = reconcile and core_catalog.bootstrap_pending() and _catalog_online_idle()
                core_catalog.sync_catalog_https(
                    bootstrap=not normal,
                    can_apply=_catalog_online_idle if normal else _catalog_apply_idle,
                    report_success=verified.append,
                )
                return bool(verified) and not core_catalog.bootstrap_needed()

            # An actual recovery marker always wins over a prior successful run.
            _plan("catalog_bootstrap", 0, "CLIENT", bootstrap, cooldown=0)

        finally:

            _LIBRARY_LOCK.release()

    except Exception:

        log_utils.exception(
            "Recuperación del catálogo local aplazada.",
            module="CATALOG"
        )



def _plan(name, interval, config, action, **policy):
    if _schedule is None:
        return "SUCCESS" if action() is True else "PENDING"
    try:
        return _schedule.run(name, interval, config, action, **policy)
    except persistent_scheduler.StateError:
        log_utils.state("scheduler-state", "Estado de planificación no disponible.", "WARNING", module="CLOUD")
        return "PENDING"


def _library_accessible(monitor, task):
    if monitor.abortRequested():
        return False
    if utils.is_client():
        return _client_catalog_ready()
    if not utils.is_online() or not _mounts_ready():
        log_utils.state(task, "Mantenimiento aplazado: red o almacenamiento multimedia no disponible.",
                        "WARNING", module="LIBRARY")
        return False
    return True


def _scheduled_client_sync(monitor, prefs):
    update = _hours_to_secs(prefs["update_period_hours"]) if prefs["update_enabled"] else 0
    clean = _hours_to_secs(prefs["clean_period_hours"]) if prefs["clean_enabled"] else 0
    period = min((value for value in (clean, update) if value > 0), default=0)

    def sync():
        if monitor.abortRequested() or not _catalog_online_idle():
            return persistent_scheduler.Deferred("catalog_link_or_activity")
        verified = []
        _sync_client_catalog(verified.append)
        if not verified:
            return persistent_scheduler.Deferred("sync_unconfirmed")
        return not verified[0] or _save_checkpoint("catalog_scan_pending", True)

    return _plan("catalog_sync", period, prefs, sync, once_per_boot=period == 0, cooldown=0)


def _scheduled_clean(monitor):
    prefs = _load_library_prefs()
    if not prefs["clean_enabled"] or not _LIBRARY_LOCK.acquire(blocking=False):
        return "BUSY" if prefs["clean_enabled"] else "NOT_DUE"
    try:
        client = utils.is_client()

        def clean():
            if not _library_accessible(monitor, "clean"):
                return persistent_scheduler.Deferred("storage_or_link_unavailable")
            if client and not _client_catalog_ready():
                return persistent_scheduler.Deferred("catalog_unverified")
            return _run_library_clean(monitor, client)

        period = _hours_to_secs(prefs["clean_period_hours"])
        return _plan("library_clean", period, (client, prefs["clean_period_hours"]),
                     clean, once_per_boot=period == 0)
    finally:
        _LIBRARY_LOCK.release()


def _scheduled_library(monitor, *, startup=False):
    prefs = _load_library_prefs()
    period = _hours_to_secs(prefs["update_period_hours"])
    scan_enabled = (prefs["update_enabled"] and (prefs["update_on_start"] or period > 0)
                    and (not startup or prefs["update_on_start"]))
    if (prefs["clean_enabled"] and _clean_pending) or not _LIBRARY_LOCK.acquire(blocking=False):
        return
    try:
        client = utils.is_client()
        config = (client, prefs["update_on_start"], prefs["update_period_hours"])

        def scan():
            if (not _library_accessible(monitor, "scan") or not _library_available()
                    or _task_is_in_cooldown("update")):
                return persistent_scheduler.Deferred("library_unavailable")
            if client:
                if not _client_catalog_ready() or monitor.abortRequested():
                    return False
                delta = core_catalog.verify_catalog_db_vs_fs(strict=True)["total"]
                queued = _schedule is not None and _schedule.checkpoint(
                    "catalog_scan_pending", independent=True).get("value") is True
                if queued or delta["missing"] or delta["extra"]:
                    if not update_library_silent():
                        return False
                    return _save_checkpoint("catalog_scan_pending", False)
                return True
            return update_library_silent()

        if scan_enabled:
            status = _plan("library_scan", period, config, scan, once_per_boot=period == 0,
                           initial_delay=period if not prefs["update_on_start"] else 0)
            if status == "BUSY" or (client and status == "PENDING"):
                return
        if not client:
            def publish():
                if (not _library_accessible(monitor, "catalog-publish") or not _library_available()
                        or quiesce.has_kodi_jobs(quiesce.ROOT) or not _catalog_apply_idle()):
                    return persistent_scheduler.Deferred("library_unavailable")
                core_catalog.generate_catalog()
                if monitor.abortRequested():
                    return False
                return utils.load_catalog_github()

            _plan("catalog_publish", period if prefs["update_enabled"] else 0, config, publish,
                  once_per_boot=not prefs["update_enabled"] or period == 0)
    finally:
        _LIBRARY_LOCK.release()


def _startup_maintenance_wrapper(monitor, *, startup=True):
    if monitor.abortRequested():
        return
    if utils.is_client():
        if not _LIBRARY_LOCK.acquire(blocking=False):
            return
        try:
            synced = _scheduled_client_sync(monitor, _load_library_prefs())
        finally:
            _LIBRARY_LOCK.release()
        if monitor.abortRequested():
            return
        if synced not in ("SUCCESS", "NOT_DUE"):
            # Browse/scan the last valid local catalog; never clean on a failed sync.
            if _client_catalog_ready():
                _scheduled_library(monitor, startup=startup)
            return
    clean = _scheduled_clean(monitor)
    if not monitor.abortRequested() and (clean in ("SUCCESS", "NOT_DUE") or not startup):
        _scheduled_library(monitor, startup=startup)


def _scheduled_pvr(prefs, *, pending_only=False):
    startup = _get_bool_setting("update_pvr", True)
    period = _hours_to_secs(prefs["update_period_hours"]) if prefs["update_enabled"] else 0
    return _plan("pvr_maintenance", period, (prefs, startup), _run_pvr_cycle,
                 once_per_boot=period == 0, initial_delay=0 if startup else period,
                 retry_min=_PVR_RETRY_SECS, pending_only=pending_only)


def _periodic_pvr_worker():
    if _pvr_startup_finished_ts is None:
        return
    prefs = _load_pvr_prefs()
    periodic = prefs["update_enabled"] and prefs["update_period_hours"] > 0
    if periodic or _get_bool_setting("update_pvr", True):
        if _scheduled_pvr(prefs, pending_only=not periodic) == "SUCCESS":
            return
    _run_pvr_cycle(limit_only=True)


def _periodic_library_worker():
    _startup_maintenance_wrapper(xbmc.Monitor(), startup=False)


def _save_checkpoint(name, value):
    if _schedule is not None:
        try:
            _schedule.checkpoint(name, value)
        except persistent_scheduler.StateError:
            log_utils.state("scheduler-state", "Estado de planificación no disponible.",
                            "WARNING", module="CLOUD")
            return False
    return True


def _storage_schedule_tick(monitor):
    global _backend_mount_recheck

    def save(value):
        _save_checkpoint("storage_retry", value)

    if _backend == backend_owner.ADDON:
        _retry_storage_startup(monitor, save)
        return
    observed = cloud_daemon.status()
    if observed is None:
        return
    storage = observed["storage"]
    if storage.get("route") not in ("AVAILABLE", "UNAVAILABLE"):
        return
    presence = storage.get("presence")
    if presence == "PRESENT":
        _backend_mount_recheck = None
    if presence in ("ABSENT", "PARTIAL"):
        now = time.monotonic()
        if _backend_mount_recheck is None or now >= _backend_mount_recheck:
            _storage_startup.require_recovery()
            _backend_mount_recheck = now + 300
    _retry_storage_startup(monitor, save, observed_route=storage["route"] == "AVAILABLE")


def _observe_schedule():
    if _schedule is None:
        return
    _save_checkpoint("configuration", persistent_scheduler.fingerprint(
        device_utils.get_device_role(), _load_library_prefs(), _load_pvr_prefs(),
        _get_bool_setting("update_pvr", True),
    ))
    if _backend != backend_owner.ADDON:
        return
    observation = storage_observation.read(quiesce.ROOT)
    _save_checkpoint("storage_observation", observation)
    if observation["presence"] in ("ABSENT", "PARTIAL"):
        _storage_startup.require_recovery()
    cloud_daemon.record_gaming_return(_schedule, quiesce.ROOT)
    if _schedule.path is not None:
        from lib import gaming_navigation, gaming_mixed

        # Catalog synchronization is independent of the platform-specific runtime.
        try:
            role = device_utils.get_device_role()
            if role in ("MASTER", "CLIENT") and not quiesce.closed(quiesce.ROOT):
                gaming_mixed.refresh(_schedule, stopping=xbmc.Monitor().abortRequested,
                                     link_available=storage_retry.link_available, role=role)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError) as error:
            log_utils.state("gaming-mixed-catalog", "Catálogo mixto aplazado. No se pudo completar la sincronización.",
                            "WARNING", module="CLOUD")
        try:
            gaming_navigation.tick(_schedule, device_utils.get_device_role(), log_utils.PROFILE_PATH,
                                   observation["route"] == "AVAILABLE", xbmc.Monitor().abortRequested)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as error:
            log_utils.state("gaming-navigation", "Catálogo GamingCloud aplazado. No se pudo completar la comprobación.",
                            "WARNING", module="CLOUD")


def _scheduled_report():
    def report():
        if not storage_retry.link_available():
            return persistent_scheduler.Deferred("no_route")
        return _upload_log()

    _plan("startup_report", 0, "report-v1", report, once_per_boot=True)


def _refresh_report_identity(emit=False):
    identity = device_utils.log_network_inventory(
        utils.get_net_info(), utils.get_zerotier_ids(require_unique=True), emit=emit,
    )
    log_utils.set_report_identity(identity)


def _stop_workers(workers):
    for worker in workers:
        worker.stop()
    deadline = time.monotonic() + 3
    for worker in workers:
        if worker.ident is not None:
            worker.join(timeout=max(0, deadline - time.monotonic()))
    pending = [worker.name for worker in workers if worker.is_alive()]
    if pending:
        log("Cierre pendiente de operaciones en curso: " + ", ".join(pending) + ".",
            "WARNING", module="CLOUD")
    else:
        log("Trabajadores de Cloud finalizados.", module="CLOUD")


def run_service(path=None, owner=backend_owner.ADDON, activation=None):
    global _schedule, _backend, _backend_mount_recheck
    _backend = owner
    _backend_mount_recheck = None
    monitor = xbmc.Monitor()

    if len(sys.argv) > 1 and sys.argv[1] == "viewlog":
        view_log()
        sys.exit()

    log_utils.start_service_log(continuous=owner == backend_owner.DAEMON)
    if activation is not None:
        log_utils.state("backend-unit", "Activación backend: " + activation,
                        "INFO" if activation == "BACKEND_ACTIVE" else "WARNING",
                        module="CLOUD")

    role = utils.get_device_role()
    role_label = {"MASTER": "MASTER", "CLIENT": "CLIENTE"}.get(role, "rol no disponible")
    try:
        platform = tvheadend_platform.detect()
        system = f"{platform.target} · firmware {platform.coreelec_build}"
    except (OSError, ValueError):
        system = "plataforma o firmware no disponible"
    version = utils.addon.getAddonInfo("version")
    boot = "UNKNOWN"
    process = str(os.getpid())
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        process = f"{os.getpid()}:{quiesce.process_identity(os.getpid())}"
        _schedule = persistent_scheduler.Schedule(
            path, boot, process, version, owner="kodi" if owner == backend_owner.ADDON else None,
            report=lambda: log("Estado de planificación inválido. Se recuperarán los pendientes.",
                               "WARNING", module="CLOUD"),
        )
        from lib import backend_oauth
        backend_oauth.attest_route(_schedule, constants)
        saved = _schedule.checkpoint("storage_retry", independent=True)
        if saved:
            same_boot = saved.get("boot") == boot
            _storage_startup.restore(saved, same_boot=same_boot,
                                     age=_schedule.elapsed(saved, across_boot=True))
            if same_boot and isinstance(saved.get("value"), dict) and saved["value"].get("pending") is False:
                try:
                    gate = storage_layout_gate()
                except OSError:
                    gate = None
                if gate in ("EXTERNAL_ACTIVE", "PRESERVED_LIVE"):
                    _storage_startup.pending = False
                    _storage_startup.last = gate
        log(f"Inicio del planificador: {_schedule.start}.", module="CLOUD")
    except (OSError, ValueError, persistent_scheduler.StateError):
        if owner == backend_owner.DAEMON:
            raise
        log("Persistencia del planificador no disponible. Planificación temporal en memoria.",
            "WARNING", module="CLOUD")
        _schedule = persistent_scheduler.Schedule(None, boot, process, version)
    identity = f"{role_label} · {system} · Cloud {version}"
    quiesce.run(lambda: _refresh_report_identity(emit=True), monitor.abortRequested)
    alerts = telegram_utils.ErrorAlerts(identity, dispatch=quiesce.run)
    try:
        alerts.start()
        log_utils.set_alert_sink(alerts)
    except RuntimeError:
        log("No se pudo iniciar el trabajador de alertas.", "WARNING", module="TELEGRAM")
    workers = []
    try:
        log(f"Cloud {version}. Inicio del servicio.", module="CLOUD")
        log(f"{role_label} · {system}", module="SYSTEM")
        try:
            fs = os.statvfs("/storage")
            log(f"Espacio disponible: {fs.f_frsize * fs.f_bavail // (1024 * 1024)} MiB.", module="SYSTEM")
        except OSError:
            log("Espacio disponible: no comprobado.", "DEBUG", module="SYSTEM")
        log_utils.import_early_boot()
        _run_service(monitor, role, alerts, workers)
    except Exception:
        log_utils.exception("El servicio terminó antes de completar la operación.", module="CLOUD")
        raise
    finally:
        _stop_workers(workers)
        log_utils.set_alert_sink(None)
        alerts.close()


def _run_service(monitor, role, alerts, workers):
    started = time.monotonic()

    name  = "0"
    major = "0"
    minor = "0"
    kodi_version = jsonrpc_utils.get_kodi_version()
    if isinstance(kodi_version, dict):
        name  = kodi_version.get("name",  name)
        major = kodi_version.get("major", major)
        minor = kodi_version.get("minor", minor)
        name = name.strip() if isinstance(name, str) else ""
        label = "Kodi" if name.casefold() in ("", "0", "kodi") else f"Kodi ({name})"
        log(f"{label} {major}.{minor}.", module="SYSTEM")

    pvr_startup = StoppableWorker(
        "pvr_update_once",
        _update_pvr_wrapper,
        monitor,
        run_once=True,
    )

    workers.append(pvr_startup)
    pvr_startup.start()

    try:
        try:
            platform = tvheadend_platform.detect()
        except (OSError, ValueError):
            platform = None
        health = pvr_monitor.PvrMonitor(
            profile=log_utils.PROFILE_PATH, rpc=xbmc.executeJSONRPC, abort=monitor.abortRequested,
            logger=log_utils, alerts=alerts, platform=platform, cloud_version=utils.addon.getAddonInfo("version"),
            convergence=lambda: _last_pvr_convergence, upload=rclone_utils.upload_pvr_incident,
        )
        for worker in (
            StoppableWorker("pvr_preventivo", health.tick, monitor, interval=60,
                            on_close=health.journal.close, on_stop=health.stop),
            StoppableWorker("pvr_informe_extraordinario", health.deliver, monitor, interval=60),
        ):
            workers.append(worker)
            worker.start()
    except Exception:
        log_utils.exception("No se pudo iniciar el mantenimiento preventivo PVR.", module="PVR")

    pvr_periodic = StoppableWorker(
        "periodic_pvr_tick",
        _periodic_pvr_worker,
        monitor,
        interval=CHECK_TICK_SECS,
    )

    if not monitor.abortRequested():
        workers.append(pvr_periodic)
        pvr_periodic.start()

    if not monitor.abortRequested():
        bootstrap_worker = StoppableWorker(
            "catalog_bootstrap_once", lambda: _catalog_bootstrap_worker(monitor),
            monitor, run_once=True)
        workers.append(bootstrap_worker)
        bootstrap_worker.start()

    if not monitor.abortRequested() and getattr(constants, "RCLONE_LEGACY_RECOVERY_AUTO_ENABLED", False) is True:
        quiesce.run(lambda: _legacy_recovery_worker(monitor), monitor.abortRequested,
                    worker="legacy_recovery")

    if not monitor.abortRequested() and getattr(constants, "RCLONE_TWO_MOUNT_NORMALIZATION_AUTO_ENABLED", False) is True:
        quiesce.run(_rclone_normalization_worker, monitor.abortRequested)

    if not monitor.abortRequested():
        storage_worker = StoppableWorker(
            "periodic_storage_startup_retry", lambda: _storage_schedule_tick(monitor),
            monitor, interval=5,
        )
        workers.append(storage_worker)
        storage_worker.start()

    if not monitor.abortRequested():
        quiesce.run(lambda: _serialized_storage_worker(
            _rclone_v2_autostart_worker, recovery=True), monitor.abortRequested)

    # Initial cutover was just attempted above. Run subsequent cutover and
    # runtime maintenance in the same worker, not two competing writer lanes.
    # Preserve both checks, their individual writer fences and the startup order.
    maintenance_first = True

    def storage_maintenance_tick():
        nonlocal maintenance_first
        if not maintenance_first:
            _serialized_storage_worker(_rclone_v2_autostart_worker, recovery=True)
        maintenance_first = False
        if not monitor.abortRequested():
            _rclone_runtime_worker(monitor)

    # PVR runs independently. Give mount supervision its first opportunity before
    # launching the library maintenance; do not wait for IPTV/EPG completion.
    if not monitor.abortRequested():
        runtime_worker = StoppableWorker(
            "periodic_rclone_runtime", storage_maintenance_tick,
            monitor, interval=CHECK_TICK_SECS)
        workers.append(runtime_worker)
        runtime_worker.start()

    oneshot_sequence = [
        ("fix_settings_once",   _fix_settings_wrapper),
        ("startup_maintenance", lambda: _startup_maintenance_wrapper(monitor)),
    ]

    log("Iniciando mantenimiento de arranque.", module="CLOUD")

    for name, fn in oneshot_sequence:
        if monitor.abortRequested():
            log("Arranque interrumpido por el cierre de Kodi.", module="CLOUD")
            break
        try:
            t = StoppableWorker(name, fn, monitor, run_once=True)
            workers.append(t)
            t.start()
            while t.is_alive() and not monitor.abortRequested():
                monitor.waitForAbort(0.25)
        except Exception:
            log_utils.exception("No se pudo ejecutar una tarea de arranque.", module="CLOUD")

    if monitor.abortRequested():
        return

    log("Fase de mantenimiento finalizada.", module="CLOUD")

    try:
        stats = get_library_stats()

        total_movies   = int(stats.get("total_movies", 0))
        total_tvshows  = int(stats.get("total_tvshows", 0))
        total_sets     = int(stats.get("total_movie_sets", 0))
        total_episodes = int(stats.get("total_episodes", 0))

        log(f"Biblioteca: {total_movies} películas, {total_tvshows} series.", module="LIBRARY")
        log(f"Sagas: {total_sets}; episodios: {total_episodes}.", "DEBUG", module="LIBRARY")
    except Exception:
        log_utils.exception("Estadísticas de biblioteca no disponibles.",
                            level="WARNING", module="LIBRARY")

    try:
        ALLOW = [
            "service.tvheadend43",
            "pvr.hts",
            "service.cloud.masqelec",
        ]

        addons = get_installed_addons_filtered(ALLOW, include_missing=True)
        versions = [f"{item['id']}: {item['version'] or 'no disponible'}" for item in addons]
        if versions:
            log("Versiones: " + " · ".join(versions), module="ADDONS")
        else:
            log("Versiones de addons no disponibles.", module="ADDONS")
        for line in format_addons_for_log(addons):
            log(line, "DEBUG", module="ADDONS")

    except Exception:
        log("Inventario de addons no disponible.", "WARNING", module="ADDONS")


    workers_periodic = [

        StoppableWorker(
            "periodic_catalog_bootstrap",
            lambda: _catalog_bootstrap_worker(
                monitor, reconcile=True
            ),
            monitor,
            interval=CATALOG_RECOVERY_INTERVAL
        ),

        StoppableWorker("periodic_library_tick", _periodic_library_worker, monitor, interval=CHECK_TICK_SECS),
        StoppableWorker("periodic_scheduler_observation", _observe_schedule, monitor, interval=300),
        StoppableWorker(
            "periodic_rclone_v2_oauth",
            lambda: _serialized_storage_worker(
                _rclone_v2_oauth_worker
            ),
            monitor,
            interval=3600
        ),
    ]
    # Release flags are immutable for this Kodi process. Do not start
    # periodic workers or acquire writer leases for disabled features.
    from lib import frontend_policy
    optional = {
        "legacy_recovery": ("periodic_legacy_recovery", lambda: _legacy_recovery_worker(monitor)),
        "normalization": ("periodic_rclone_normalization", _rclone_normalization_worker),
        "token_sync": ("periodic_rclone_token_tick", lambda: _serialized_storage_worker(rclone_token_sync.tick)),
    }
    for key in frontend_policy.optional_workers(constants):
        name, action = optional[key]
        workers_periodic.append(StoppableWorker(name, action, monitor, interval=CHECK_TICK_SECS))
    workers_periodic.append(StoppableWorker(
        "periodic_report_identity", _refresh_report_identity, monitor, interval=300,
    ))
    firmware_thread = None
    try:
        firmware_thread = (
            firmware_service.create_firmware_worker(
                monitor=monitor,
                library_lock=_LIBRARY_LOCK,
                pvr_lock=_PVR_LOCK,
                logger=log_utils.logger("FIRMWARE"),
                worker_factory=StoppableWorker,
                discovery_schedule=_plan,
            )
        )

        if firmware_thread is not None:
            workers_periodic.append(firmware_thread)

    except Exception:
        log_utils.exception("No se pudo preparar el trabajador de firmware.", module="FIRMWARE")


    workers.extend(workers_periodic)
    for w in workers_periodic:
        try:
            w.start()
        except Exception:
            log_utils.exception("No se pudo iniciar una tarea periódica.", module="CLOUD")


    if not monitor.abortRequested():
        log(f"Trabajadores periódicos Kodi activos antes del informe: "
            f"{sum(w.is_alive() and not getattr(w, '_run_once', False) for w in workers)}.", module="CLOUD")

        # Capturar el primer resultado sin retrasar
        # indefinidamente el informe de arranque.
        if firmware_thread is not None:
            deadline = time.monotonic() + 5.0

            while not firmware_thread.first_tick_done.is_set():
                if monitor.abortRequested():
                    break

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    log("Primera comprobación en curso.", module="FIRMWARE")
                    break

                if monitor.waitForAbort(min(0.1, remaining)):
                    break

        if not monitor.abortRequested():
            log(f"Fases de arranque finalizadas en {time.monotonic() - started:.1f} s.",
                module="CLOUD")
            try:
                quiesce.run(_scheduled_report, monitor.abortRequested)
                report_worker = StoppableWorker(
                    "periodic_startup_report", _scheduled_report, monitor, interval=300,
                )
                workers.append(report_worker)
                report_worker.start()
            except Exception:
                log_utils.exception("No se pudo iniciar la transferencia del informe.", module="REPORT")

    while not monitor.abortRequested():
        if monitor.waitForAbort(SLEEP_INTERVAL_SECS):
            break

    log("Cerrando el servicio Cloud.", module="CLOUD")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "viewlog":
        run_service()
    else:
        path = backend_owner.schedule_path(log_utils.PROFILE_PATH)
        from lib import backend_activation
        activation = backend_activation.activate(path, utils.addon.getAddonInfo("version"))
        with backend_owner.addon(path) as owner:
            run_service(path, owner, activation)



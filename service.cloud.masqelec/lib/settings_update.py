# -*- coding: utf-8 -*-
"""Actualizador independiente de KodiELEC Settings NG/NE (Kodi 21).

Distribución en cloud.masqelec/21; no modifica /usr/share ni addon_data.
La sustitución no se habilita por defecto hasta superar el ensayo en equipo.
"""
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from lib import cloud_version_routes as routes
from lib import tvheadend_platform as platform
from lib import tvheadend_transaction as transaction

ADDON = 'service.coreelec.settings'
MANIFEST = 'system/settings/manifest.json'
ACTIVE = Path('/storage/.kodi/addons') / ADDON
SYSTEM = Path('/usr/share/kodi/addons') / ADDON
STATE = Path('/storage/.kodi/userdata/addon_data/service.cloud.masqelec/settings-update')
VERSION_RE = re.compile(r'(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){1,3}\Z')
SHA_RE = re.compile(r'[0-9a-f]{64}\Z')
MAX_MANIFEST = 65536
MAX_ZIP = 16 * 1024 * 1024
MAX_UNPACK = 64 * 1024 * 1024
MAX_ENTRIES = 4096


class SettingsUpdateError(RuntimeError):
    pass


def require(ok, reason):
    if not ok:
        raise SettingsUpdateError(reason)


def parse_version(value):
    require(type(value) is str and VERSION_RE.fullmatch(value), 'INVALID_VERSION')
    parts = tuple(map(int, value.split('.')))
    return parts + (0,) * (4 - len(parts))


def addon_version(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 256 * 1024, 'BAD_ADDON_XML_SIZE')
    require(b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(), 'UNSAFE_XML')
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise SettingsUpdateError('INVALID_ADDON_XML') from None
    require(root.tag == 'addon' and root.get('id') == ADDON, 'WRONG_ADDON_ID')
    version = root.get('version')
    parse_version(version)
    return version


def local_version(root):
    path = root / 'addon.xml'
    require(not path.is_symlink() and path.is_file(), 'UNSAFE_INSTALLED_ADDON')
    return addon_version(path.read_bytes())


def unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, 'DUPLICATE_JSON_KEY')
        out[key] = value
    return out


def parse_manifest(raw, branch, target):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_MANIFEST, 'INVALID_MANIFEST_SIZE')
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError):
        raise SettingsUpdateError('INVALID_MANIFEST_JSON') from None
    require(type(data) is dict and set(data) == {'schema', 'addon_id', 'kodi_major', 'packages'}, 'INVALID_MANIFEST_FIELDS')
    require(type(data['schema']) is int and data['schema'] == 1, 'INVALID_SCHEMA')
    require(data['addon_id'] == ADDON, 'WRONG_MANIFEST_ADDON')
    require(type(data['kodi_major']) is int and data['kodi_major'] == int(branch) == 21, 'INVALID_KODI_MAJOR')
    entries = data['packages']
    require(type(entries) is list and 1 <= len(entries) <= 2, 'INVALID_PACKAGE_LIST')
    targets = []
    selected = None
    for entry in entries:
        require(type(entry) is dict and set(entry) == {'target', 'version', 'path', 'size', 'sha256'}, 'INVALID_PACKAGE_FIELDS')
        variant = entry['target']
        require(variant in platform.SUPPORTED_ARCHITECTURES and variant not in targets, 'INVALID_PACKAGE_TARGET')
        targets.append(variant)
        parse_version(entry['version'])
        require(entry['path'] == f'system/settings/{variant}/{ADDON}-{entry["version"]}.zip', 'INVALID_PACKAGE_PATH')
        require(type(entry['size']) is int and 0 < entry['size'] <= MAX_ZIP, 'INVALID_PACKAGE_SIZE')
        require(type(entry['sha256']) is str and SHA_RE.fullmatch(entry['sha256']), 'INVALID_PACKAGE_HASH')
        if variant == target:
            selected = entry
    require(selected is not None, 'TARGET_NOT_PUBLISHED')
    return selected


def fetch_bytes(url, maximum, expected=None):
    require(url.startswith('https://raw.githubusercontent.com/masQelec/cloud.masqelec/21/'), 'INVALID_DOWNLOAD_URL')
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            raise SettingsUpdateError('REDIRECT_BLOCKED')
    opener = urllib.request.build_opener(NoRedirect())
    request = urllib.request.Request(url, headers={'User-Agent': 'masQelec-Settings/1', 'Accept-Encoding': 'identity'})
    try:
        with opener.open(request, timeout=30) as response:
            require(response.geturl() == url and response.status == 200, 'HTTP_NOT_VERIFIED')
            require(response.headers.get('Content-Encoding', 'identity').lower() == 'identity', 'UNEXPECTED_ENCODING')
            length = response.headers.get('Content-Length')
            if length is not None:
                require(length.isascii() and length.isdecimal() and int(length) <= maximum, 'BAD_CONTENT_LENGTH')
                if expected is not None:
                    require(int(length) == expected, 'SIZE_MISMATCH')
            data = response.read(maximum + 1)
    except (OSError, urllib.error.URLError) as exc:
        raise SettingsUpdateError('DOWNLOAD_FAILED') from exc
    require(0 < len(data) <= maximum, 'DOWNLOAD_SIZE_LIMIT')
    if expected is not None:
        require(len(data) == expected, 'DOWNLOAD_SIZE_MISMATCH')
    return data


def validate_zip(data, package):
    require(len(data) == package['size'], 'ZIP_SIZE_MISMATCH')
    require(hashlib.sha256(data).hexdigest() == package['sha256'], 'ZIP_SHA256_MISMATCH')
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            require(0 < len(infos) <= MAX_ENTRIES, 'ZIP_MEMBER_LIMIT')
            seen = set()
            unpacked = 0
            for info in infos:
                name = info.filename
                parts = name.rstrip('/').split('/')
                require(info.orig_filename == name and not name.startswith('/') and '\\' not in name and ':' not in name and all(p not in ('', '.', '..') for p in parts) and parts[0] == ADDON, 'UNSAFE_ZIP_PATH')
                require(name not in seen and all(ord(c) >= 32 and ord(c) != 127 for c in name), 'DUPLICATE_OR_INVALID_ZIP_PATH')
                seen.add(name)
                mode = info.external_attr >> 16
                kind = stat.S_IFMT(mode)
                require(kind in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG) and not mode & 0o7000, 'UNSAFE_ZIP_TYPE')
                require(not info.flag_bits & 1, 'ENCRYPTED_ZIP_MEMBER')
                require(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), 'UNSUPPORTED_COMPRESSION')
                unpacked += info.file_size
                require(unpacked <= MAX_UNPACK, 'ZIP_UNPACKED_LIMIT')
            required_files = (
                'addon.xml',
                'service.py',
                'default.py',
                'resources/lib/oeWindows.py',
                'resources/lib/modules/hardware.py',
            )
            if package['target'] == 'Amlogic-ne.aarch64':
                required_files += ('resources/lib/modules/storage.py',)
            for required in required_files:
                require(ADDON + '/' + required in seen, 'MISSING_ADDON_FILE')
            require(addon_version(archive.read(ADDON + '/addon.xml')) == package['version'], 'ZIP_VERSION_MISMATCH')
            require(archive.testzip() is None, 'ZIP_CRC_FAILED')
    except (zipfile.BadZipFile, RuntimeError, ValueError, EOFError, OSError):
        raise SettingsUpdateError('INVALID_ZIP') from None


def extract_candidate(data, directory):
    import io
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for item in archive.infolist():
            parts = item.filename.rstrip('/').split('/')[1:]
            if not parts:
                continue
            out = directory.joinpath(*parts)
            if item.is_dir():
                out.mkdir(parents=True, exist_ok=True)
            else:
                out.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(item) as source, out.open('xb') as dest:
                    shutil.copyfileobj(source, dest, 256 * 1024)
                out.chmod(0o755 if item.external_attr >> 16 & 0o111 else 0o644)


def rpc_call(method, params):
    import xbmc
    try:
        result = json.loads(xbmc.executeJSONRPC(json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params})))
    except (ValueError, TypeError):
        raise SettingsUpdateError('KODI_RPC_UNAVAILABLE') from None
    if type(result) is not dict or result.get('id') != 1:
        raise SettingsUpdateError('KODI_RPC_FAILED method=' + method + ' invalid_response')

    if 'error' in result:
        error = result['error']
        code = error.get('code') if type(error) is dict else 'unknown'
        message = error.get('message', '') if type(error) is dict else ''
        message = str(message).replace('\\n', ' ').replace('\\r', ' ')[:160]
        raise SettingsUpdateError(
            'KODI_RPC_FAILED method={} rpc_code={} rpc_message={!r}'.format(
                method, code, message
            )
        )

    require('result' in result, 'KODI_RPC_FAILED method=' + method + ' missing_result')
    return result['result']


def kodi_state():
    reply = rpc_call('Addons.GetAddonDetails', {'addonid': ADDON, 'properties': ['version', 'enabled']})
    addon = reply.get('addon') if type(reply) is dict else None
    require(type(addon) is dict and addon.get('addonid') == ADDON and type(addon.get('enabled')) is bool, 'KODI_ADDON_STATE_INVALID')
    parse_version(addon.get('version'))
    return addon['version'], addon['enabled']



def wait_version(expected, monitor, attempts=20):
    for n in range(attempts):
        try:
            if kodi_state()[0] == expected:
                return
        except SettingsUpdateError:
            pass
        if n < attempts - 1 and monitor.waitForAbort(1):
            raise SettingsUpdateError('KODI_ABORTED')
    raise SettingsUpdateError('KODI_VERSION_NOT_CONFIRMED')


def write_journal(path, record):
    temp = path.with_suffix('.new')
    require(not path.exists() and not temp.exists(), 'RECOVERY_ALREADY_PENDING')
    with temp.open('x', encoding='utf-8') as handle:
        json.dump(record, handle, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    transaction.sync_directory(path.parent)


def recover_pending():
    """Restore/abort a pending swap without toggling a system addon.

    A pre-swap journal with (ACTIVE=old, candidate=new) is safely
    cancelled; a post-swap journal is reversed atomically. Never clear
    the journal before confirming Kodi and the old on-disk version.
    """
    journal = STATE / 'pending.json'
    require(journal.is_file() and not journal.is_symlink(), 'INVALID_RECOVERY_JOURNAL')
    record = _read_pending_for_boot()
    old, new = record['old'], record['new']
    candidate = STATE / 'candidate'
    require(safe_window(), 'RECOVERY_WINDOW_BUSY')
    observed, enabled = kodi_state()
    require(enabled, 'KODI_ADDON_DISABLED')
    require(not ACTIVE.is_symlink() and not SYSTEM.is_symlink() and not candidate.is_symlink(),
            'UNSAFE_RECOVERY_PATH')
    if record['previous_user']:
        require(ACTIVE.is_dir() and candidate.is_dir(), 'RECOVERY_DIRECTORIES_MISSING')
        a, c = local_version(ACTIVE), local_version(candidate)
        if (a, c) == (old, new):
            # Interrupted BEFORE swap: nothing changed in Kodi or ACTIVE.
            require(observed == old, 'RECOVERY_KODI_VERSION_MISMATCH')
        elif (a, c) == (new, old):
            # Interrupted AFTER swap: preserve old files via atomic exchange.
            require(ACTIVE.stat().st_dev == candidate.stat().st_dev, 'CROSS_DEVICE_SWAP')
            require(safe_window(), 'RECOVERY_WINDOW_BUSY')
            transaction.atomic_exchange(ACTIVE, candidate)
            transaction.sync_directory(ACTIVE.parent)
            rescan()
            wait_version(old, __import__('xbmc').Monitor())
        else:
            raise SettingsUpdateError('RECOVERY_IDENTITY_MISMATCH')
    else:
        require(local_version(SYSTEM) == old, 'SYSTEM_FALLBACK_CHANGED')
        if ACTIVE.is_dir():
            require(local_version(ACTIVE) == new, 'RECOVERY_IDENTITY_MISMATCH')
            failed = STATE / 'failed-install'
            require(not os.path.lexists(failed), 'PREVIOUS_FAILED_INSTALL_PRESENT')
            require(safe_window(), 'RECOVERY_WINDOW_BUSY')
            os.replace(ACTIVE, failed)
            transaction.sync_directory(ACTIVE.parent)
            rescan()
            wait_version(old, __import__('xbmc').Monitor())
        else:
            require(not os.path.lexists(ACTIVE), 'UNSAFE_ACTIVE_PATH')
            require(observed == old, 'RECOVERY_KODI_VERSION_MISMATCH')
    require(kodi_state() == (old, True), 'RECOVERY_NOT_CONFIRMED')
    require(local_version(ACTIVE if record['previous_user'] else SYSTEM) == old,
            'RECOVERY_DISK_NOT_CONFIRMED')
    journal.unlink()
    transaction.sync_directory(STATE)
    # Cleanup occurs AFTER journal finalization; a crash leaves a harmless orphan.
    if candidate.is_dir():
        shutil.rmtree(candidate)
    return 'ROLLED_BACK'


# SETTINGS_UPDATER_158: offline recovery piggybacks on the already protected
# masqelec-tvh-recovery.service before Kodi. Never touch addon_data or /usr/share.
BOOT_MARKER = STATE / 'boot-recovered.json'


def _read_pending_for_boot():
    journal = STATE / 'pending.json'
    require(journal.is_file() and not journal.is_symlink(), 'INVALID_RECOVERY_JOURNAL')
    require(journal.stat().st_size <= 16384, 'RECOVERY_JOURNAL_TOO_LARGE')
    try:
        record = json.loads(journal.read_text(encoding='utf-8'), object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError):
        raise SettingsUpdateError('INVALID_RECOVERY_RECORD') from None
    require(type(record) is dict and set(record) == {'old', 'new', 'previous_user'}, 'INVALID_RECOVERY_RECORD')
    old, new = record['old'], record['new']
    parse_version(old)
    parse_version(new)
    require(type(record['previous_user']) is bool and parse_version(new) > parse_version(old), 'INVALID_RECOVERY_RECORD')
    return record


def _atomic_json(path, record):
    temp = path.with_suffix('.new')
    require(not temp.exists() and not temp.is_symlink(), 'UNSAFE_PENDING_MARKER')
    with temp.open('x', encoding='utf-8') as stream:
        json.dump(record, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)
    transaction.sync_directory(path.parent)


def recover_before_kodi():
    """Restore old addon files before Kodi startup (no JSON-RPC calls).

    Called by the existing Tvheadend pre-Kodi recovery systemd unit.
    An interrupted pre-swap update is cancelled; a completed swap is
    reversed. A boot marker asks Kodi runtime to reconcile the old addon.
    """
    if not STATE.exists():
        return 'NO_PENDING'
    require(STATE.is_dir() and not STATE.is_symlink(), 'UNSAFE_STATE_DIR')
    journal = STATE / 'pending.json'
    if not os.path.lexists(journal):
        return 'NO_PENDING'
    require(not BOOT_MARKER.is_symlink(), 'UNSAFE_BOOT_MARKER')
    from lib import tvheadend_boot as boot
    require(boot.boot_quiescent(), 'BOOT_NOT_QUIESCENT')
    lock = os.open(STATE / 'update.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = _read_pending_for_boot()
        old, new = record['old'], record['new']
        candidate = STATE / 'candidate'
        require(not ACTIVE.is_symlink() and not candidate.is_symlink() and not SYSTEM.is_symlink(), 'UNSAFE_RECOVERY_PATH')
        if record['previous_user']:
            require(ACTIVE.is_dir() and candidate.is_dir(), 'RECOVERY_DIRECTORIES_MISSING')
            observed = (local_version(ACTIVE), local_version(candidate))
            if observed == (new, old):
                require(ACTIVE.stat().st_dev == candidate.stat().st_dev, 'CROSS_DEVICE_SWAP')
                transaction.atomic_exchange(ACTIVE, candidate)
            else:
                require(observed == (old, new), 'RECOVERY_IDENTITY_MISMATCH')
            require(local_version(ACTIVE) == old, 'RESTORED_VERSION_NOT_CONFIRMED')
        else:
            require(local_version(SYSTEM) == old, 'SYSTEM_FALLBACK_CHANGED')
            failed = STATE / 'failed-install'
            require(not failed.is_symlink(), 'UNSAFE_FAILED_INSTALL')
            if ACTIVE.is_dir():
                require(local_version(ACTIVE) == new, 'RECOVERY_IDENTITY_MISMATCH')
                require(not os.path.lexists(failed), 'FAILED_INSTALL_ALREADY_EXISTS')
                os.replace(ACTIVE, failed)
                transaction.sync_directory(ACTIVE.parent)
            else:
                require(not os.path.lexists(ACTIVE), 'UNSAFE_ACTIVE_PATH')
        # Persist the requirement to restore Kodi enabled state before
        # marking file recovery finished (idempotent after power loss).
        _atomic_json(BOOT_MARKER, {'version': old})
        journal.unlink()
        transaction.sync_directory(STATE)
        # Deleting old candidate is optional: failure leaves no corrupt active.
        return 'FILES_RECOVERED'
    finally:
        os.close(lock)


def finalize_boot_recovery(monitor):
    """Reconcile post-boot files with Kodi; never toggle a system addon."""
    require(BOOT_MARKER.is_file() and not BOOT_MARKER.is_symlink(), 'UNSAFE_BOOT_MARKER')
    require(BOOT_MARKER.stat().st_size <= 1024, 'BOOT_MARKER_TOO_LARGE')
    try:
        record = json.loads(BOOT_MARKER.read_text(encoding='utf-8'), object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError):
        raise SettingsUpdateError('INVALID_BOOT_MARKER') from None
    require(type(record) is dict and set(record) == {'version'}, 'INVALID_BOOT_MARKER')
    old = record['version']
    parse_version(old)
    require(not (STATE / 'pending.json').exists(), 'RECOVERY_STILL_PENDING')
    require(local_version(ACTIVE if ACTIVE.is_dir() else SYSTEM) == old,
            'RESTORED_DISK_VERSION_MISMATCH')
    rescan()
    wait_version(old, monitor)
    require(kodi_state() == (old, True), 'KODI_RESTORATION_NOT_CONFIRMED')
    BOOT_MARKER.unlink()
    transaction.sync_directory(STATE)
    return 'BOOT_RECOVERY_CONFIRMED'




def rescan():
    import xbmc
    xbmc.executebuiltin('UpdateLocalAddons', True)


def safe_window():
    """Solo impedir cambios mientras está abierto el Panel de control KodiELEC.

    Los paquetes anteriores a la señal compartida usan una protección
    conservadora para cualquier diálogo modal hasta recibir el nuevo addon.
    """
    import xbmc
    import xbmcgui

    try:
        panel_state = xbmcgui.Window(10000).getProperty('MasQelec.SettingsPanelOpen')
        if panel_state == '1':
            return False
        if panel_state not in ('', '0'):
            return False
        location = ACTIVE if ACTIVE.is_dir() else SYSTEM
        installed_version = parse_version(local_version(location))
        source = location / 'oe.py'

        if source.is_symlink():
            return False

        # Settings anteriores a 21.99.30 no tienen la señal compartida.
        # Mantener la protección legacy mientras se actualizan.
        if installed_version < parse_version('21.99.30'):
            return not xbmc.getCondVisibility('System.HasModalDialog')

        # Las versiones modernas deben incorporar la señal del panel.
        if not source.is_file():
            return False
        with source.open('rb') as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            return False
        return b'MasQelec.SettingsPanelOpen' in raw
    except Exception:
        return False


def ensure_private_state():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not STATE.is_symlink() and stat.S_ISDIR(STATE.lstat().st_mode), 'UNSAFE_STATE_DIR')
    STATE.chmod(0o700)


def run(branch, base, authorized=False):
    """Una actualización en un ciclo. Fail-closed ante journal pendiente.

    El primer despliegue se prueba con authorized=False y no escribe nada.
    """
    if authorized is not True:
        return 'NOT_AUTHORIZED'
    require(branch == '21' and base == routes.raw_base_for_branch(branch), 'INVALID_ROUTE')
    device = platform.detect()
    import xbmc
    monitor = xbmc.Monitor()
    if monitor.abortRequested() or not safe_window():
        return 'DEFERRED_ACTIVITY'
    ensure_private_state()
    lock = os.open(STATE / 'update.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'DEFERRED_BUSY'
        if os.path.lexists(BOOT_MARKER):
            return finalize_boot_recovery(monitor)
        # No iniciar cambios con una recuperación pendiente.
        if (STATE / 'pending.json').exists():
            return recover_pending()
        orphan = STATE / 'candidate'
        if orphan.is_dir() and not orphan.is_symlink():
            shutil.rmtree(orphan)
        elif os.path.lexists(orphan):
            raise SettingsUpdateError('UNSAFE_ORPHAN_CANDIDATE')
        old_version, enabled = kodi_state()
        require(enabled, 'KODI_ADDON_DISABLED')
        require(not ACTIVE.is_symlink() and not SYSTEM.is_symlink(), 'UNSAFE_ADDON_DIRECTORY')
        if ACTIVE.exists():
            require(ACTIVE.is_dir() and local_version(ACTIVE) == old_version, 'INSTALLED_VERSION_MISMATCH')
        else:
            require(local_version(SYSTEM) == old_version, 'SYSTEM_ADDON_VERSION_MISMATCH')
        manifest = fetch_bytes(base + '/' + MANIFEST, MAX_MANIFEST)
        package = parse_manifest(manifest, branch, device.target)
        compare = (parse_version(package['version']) > parse_version(old_version))
        if not compare:
            return 'UP_TO_DATE' if parse_version(package['version']) == parse_version(old_version) else 'LOCAL_NEWER'
        data = fetch_bytes(base + '/' + package['path'], MAX_ZIP, expected=package['size'])
        validate_zip(data, package)
        if monitor.abortRequested() or not safe_window():
            return 'DEFERRED_ACTIVITY'
        # tmpfs para descarga/verificación; /storage para renombrado atómico.
        with tempfile.TemporaryDirectory(prefix='masqelec-settings-', dir='/tmp') as scratch:
            temp_zip = Path(scratch) / 'settings.zip'
            temp_zip.write_bytes(data)
            # Única copia de trabajo persistente antes del intercambio.
            candidate = STATE / 'candidate'
            require(not candidate.exists() and not candidate.is_symlink(), 'CANDIDATE_EXISTS')
            candidate.mkdir(mode=0o700)
            try:
                extract_candidate(temp_zip.read_bytes(), candidate)
                require(local_version(candidate) == package['version'], 'CANDIDATE_VERSION_MISMATCH')
                require(candidate.stat().st_dev == ACTIVE.parent.stat().st_dev, 'CROSS_DEVICE_SWAP')
                if monitor.abortRequested() or not safe_window():
                    return 'DEFERRED_ACTIVITY'
                        # La recuperación offline de TVH debe estar instalada y activa.
                from lib import tvheadend_boot_install as boot_install
                require(boot_install.recovery_ready(), 'BOOT_PROTECTION_NOT_READY')
        # Journal before filesystem swap. System Settings stays enabled.
                require(safe_window(), 'PANEL_OPENED_BEFORE_DISABLE')
                current = {'old':old_version,'new':package['version'],'previous_user':ACTIVE.exists()}
                journal = STATE / 'pending.json'
                write_journal(journal, current)
                try:
                    require(safe_window(), 'PANEL_OPENED_BEFORE_SWAP')
                    if ACTIVE.exists():
                        transaction.atomic_exchange(ACTIVE, candidate)
                    else:
                        os.replace(candidate, ACTIVE)
                    transaction.sync_directory(ACTIVE.parent)
                    rescan()
                    wait_version(package['version'], monitor)
                    require(kodi_state() == (package['version'], True), 'KODI_INSTALL_NOT_CONFIRMED')
                    journal.unlink()
                    return 'UPDATED' if current['previous_user'] else 'INSTALLED'
                except Exception:
                    # Revertir antes de volver a habilitar, sin tocar addon_data.
                    if current['previous_user']:
                        require(candidate.is_dir() and ACTIVE.is_dir(), 'ROLLBACK_DIRECTORIES_MISSING')
                        active_version = local_version(ACTIVE)
                        candidate_version = local_version(candidate)
                        if active_version == package['version'] and candidate_version == old_version:
                            transaction.atomic_exchange(ACTIVE, candidate)
                        else:
                            require(active_version == old_version and candidate_version == package['version'], 'ROLLBACK_IDENTITY_MISMATCH')
                    elif ACTIVE.is_dir():
                        require(local_version(ACTIVE) == package['version'], 'ROLLBACK_IDENTITY_MISMATCH')
                        os.replace(ACTIVE, candidate)
                    rescan()
                    wait_version(old_version, monitor)
                    require(kodi_state() == (old_version, True), 'ROLLBACK_NOT_CONFIRMED')
                    journal.unlink()
                    raise
            finally:
                # No borrar candidate con recuperación pendiente.
                if not (STATE / 'pending.json').exists() and candidate.is_dir():
                    shutil.rmtree(candidate)
    finally:
        os.close(lock)

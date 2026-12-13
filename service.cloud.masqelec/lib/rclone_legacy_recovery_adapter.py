"""Legacy recovery adapter, using only existing authorized account workflows.

No network operation on import. The common writer lease is mandatory for
operational calls. Never publish account data or log configuration contents.
"""
import hashlib
import os
import stat
import time
from pathlib import Path

from lib import constants, device_utils
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_startup_stage as stage
from lib import rclone_two_mount_normalization_guards as checks
from lib import rclone_two_mount_normalization_systemd as sd
from lib import rclone_two_mount_native_writers as native
from lib import rclone_two_mount_journal as journal
from lib import rclone_legacy_recovery_transaction as tx
from lib import rclone_two_mount_plan as plan
from lib import rclone_token_policy as policy
from lib import rclone_conf_merge as conf

UNITS = rollout.LEGACY_SERVICES
LAST_ATTEMPT = None


def release_allowed():
    return all(getattr(constants, flag, False) is True for flag in (
        'RCLONE_LEGACY_RECOVERY_AUTO_ENABLED',
        'RCLONE_TWO_MOUNT_FEATURE_ALLOWED',
        'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED',
        'RCLONE_TWO_MOUNT_AUTO_RECOVERY_ENABLED',
    ))


def pair_valid(before, after):
    """Only OneDrive OAuth changes, same complete layout and identity."""
    policy.validate_master_layout(before)
    policy.validate_master_layout(after)
    if not conf.same_non_token_settings(before, after):
        return False
    old, new = policy.sections(before), policy.sections(after)
    for name in old:
        if old[name].get('type', '').lower() != 'onedrive':
            if old[name] != new[name]:
                return False
    # Verify both crypt dependencies rather than accepting arbitrary OneDrive.
    a = [set(policy.oauth_tokens(plan.account_snapshot(before, i))) for i in (0, 1)]
    b = [set(policy.oauth_tokens(plan.account_snapshot(after, i))) for i in (0, 1)]
    return a == b and len(a[0] | a[1]) == 2


def bundle_digest(before, after, units):
    digest = hashlib.sha256()
    for content in [before, after] + [units[name] for name in UNITS]:
        digest.update(len(content).to_bytes(8, 'big'))
        digest.update(content)
    return digest.hexdigest()


def _private_read(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError('Unsafe private file')
    return stage._read_file(str(path), confidential=True)


class LegacyOperations:
    def __init__(self, *, idle):
        self.idle_callback = idle
        self.lease = None
        self.bundle = None
        self.expected = None
        self.folder = None
        self.reason = 'NO_NEW_TRANSACTION'
        self.controller = sd.NormalizationSystemd(enabled=True, exclusive=self.owned)

    def bind_lease(self, lease):
        self.lease = lease

    def owned(self):
        return self.lease is not None and self.lease.owned()

    def eligible(self):
        # Do not call recovery_required() here: it includes OUR own journal.
        if not (self.owned() and os.geteuid() == 0 and release_allowed()
                and device_utils.get_device_role() == 'CLIENT'
                and rollout.mode(True) == 'legacy'
                and not os.path.lexists(rollout.STATE_PATH)
                and not guard.client_recovery_pending()
                and not fence.normalization_pending()
                and not os.path.lexists(os.path.join(guard.TXN_PARENT, rollout.CANDIDATE_ID))):
            return False
        # An unresolved previous R41 pilot is not authorization for a new write.
        for attempt in Path(guard.LEGACY_TXN_PARENT).parent.glob('r41-legacy-auto-*'):
            phase = attempt / 'install.phase'
            if os.path.lexists(phase):
                if _private_read(phase)[0].strip() not in (b'PREPARED', b'MEDIA_VERIFIED'):
                    return False
        return True

    def idle(self):
        if not self.owned() or self.idle_callback() is not True:
            return False
        from lib import pvr_http
        ok, code, data, _ = pvr_http._tvh_api_get_json('status/activity', timeout_s=5)
        if ok is not True or code != 200 or not isinstance(data, dict):
            return False
        activities, now = data.get('activities'), data.get('current_time')
        if not isinstance(activities, dict) or type(now) is not int or now <= 0:
            return False
        dvr = activities.get('dvr')
        return type(dvr) is int and (dvr == 0 or dvr - now > 900) and self.idle_callback() is True

    def canonical(self):
        return _private_read(Path(stage.LOCAL_CONF))

    def units(self):
        if not checks.canonical_unit_layout(stage.LEGACY_UNIT_DIR):
            raise ValueError('Unverified layout')
        return {name: stage._read_file(os.path.join(stage.LEGACY_UNIT_DIR, name))[0] for name in UNITS}

    def layout(self):
        return self.expected is not None and native.expected_commands(self.units()) == self.expected and native.verify_effective(self.expected)

    def _no_mounts(self):
        return checks.mounts_clear(checks.read_mountinfo())

    def _states(self):
        return {name: self.controller._status(name) for name in UNITS}

    @staticmethod
    def _known_state(s):
        if s['LoadState'] != 'loaded' or s['UnitFileState'] not in ('enabled', 'disabled') or s['NeedDaemonReload'] != 'no':
            return False
        return sd.running(s) or sd.stopped(s) or (
            s['ControlPID'] == 0 and s['MainPID'] == 0 and
            (s['ActiveState'], s['SubState']) in (('activating', 'auto-restart'), ('failed', 'failed')))

    def _writers(self, allowed):
        # A systemd service in auto-restart with no PID is not a writer.
        # All actual rclone processes must still match argv, executable and cgroup.
        def status(name):
            value = native.unit_status(name)
            if (value['MainPID'] == '0' and value['ControlPID'] == '0'
                    and (value['ActiveState'], value['SubState']) in (('activating', 'auto-restart'), ('failed', 'failed'))):
                value = dict(value, ActiveState='inactive', SubState='dead')
            return value
        return native.verify(self.expected, allowed, status=status)

    def _partial_mounts_valid(self):
        entries = checks.protected_mounts(checks.read_mountinfo())
        if not set(entries).issubset(checks.TARGETS):
            return False
        devices = set()
        for path, e in entries.items():
            if e['fstype'] != 'fuse.rclone' or e['fsroot'] != '/' or e['source'] != checks.TARGETS[path] or e['device'] in devices:
                return False
            devices.add(e['device'])
        return True

    def prepare_plan(self):
        """Delegate the authenticated candidate check to the existing client API."""
        if not self.eligible() or not self.idle():
            self.reason = 'DEFERRED_ACTIVITY'
            return None
        mounts = checks.read_mountinfo()
        if checks.legacy_layout_healthy(mounts):
            self.reason = 'LEGACY_HEALTHY'
            return None
        if not checks.mounts_clear(mounts):
            self.reason = 'DEFERRED_PARTIAL_MOUNTS'
            return None
        units = self.units()
        self.expected = native.expected_commands(units)
        if not self.stop_safe():
            self.reason = 'BLOCKED_NATIVE_WRITERS'
            return None
        # Initial recovery must not change previously disabled units.
        if any(s['UnitFileState'] != 'enabled' for s in self._states().values()):
            self.reason = 'BLOCKED_NATIVE_WRITERS'
            return None
        from lib import rclone_two_mount_media_samples as media
        if not media.discover():
            self.reason = 'DEFERRED_MEDIA_VERIFICATION'
            return None
        from lib import rclone_two_mount_client_worker as client
        from lib import rclone_two_mount_client_runtime as runtime
        from lib import rclone_two_mount_master_runtime as master
        from lib import rclone_two_mount_v2_publication as publication
        original, generation = self.canonical()

        def sources():
            raw, _ = self.canonical()
            return raw, tuple(plan.account_snapshot(raw, i) for i in (0, 1))

        _, accounts = sources()
        failed = []
        for i, account in enumerate(accounts):
            state = client._auth_state(i, account)
            if state == 'auth':
                failed.append(i)
            elif state != 'ok':
                self.reason = 'DEFERRED_OAUTH_UNAVAILABLE'
                return None
        if not failed:
            self.reason = 'NO_CONFIRMED_AUTH_FAILURE'
            return None
        if not publication.available():
            self.reason = 'BLOCKED_CANDIDATE'
            return None
        key, token = master._get_device_key(), master._get_gh_token()
        if not key or not token:
            self.reason = 'BLOCKED_CANDIDATE'
            return None
        transport = master.GitHubV2Transport(token)
        merged = original
        replaced = set()
        for i in failed:
            result = runtime.verify_once(account_index=i, auth_status='auth', read_sources=sources,
                head=transport.head, get=transport.get, probe=client._probe_private,
                key=key, release_authorized=True, return_candidate=True)
            if not isinstance(result, dict) or result.get('status') != 'candidate_probe_verified':
                self.reason = 'BLOCKED_CANDIDATE'
                return None
            candidate = result['prepared']['candidate_account']
            names = tuple(policy.oauth_tokens(accounts[i]))
            if len(names) != 1 or not conf.same_non_token_settings(accounts[i], candidate):
                raise ValueError('Account identity changed')
            merged = policy.tokens_from_master(merged, candidate, names, allow_same_refresh=True)
            replaced.update(names)
        old, new = policy.oauth_tokens(original), policy.oauth_tokens(merged)
        if not (pair_valid(original, merged) and all(old[k] == new[k] for k in old if k not in replaced)
                and original != merged and self.canonical() == (original, generation)
                and self.units() == units and self.idle() and self.stop_safe()):
            self.reason = 'BLOCKED_CONFIGURATION_CHANGED'
            return None
        self.bundle = (original, merged, units)
        return bundle_digest(*self.bundle)

    def prepare(self, folder, digest):
        if not self.owned() or self.bundle is None or bundle_digest(*self.bundle) != digest:
            return False
        before, after, units = self.bundle
        if self.canonical()[0] != before or not self.stop_safe():
            return False
        for name, data in [('before.conf', before), ('candidate.conf', after)] + list(units.items()):
            journal._write_new(str(folder / name), data)
        journal._sync(str(folder))
        return True

    def validate(self, folder, digest):
        if not self.owned():
            return False
        journal._private_dir(str(folder))
        before, after = (_private_read(folder / name)[0] for name in ('before.conf', 'candidate.conf'))
        units = {name: _private_read(folder / name)[0] for name in UNITS}
        if before == after or not pair_valid(before, after) or bundle_digest(before, after, units) != digest or self.units() != units:
            return False
        self.bundle = before, after, units
        self.expected = native.expected_commands(units)
        self.folder = folder
        return self.layout()

    def observe(self, folder, digest):
        if not self.owned() or self.bundle is None:
            return 'UNKNOWN'
        before, after, _ = self.bundle
        raw = self.canonical()[0]
        if raw == before:
            return 'BEFORE'
        if raw == after:
            return 'CANDIDATE'
        # This is compatibility, not evidence of how the token changed.
        # Engine allows it only after durable start authorization and real media proof.
        return 'REFRESHED' if pair_valid(after, raw) else 'UNKNOWN'

    def stop_safe(self):
        return (self.eligible() and self.layout() and self.controller._v2_idle()
                and self._no_mounts() and all(self._known_state(s) for s in self._states().values())
                and self._writers(UNITS))

    def frozen(self):
        return (self.owned() and self.layout() and self.controller._v2_idle() and self._no_mounts()
                and all(sd.stopped(s) and s['UnitFileState'] == 'disabled' for s in self._states().values())
                and self._writers(()))

    def stop(self):
        if not self.stop_safe() or not self.idle():
            return False
        # Persistently disable automatic boot starts before stopping.
        for name in UNITS:
            if not self.owned() or not self.layout():
                return False
            state = self.controller._status(name)
            if not self._known_state(state):
                return False
            if state['UnitFileState'] == 'enabled' and not self.controller._control('disable', name):
                return False
        os.sync()
        if not self.stop_safe():
            return False
        for name in UNITS:
            if not self.owned() or not self.layout() or not self._writers(UNITS):
                return False
            state = self.controller._status(name)
            if not sd.stopped(state) and not self.controller._control('stop', name):
                return False
        for _ in range(20):
            if self.frozen():
                return True
            time.sleep(.5)
        return False

    def install(self, folder, digest):
        if not (self.owned() and tx.read_state(folder)['phase'] == 'COMMITTING'
                and self.validate(folder, digest) and self.idle() and self.frozen()
                and self.observe(folder, digest) == 'BEFORE'):
            return False
        _, after, _ = self.bundle
        journal._replace_private(stage.LOCAL_CONF, after)
        return self.canonical()[0] == after

    def start_safe(self):
        if not (self.eligible() and self.folder is not None and self.layout()
                and self.controller._v2_idle() and self._partial_mounts_valid()
                and all(self._known_state(s) for s in self._states().values()) and self._writers(UNITS)):
            return False
        state = tx.read_state(self.folder)
        return (state['phase'] in ('START_REQUESTED', 'MOUNTS_HEALTHY', 'MEDIA_VERIFIED')
                and self.observe(self.folder, state['plan']) in ('CANDIDATE', 'REFRESHED'))

    def start_missing(self):
        if not self.start_safe() or not self.idle():
            return False
        for name in UNITS:
            if not self.start_safe():
                return False
            s = self.controller._status(name)
            if s['UnitFileState'] == 'disabled':
                if not self.controller._control('enable', name):
                    return False
            s = self.controller._status(name)
            if s['UnitFileState'] != 'enabled':
                return False
            if sd.stopped(s) or s['ActiveState'] == 'failed':
                if not self.controller._control('start', name):
                    return False
            elif not self._known_state(s):
                return False
        return True

    def healthy(self):
        return (self.start_safe() and all(sd.running(s) and s['UnitFileState'] == 'enabled' for s in self._states().values())
                and checks.legacy_layout_healthy(checks.read_mountinfo()))

    def media_verified(self):
        from lib import rclone_two_mount_media_samples as media
        from lib import rclone_two_mount_client_worker as client
        if not self.healthy():
            return False
        samples = media.discover()
        return (isinstance(samples, (tuple, list)) and len(samples) == 2
                and all(client._media_check(i, samples) for i in (0, 1)) and self.healthy())


def tick(*, idle):
    global LAST_ATTEMPT
    if not release_allowed():
        return 'DISABLED'
    try:
        if device_utils.get_device_role() != 'CLIENT':
            return 'NOT_CLIENT'
        if rollout.mode(True) != 'legacy':
            return 'NOT_LEGACY'
        parent = guard.LEGACY_TXN_PARENT
        pending = guard.legacy_recovery_pending(parent)
        now = time.monotonic()
        if not pending and LAST_ATTEMPT is not None and now - LAST_ATTEMPT < 3600:
            return 'DEFERRED_COOLDOWN'
        ops = LegacyOperations(idle=idle)
        if not pending:
            LAST_ATTEMPT = now
        result = tx.execute(parent, ops, authorized=True, prepare_plan=None if pending else ops.prepare_plan)
        return ops.reason if result == 'NO_NEW_TRANSACTION' else result
    except Exception:
        return 'RECOVERY_REVIEW_REQUIRED'

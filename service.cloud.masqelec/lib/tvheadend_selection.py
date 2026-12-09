"""Use the firmware selector for the updater and for runtime identity checks."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

from lib import tvheadend_transaction as tx

FACTORY = Path("/usr/share/kodi/addons/service.tvheadend43")
SELECTOR = Path("/usr/lib/coreelec/tvheadend-select.py")


def selected(user, factory=FACTORY, selector=SELECTOR):
    # Keep the pre-R31 behavior on firmware without the selector.
    if not selector.is_file():
        return user
    try:
        result = subprocess.run(
            ["/usr/bin/python3", str(selector), "--path"], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise tx.TransactionError("TVH_SELECTION_UNVERIFIED") from error
    for root in (factory, user):
        if result.returncode == 0 and result.stdout == str(root) + "\n":
            return root
    raise tx.TransactionError("TVH_SELECTION_UNVERIFIED")


def seed_factory(factory, active, transaction_root, expected):
    """Provide an exchangeable rollback copy without replacing the running factory tree."""
    if active.parent.resolve() != active.parent:
        raise tx.TransactionError("UNSAFE_ACTIVE_ADDON_PARENT")
    seed = transaction_root / "factory-seed"
    needed = sum(path.stat().st_size for path in factory.rglob("*") if path.is_file())
    if shutil.disk_usage(transaction_root).free < needed + 32 * 1024 * 1024:
        raise tx.TransactionError("INSUFFICIENT_FACTORY_SEED_SPACE")
    shutil.copytree(factory, seed, symlinks=True)
    tx.sync_tree(seed)
    if tx.identity(seed) != expected:
        raise tx.TransactionError("FACTORY_SEED_IDENTITY_MISMATCH")
    if os.path.lexists(active):
        if active.resolve() != active or not stat.S_ISDIR(active.lstat().st_mode):
            raise tx.TransactionError("UNSAFE_ACTIVE_ADDON_PATH")
        # The superseded addon remains in the private transaction archive.
        tx.atomic_exchange(seed, active)
    else:
        os.rename(seed, active)
        tx.sync_directory(active.parent)
        tx.sync_directory(transaction_root)

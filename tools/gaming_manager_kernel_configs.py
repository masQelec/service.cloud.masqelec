"""Persistent local kernel configuration pins for all native port imports."""
from pathlib import Path
from lib import native_port_manifest as native
from lib import gaming_runtime_evidence_export as ex
from gaming_manager_port_import import kernel_pin
from gaming_manager_simple_profiles import (
    NG, NE, COMMON_BUILD_DEFAULTS, kernel_compatibility, atomic, locked
)

FILE = "port-kernels-v1.json"
TARGETS = (NG, NE)
SCHEMA = "gaming-manager-kernel-configs/1"


def check(pins, recipe):
    native.require(type(pins) is dict and set(pins) == set(TARGETS), "PORT_KERNEL_CONFIGS_REQUIRED")
    paths = {}
    for target, pin in pins.items():
        native.require(type(pin) is dict and set(pin) == {"path", "sha256"}
                       and native.valid_hash(pin["sha256"]), "PORT_KERNEL_PIN")
        native.require(kernel_pin(pin["path"]) == pin, "PORT_KERNEL_CONFIG_CHANGED")
        paths[target] = Path(pin["path"])
    native.require(paths[NG] != paths[NE], "PORT_KERNEL_TARGETS_DISTINCT")
    kernel_compatibility(recipe, paths)
    return paths


def read(state):
    path = Path(state) / FILE
    if not path.exists() and not path.is_symlink():
        return None
    doc = ex.decode(ex.private_read(path, 16384), 16384)
    native.require(type(doc) is dict and set(doc) == {"schema", "pins"}
                   and doc["schema"] == SCHEMA, "PORT_KERNEL_SETTINGS")
    return doc["pins"]


def _write(folder, paths, recipe):
    pins = {target: kernel_pin(str(path)) for target, path in paths.items()}
    check(pins, recipe)
    atomic(folder / FILE, native.canonical({"schema": SCHEMA, "pins": pins}))
    return pins


def save(state, paths, recipe=COMMON_BUILD_DEFAULTS):
    """One explicit configuration change, not a per-port input."""
    with locked(state) as folder:
        return _write(folder, paths, recipe)


def discover(home=None):
    """Only generated configs in target-specific KodiELEC/CoreELEC build trees.
    Never substitute an arbitrary source defconfig or another target's config.
    """
    home = Path.home() if home is None else Path(home)
    result = {}
    for target in TARGETS:
        found = {}
        for repo in ("KodiELEC", "CoreELEC"):
            root = home / "GitHub" / repo
            for build in sorted(root.glob("build.CoreELEC-" + target + "-*")):
                if build.is_symlink() or not build.is_dir():
                    continue
                for path in [*sorted(build.glob("build/linux-*/.config")),
                             *sorted([*build.glob("linux-*/.config"),
                                    *build.glob("linux-*/build/.config")])]:
                    if not path.is_file() or path.is_symlink():
                        continue
                    pin = kernel_pin(str(path))
                    found.setdefault(pin["sha256"], path)
        native.require(found, "PORT_KERNEL_NOT_FOUND_" + target)
        native.require(len(found) == 1, "PORT_KERNEL_AMBIGUOUS_" + target)
        result[target] = next(iter(found.values()))
    return result


def redetect(state, recipe=COMMON_BUILD_DEFAULTS, *, home=None):
    return save(state, discover(home), recipe)


def resolve(state, recipe, *, home=None):
    """Use the verified existing pins, or initialize once from unambiguous builds.
    A saved pin that changed is not silently replaced.
    """
    with locked(state) as folder:
        pins = read(folder)
        if pins is None:
            pins = _write(folder, discover(home), recipe)
        return check(pins, recipe)

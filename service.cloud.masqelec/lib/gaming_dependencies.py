"""Addon-contained Gaming dependencies for the running Python ABI."""
from pathlib import Path
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[1] / "resources" / "gaming-python"


def platform_path():
    abi = sysconfig.get_config_var("SOABI")
    targets = {"cpython-311-arm-linux-gnueabihf": "armhf",
               "cpython-311-aarch64-linux-gnu": "arm64"}
    name = targets.get(abi)
    if name:
        path = ROOT / name
        if path.is_dir():
            return path
    return None


def enable():
    selected = platform_path()
    paths = (ROOT / "common", selected)
    for path in paths:
        if path is not None and path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))


def native_library():
    path = platform_path()
    if path and (path / "libfuse3.so.3").is_file() and any(path.glob("pyfuse3*.so")):
        return path
    return None

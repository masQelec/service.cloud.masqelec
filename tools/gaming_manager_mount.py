"""Explicit local transition to RO/cache-off for an already qualified crypt mount."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import time
import tempfile

from gaming_import_transfer import lock, private_dir
from gaming_remote_qualification import (discover, cache_observation, preflight, STATE,
                                         REMOTE, BINARY, DirectRead, direct_inventory)
from gaming_manager import require_stable_mount

UNIT="gaming-cloud.service"
# Exact supported mount options. Never copy unknown arguments/credentials into a unit.
FLAGS={"--config","--cache-dir","--vfs-cache-mode","--vfs-cache-max-size",
       "--vfs-cache-max-age","--vfs-cache-poll-interval","--vfs-write-back",
       "--dir-cache-time","--poll-interval","--buffer-size","--transfers",
       "--checkers","--umask","--log-level"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def readonly_args(args, binding):
    require(args[:3]==[BINARY,"mount",REMOTE] and args[3:4]==[str(binding.mount)],"MOUNT_COMMAND_UNEXPECTED")
    flags={}
    for token in args[4:]:
        key,sep,value=token.partition("=")
        require(sep and key in FLAGS and key not in flags and re.fullmatch(r"[a-zA-Z0-9_./:+-]+",value),
                "MOUNT_OPTION_UNSUPPORTED")
        flags[key]=value
    require(flags.get("--config")==str(binding.config) and flags.get("--cache-dir")==str(binding.cache_dir)
            and flags.get("--vfs-cache-mode")==binding.cache_mode,"MOUNT_CONFIG_CHANGED")
    flags["--vfs-cache-mode"]="off"
    # Cache-only tuning is unnecessary for this mount. Keep other known options.
    for key in ("--vfs-cache-max-size","--vfs-cache-max-age","--vfs-cache-poll-interval","--vfs-write-back"):
        flags.pop(key,None)
    return args[:4]+[k+"="+v for k,v in flags.items()]+["--read-only"]


def systemctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],stderr=subprocess.DEVNULL,timeout=120).decode().strip()


def settle():
    for _ in range(30):
        try:
            return discover()
        except (OSError,ValueError):
            time.sleep(1)
    raise ValueError("MOUNT_START_TIMEOUT")


def switch(*, confirmed=False):
    require(confirmed,"EXPLICIT_NO_WRITERS_CONFIRMATION_REQUIRED")
    binding=discover()
    if binding.readonly and binding.cache_mode=="off":
        require_stable_mount(binding)
        return "ALREADY_READONLY"
    require(not binding.readonly and binding.cache_mode=="full","MOUNT_MODE_UNEXPECTED")
    require(systemctl("show","-p","MainPID","--value",UNIT)==str(binding.pid),"MOUNT_UNIT_PID_MISMATCH")
    args=(Path("/proc")/str(binding.pid)/"cmdline").read_bytes().decode().rstrip("\0").split("\0")
    result=readonly_args(args,binding)
    require(all(re.fullmatch(r"[a-zA-Z0-9_./:=+-]+",v) for v in result),"SYSTEMD_ARGUMENT_UNSAFE")
    conf=Path.home()/".config/systemd/user"/(UNIT+".d")
    conf.mkdir(parents=True,exist_ok=True)
    require(conf.resolve()==conf,"DROPIN_PATH_UNSAFE")
    drop=conf/"90-masqelec-producer-ro.conf"
    require(not drop.exists() and not drop.is_symlink(),"DROPIN_ALREADY_EXISTS")
    data=("[Service]\nExecStart=\nExecStart="+" ".join(result)+"\n").encode()
    report=preflight(binding)
    require(report["inventory_match"] and report["cache_observation"]=="NO_DIRTY_METADATA_OBSERVED",
            "CACHE_OR_INVENTORY_UNVERIFIED")
    private_dir(STATE)
    with lock(STATE):
        binding.check()
        require(cache_observation(binding)==("NO_DIRTY_METADATA_OBSERVED",0),"VFS_DIRTY")
        inventory=direct_inventory(DirectRead(binding))
        created=False
        stopped=False
        try:
            stopped=True
            systemctl("stop",UNIT)
            require(cache_observation(binding)==("NO_DIRTY_METADATA_OBSERVED",0),"VFS_DIRTY_AFTER_STOP")
            # O_EXCL; never overwrite another operator's drop-in.
            fd,tmp=tempfile.mkstemp(prefix=".producer-ro-",dir=conf)
            try:
                with os.fdopen(fd,"wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(tmp,drop,follow_symlinks=False)
                created=True
            finally:
                Path(tmp).unlink(missing_ok=True)
            systemctl("daemon-reload")
            systemctl("start",UNIT)
            new=settle()
            require(new.account==binding.account and new.config==binding.config and new.mount==binding.mount,
                    "ACCOUNT_CHANGED")
            require_stable_mount(new)
            final=preflight(new)
            require(final["inventory_match"] and direct_inventory(DirectRead(new))==inventory,"INVENTORY_CHANGED")
            return "READONLY_CACHE_OFF"
        except BaseException:
            if stopped:
                if created:
                    systemctl("stop",UNIT)
                    require(drop.read_bytes()==data,"DROPIN_CHANGED_DURING_ROLLBACK")
                    drop.unlink()
                    systemctl("daemon-reload")
                systemctl("start",UNIT)
            raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-no-writers",action="store_true")
    args=parser.parse_args()
    try:
        print("MOUNT="+switch(confirmed=args.confirm_no_writers))
        print("GAMINGCLOUD_WRITE=NO")
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        reason=str(exc)
        print("BLOCKED="+(reason if re.fullmatch(r"[A-Z0-9_]+",reason) else type(exc).__name__))
        raise SystemExit(2) from None


if __name__=="__main__":
    os.umask(0o077)
    main()

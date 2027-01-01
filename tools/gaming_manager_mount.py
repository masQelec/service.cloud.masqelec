"""Explicit local transition to RO/cache-off for an already qualified crypt mount."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import time
import tempfile
import stat
import json
import pwd
from dataclasses import replace

from gaming_import_transfer import lock, private_dir
from gaming_remote_qualification import (discover, cache_observation, preflight, STATE,
                                         REMOTE, DirectRead, direct_inventory)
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
    require(args[:3]==[binding.binary,"mount",REMOTE] and args[3:4]==[str(binding.mount)],"MOUNT_COMMAND_UNEXPECTED")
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


def system_control(*args):
    cmd = ["/usr/bin/systemctl", "--system", *args]
    if args[0] != "show":
        cmd = ["/usr/bin/sudo", "-n", *cmd]
    return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=120).decode().strip()


def owner(binding):
    matches = []
    for scope, ctl in (("user", systemctl), ("system", system_control)):
        try:
            pid = ctl("show", "-p", "MainPID", "--value", UNIT)
        except subprocess.CalledProcessError:
            continue
        if pid == str(binding.pid):
            matches.append((scope, ctl))
    require(len(matches) == 1, "MOUNT_UNIT_PID_MISMATCH")
    return matches[0]


def system_dropin(conf, data):
    # No sudoers policy is installed. An existing administrator must explicitly
    # authenticate in a terminal; these are fixed destinations, never GUI input.
    require(conf == Path("/etc/systemd/system") / (UNIT + ".d"), "DROPIN_PATH_UNSAFE")
    sudo = ["/usr/bin/sudo", "-n"]
    def run(*args):
        return subprocess.check_output([*sudo, *args], timeout=120).decode().strip()
    if not conf.exists():
        run("/usr/bin/mkdir", "-m", "0755", str(conf))
    info = conf.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
            and conf.resolve() == conf, "DROPIN_PATH_UNSAFE")
    drop = conf / "90-masqelec-producer-ro.conf"
    require(not drop.exists() and not drop.is_symlink(), "DROPIN_ALREADY_EXISTS")
    # Install into a root-owned temporary file; link atomically without overwrite.
    with tempfile.NamedTemporaryFile() as source:
        source.write(data)
        source.flush()
        tmp = run("/usr/bin/mktemp", str(conf / ".producer-ro-XXXXXXXX"))
        require(re.fullmatch(re.escape(str(conf)) + r"/\.producer-ro-[A-Za-z0-9]+", tmp), "DROPIN_PATH_UNSAFE")
        try:
            run("/usr/bin/install", "-o", "root", "-g", "root", "-m", "0644", source.name, tmp)
            require(Path(tmp).read_bytes() == data, "DROPIN_CONTENT_CHANGED")
            run("/usr/bin/ln", "-T", tmp, str(drop))
        finally:
            try:
                run("/usr/bin/rm", "-f", tmp)
            except subprocess.SubprocessError:
                # A root-owned inert temporary file is safer than hiding an installed drop-in.
                pass


def remove_system_dropin(drop, data):
    require(drop == Path("/etc/systemd/system") / (UNIT + ".d") / "90-masqelec-producer-ro.conf"
            and not drop.is_symlink() and drop.stat().st_uid == 0
            and drop.read_bytes() == data, "DROPIN_CHANGED_DURING_ROLLBACK")
    subprocess.check_output(["/usr/bin/sudo", "-n", "/usr/bin/rm", str(drop)], timeout=120)



def settle():
    for _ in range(30):
        try:
            return discover()
        except (OSError,ValueError):
            time.sleep(1)
    raise ValueError("MOUNT_START_TIMEOUT")


def switch(*, confirmed=False, authorize_system=False, restore=False):
    require(confirmed,"EXPLICIT_NO_WRITERS_CONFIRMATION_REQUIRED")
    binding=discover()
    scope, ctl = owner(binding)
    if not restore and binding.readonly and binding.cache_mode=="off":
        require_stable_mount(binding)
        return "ALREADY_READONLY"
    require((binding.readonly and binding.cache_mode=="off") if restore else
            (not binding.readonly and binding.cache_mode=="full"), "MOUNT_MODE_UNEXPECTED")
    require(scope != "system" or authorize_system, "SYSTEM_MOUNT_ADMIN_AUTHORIZATION_REQUIRED")
    if scope == "system":
        require(ctl("show","-p","User","--value",UNIT)==pwd.getpwuid(os.geteuid()).pw_name,
                "SYSTEM_MOUNT_USER_UNEXPECTED")
        require(systemctl("show","-p","ActiveState","--value",UNIT) in {"inactive","failed"},
                "RESIDUAL_USER_UNIT_REQUIRES_REVIEW")
        # Fail before stopping if the administrator has not authenticated.
        subprocess.check_output(["/usr/bin/sudo","-n","-v"], timeout=30)
    args=(Path("/proc")/str(binding.pid)/"cmdline").read_bytes().decode().rstrip("\0").split("\0")
    result=readonly_args([a for a in args if a!="--read-only"],binding) if restore else readonly_args(args,binding)
    require(all(re.fullmatch(r"[a-zA-Z0-9_./:=+-]+",v) for v in result),"SYSTEMD_ARGUMENT_UNSAFE")
    conf=(Path.home()/".config/systemd/user" if scope=="user" else Path("/etc/systemd/system"))/(UNIT+".d")
    if scope=="user": conf.mkdir(parents=True,exist_ok=True)
    require(conf.resolve()==conf,"DROPIN_PATH_UNSAFE")
    drop=conf/"90-masqelec-producer-ro.conf"
    data=("[Service]\nExecStart=\nExecStart="+" ".join(result)+"\n").encode()
    def exists_exact():
        return (not drop.is_symlink() and drop.is_file() and drop.read_bytes()==data)
    require(exists_exact() if restore else not drop.exists() and not drop.is_symlink(),
            "DROPIN_MISSING_OR_CHANGED" if restore else "DROPIN_ALREADY_EXISTS")

    def create():
        if scope=="system":
            system_dropin(conf,data)
        else:
            fd,tmp=tempfile.mkstemp(prefix=".producer-ro-",dir=conf)
            try:
                with os.fdopen(fd,"wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(tmp,drop,follow_symlinks=False)
            finally:
                Path(tmp).unlink(missing_ok=True)

    def remove():
        require(exists_exact(), "DROPIN_CHANGED_DURING_ROLLBACK")
        if scope=="system": remove_system_dropin(drop,data)
        else: drop.unlink()

    def clean_cache():
        if restore and not (binding.cache_dir/"vfsMeta").exists() and not (binding.cache_dir/"vfsMeta").is_symlink():
            return True
        observed=replace(binding,cache_mode="full") if restore else binding
        return cache_observation(observed)==("NO_DIRTY_METADATA_OBSERVED",0)

    report=preflight(binding)
    require(report["inventory_match"] and (report["cache_observation"]=="OFF_NO_DISK_CACHE" if restore else report["cache_observation"]=="NO_DIRTY_METADATA_OBSERVED"),
            "CACHE_OR_INVENTORY_UNVERIFIED")
    private_dir(STATE)
    with lock(STATE):
        binding.check()
        require(owner(binding)[0] == scope, "MOUNT_UNIT_PID_MISMATCH")
        require(clean_cache(),"VFS_DIRTY")
        inventory=direct_inventory(DirectRead(binding))
        if scope=="system":
            require(systemctl("show","-p","ActiveState","--value",UNIT) in {"inactive","failed"},
                    "RESIDUAL_USER_UNIT_REQUIRES_REVIEW")
            subprocess.check_output(["/usr/bin/sudo","-n","-v"], timeout=30)
        created=False
        stopped=False
        try:
            stopped=True
            ctl("stop",UNIT)
            require(clean_cache(),"VFS_DIRTY_AFTER_STOP")
            if restore: remove()
            else: create()
            created=True
            ctl("daemon-reload")
            ctl("start",UNIT)
            new=settle()
            require(new.account==binding.account and new.config==binding.config and new.mount==binding.mount,
                    "ACCOUNT_CHANGED")
            require((new.binary,new.binary_identity)==(binding.binary,binding.binary_identity), "RCLONE_EXECUTABLE_CHANGED")
            require((not new.readonly and new.cache_mode=="full") if restore else
                    (new.readonly and new.cache_mode=="off"), "MOUNT_MODE_UNEXPECTED")
            require(owner(new)[0]==scope, "MOUNT_UNIT_PID_MISMATCH")
            require_stable_mount(new)
            final=preflight(new)
            require(final["inventory_match"] and direct_inventory(DirectRead(new))==inventory,"INVENTORY_CHANGED")
            return "READWRITE_CACHE_FULL" if restore else "READONLY_CACHE_OFF"
        except BaseException:
            if stopped:
                if created:
                    ctl("stop",UNIT)
                    if restore: create()
                    else: remove()
                    ctl("daemon-reload")
                ctl("start",UNIT)
                restored=settle()
                require(restored.account==binding.account and restored.config==binding.config
                        and restored.mount==binding.mount and restored.readonly==binding.readonly
                        and restored.cache_mode==binding.cache_mode and owner(restored)[0]==scope
                        and (restored.binary,restored.binary_identity)==(binding.binary,binding.binary_identity),
                        "MOUNT_ROLLBACK_UNVERIFIED")
                require_stable_mount(restored)
            raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-no-writers",action="store_true")
    parser.add_argument("--inspect-owner",action="store_true",help="Read-only ownership check")
    parser.add_argument("--restore-rw",action="store_true",help="Restore the original unit by removing only the exact managed RO drop-in")
    parser.add_argument("--authorize-system",action="store_true",help="Explicit administrator-authorized system-unit transition; requires sudo authentication")
    args=parser.parse_args()
    try:
        if args.inspect_owner:
            b=discover()
            scope,_=owner(b)
            print(json.dumps({"scope":scope,"pid":b.pid,"mount_id":b.mount_id,"readonly":b.readonly,"cache_mode":b.cache_mode,"binary":b.binary}))
            return
        print("MOUNT="+switch(confirmed=args.confirm_no_writers,authorize_system=args.authorize_system,restore=args.restore_rw))
        print("GAMINGCLOUD_WRITE=NO")
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        reason=str(exc)
        print("BLOCKED="+(reason if re.fullmatch(r"[A-Z0-9_]+",reason) else type(exc).__name__))
        raise SystemExit(2) from None


if __name__=="__main__":
    os.umask(0o077)
    main()

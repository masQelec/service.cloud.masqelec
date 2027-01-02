#!/usr/bin/env python3
"""GM-R07-B: local-only deterministic data image and dm-verity tree builder.

No signing, transfer, mount, catalogue, cache or service operations.
The existing SquashFS descriptor validator is the authority for geometry.
"""
import argparse
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv

EPOCH = 0
BLOCK = 131072
MAX_IMAGE = 64 * 1024**3
CHUNK = 1024**2
SALT_DOMAIN = b"masqelec-gaming-squashfs-verity-salt/1\0"
DENIED = {"saves", "savestates", "states", "userdata", "shadercache", "credentials",
          "config", "configs", "settings", "scripts", "runtime", "bin", "lib",
          "passwords", "secrets", "backups"}
DENIED_FILE = {"settings.txt", "options.txt", "credentials.json", "rclone.conf", "config.ini"}
DENIED_SUFFIX = {".exe", ".dll", ".so", ".dylib", ".sh", ".bat", ".cmd", ".ps1",
                 ".py", ".pl", ".elf", ".pem", ".key", ".pfx", ".p12"}
MAGICS = (b"\x7fELF", b"MZ", b"#!", b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe",
          b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"-----BEGIN PRIVATE KEY",
          b"-----BEGIN OPENSSH PRIVATE KEY", b"-----BEGIN RSA PRIVATE KEY",
          b"-----BEGIN EC PRIVATE KEY", b"-----BEGIN ENCRYPTED PRIVATE KEY")
SQUASH_ARGS = ("-noappend", "-noI", "-noD", "-noF", "-noX", "-no-fragments",
               "-no-xattrs", "-all-root", "-b", str(BLOCK), "-processors", "2",
               "-mkfs-time", str(EPOCH), "-all-time", str(EPOCH), "-no-progress")


def require(ok, code):
    native.require(ok, code)


def canonical_path(path):
    path = Path(path).absolute()
    require(path == path.resolve(strict=True), "BUILD_PATH_ALIAS")
    return path


def allowed(name):
    parts = Path(name).parts
    require(all(p.casefold() not in DENIED for p in parts), "BUILD_PERSONAL_OR_RUNTIME_PATH")
    leaf = parts[-1].casefold()
    require(leaf not in DENIED_FILE and Path(leaf).suffix not in DENIED_SUFFIX
            and not re.search(r"\.so(?:\.|$)", leaf), "BUILD_EXECUTABLE_OR_PRIVATE_PATH")


def signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def inventory(root, destination=None):
    """Bounded traversal with no-follow file opens, optional normalized private copy."""
    root = canonical_path(root)
    require(root.is_dir(), "BUILD_SOURCE")
    root_info = root.stat()
    rows, seen, walked = [], set(), set()
    total = 0
    def add(row):
        require(len(rows) < 10000, "BUILD_ENTRY_LIMIT")
        rows.append(row)
    for dirname, dirs, files, fd in os.fwalk(root, topdown=True, follow_symlinks=False):
        rel = Path(dirname).relative_to(root)
        walked.add(rel.as_posix())
        dirs.sort()
        files.sort()
        for name in dirs:
            path = (rel/name).as_posix()
            allowed(path)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            require(stat.S_ISDIR(info.st_mode) and info.st_dev == root_info.st_dev
                    and not info.st_mode & 0o7000, "BUILD_DIRECTORY_TYPE")
            seen.add(path)
            add({"path": path, "kind": "directory"})
            if destination is not None:
                (destination/path).mkdir(mode=0o755)
        for name in files:
            path = (rel/name).as_posix()
            allowed(path)
            f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(f, "rb") as stream:
                info = os.fstat(stream.fileno())
                require(stat.S_ISREG(info.st_mode) and info.st_dev == root_info.st_dev
                        and info.st_nlink == 1 and not info.st_mode & 0o7111,
                        "BUILD_FILE_TYPE_OR_MODE")
                require(info.st_size <= 2**34 and total + info.st_size <= MAX_IMAGE,
                        "BUILD_DATA_LIMIT")
                h = hashlib.sha256()
                count = 0
                first = True
                out = (destination/path).open("xb") if destination is not None else None
                try:
                    while chunk := stream.read(CHUNK):
                        if first:
                            require(not chunk.startswith(MAGICS), "BUILD_EXECUTABLE_OR_PRIVATE_MAGIC")
                            first = False
                        count += len(chunk)
                        require(count <= info.st_size, "BUILD_SOURCE_CHANGED")
                        h.update(chunk)
                        if out is not None:
                            out.write(chunk)
                    require(count == info.st_size and signature(info) == signature(os.fstat(stream.fileno())),
                            "BUILD_SOURCE_CHANGED")
                    require(signature(info) == signature(os.stat(name, dir_fd=fd, follow_symlinks=False)),
                            "BUILD_SOURCE_CHANGED")
                finally:
                    if out is not None:
                        out.close()
                if destination is not None:
                    os.chmod(destination/path, 0o644)
                    os.utime(destination/path, (EPOCH,EPOCH))
                total += count
                add({"path":path,"kind":"file","bytes":count,"sha256":h.hexdigest()})
    require(walked == seen | {"."} and signature(root_info) == signature(root.stat()),
            "BUILD_SOURCE_CHANGED")
    rows.sort(key=lambda x:x["path"])
    native.validate_entries(rows, prepared_marker=False)
    if destination is not None:
        for path in sorted(seen, key=lambda x:x.count("/"), reverse=True):
            os.chmod(destination/path, 0o755)
            os.utime(destination/path, (EPOCH,EPOCH))
        os.chmod(destination,0o755)
        os.utime(destination,(EPOCH,EPOCH))
    return rows


def run_tool(args):
    env = {"PATH":"/usr/bin:/bin:/usr/sbin:/sbin","LC_ALL":"C","TZ":"UTC",
           "HOME":str(Path.home())}
    return subprocess.run(list(map(str,args)), env=env, check=False,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", timeout=7200)


def checked_output(args, result):
    require(result.returncode == 0, "BUILD_TOOL_FAILED:"+Path(args[0]).name
            +":exit="+str(result.returncode)+"\n"+result.stdout[-2000:])
    return result.stdout


def command(args):
    return checked_output(args, run_tool(args))


def tool_version(tool, path, option):
    args = [path, option]
    result = run_tool(args)
    # Some unsquashfs releases print their version and use a nonzero
    # informational exit. Never extend this exception to extraction/verification.
    lines = result.stdout.strip().splitlines()
    if (tool == "unsquashfs" and option == "-version"
            and result.returncode in (1, 2) and lines
            and re.fullmatch(r"unsquashfs version [0-9]+(?:\.[0-9]+)+(?: \([0-9/.-]+\))?", lines[0])):
        return result.stdout.strip()
    return checked_output(args, result).strip()


def digest_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def tools_info():
    result = {}
    for tool, option in (("mksquashfs","-version"),("unsquashfs","-version"),("veritysetup","--version")):
        path = shutil.which(tool, path="/usr/bin:/bin:/usr/sbin:/sbin")
        require(path is not None, "BUILD_TOOL_MISSING:"+tool)
        path = Path(path).resolve(strict=True)
        result[tool] = {"path":str(path),"sha256":digest_file(path),
                        "version":tool_version(tool,path,option)}
    return result


def check_superblock(image, settings=None):
    from gaming_manager_simple_profiles import BUILD_DEFAULTS, audit_image
    settings = settings or BUILD_DEFAULTS
    # SquashFS v4 little-endian fields through s_major/s_minor.
    with Path(image).open("rb") as f:
        header = f.read(32)
    require(len(header)==32, "BUILD_SUPERBLOCK")
    magic, _, stamp, block, fragments, _, log, _, _, major, minor = struct.unpack("<5I6H",header)
    require(magic==0x73717368 and stamp==EPOCH and block==settings["block_bytes"] and block==1<<log
            and fragments==0 and (major,minor)==(4,0), "BUILD_SUPERBLOCK")
    audit=audit_image(image)
    require(audit["compressor"]==("gzip" if settings["compression"]=="none" else settings["compression"]), "BUILD_COMPRESSION_MISMATCH")
    if settings["compression"]=="none":
        require(audit["uncompressed_inodes"] and audit["uncompressed_data"], "BUILD_COMPRESSION_MISMATCH")


def verity_geometry(size, digest):
    require(type(size) is int and 0 < size <= MAX_IMAGE and size%4096==0
            and native.valid_hash(digest), "BUILD_IMAGE_SIZE_OR_HASH")
    # Salt is public; its deterministic domain binds this exact immutable image.
    salt = native.sha(SALT_DOMAIN+bytes.fromhex(digest))
    return {"format":1,"algorithm":"sha256","data_block_bytes":4096,
            "hash_block_bytes":4096,"data_blocks":size//4096,
            "hash_offset_bytes":4096,"tree_bytes":sq.verity_tree_bytes(size//4096),
            "salt":salt}


def make_verity(image, tree, size, digest, executable):
    v = verity_geometry(size,digest)
    # Reserve the exact tree length and zero the unused initial offset.
    with tree.open("xb") as f:
        f.truncate(v["tree_bytes"])
    stdout=command([executable,*dv.options(v),"format",image,tree])
    roots=re.findall(r"^Root hash:\s*([0-9a-f]{64})\s*$",stdout,re.M)
    require(len(roots)==1,"BUILD_VERITY_ROOT")
    v.update(root_hash=roots[0],tree_sha256=digest_file(tree))
    sq.verity(v,size)
    dv.tree_check(tree,v)
    command([executable,*dv.options(v),"verify",image,tree,v["root_hash"]])
    dv.tree_check(tree,v)
    require(sq.image_index(image)[:2]==(size,digest),"BUILD_IMAGE_CHANGED")
    return v


def build_recipe(settings, kernel_configs=None, approved=False):
    from gaming_manager_simple_profiles import BUILD_DEFAULTS, build_settings, kernel_compatibility
    settings=build_settings(dict(settings or BUILD_DEFAULTS))
    if settings!=BUILD_DEFAULTS:
        require(approved is True,"BUILD_EXPLICIT_APPROVAL")
        kernel_compatibility(settings,kernel_configs)
    args=list(SQUASH_ARGS)
    args[args.index("-b")+1]=str(settings["block_bytes"])
    if settings["compression"]!="none":
        for flag in ("-noI","-noD","-noF","-noX"): args.remove(flag)
        args.extend(["-comp",settings["compression"]])
        if settings["level"] is not None:
            args.extend(["-Xcompression-level",str(settings["level"])])
    return settings,args


def build(source, output, *, settings=None, kernel_configs=None, approved=False, progress=None):
    emit=progress or (lambda *_:None)
    settings,args=build_recipe(settings,kernel_configs,approved)
    source = canonical_path(source)
    output = Path(output).absolute()
    parent = canonical_path(output.parent)
    require(not output.exists() and not output.is_symlink() and output.name not in ("",".",".."),
            "BUILD_OUTPUT_EXISTS")
    require(not output.is_relative_to(source) and not source.is_relative_to(output),
            "BUILD_OUTPUT_INSIDE_SOURCE")
    cloud = (Path.home()/"GamingCloud").resolve()
    require(not source.is_relative_to(cloud) and not output.is_relative_to(cloud),
            "BUILD_LOCAL_ONLY")
    # Refuse a real mount as output/source. Source data is local, not the live mount.
    require(not source.is_mount() and not output.parent.is_mount(), "BUILD_MOUNT_ROOT")
    versions = tools_info()
    with tempfile.TemporaryDirectory(prefix=".gm-squashfs-",dir=parent) as tmp:
        work=Path(tmp)
        stage=work/"stage"
        stage.mkdir()
        emit(25,"Copia local de recursos")
        entries=inventory(source,stage)
        require(inventory(source)==entries and inventory(stage)==entries,"BUILD_SNAPSHOT_CHANGED")
        raw_inventory=native.canonical(entries)
        require(len(raw_inventory)<=native.LIMIT-4096,"BUILD_INVENTORY_LIMIT")
        resource_revision=native.sha(raw_inventory)
        result=work/"result"
        result.mkdir(mode=0o700)
        image=result/"game.squashfs"
        emit(40,"Compresión SquashFS")
        command([versions["mksquashfs"]["path"],stage,image,*args])
        check_superblock(image,settings)
        size,digest,blocks=sq.image_index(image)
        require(size%4096==0 and size>0 and native.valid_hash(digest),"BUILD_IMAGE_ALIGNMENT")
        extracted=work/"extracted"
        emit(55,"Extracción y comparación de contenido")
        command([versions["unsquashfs"]["path"],"-no-progress","-processors","2","-d",extracted,image])
        require(inventory(extracted)==entries,"BUILD_EXTRACTED_INVENTORY")
        emit(70,"Generación y verificación DM-Verity")
        v=make_verity(image,result/"hash.verity",size,digest,versions["veritysetup"]["path"])
        report={"schema":"gaming-manager-squashfs-build/1",
                "resource_revision":resource_revision,"data_bytes":sum(x.get("bytes",0) for x in entries),
                "files":sum(x["kind"]=="file" for x in entries),
                "directories":sum(x["kind"]=="directory" for x in entries),
                "image":{"bytes":size,"sha256":digest,"block_bytes":sq.BLOCK,"blocks":blocks},
                "verity":v,"recipe":{"args":args,"epoch":EPOCH,"tools":versions},
                "signed":False,"published":False}
        (result/"inventory.json").write_bytes(raw_inventory)
        (result/"report.json").write_bytes(native.canonical(report))
        require(not output.exists() and not output.is_symlink(),"BUILD_OUTPUT_EXISTS")
        # No catalogue or remote state. Atomic rename of a complete local result.
        rename_noreplace(result,output)
    return report


def rename_noreplace(source, output):
    # Linux RENAME_NOREPLACE prevents an empty directory race from replacing
    # someone else's output, unlike plain os.rename on directories.
    libc=ctypes.CDLL(None,use_errno=True)
    require(hasattr(libc,"renameat2"),"BUILD_ATOMIC_RENAME_UNAVAILABLE")
    fn=libc.renameat2
    fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
    fn.restype=ctypes.c_int
    if fn(-100,os.fsencode(source),-100,os.fsencode(output),1):
        err=ctypes.get_errno()
        if err == errno.EEXIST:
            raise ValueError("BUILD_OUTPUT_EXISTS")
        raise OSError(err,os.strerror(err))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--settings-state",type=Path)
    p.add_argument("--game-id")
    p.add_argument("--ng-kernel-config",type=Path)
    p.add_argument("--ne-kernel-config",type=Path)
    p.add_argument("--authorize-build",action="store_true")
    args=p.parse_args()
    os.umask(0o077)
    from gaming_manager_simple_profiles import load,NG,NE,effective_build,common_build_settings
    require(not args.game_id or args.settings_state,"BUILD_SETTINGS_STATE_REQUIRED")
    if args.game_id:
        import re
        require(re.fullmatch(r"gc-[0-9a-f]{32}",args.game_id) is not None,"PORT_SETTINGS_ID")
    settings=common_build_settings(effective_build(load(args.settings_state),args.game_id)) if args.settings_state else None
    if args.settings_state: require(args.authorize_build,"BUILD_EXPLICIT_APPROVAL")
    configs={NG:args.ng_kernel_config,NE:args.ne_kernel_config} if args.ng_kernel_config and args.ne_kernel_config else None
    report=build(args.source,args.output,settings=settings,kernel_configs=configs,approved=args.authorize_build)
    print(json.dumps({k:v for k,v in report.items() if k not in {"recipe","image"}},
                     indent=2))
    print("IMAGE_SHA256="+report["image"]["sha256"])
    print("GM_R07_B_LOCAL_BUILD=PASS")
    print("PUBLICATION=NO; SIGNING=NO; MOUNT_MODIFIED=NO")


if __name__=="__main__":
    main()

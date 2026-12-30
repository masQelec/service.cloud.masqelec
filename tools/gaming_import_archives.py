"""Private archive staging. No extraction into GamingCloud; no launch decisions."""
import ctypes as C
import ctypes.util
import os
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
from gaming_import import canonical_root, separate, safe_destination, open_source, hash_stream, plan, classify
from lib import gaming_navigation as nav

ARCHIVES = {".zip", ".7z"}
ARCADE = {"arcade","mame","mame2000","mame2003","mame2003plus","mame2010","fbneo","fba","neogeo"}
MAX_BYTES = 32 * 1024**3
MAX_MEMBERS = 10000
MAX_STAGE = 64 * 1024**3
IGNORE = {".txt", ".nfo", ".diz", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".md"}
# Only unambiguous conventional cartridge/container extensions. ISO, BIN,
# CHD, PBP, ZIP etc. need a declared platform; no inference from a game title.
EXT_PLATFORM = {ext: system for system, exts in {
    "nes":"nes fds unf unif", "snes":"sfc smc fig swc", "gba":"gba",
    "gb":"gb", "gbc":"gbc", "n64":"z64 n64 v64", "nds":"nds dsi",
    "3ds":"3ds cia", "megadrive":"md gen smd", "sega32x":"32x",
    "gamegear":"gg", "mastersystem":"sms", "pcengine":"pce",
    "atari2600":"a26", "atari5200":"a52", "atari7800":"a78",
    "lynx":"lnx", "jaguar":"j64 jag", "wonderswan":"ws wsc",
    "ngp":"ngp ngc", "amiga":"adf adz dms ipf", "wii":"wbfs",
}.items() for ext in exts.split()}
PROFILE = {"psp":{"iso","cso","chd","pbp"},
           "psx":{"iso","chd","pbp"}, "ps2":{"iso","chd","cso"},
           "gc":{"iso","rvz","gcz"}, "wii":{"iso","wbfs","rvz","gcz"},
           "dreamcast":{"cdi","chd","iso"}, "saturn":{"chd","iso"}}
ALIASES={"genesis":"megadrive","sms":"mastersystem","gamecube":"gc"}
KNOWN=set(EXT_PLATFORM.values())|set(PROFILE)|set(ALIASES)|ARCADE

def declared_platform(rel, explicit):
    if explicit:
        return explicit
    if len(rel.parts)>1:
        name=rel.parts[0].lower()
        if name in KNOWN:
            return name
    return None

def standalone(path, system):
    suffix=path.suffix.lower().lstrip(".")
    if classify(path)!="NEW":
        return False
    profile=ALIASES.get(system,system)
    if profile in PROFILE:
        return suffix in PROFILE[profile]
    # Do not silently route a known foreign cartridge into the wrong system.
    owner=EXT_PLATFORM.get(suffix)
    return not owner or owner==ALIASES.get(system,system)

def require(ok, code):
    if not ok:
        raise ValueError(code)

def archive_members(path, output=None, expected_digest=None):
    """Use libarchive as a decoder, never its filesystem extraction API."""
    name = ctypes.util.find_library("archive")
    require(name, "LIBARCHIVE_MISSING")
    lib = C.CDLL(name)
    def fn(name, result, *args):
        f = getattr(lib, name)
        f.restype, f.argtypes = result, list(args)
        return f
    P, I, S, L = C.c_void_p, C.c_int, C.c_char_p, C.c_int64
    new = fn("archive_read_new",P)
    zipfmt = fn("archive_read_support_format_zip",I,P)
    seven = fn("archive_read_support_format_7zip",I,P)
    op = fn("archive_read_open_fd",I,P,I,C.c_size_t)
    nxt = fn("archive_read_next_header",I,P,C.POINTER(P))
    fmt = fn("archive_format",I,P)
    close = fn("archive_read_free",I,P)
    entryname = fn("archive_entry_pathname_utf8",S,P)
    kind = fn("archive_entry_filetype",I,P)
    size = fn("archive_entry_size",L,P)
    link = fn("archive_entry_hardlink",S,P)
    sym = fn("archive_entry_symlink",S,P)
    encrypted = fn("archive_entry_is_encrypted",I,P)
    read = fn("archive_read_data",C.c_ssize_t,P,P,C.c_size_t)
    a = new()
    require(a, "ARCHIVE_INIT_FAILED")
    seen, prefixes, files, total = {}, {}, [], 0
    try:
        require(zipfmt(a)==0 and seven(a)==0, "ARCHIVE_DECODER_UNAVAILABLE")
        with open_source(path.parent,(path.name,)) as src:
            before=os.fstat(src.fileno())
            require(stat.S_ISREG(before.st_mode),"ARCHIVE_SOURCE_INVALID")
            require(op(a,src.fileno(),65536)==0,"ARCHIVE_CORRUPT")
            e = P()
            buf = C.create_string_buffer(1024**2)
            while True:
                ret = nxt(a,C.byref(e))
                if ret == 1: break
                require(ret==0,"ARCHIVE_CORRUPT_OR_ENCRYPTED")
                require((fmt(a)&0xff0000) == {".zip":0x50000,".7z":0xe0000}[path.suffix.lower()], "ARCHIVE_FORMAT_MISMATCH")
                raw = entryname(e)
                require(raw, "ARCHIVE_FILENAME_INVALID")
                try: name = raw.decode("utf-8").rstrip("/")
                except UnicodeError: raise ValueError("ARCHIVE_FILENAME_INVALID") from None
                parts = name.split("/")
                require(not any(x in ("",".","..") for x in parts) and "\\" not in name
                        and ":" not in name and not any(ord(ch)<32 for ch in name), "ARCHIVE_UNSAFE_PATH")
                try: safe_destination("roms/test/"+name)
                except ValueError: raise ValueError("ARCHIVE_UNSAFE_PATH") from None
                typ = kind(e)
                require(typ in (stat.S_IFREG,stat.S_IFDIR) and not link(e) and not sym(e), "ARCHIVE_LINK_OR_SPECIAL_FILE")
                require(encrypted(e)==0, "ARCHIVE_ENCRYPTED")
                key = name.casefold()
                require(key not in seen and len(seen)<MAX_MEMBERS,"ARCHIVE_DUPLICATE_OR_LIMIT")
                for i in range(1,len(parts)+1):
                    prefix = "/".join(parts[:i])
                    require(prefix.casefold() not in prefixes or prefixes[prefix.casefold()]==prefix,"ARCHIVE_PATH_COLLISION")
                    prefixes[prefix.casefold()]=prefix
                    if i==len(parts): break
                    require(prefix.casefold() not in seen or seen[prefix.casefold()] == (prefix,stat.S_IFDIR), "ARCHIVE_PATH_COLLISION")
                require(not (typ==stat.S_IFREG and any(k.startswith(key+"/") for k in seen)), "ARCHIVE_PATH_COLLISION")
                seen[key]=(name,typ)
                if typ == stat.S_IFDIR: continue
                n = size(e)
                require(0<=n<=MAX_BYTES-total,"ARCHIVE_SIZE_LIMIT")
                total+=n
                dest = output.joinpath(*parts) if output else None
                if dest:
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    require(shutil.disk_usage(output).free >= n+256*1024**2,"ARCHIVE_DISK_SPACE")
                f = dest.open("xb") if dest else None
                got = 0
                try:
                    while True:
                        count = read(a,buf,len(buf))
                        require(count>=0,"ARCHIVE_CORRUPT_OR_ENCRYPTED")
                        if not count: break
                        got+=count
                        require(got<=n,"ARCHIVE_SIZE_MISMATCH")
                        if f: f.write(buf.raw[:count])
                finally:
                    if f: f.close()
                require(got==n,"ARCHIVE_SIZE_MISMATCH")
                files.append(PurePosixPath(name))
            require(files,"ARCHIVE_EMPTY")
            if expected_digest is not None:
                src.seek(0)
                require(hash_stream(src)==expected_digest,"ARCHIVE_SOURCE_CHANGED")
            after=os.fstat(src.fileno())
            require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)==
                    (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns),"ARCHIVE_SOURCE_CHANGED")
    finally:
        close(a)
    return files

def prepare(source, mount, platform, output):
    source, mount = canonical_root(source), canonical_root(mount)
    separate(source,mount)
    separate(source,output.absolute())
    separate(mount,output.absolute())
    if platform is not None:
        require(nav.PLATFORM.fullmatch(platform),"IMPORT_PLATFORM_REQUIRED")
    paths=[]
    def walk_error(exc): raise exc
    for directory, dirs, names in os.walk(source,followlinks=False,onerror=walk_error):
        for name in dirs+names:
            require(not (Path(directory)/name).is_symlink(),"SOURCE_SYMLINK")
        dirs[:]=sorted(d for d in dirs if not d.startswith(".") and d.casefold() not in nav.REDACTED_DIRS)
        paths.extend(Path(directory)/n for n in sorted(names) if not n.startswith(".") and n.casefold() not in nav.REDACTED_DIRS)
        require(len(paths)<=nav.MAX_ENTRIES,"IMPORT_FILE_LIMIT")
    if platform=="ports" or (platform and not any(p.suffix.lower() in ARCHIVES for p in paths)):
        result=plan(source,mount,platform)
        output.mkdir(mode=0o700)
        return result
    output.mkdir(mode=0o700)
    stage=output/"prepared"
    stage.mkdir(mode=0o700)
    work=output/"archive-work"
    work.mkdir(mode=0o700)
    occupied=set()
    total=0
    reviews=[]
    def review(rel,reason,members=()):
        reviews.append({"source":str(rel),"reason":reason,"members":[str(p) for p in members][:100]})
    def put(src, rel):
        nonlocal total
        key=str(rel).casefold()
        require(key not in occupied,"ARCHIVE_DESTINATION_COLLISION")
        occupied.add(key)
        total+=src.stat().st_size
        require(total<=MAX_STAGE and shutil.disk_usage(stage).free>=src.stat().st_size+256*1024**2,"ARCHIVE_STAGE_LIMIT")
        dest=stage/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        with open_source(src.parent,(src.name,)) as f, dest.open("xb") as target:
            hash_stream(f,target)
    def target(rel,system,name):
        if platform:
            return rel.parent/name
        # Preserve subdirectories within a recognized platform folder.
        folder=rel.parent
        if declared_platform(rel,None):
            folder=Path(*rel.parts[1:-1])
        return Path(system)/folder/name
    try:
        for i,path in enumerate(paths):
            rel=path.relative_to(source)
            system=declared_platform(rel,platform)
            if path.suffix.lower() not in ARCHIVES:
                if path.suffix.lower() in IGNORE:
                    continue
                chosen=system or EXT_PLATFORM.get(path.suffix.lower().lstrip("."))
                if not chosen or not standalone(path,chosen):
                    review(rel,"IMPORT_PLATFORM_OR_DEPENDENCIES_REVIEW")
                else:
                    put(path,target(rel,chosen,path.name))
                continue
            snapshot=work/("input"+path.suffix.lower())
            require(path.stat().st_size<=MAX_BYTES and shutil.disk_usage(work).free>=path.stat().st_size+256*1024**2,"ARCHIVE_SIZE_LIMIT")
            with open_source(source,rel.parts) as f, snapshot.open("xb") as out:
                hash_stream(f,out)
            if system in ARCADE:
                archive_members(snapshot)
                put(snapshot,target(rel,system,path.name))
            else:
                extracted=work/"members"
                extracted.mkdir()
                members=archive_members(snapshot,extracted)
                candidates=[]
                unresolved=[]
                for member in members:
                    if member.suffix.lower() in IGNORE:
                        continue
                    chosen=system or EXT_PLATFORM.get(member.suffix.lower().lstrip("."))
                    if not chosen or not standalone(member,chosen):
                        unresolved.append(member)
                    else:
                        candidates.append((member,chosen))
                # Never extract a partial compound game: if a member is
                # ambiguous or a dependency, the entire archive needs review.
                if unresolved or not candidates:
                    review(rel,"ARCHIVE_DEPENDENCIES_REVIEW" if unresolved else "ARCHIVE_AMBIGUOUS_OR_UNSUPPORTED",members)
                else:
                    for member,chosen in candidates:
                        # EBOOT.PBP is a generic filename; keep its enclosing
                        # directory (or archive stem) to avoid merging titles.
                        name=Path(member.name)
                        if member.name.casefold()=="eboot.pbp":
                            name=Path(member.parent.name or path.stem)/member.name
                        put(extracted.joinpath(*member.parts),target(rel,chosen,name))
                shutil.rmtree(extracted)
            snapshot.unlink()
        work.rmdir()
        result=plan(stage,mount,platform, verified_archives=True)
        if reviews:
            with (output/"review.json").open("x",encoding="utf-8") as f:
                json.dump({"schema":1,"items":reviews},f,ensure_ascii=False,indent=2)
        return result
    except BaseException:
        shutil.rmtree(work,ignore_errors=True)
        shutil.rmtree(stage,ignore_errors=True)
        raise

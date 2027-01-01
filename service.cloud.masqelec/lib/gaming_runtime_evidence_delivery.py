"""Opt-in local outbox delivery via restricted OpenSSH; no automatic deployment."""
import hashlib
import hmac
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import time

from . import gaming_runtime_evidence_export as ex
from . import native_port_manifest as native

SCHEMA="gaming-runtime-evidence-receipt/1"
DOMAIN=b"masqelec-gaming-runtime-evidence-receipt-v1\0"
DIRECTORY="runtime-evidence-delivery-v1"
CONFIG="runtime-evidence-delivery-config-v1.json"
MAX_ACK=4096
MAX_SECONDS=15
SEND_BYTES_S=512*1024
SEND_CHUNK=16*1024
COMMAND="masqelec-evidence-receive-v1"
USER=re.compile(r"[a-z_][a-z0-9_-]{0,31}")
HOST=re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")


def receipt(raw, credential, receiver):
    eid,body=ex.verify(raw,credential)
    producer,key,secret=ex.credentials(credential)
    ex.require(type(receiver) is str and ex.LABEL.fullmatch(receiver),"DELIVERY_RECEIVER")
    row={"schema":SCHEMA,"receiver_id":receiver,"producer_id":producer,"key_id":key,
         "evidence_id":eid,"report_sha256":body["report_sha256"],
         "envelope_sha256":native.sha(raw),"status":"DURABLY_IMPORTED"}
    return ex.canonical({"body":row,"mac":hmac.new(secret,DOMAIN+ex.canonical(row),hashlib.sha256).hexdigest()})


def verify_receipt(ack,raw,credential,receiver):
    ex.require(type(ack) is bytes and len(ack)<=MAX_ACK and
               hmac.compare_digest(ack,receipt(raw,credential,receiver)),"DELIVERY_RECEIPT")
    return ex.decode(ack,MAX_ACK)["body"]


def private_dir(path):
    path=ex.private_profile(path)
    ex._private_dir(path)
    return path


def config(profile):
    row=ex.decode(ex.private_read(profile/CONFIG,8192),8192)
    ex.require(type(row) is dict and set(row)=={"receiver_id","host","user","port","identity_file","known_hosts","enabled"}
               and row["enabled"] is True and type(row["receiver_id"]) is str and ex.LABEL.fullmatch(row["receiver_id"])
               and type(row["host"]) is str and HOST.fullmatch(row["host"]) and ".." not in row["host"]
               and type(row["user"]) is str and USER.fullmatch(row["user"])
               and type(row["port"]) is int and 1<=row["port"]<=65535,"DELIVERY_CONFIG")
    for field in ("identity_file","known_hosts"):
        ex.require(type(row[field]) is str,"DELIVERY_SSH_FILE")
        path=Path(row[field])
        ex.require(path.is_absolute() and path.resolve(strict=True)==path and
                   not path.is_relative_to(profile/ex.OUTBOX) and
                   re.fullmatch(r"/[A-Za-z0-9_./-]+",str(path)),"DELIVERY_SSH_FILE")
        info=path.lstat()
        ex.require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
                   and stat.S_IMODE(info.st_mode)==0o600 and info.st_size>0,"DELIVERY_SSH_FILE")
    ex.require(row["identity_file"]!=row["known_hosts"],"DELIVERY_SSH_FILE")
    return row


def ssh_args(row):
    # No inherited SSH config, agent, passwords, forwarding or host trust on first use.
    return ["/usr/bin/ssh","-F","/dev/null","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes",
            "-o","GlobalKnownHostsFile=/dev/null","-o","UserKnownHostsFile="+row["known_hosts"],
            "-o","IdentitiesOnly=yes","-o","IdentityAgent=none","-o","ClearAllForwardings=yes",
            "-o","ProxyCommand=none","-o","ConnectTimeout=3","-o","ConnectionAttempts=1",
            "-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
            "-o","LogLevel=ERROR","-i",row["identity_file"],"-p",str(row["port"]),
            "--",row["user"]+"@"+row["host"],COMMAND]


def exchange(args,raw,*,timeout=MAX_SECONDS,allowed=lambda:True):
    """Bounded pipes/deadline and conservative sender pacing. No remote stderr."""
    ex.require(type(raw) is bytes and len(raw)<=ex.MAX_BYTES,"DELIVERY_SIZE")
    deadline=time.monotonic()+timeout
    ex.require(allowed() is True,"DELIVERY_DEFERRED")
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          close_fds=True) as proc:
        try:
            os.set_blocking(proc.stdin.fileno(),False)
            result=bytearray()
            offset=0
            next_send=next_check=time.monotonic()
            while True:
                now=time.monotonic()
                ex.require(now<deadline,"DELIVERY_TIMEOUT")
                if now>=next_check:
                    ex.require(allowed() is True,"DELIVERY_DEFERRED")
                    next_check=time.monotonic()+0.5
                    continue
                if offset==len(raw) and not proc.stdin.closed:
                    proc.stdin.close()  # receiver requires EOF
                waiting=not proc.stdin.closed
                writers=[proc.stdin] if waiting and now>=next_send else []
                until=min(deadline,next_check,next_send if waiting and not writers else deadline)
                readable,writable,_=select.select([proc.stdout],writers,[],max(0,until-now))
                if readable:
                    data=os.read(proc.stdout.fileno(),MAX_ACK+1-len(result))
                    if not data:
                        ex.require(not waiting,"DELIVERY_TRUNCATED")
                        break
                    result.extend(data)
                    ex.require(len(result)<=MAX_ACK,"DELIVERY_ACK_LIMIT")
                if writable:
                    try:
                        count=os.write(proc.stdin.fileno(),raw[offset:offset+SEND_CHUNK])
                    except BlockingIOError:
                        continue
                    ex.require(count>0,"DELIVERY_PIPE")
                    offset+=count
                    next_send=time.monotonic()+count/SEND_BYTES_S
            ex.require(proc.wait(timeout=max(0.01,deadline-time.monotonic()))==0,"DELIVERY_SSH_FAILED")
            return bytes(result)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def commit_receipt(root,dest,ack):
    pending=root/(".pending-"+dest.name)
    if os.path.lexists(pending):
        previous=ex.private_read(pending,MAX_ACK)
        ex.require(ack.startswith(previous),"DELIVERY_PENDING_CONFLICT")
        if previous!=ack:
            pending.unlink()
            ex._sync(root)
    if not os.path.lexists(pending):
        ex._write_new(pending,ack)
    else:
        fd=os.open(pending,os.O_RDONLY|os.O_NOFOLLOW)
        try: os.fsync(fd)
        finally: os.close(fd)
    ex._sync(root)
    try: os.link(pending,dest,follow_symlinks=False)
    except FileExistsError:
        ex.require(hmac.compare_digest(ex.private_read(dest,MAX_ACK),ack),"DELIVERY_RECEIPT_CONFLICT")
    ex._sync(root)
    pending.unlink()
    ex._sync(root)


def deliver_one(profile,credential,receiver,send,*,allowed=lambda:True):
    """At most one committed envelope per tick; exact ACK before skipping on retry.
    Separate receipt directory keeps the C outbox format unchanged. No deletion.
    """
    profile=ex.private_profile(profile)
    out=ex.Outbox(profile,credential)
    receipts=profile/DIRECTORY
    try:
        receipts.mkdir(mode=0o700)
        ex._sync(profile)
    except FileExistsError:
        pass
    private_dir(receipts)
    # Independent lock; no outbox lock held over network. Recovery/final publish
    # are coordinated via the C lock; completed files are immutable.
    from . import quiesce as q
    import fcntl
    with q._lock(".delivery-lock",fcntl.LOCK_EX|fcntl.LOCK_NB,receipts):
        out.recover()
        with out.lock():
            ids,_,_=out.inventory()
            paths=[out.root/("evidence-"+eid+".json") for eid in sorted(ids)]
        # Fail closed on tampered receipts and bound persistent storage.
        receipt_paths=list(receipts.iterdir())
        receipt_ids={p.name.removeprefix(".pending-") for p in receipt_paths if p.name!=".delivery-lock"}
        ex.require(len(receipt_paths)<=2*ex.MAX_REPORTS+1 and len(receipt_ids)<=ex.MAX_REPORTS and
                   all(p.name==".delivery-lock" or re.fullmatch(r"(?:\.pending-)?receipt-[0-9a-f]{64}\.json",p.name)
                       for p in receipt_paths),"DELIVERY_RECEIPT_LIMIT")
        for path in paths:
            if not os.path.lexists(path):
                continue
            raw=ex.private_read(path,ex.MAX_BYTES)
            eid,_=ex.verify(raw,credential)
            ex.require(path.name=="evidence-"+eid+".json","DELIVERY_FILENAME")
            dest=receipts/("receipt-"+eid+".json")
            pending=receipts/(".pending-"+dest.name)
            if os.path.lexists(dest):
                ack=ex.private_read(dest,MAX_ACK)
                verify_receipt(ack,raw,credential,receiver)
                if os.path.lexists(pending):
                    commit_receipt(receipts,dest,ack)
                continue
            if dest.name not in receipt_ids:
                ex.require(len(receipt_ids)<ex.MAX_REPORTS,"DELIVERY_RECEIPT_LIMIT")
            if os.path.lexists(pending):
                ack=ex.private_read(pending,MAX_ACK)
                try: verify_receipt(ack,raw,credential,receiver)
                except ValueError: pass  # resend; only exact prefix may be replaced
                else:
                    commit_receipt(receipts,dest,ack)
                    return "RECOVERED"
            if allowed() is not True:
                return "DEFERRED"
            ack=send(raw)
            verify_receipt(ack,raw,credential,receiver)
            commit_receipt(receipts,dest,ack)
            return "DELIVERED"
        return "IDLE"

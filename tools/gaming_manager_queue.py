"""Private persistent queue client and systemd user worker for Gaming Manager."""
import argparse
import os
from pathlib import Path
import re
import sys
import time
from lib import gaming_catalog as c
from lib.rclone_two_mount_journal import _replace_private
from gaming_manager_desktop_model import Jobs, TASKS, json_at, fail, MOUNT
from gaming_import_transfer import private_dir


class PersistentJobs:
    """GUI never starts or owns the child: server polls durable requests."""
    def __init__(self,state):
        state=Path(state).absolute()
        if any(state.resolve().is_relative_to(root.resolve()) for root in (MOUNT, Path(__file__).parents[1])):
            fail("STATE_MUST_BE_OUTSIDE_REPO_AND_MOUNT")
        state.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        if state.parent.resolve()!=state.parent:
            fail("STATE_PARENT_UNSAFE")
        self.state=private_dir(state)
        self.rows={}
        self.pending=[]
        self.child=None
        self.active=None
        self.persistent=True
        self.tick()

    def save(self,row):
        Jobs.save(self,row)

    def submit(self,action,fields):
        # Reuse exact N21 validation/snapshotting, with persistent command record.
        jid=Jobs.submit(self,action,fields)
        self.pending.clear()
        return jid

    def tick(self):
        rows={}
        for path in sorted(self.state.glob("job-*")):
            if path.is_symlink() or not re.fullmatch(r"job-[a-f0-9]{32}",path.name):
                continue
            try:
                row=json_at(path,"job.json",32768)
                if row["id"]==path.name and row["action"] in TASKS:
                    rows[path.name]=row
            except (OSError,ValueError,KeyError,TypeError):
                continue
        changed=rows!=self.rows
        self.rows=rows
        self.active=next((jid for jid,row in rows.items() if row["status"]=="RUNNING"),None)
        return changed

    def cancel(self,jid):
        if self.rows[jid]["status"] in {"RUNNING","QUEUED"}:
            _replace_private(self.state/jid/"cancel",b"cancel")

    def resume(self,jid):
        if self.rows[jid]["action"] not in {"batch","import-flow","port-import"} or self.rows[jid]["status"] not in {"FAILED","CANCELLED","INTERRUPTED"}:
            fail("TASK_RESUME_UNSUPPORTED")
        _replace_private(self.state/jid/"resume",b"resume")

    def result(self,jid):
        return Jobs.result(self,jid)

    def log(self,jid):
        return Jobs.log(self,jid)

    def close(self):
        pass


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state",required=True,type=Path)
    a=p.parse_args()
    queue=Jobs(a.state,persistent=True)
    while True:
        queue.tick()
        time.sleep(.35)

if __name__=="__main__":
    main()

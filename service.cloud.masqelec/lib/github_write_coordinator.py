"""Device-wide, nonblocking GitHub reference mutation admission."""
import hashlib
import re
from contextlib import contextmanager, nullcontext
from pathlib import Path

from .rclone_two_mount_journal import locked

ROOT = Path('/storage/.config/masqelec')


@contextmanager
def hold(repository, branch):
    if not isinstance(repository, str) or not re.fullmatch(
            r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('Invalid GitHub repository')
    if not isinstance(branch, str) or not re.fullmatch(
            r'[A-Za-z0-9][A-Za-z0-9/_-]{0,80}', branch):
        raise ValueError('Invalid GitHub branch')
    key = hashlib.sha256((repository.lower() + '\0' + branch).encode()).hexdigest()
    with locked(str(ROOT / ('github-write-' + key))):
        yield


def mutation(method, repository, branch):
    """Immutable Git object creation does not move a branch reference."""
    return hold(repository, branch) if method in ('PUT', 'PATCH', 'DELETE') else nullcontext()

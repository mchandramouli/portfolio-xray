"""Proof that a sync process is alive: an OS file lock it holds for as long as it runs.

The database row says a run is "running"; this lock says whether anything is. The OS drops the
lock when the process ends for any reason, including a kill or a container stop, so there is no
process id to go stale or be reused. Without `fcntl` (Windows) the answer is "cannot tell" and
the caller falls back to the heartbeat.
"""

from __future__ import annotations

from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

AVAILABLE = fcntl is not None


class RunLock:
    """Held by the sync process from start to finish."""

    def __init__(self, path: Path | str):
        self.path, self._f = Path(path), None

    def acquire(self) -> bool:
        if fcntl is None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+")  # noqa: SIM115 - held open on purpose
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._f = f
        return True

    def release(self) -> None:
        if self._f is not None:
            self._f.close()  # closing drops the lock
            self._f = None

    def __enter__(self) -> RunLock:
        if not self.acquire():
            raise RuntimeError("another sync holds the lock")
        return self

    def __exit__(self, *exc) -> None:
        self.release()


_PROBE = (
    "import fcntl,sys\n"
    "f=open(sys.argv[1],'a+')\n"
    "try:\n"
    "    fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); sys.exit(0)\n"  # got it: NOT enforced
    "except OSError:\n"
    "    sys.exit(1)\n"  # refused: enforced
)
_enforced: dict[str, bool | None] = {}


def locks_enforced(folder: Path | str) -> bool | None:
    """Whether a file lock taken in this process stops another process on the same folder.

    Some mounts do not enforce it (a bind mount on Docker Desktop for Mac): two processes both
    get the lock, and SQLite's own write lock fails the same way. True when enforced, False when
    not, None when it cannot be tested (no `fcntl`). Tested once per folder per process."""
    key = str(folder)
    if key in _enforced:
        return _enforced[key]
    result: bool | None = None
    if fcntl is not None:
        import subprocess
        import sys
        import tempfile

        d = Path(folder)
        d.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=d, prefix=".locktest-", delete=True) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                rc = subprocess.run(  # noqa: S603 - our own interpreter, a fixed script
                    [sys.executable, "-c", _PROBE, f.name], timeout=20, check=False
                ).returncode
                result = rc == 1
            except (OSError, subprocess.SubprocessError):
                result = None
    _enforced[key] = result
    return result


def is_held(path: Path | str) -> bool | None:
    """True when some process holds the lock, False when none does, None when unknown."""
    if fcntl is None:
        return None
    p = Path(path)
    if not p.exists():
        return False
    with open(p, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        return False

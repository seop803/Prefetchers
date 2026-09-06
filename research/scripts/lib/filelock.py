"""A minimal advisory file lock (POSIX flock) used to keep two concurrent
runner invocations from building the same prefetcher into the same build
directory at once."""
import contextlib
import fcntl
import os


@contextlib.contextmanager
def locked(lock_path):
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

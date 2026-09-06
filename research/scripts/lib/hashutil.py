"""Small hashing helpers shared by config generation, trace discovery, and the runner."""
import hashlib


def sha256_file(path, chunk_size=1024 * 1024):
    """Return the hex SHA-256 digest of a file's contents."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(chunk_size), b''):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()

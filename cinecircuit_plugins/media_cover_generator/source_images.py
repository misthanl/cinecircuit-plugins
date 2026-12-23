"""Bounded cache for gateway images with a provider-supplied modification tag."""

import hashlib
import os
from pathlib import Path
import re
import tempfile

from filelock import FileLock

from .encoding import cover_directory

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_CACHE_BYTES = 48 * 1024 * 1024
MAX_CACHE_ENTRIES = 128
_CACHE_NAME = re.compile(r"[a-f0-9]{64}\.img")


def _directory() -> Path:
    folder = cover_directory() / "source-cache"
    if folder.is_symlink():
        raise ValueError("封面图片缓存目录不能是链接")
    folder.mkdir(exist_ok=True)
    return folder


def _entries(folder: Path) -> list[Path]:
    return [file for file in folder.iterdir() if _CACHE_NAME.fullmatch(file.name) and not file.is_symlink() and file.is_file()]


def cached_image_key(server: str, item: str, image_type: str, tag: str) -> str:
    return hashlib.sha256("\0".join((server, item, image_type, tag)).encode()).hexdigest()


def read_cached_image(key: str) -> bytes | None:
    folder = _directory()
    entry = folder / f"{key}.img"
    with FileLock(str(folder / ".lock")):
        if entry.is_symlink() or not entry.is_file():
            return None
        with entry.open("rb") as image:
            data = image.read(MAX_IMAGE_BYTES + 1)
        return data if 0 < len(data) <= MAX_IMAGE_BYTES else None


def write_cached_image(key: str, data: bytes) -> None:
    if not 0 < len(data) <= MAX_IMAGE_BYTES:
        return
    folder = _directory()
    with FileLock(str(folder / ".lock")):
        with tempfile.NamedTemporaryFile(prefix=".incoming-", dir=folder, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(data)
                stream.close()
                os.replace(temporary, folder / f"{key}.img")
            finally:
                temporary.unlink(missing_ok=True)
        total = 0
        entries = sorted(_entries(folder), key=lambda file: file.stat().st_mtime_ns, reverse=True)
        for index, path in enumerate(entries):
            size = path.stat().st_size
            if index < MAX_CACHE_ENTRIES and total + size <= MAX_CACHE_BYTES:
                total += size
            else:
                path.unlink()


def clear_cached_images() -> None:
    if not (cover_directory() / "source-cache").exists():
        return
    folder = _directory()
    with FileLock(str(folder / ".lock")):
        for entry in _entries(folder):
            entry.unlink()

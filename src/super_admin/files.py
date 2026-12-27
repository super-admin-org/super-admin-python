"""Uploaded files: reading them from a request, checking them, and keeping them."""

from __future__ import annotations

import logging
import re
import secrets
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .source import recording

log = logging.getLogger("super_admin")

IMAGES = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "bmp": "image/bmp", "webp": "image/webp"}
# A browser could run these with the panel's rights when they are opened. A field takes them only when it names them.
ACTIVE = frozenset("htm html xhtml shtml xht svg svgz xml xsl js mjs php phtml phar cgi pl py rb asp aspx jsp exe bat cmd sh ps1".split())


@dataclass(frozen=True)
class Upload:
    """A file of a sent form."""

    name: str
    data: bytes


@dataclass(frozen=True)
class Pending:
    """A checked file that isn't stored yet."""

    folder: str
    extension: str
    data: bytes
    name: str = ""
    """What the admin's file is called."""


def parse_multipart(body: bytes, content_type: str, max_parts: int) -> tuple[dict[str, list[str]], dict[str, list[Upload]]]:
    """The fields and files of a multipart/form-data body. Raises ValueError when it has too many parts."""
    fields: dict[str, list[str]] = {}
    files: dict[str, list[Upload]] = {}
    found = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type, re.IGNORECASE)
    if not found:
        return fields, files
    mark = b"\r\n--" + (found[1] or found[2]).encode("latin-1")
    parts = (b"\r\n" + body).split(mark)
    if len(parts) > max_parts:
        raise ValueError("too many parts")
    for part in parts[1:]:
        if part.startswith(b"--"):
            break
        head, separator, data = part.partition(b"\r\n\r\n")
        if not separator:
            continue
        line = re.search(r"^content-disposition:(.*)$", head.decode("utf-8", "replace"), re.IGNORECASE | re.MULTILINE)
        named = re.search(r'[;\s]name="([^"]*)"', line[1]) if line else None
        if not line or not named:
            continue
        name = named[1].replace("%22", '"').removesuffix("[]")
        filename = re.search(r'[;\s]filename="([^"]*)"', line[1])
        if filename is None:
            fields.setdefault(name, []).append(data.decode("utf-8", "replace"))
        elif filename[1]:
            files.setdefault(name, []).append(Upload(re.split(r"[\\/]", filename[1])[-1], data))
    return fields, files


def image_type(data: bytes) -> str:
    """The extension for the picture's real type, or nothing when it isn't a picture the panel shows."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "bmp" if data.startswith(b"BM") else ""


def check(upload: Upload, *, folder: str, picture: bool, accept: Iterable[str], max_size: int) -> Pending:
    """Raises ValueError with a message for the form."""
    allowed = [one.lower().lstrip(".") for one in accept]
    extension = upload.name.rpartition(".")[2].lower() if "." in upload.name else ""
    if max_size and len(upload.data) > max_size:
        raise ValueError(f"The file {upload.name} is too large. Use at most {size_text(max_size)}.")
    if picture:
        extension = image_type(upload.data)
        if not extension:
            raise ValueError("Choose a JPEG, PNG, GIF, BMP or WebP picture.")
        allowed = ["jpg" if one == "jpeg" else one for one in allowed]
    if allowed and extension not in allowed:
        raise ValueError(f"Choose a file of the type {', '.join(allowed)}.")
    if not allowed and extension in ACTIVE:
        raise ValueError(f"Files of the type {extension} aren't allowed here.")
    return Pending(folder, extension if re.fullmatch(r"[a-z0-9]{1,10}", extension) else "", upload.data, upload.name)


def size_text(size: int) -> str:
    return f"{size / 1024 / 1024:.3g} MB" if size >= 1024 * 1024 else f"{size / 1024:.3g} KB"


class Storage(ABC):
    """Where uploaded files are kept. Write your own for S3 and the like."""

    @abstractmethod
    def save(self, path: str, data: bytes) -> str:
        """Stores a new file and returns the path to keep in the row."""

    @abstractmethod
    def read(self, path: str) -> bytes | None:
        """The file, or None. Asked when ``url`` gives nothing, and to keep a deleted file in the trash of the change history."""

    @abstractmethod
    def delete(self, path: str) -> None: ...

    def url(self, path: str) -> str:
        """The file's public address. When it is empty, the panel sends the file, to signed-in admins only."""
        return ""


class LocalStorage(Storage):
    """A folder on this machine. Without ``url``, the public address of the folder, its files stay private."""

    def __init__(self, folder: str | Path, url: str = "") -> None:
        self.folder, self.base = Path(folder).resolve(), url.rstrip("/")

    def _file(self, path: str) -> Path | None:
        file = (self.folder / path).resolve()
        return file if file.is_relative_to(self.folder) and file != self.folder else None

    def save(self, path: str, data: bytes) -> str:
        file = self._file(path)
        assert file is not None
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return path

    def read(self, path: str) -> bytes | None:
        file = self._file(path)
        return file.read_bytes() if file and file.is_file() else None

    def delete(self, path: str) -> None:
        if file := self._file(path):
            file.unlink(missing_ok=True)

    def url(self, path: str) -> str:
        return f"{self.base}/{path}" if self.base else ""


def is_link(path: str) -> bool:
    """Whether a stored value is an address already. The panel never deletes the file behind one."""
    return path.startswith(("/", "http://", "https://"))


class Batch:
    """Stores the new files of one form, and takes them back when the row isn't saved."""

    def __init__(self, storage: Storage | None) -> None:
        self.storage = storage
        self.stored: list[str] = []

    def store(self, value: Any) -> Any:
        """The value with a path in place of every pending file."""
        if isinstance(value, Pending):
            assert self.storage is not None
            name = secrets.token_hex(16) + (f".{value.extension}" if value.extension else "")
            path = self.storage.save(f"{value.folder}/{name}", value.data)
            self.stored.append(path)
            return path
        return [self.store(one) for one in value] if isinstance(value, list) else value

    def retire(self, paths: Iterable[str]) -> None:
        """Deletes the files of a row that changed or is gone. With the change history, they go to its trash."""
        recorder = recording.get()
        if recorder is None or not recorder.keeps_files:
            return self.discard(paths)
        for path in paths:
            if self.storage is None or not path or is_link(path):
                continue
            try:
                recorder.trash(self.storage, path)
            except Exception:
                log.warning("Super Admin: the file %s wasn't moved to the trash.", path, exc_info=True)
        return None

    def undo(self) -> None:
        self.discard(self.stored)

    def discard(self, paths: Iterable[str]) -> None:
        """Deletes files. A failure only leaves a file behind, so it is logged and the request goes on."""
        for path in paths:
            if self.storage is None or not path or is_link(path):
                continue
            try:
                self.storage.delete(path)
            except Exception:
                log.warning("Super Admin: the file %s wasn't deleted.", path, exc_info=True)

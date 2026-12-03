# SMCstylus CRD Bridge – file and folder manifests, chunk hashing and safe publication.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import threading
import unicodedata
from pathlib import Path


CHUNK_SIZE = 256 * 1024
MAX_ENTRIES = 10_000
MAX_TOTAL_SIZE = 1 << 40
_MAX_MANIFEST_BYTES = 8 * 1024 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_RESERVED = {"con", "prn", "aux", "nul", "conin$", "conout$"}
_RESERVED.update(f"{prefix}{number}" for prefix in ("com", "lpt") for number in "123456789¹²³")


def _parts(value: str) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 1024:
        raise ValueError("Invalid bundle path.")
    parts = tuple(value.split("/"))
    if len(parts) > 64:
        raise ValueError("Bundle path is too deep.")
    for part in parts:
        if (not part or part in {".", ".."} or part.endswith((" ", "."))
                or len(part.encode("utf-8")) > 255
                or any(ord(character) < 32 or character in '\\:*?"<>|' for character in part)
                or part.split(".")[0].casefold() in _RESERVED):
            raise ValueError("Bundle paths must be safe on Linux and Windows.")
    return parts


def wire_manifest(manifest: dict) -> dict:
    """Validate and copy only public metadata; local source snapshots never leave here."""
    if not isinstance(manifest, dict):
        raise ValueError("Manifest must be an object.")
    name, kind, entries, total = (manifest.get(key) for key in ("name", "kind", "entries", "total_size"))
    if len(_parts(name)) != 1 or name.casefold() == ".smcstylus-partials":
        raise ValueError("Invalid bundle root name.")
    if not isinstance(kind, str) or kind not in {"file", "directory"} or not isinstance(entries, list) or not 1 <= len(entries) <= MAX_ENTRIES:
        raise ValueError("Invalid manifest kind or entry count.")
    if type(total) is not int or not 0 <= total <= MAX_TOTAL_SIZE:
        raise ValueError("Invalid manifest total size.")
    copied, paths, folded, measured = [], {}, set(), 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Manifest entries must be objects.")
        path, entry_kind, size = (entry.get(key) for key in ("path", "kind", "size"))
        parts = _parts(path)
        if parts[0] != name or not isinstance(entry_kind, str) or entry_kind not in {"file", "directory"}:
            raise ValueError("Entry escapes the bundle root.")
        if type(size) is not int or not 0 <= size <= MAX_TOTAL_SIZE or (entry_kind == "directory" and size != 0):
            raise ValueError("Invalid entry size.")
        normalized = tuple(unicodedata.normalize("NFC", part).casefold() for part in parts)
        if normalized in folded:
            raise ValueError("Bundle paths collide on a case-insensitive filesystem.")
        folded.add(normalized)
        paths[parts] = entry_kind
        item = {"path": path, "kind": entry_kind, "size": size}
        if entry_kind == "file":
            digest = entry.get("sha256")
            if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
                raise ValueError("Invalid file SHA-256.")
            item["sha256"] = digest
            measured += size
            if measured > MAX_TOTAL_SIZE:
                raise ValueError("Bundle is too large.")
        copied.append(item)
    if copied[0]["path"] != name or copied[0]["kind"] != kind or (kind == "file" and len(copied) != 1):
        raise ValueError("Manifest must begin with its root entry.")
    for parts in paths:
        if len(parts) > 1 and paths.get(parts[:-1]) != "directory":
            raise ValueError("Entry parent is missing or is a file.")
    if measured != total:
        raise ValueError("Manifest total does not match its files.")
    result = {"name": name, "kind": kind, "entries": copied, "total_size": total}
    if len(json.dumps(result, ensure_ascii=True).encode("utf-8")) > _MAX_MANIFEST_BYTES:
        raise ValueError("Manifest is too large.")
    return result


def _safe_stat(path: Path, kind: str | None = None) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("Symlinks and reparse points are not supported.")
    actual = "file" if stat.S_ISREG(info.st_mode) else "directory" if stat.S_ISDIR(info.st_mode) else None
    if actual is None or (kind is not None and actual != kind):
        raise ValueError("Only regular files and directories are supported.")
    return info


def _check_parents(path: Path) -> None:
    for parent in reversed((path, *path.parents)):
        _safe_stat(parent, "directory")


def _signature(info: os.stat_result) -> list[int]:
    # ctime is metadata and Windows may change it when a file is opened.
    return [info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns]


def _open_file(path: Path, writable: bool = False, create: bool = False):
    _check_parents(path.parent)
    before = None
    try:
        before = _safe_stat(path, "file")
    except FileNotFoundError:
        if not create:
            raise
    flags = os.O_RDWR if writable else os.O_RDONLY
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    if before is None:
        flags |= os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    try:
        opened = os.fstat(descriptor)
        after = _safe_stat(path, "file")
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (after.st_dev, after.st_ino):
            raise ValueError("File changed while opening.")
        if before is not None and _signature(before) != _signature(opened):
            raise ValueError("File changed while opening.")
        if writable and opened.st_nlink != 1:
            raise ValueError("Partial files must not be hard-linked.")
        return os.fdopen(descriptor, "r+b" if writable else "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _hash_file(path: Path) -> tuple[str, list[int]]:
    with _open_file(path) as stream:
        before = _signature(os.fstat(stream.fileno()))
        digest = hashlib.sha256()
        remaining = before[3]
        while remaining:
            chunk = stream.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                raise ValueError("Source was truncated while reading.")
            digest.update(chunk)
            remaining -= len(chunk)
        if before != _signature(os.fstat(stream.fileno())) or before != _signature(_safe_stat(path, "file")):
            raise ValueError("Source changed while reading.")
        return digest.hexdigest(), before


def build_manifest(path: Path) -> dict:
    root = Path(path).absolute()
    _check_parents(root.parent)
    _parts(root.name)
    entries, snapshots, total = [], {}, 0

    def visit(current: Path, relative: str) -> None:
        nonlocal total
        _parts(relative)
        if len(entries) >= MAX_ENTRIES:
            raise ValueError("Bundle has too many entries.")
        info = _safe_stat(current)
        if stat.S_ISREG(info.st_mode):
            total += info.st_size
            if total > MAX_TOTAL_SIZE:
                raise ValueError("Bundle is too large.")
            digest, snapshot = _hash_file(current)
            if snapshot != _signature(info):
                raise ValueError("Source changed while building manifest.")
            entries.append({"path": relative, "kind": "file", "size": info.st_size, "sha256": digest})
            snapshots[relative] = snapshot
        else:
            entries.append({"path": relative, "kind": "directory", "size": 0})
            snapshot = _signature(info)
            for child in sorted(current.iterdir(), key=lambda value: value.name.casefold()):
                visit(child, f"{relative}/{child.name}")
            if snapshot != _signature(_safe_stat(current, "directory")):
                raise ValueError("Directory changed while building manifest.")
            snapshots[relative] = snapshot

    visit(root, root.name)
    manifest = wire_manifest({"name": root.name, "kind": entries[0]["kind"], "entries": entries, "total_size": total})
    manifest["_source"] = {"root": str(root), "stats": snapshots}
    return manifest


def source_chunk(root: Path, manifest: dict, entry_index: int, offset: int) -> bytes:
    root = Path(root).absolute()
    if type(entry_index) is not int or not 0 <= entry_index < len(manifest["entries"]):
        raise ValueError("Invalid source entry index.")
    entry = manifest["entries"][entry_index]
    if entry["kind"] != "file" or type(offset) is not int or not 0 <= offset <= entry["size"]:
        raise ValueError("Invalid source offset.")
    source = manifest.get("_source", {})
    if source.get("root") != str(root):
        raise ValueError("Source snapshot is missing or belongs to another path.")
    parts = _parts(entry["path"])
    if parts[0] != root.name:
        raise ValueError("Source path escapes its root.")
    current = root.parent
    for part in parts:
        current = current / part
        relative = current.relative_to(root.parent).as_posix()
        if _signature(_safe_stat(current)) != source["stats"].get(relative):
            raise ValueError("Source changed since its manifest was built.")
    expected = source["stats"][entry["path"]]
    with _open_file(current) as stream:
        if _signature(os.fstat(stream.fileno())) != expected:
            raise ValueError("Source changed before reading a chunk.")
        stream.seek(offset)
        data = stream.read(min(CHUNK_SIZE, entry["size"] - offset))
        if (_signature(os.fstat(stream.fileno())) != expected
                or _signature(_safe_stat(current, "file")) != expected
                or len(data) != min(CHUNK_SIZE, entry["size"] - offset)):
            raise ValueError("Source changed while reading a chunk.")
        return data


def _ensure_directory(path: Path, private: bool = False) -> None:
    _check_parents(path.parent)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = _safe_stat(path, "directory")
    if private and os.name == "posix" and (info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077):
        raise ValueError("Partial storage must be an owner-only directory.")


class ReceiveBundle:
    def __init__(self, download_dir: Path, sender_id: str, transfer_id: str, manifest: dict) -> None:
        self.manifest = wire_manifest(manifest)
        for identifier in (sender_id, transfer_id):
            if (not isinstance(identifier, str) or not 1 <= len(identifier.encode("utf-8")) <= 256
                    or any(ord(character) < 32 for character in identifier)):
                raise ValueError("Invalid sender or transfer identifier.")
        self.download_dir = Path(download_dir).absolute()
        for parent in reversed((self.download_dir, *self.download_dir.parents)):
            if parent.parent != parent:
                _ensure_directory(parent)
        partials = self.download_dir / ".smcstylus-partials"
        _ensure_directory(partials, private=True)
        identity = hashlib.sha256(json.dumps([sender_id, transfer_id]).encode("utf-8")).hexdigest()
        self.staging = partials / identity
        self._metadata = {"version": 1, "sender": sender_id, "transfer": transfer_id, "manifest": self.manifest}
        self._lock = threading.RLock()
        self._finished: Path | None = None
        self._cancelled = False
        try:
            self.staging.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            created = False
        _ensure_directory(self.staging, private=True)
        info = _safe_stat(self.staging, "directory")
        self._identity = (info.st_dev, info.st_ino)
        metadata_path = self.staging / "bundle.json"
        if created:
            with _open_file(metadata_path, writable=True, create=True) as stream:
                stream.write(json.dumps(self._metadata, ensure_ascii=True).encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
        else:
            with _open_file(metadata_path) as stream:
                raw = stream.read(_MAX_MANIFEST_BYTES + 2049)
            if len(raw) > _MAX_MANIFEST_BYTES + 2048 or json.loads(raw) != self._metadata:
                raise ValueError("Partial transfer does not match this sender and manifest.")
        self._offsets: dict[str, int] = {}
        self.offsets()

    def _check_owned(self) -> None:
        if self._cancelled or self._finished is not None:
            raise ValueError("Transfer is already closed.")
        _check_parents(self.staging.parent)
        info = _safe_stat(self.staging, "directory")
        if (info.st_dev, info.st_ino) != self._identity:
            raise ValueError("Partial directory was replaced.")

    def _paths(self, index: int) -> tuple[Path, Path]:
        return self.staging / f"{index}.part", self.staging / f"{index}.chunks"

    def _recover(self, index: int) -> int:
        entry = self.manifest["entries"][index]
        part_path, journal_path = self._paths(index)
        with _open_file(part_path, writable=True, create=True) as part, _open_file(journal_path, writable=True, create=True) as journal:
            verified, journal_end = 0, 0
            while verified < entry["size"]:
                line = journal.readline(128)
                try:
                    length_text, digest = line.decode("ascii").rstrip("\n").split(" ")
                    length = int(length_text)
                except (UnicodeError, ValueError):
                    break
                if (not line.endswith(b"\n") or not _DIGEST.fullmatch(digest)
                        or length != min(CHUNK_SIZE, entry["size"] - verified)):
                    break
                data = part.read(length)
                if len(data) != length or hashlib.sha256(data).hexdigest() != digest:
                    break
                verified += length
                journal_end = journal.tell()
            if os.fstat(part.fileno()).st_size != verified:
                part.truncate(verified)
                part.flush()
                os.fsync(part.fileno())
            if os.fstat(journal.fileno()).st_size != journal_end:
                journal.truncate(journal_end)
                journal.flush()
                os.fsync(journal.fileno())
            return verified

    def offsets(self) -> dict[str, int]:
        with self._lock:
            self._check_owned()
            self._offsets = {str(index): self._recover(index) for index, entry in enumerate(self.manifest["entries"]) if entry["kind"] == "file"}
            return dict(self._offsets)

    def write(self, entry_index: int, offset: int, data: bytes, sha256: str) -> int:
        with self._lock:
            self._check_owned()
            if type(entry_index) is not int or str(entry_index) not in self._offsets:
                raise ValueError("Invalid receive entry index.")
            entry = self.manifest["entries"][entry_index]
            if type(offset) is not int or offset != self._offsets[str(entry_index)]:
                raise ValueError("Chunk is out of order; request verified offsets again.")
            if (not isinstance(data, bytes) or not data or len(data) != min(CHUNK_SIZE, entry["size"] - offset)
                    or not isinstance(sha256, str) or not _DIGEST.fullmatch(sha256)
                    or hashlib.sha256(data).hexdigest() != sha256):
                raise ValueError("Chunk length or SHA-256 is invalid.")
            part_path, journal_path = self._paths(entry_index)
            with _open_file(part_path, writable=True) as part, _open_file(journal_path, writable=True) as journal:
                if os.fstat(part.fileno()).st_size != offset:
                    raise ValueError("Partial file changed; request verified offsets again.")
                part.seek(offset)
                part.write(data)
                part.flush()
                os.fsync(part.fileno())
                journal.seek(0, os.SEEK_END)
                journal.write(f"{len(data)} {sha256}\n".encode("ascii"))
                journal.flush()
                os.fsync(journal.fileno())
            self._offsets[str(entry_index)] = offset + len(data)
            return offset + len(data)

    def finish(self) -> Path:
        with self._lock:
            if self._finished is not None:
                return self._finished
            self._check_owned()
            offsets = self.offsets()
            for index, entry in enumerate(self.manifest["entries"]):
                if entry["kind"] == "file":
                    if offsets[str(index)] != entry["size"] or _hash_file(self._paths(index)[0])[0] != entry["sha256"]:
                        raise ValueError("Bundle is incomplete or its whole-file SHA-256 differs.")
            name = self.manifest["name"]
            for number in range(10_000):
                candidate = name if number == 0 else f"{Path(name).stem} ({number}){Path(name).suffix}" if self.manifest["kind"] == "file" else f"{name} ({number})"
                destination = self.download_dir / candidate
                _check_parents(self.download_dir)
                try:
                    if self.manifest["kind"] == "file":
                        os.link(self._paths(0)[0], destination, follow_symlinks=False)
                    else:
                        destination.mkdir(mode=0o700)
                    break
                except FileExistsError:
                    continue
            else:
                raise FileExistsError("No unused destination name is available.")
            if self.manifest["kind"] == "directory":
                # shortcut: directory publication is exclusive but incremental; a crash needs recovery.
                for entry in sorted(self.manifest["entries"][1:], key=lambda item: len(_parts(item["path"]))):
                    if entry["kind"] == "directory":
                        target = destination.joinpath(*_parts(entry["path"])[1:])
                        _check_parents(target.parent)
                        target.mkdir(mode=0o700)
                for index, entry in enumerate(self.manifest["entries"]):
                    if entry["kind"] == "file":
                        target = destination.joinpath(*_parts(entry["path"])[1:])
                        _check_parents(target.parent)
                        os.link(self._paths(index)[0], target, follow_symlinks=False)
            self._finished = destination
            shutil.rmtree(self.staging)
            return destination

    def cancel(self) -> None:
        with self._lock:
            if self._cancelled or self._finished is not None:
                return
            self._check_owned()
            shutil.rmtree(self.staging)
            self._cancelled = True

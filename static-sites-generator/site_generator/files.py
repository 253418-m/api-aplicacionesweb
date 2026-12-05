"""Política de rutas e inventario de archivos empaquetados."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .contracts import FileDigest, GeneratorError


MAX_FILES = 5000
MAX_FILE = 20 * 1024 * 1024
MAX_TREE = 80 * 1024 * 1024
_PRIVATE = {
    ".git", "cms-api", "cms-admin", "review-agent", "static-sites-generator",
    "design-spec", "referencias-material", "secrets", ".aws", ".ssh", ".quarto", ".generator-data",
}
_DEVICES = {"con", "prn", "aux", "nul", *(f"{kind}{n}" for kind in ("com", "lpt") for n in "123456789¹²³")}
_SEGMENT = re.compile(r"^[\w.-]{1,150}$", re.UNICODE)


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def checked_path(value: str) -> PurePosixPath:
    parts = value.split("/")
    for segment in parts:
        lower = segment.casefold()
        if (not _SEGMENT.fullmatch(segment) or segment in {".", ".."} or segment.endswith(".")
                or lower in _PRIVATE or lower.startswith((".env", ".git", ".generator-"))
                or lower.split(".", 1)[0] in _DEVICES
                or lower.endswith((".pem", ".key", ".pfx", ".p12", ".sqlite", ".sqlite3"))):
            raise GeneratorError("unsafe_path", "El archivo queda fuera de la política de rutas.")
    if len(value) > 420:
        raise GeneratorError("unsafe_path", "La ruta excede el límite permitido.")
    return PurePosixPath(value)


def checked_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0,
    ):
        raise GeneratorError("unsafe_path", "Se detectó un enlace o punto de reanálisis.")
    return info


def read_file(path: Path) -> bytes:
    before = checked_stat(path)
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_FILE:
        raise GeneratorError("unsafe_file", "Tipo o tamaño de archivo no admitido.")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE + 1)
    after = checked_stat(path)
    if len(data) != before.st_size or (before.st_dev, before.st_ino, before.st_mtime_ns) != (
        after.st_dev, after.st_ino, after.st_mtime_ns,
    ):
        raise GeneratorError("file_changed", "El archivo cambió durante la lectura.")
    return data


def bundle(files) -> tuple[bytes, list[FileDigest]]:
    output = BytesIO()
    records = []
    seen = set()
    total = 0
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in files:
            checked_path(name)
            folded = name.casefold()
            total += len(data)
            if folded in seen or len(seen) >= MAX_FILES or len(data) > MAX_FILE or total > MAX_TREE:
                raise GeneratorError("file_limit", "Archivos duplicados o límites de tamaño excedidos.")
            seen.add(folded)
            # Fecha fija y nombres ordenados por el llamador para obtener inventarios comparables.
            archive.writestr(_zip_entry(name), data)
            records.append(FileDigest(path=name, sha256=digest(data), size=len(data)))
    return output.getvalue(), records


def _zip_entry(name: str):
    entry = ZipInfo(name)
    entry.compress_type = ZIP_DEFLATED
    return entry


def validate_bundle(data: bytes, records: list[FileDigest], destination: Path | None = None) -> None:
    expected = {entry.path: entry for entry in records}
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if (len(entries) != len(expected) or set(archive.namelist()) != set(expected)
                or len({entry.filename.casefold() for entry in entries}) != len(entries)
                or len(entries) > MAX_FILES or sum(entry.file_size for entry in entries) > MAX_TREE):
            raise GeneratorError("checksum_mismatch", "El inventario del ZIP no coincide.", status=409)
        for entry in entries:
            name = checked_path(entry.filename)
            record = expected[entry.filename]
            if entry.file_size != record.size or entry.file_size > MAX_FILE or (
                entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16)
            ):
                raise GeneratorError("checksum_mismatch", "Tipo o tamaño del archivo no coincide.", status=409)
            content = archive.read(entry)
            if digest(content) != record.sha256:
                raise GeneratorError("checksum_mismatch", "La huella del archivo no coincide.", status=409)
            if destination is not None:
                path = destination.joinpath(*name.parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write(content)


def tree_files(root: Path, *, ignored_files: tuple[str, ...] = ()):
    checked_stat(root)
    for directory, subdirs, filenames in os.walk(root, followlinks=False):
        base = Path(directory)
        subdirs.sort()
        for name in subdirs:
            child = base / name
            checked_path(child.relative_to(root).as_posix())
            checked_stat(child)
        for name in sorted(filenames):
            if name in ignored_files:
                continue
            child = base / name
            relative = child.relative_to(root).as_posix()
            checked_path(relative)
            yield relative, child

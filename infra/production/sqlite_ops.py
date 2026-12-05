"""Respaldo consistente e inspección o purga explícita de SQLite."""

import argparse
from contextlib import closing
from pathlib import Path
import os
import sqlite3
from time import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("backup", "check", "purge-metrics"))
    parser.add_argument("source", type=Path)
    parser.add_argument("target", nargs="?", type=Path)
    args = parser.parse_args()
    if (args.action == "backup") != (args.target is not None):
        parser.error("Solo backup requiere un destino nuevo.")
    path = args.source.resolve(strict=True)
    mode = "rw" if args.action == "purge-metrics" else "ro"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=10)) as source:
        if args.action == "backup":
            target = args.target.absolute()
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            with closing(sqlite3.connect(target)) as copy:
                source.backup(copy)
                if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise RuntimeError("Respaldo inválido.")
        elif args.action == "check":
            if source.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise RuntimeError("Comprobación SQLite fallida.")
        else:
            with source:
                removed = source.execute("DELETE FROM views WHERE occurred < ?", (int(time()) - 90 * 86400,))
                print(f"Vistas purgadas: {removed.rowcount}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

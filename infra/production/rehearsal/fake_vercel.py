#!/usr/bin/env python3
"""Simulador local de staging y promoción para el ensayo."""

import json
import os
from pathlib import Path
import shutil
import sys


def point(sites, link, release):
    pending = sites / ("." + link)
    pending.unlink(missing_ok=True)
    pending.symlink_to(release.relative_to(sites), target_is_directory=True)
    if (sites / link).is_dir() and not (sites / link).is_symlink():
        (sites / link).rmdir()
    pending.replace(sites / link)


def main():
    sites = Path(os.environ["REHEARSAL_DIR"]) / "site"
    if sys.argv[1] == "deploy":
        assert "--skip-domain" in sys.argv and "--prebuilt" in sys.argv
        package = Path(".vercel/output")
        assert json.loads((package / "config.json").read_text())["version"] == 3
        static = package / "static"
        marker = json.loads((static / "__cms-release.json").read_text())
        assert "cmsRevision=" + str(marker["revision"]) in sys.argv
        release = sites / "releases" / str(marker["operation_id"])
        shutil.copytree(static, release, dirs_exist_ok=True)
        release.chmod(0o755)
        for path in release.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
        point(sites, "candidate", release)
        print("https://candidate.test")
    elif sys.argv[1] == "promote":
        assert sys.argv[2] == "https://candidate.test"
        point(sites, "live", (sites / "candidate").resolve())
        if (sites / "lose-ack").exists():
            (sites / "lose-ack").unlink()
            return 1
    else:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

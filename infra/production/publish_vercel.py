"""Publica una entrega con el protocolo de verificación de Core."""

import argparse
import fcntl
import json
import os
import re
from pathlib import Path
import ssl
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from uuid import UUID, uuid4


class PublicationError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def run(args, *, cwd=None, timeout=45):
    try:
        return subprocess.run(args, cwd=cwd, timeout=timeout, capture_output=True, text=True, encoding="utf-8")
    except (OSError, subprocess.TimeoutExpired):
        raise PublicationError("command_unavailable") from None


def origin(value, suffix=None):
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.netloc != parsed.hostname
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment
            or (suffix and not parsed.hostname.endswith(suffix))):
        raise PublicationError("invalid_origin")
    return value.rstrip("/")


def save(path, state):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class Publisher:
    def __init__(self, args):
        self.args = args
        self.path = args.exports / "publisher-state.json"
        self.origin = origin(args.origin)
        self.http = build_opener(NoRedirect(), HTTPSHandler(context=ssl.create_default_context(cafile=args.ca_file)))

    def worker(self, action, *args, allowed=()):
        if action == "verify" and self.args.trace_verification:
            args = (*args, "--trace")
        result = run([*self.args.compose, "exec", "-T", "delivery-worker", "python", "-m",
                      "app.cli.vercel_release", action, *args])
        payload = json.loads(result.stdout)
        if result.returncode:
            if payload.get("code") in allowed:
                return None
            code = payload.get("code", "")
            if not isinstance(code, str) or not re.fullmatch("[a-z0-9_]{1,72}", code):
                code = "unknown_error"
            if action == "verify" and payload.get("phase") in {"candidate", "stable"}:
                print(json.dumps({"verification": payload}), file=sys.stderr)
            raise PublicationError("worker_rejected_" + action + ":" + code)
        if action == "verify" and self.args.trace_verification and result.stderr:
            print(result.stderr.strip(), file=sys.stderr)
        return payload

    def marker(self):
        request = Request(self.origin + "/__cms-release.json?" + uuid4().hex,
                          headers={"Cache-Control": "no-cache"})
        try:
            with self.http.open(request, timeout=10) as response:
                data = response.read(1025)
                marker = json.loads(data)
                if (len(data) > 1024 or not isinstance(marker, dict)
                        or set(marker) != {"operation_id", "revision", "sha256"}
                        or type(marker["revision"]) is not int or marker["revision"] <= 0
                        or not isinstance(marker["operation_id"], str)
                        or not isinstance(marker["sha256"], str)
                        or not re.fullmatch(r"[a-f0-9]{64}", marker["sha256"])):
                    raise PublicationError("invalid_stable_marker")
                UUID(marker["operation_id"])
                return marker
        except HTTPError as error:
            if error.code == 404:
                return None
            raise PublicationError("stable_http_error") from None
        except (URLError, TimeoutError):
            raise PublicationError("stable_unavailable") from None

    def stage(self, previous):
        name = "publisher-" + uuid4().hex
        release = self.worker("stage", "--output", "/exports/" + name, allowed=("no_prepared_release",))
        if release is None:
            return None
        package = self.args.exports / name
        if self.args.project_link:
            (package / ".vercel" / "project.json").write_bytes(self.args.project_link.read_bytes())
        result = run([self.args.vercel, "deploy", "--prebuilt", "--prod", "--skip-domain", "--yes",
                      "--meta", "cmsRevision=" + str(release["revision"])], cwd=package, timeout=300)
        if result.returncode:
            raise PublicationError("stage_failed")
        url = origin(result.stdout.strip(), self.args.candidate_suffix)
        if url == self.origin:
            raise PublicationError("candidate_is_stable")
        state = {"release": release, "candidate": url, "previous": previous}
        save(self.path, state)
        return state

    def step(self):
        status = self.worker("status")
        if status["public_origin"] != self.origin:
            raise PublicationError("wrong_stable_origin")
        state = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None
        hold = status["held"]
        if hold is not None and (state is None or hold != state["release"]):
            raise PublicationError("unrecognized_hold")
        if state and hold is None and status["active"] == state["release"]:
            self.path.unlink()
            return "completed"
        if state and hold is None and status["desired_revision"] != state["release"]["revision"]:
            self.path.unlink()
            return "superseded"
        if state is None:
            if status["desired_revision"] <= status["public_revision"]:
                return "idle"
            if self.marker() != status["active"]:
                raise PublicationError("unexpected_stable_release")
            state = self.stage(status["active"])
            if state is None:
                return "building"
        release = state["release"]
        revision = ("--revision", str(release["revision"]))
        candidate = origin(state["candidate"], self.args.candidate_suffix)
        if candidate == self.origin:
            raise PublicationError("candidate_is_stable")
        observed = self.marker()
        if observed == release:
            if hold is None:
                raise PublicationError("promotion_without_hold")
            self.worker("verify", *revision)
            if status["active"] != release:
                return "reconciling"
            self.worker("resume", *revision)
            self.path.unlink()
            return "completed"
        if observed != state["previous"] or status["active"] != state["previous"]:
            raise PublicationError("unexpected_stable_release")
        self.worker("verify", *revision, "--origin", candidate)
        self.worker("hold", *revision)
        result = run([self.args.vercel, "promote", candidate, "--yes"], timeout=120)
        if result.returncode:
            raise PublicationError("promotion_uncertain")
        return "promoted"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exports", required=True, type=Path)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--project-link", type=Path)
    parser.add_argument("--vercel", default="vercel")
    parser.add_argument("--candidate-suffix", default=".vercel.app")
    parser.add_argument("--ca-file")
    parser.add_argument("--trace-verification", action="store_true")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("compose", nargs="+", help="Comando Compose después de --.")
    args = parser.parse_args()
    if not args.candidate_suffix.startswith(".") or (args.vercel == "vercel" and not args.project_link):
        parser.error("Configura el proyecto vinculado y el dominio de candidatos.")
    publisher = Publisher(args)
    with (args.exports / "publisher.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        while True:
            try:
                state = publisher.step()
                if state != "idle" or not args.watch:
                    print(state, flush=True)
            except (PublicationError, OSError, ValueError, KeyError, TypeError) as error:
                print(str(error) if isinstance(error, PublicationError) else "invalid_publisher_state", file=sys.stderr)
                return 1
            if not args.watch:
                return 0
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())

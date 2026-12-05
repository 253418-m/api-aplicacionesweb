import asyncio
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from uuid import UUID
from unittest.mock import patch

import httpx2

from app.cli import vercel_release
from app.infrastructure import vercel_release as release_http


CANDIDATE = "https://example-candidate.vercel.app"
STABLE = "https://example.vercel.app"
SECRET = "synthetic-bypass-test-value"
HEADER = "x-vercel-protection-bypass"
RELEASE = {"revision": 7}
PUBLISHER = Path(__file__).resolve().parents[2] / "infra/production/publish_vercel.py"
spec = importlib.util.spec_from_file_location("publish_vercel", PUBLISHER)
publisher = importlib.util.module_from_spec(spec)
if sys.platform == "win32":
    # These tests exercise a single step, independently of the Linux supervisor lock.
    with patch.dict(sys.modules, {"fcntl": ModuleType("fcntl")}):
        spec.loader.exec_module(publisher)
else:
    spec.loader.exec_module(publisher)


class PublisherBypassTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        exports = Path(temp.name)
        link = exports / "project.json"
        link.write_text('{"projectId":"prj_example","orgId":"team_example"}', encoding="utf-8")
        self.state = exports / "publisher-state.json"
        self.state.write_text(json.dumps({"release": RELEASE, "candidate": CANDIDATE, "previous": None}),
                              encoding="utf-8")
        args = SimpleNamespace(exports=exports, origin=STABLE, project_link=link,
                               ca_file=None, candidate_suffix=".vercel.app", vercel="vercel",
                               compose=["docker", "compose"], trace_verification=False)
        env = patch.dict("os.environ", {publisher.BYPASS_ENV: SECRET})
        env.start()
        self.addCleanup(env.stop)
        self.app = publisher.Publisher(args)
        self.remote = {"url": CANDIDATE.removeprefix("https://"), "projectId": "prj_example",
                       "target": "production", "readyState": "READY", "meta": {"cmsRevision": "7"}}
        self.status = {"public_origin": STABLE, "active": None, "held": None, "desired_revision": 7,
                       "public_revision": 0}

    def run_command(self, args, **kwargs):
        if args[1] == "api":
            return SimpleNamespace(returncode=0, stdout=json.dumps(self.remote))
        if "status" in args:
            return SimpleNamespace(returncode=0, stdout=json.dumps(self.status))
        return SimpleNamespace(returncode=0, stdout="{}")

    def test_candidate_is_validated_before_secret_reaches_worker(self):
        with patch.object(self.app, "marker", return_value=None), \
                patch.object(publisher, "run", side_effect=self.run_command) as command:
            self.assertEqual(self.app.step(), "promoted")
        status, api, verify, hold, promote = command.call_args_list
        self.assertEqual(api.args[0], [
            "vercel", "api", "/v13/deployments/example-candidate.vercel.app?teamId=team_example", "-X", "GET",
        ])
        self.assertEqual(verify.args[0][-3:], ["--origin", CANDIDATE, "--bypass-stdin"])
        self.assertEqual(verify.kwargs["stdin"], SECRET)
        for call in (status, api, hold, promote):
            self.assertIsNone(call.kwargs.get("stdin"))
        self.assertTrue(all(SECRET not in call.args[0] for call in command.call_args_list))
        self.assertNotIn(SECRET, self.state.read_text(encoding="utf-8"))

    def test_wrong_project_or_alias_stops_before_verification(self):
        for invalid in ({"projectId": "prj_other"}, {"url": "other.vercel.app"},
                        {"meta": {"cmsRevision": "8"}}, {"readyState": "ERROR"}):
            with self.subTest(invalid=invalid), patch.dict(self.remote, invalid), \
                    patch.object(self.app, "marker", return_value=None), \
                    patch.object(publisher, "run", side_effect=self.run_command) as command:
                with self.assertRaisesRegex(publisher.PublicationError, "candidate_identity_mismatch"):
                    self.app.step()
                self.assertEqual(command.call_count, 2)

    def test_recovery_checks_stable_without_secret(self):
        self.status["held"] = RELEASE
        with patch.object(self.app, "marker", return_value=RELEASE), \
                patch.object(publisher, "run", side_effect=self.run_command) as command:
            self.assertEqual(self.app.step(), "reconciling")
        verify = command.call_args_list[-1]
        self.assertEqual(verify.args[0][-3:], ["verify", "--revision", "7"])
        self.assertIsNone(verify.kwargs["stdin"])

    def test_unconfigured_bypass_retains_original_flow(self):
        self.app.bypass_secret = None
        with patch.object(self.app, "marker", return_value=None), \
                patch.object(publisher, "run", side_effect=self.run_command) as command:
            self.assertEqual(self.app.step(), "promoted")
        self.assertFalse(any("api" in call.args[0] or "--bypass-stdin" in call.args[0]
                             for call in command.call_args_list))

    def test_run_removes_secret_from_subprocess_environment(self):
        with patch.object(publisher.subprocess, "run") as child:
            publisher.run(["vercel", "api", "/v2/user"])
            publisher.run(["docker", "compose"], stdin=SECRET)
        for call in child.call_args_list:
            self.assertNotIn(publisher.BYPASS_ENV, call.kwargs["env"])
        self.assertIsNone(child.call_args_list[0].kwargs["input"])
        self.assertEqual(child.call_args_list[1].kwargs["input"], SECRET)


class CandidateHTTPTest(unittest.TestCase):
    def verify(self, origin, secret, responder, *, release=None, entries=None):
        settings = SimpleNamespace(public_origin=vercel_release.DeliverySettings.public_origin,
                                   delivery_public_origin=STABLE, delivery_http_timeout_seconds=5)
        client = httpx2.AsyncClient
        with patch.object(vercel_release.httpx2, "AsyncClient",
                          side_effect=lambda **kwargs: client(transport=httpx2.MockTransport(responder), **kwargs)), \
                patch.object(release_http, "artifact", return_value=(None, entries or {})):
            if release is None:
                release = SimpleNamespace(revision=7, model_dump_json=lambda: "{}")
            checks = []
            result = asyncio.run(vercel_release.verify(
                settings, None, release, {"target": {"canonical_path": "/cms/example/"}}, origin,
                report=checks.append, bypass_secret=secret))
            return result, checks

    def test_candidate_header_is_sent_without_following_redirect(self):
        seen = []

        def responder(request):
            seen.append((request.url.host, request.headers.get(HEADER)))
            return httpx2.Response(302, headers={"Location": "https://other.vercel.app/"}, text=SECRET)

        result, checks = self.verify(CANDIDATE, SECRET, responder)
        self.assertFalse(result)
        self.assertEqual(seen, [("example-candidate.vercel.app", SECRET)])
        self.assertEqual(checks[0]["code"], "http_status_mismatch")
        self.assertNotIn(SECRET, json.dumps(checks))

    def test_candidate_still_requires_matching_marker_and_hashes(self):
        release = release_http.ActiveRelease(operation_id=UUID(int=1), revision=7, sha256="a" * 64)
        body = b"expected"
        entry = SimpleNamespace(size=len(body), sha256=sha256(body).hexdigest())
        entries = {"index.html": entry}

        def verify_body(root_body):
            def responder(request):
                self.assertEqual(request.headers.get(HEADER), SECRET)
                if request.url.path == "/__cms-release.json":
                    return httpx2.Response(200, text=release.model_dump_json())
                if request.url.path == "/":
                    return httpx2.Response(200, content=root_body)
                return httpx2.Response(404)

            return self.verify(CANDIDATE, SECRET, responder, release=release, entries=entries)

        self.assertTrue(verify_body(body)[0])
        success, checks = verify_body(b"tampered")
        self.assertFalse(success)
        self.assertEqual(checks[-1]["code"], "body_sha256_mismatch")

    def test_stable_http_uses_no_header(self):
        def responder(request):
            self.assertEqual(request.url.host, "example.vercel.app")
            self.assertNotIn(HEADER, request.headers)
            return httpx2.Response(404)

        self.assertFalse(self.verify(None, None, responder)[0])

    def test_rejects_secret_for_stable_or_non_vercel_origins(self):
        for origin in (None, STABLE, "https://example.vercel.app.invalid", "https://nested.example.vercel.app"):
            with self.subTest(origin=origin), self.assertRaisesRegex(
                    vercel_release.DeliveryError, "invalid_vercel_candidate"):
                self.verify(origin, SECRET, lambda request: self.fail("Unexpected HTTP request"))

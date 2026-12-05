"""Cola local SQLite y ZIP publicado atómicamente con el estado del build."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import time
from uuid import UUID

from uuid6 import uuid7

from .contracts import Acceptance, ArtifactManifest, BuildRequest, BuildStatus, FileDigest, GeneratorError
from .files import canonical, digest
from .historical_covers import ARTICLES


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    revision TEXT PRIMARY KEY, inventory TEXT NOT NULL, archive BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS builds (
    build_id TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL UNIQUE,
    key_hash TEXT NOT NULL UNIQUE,
    payload_hash TEXT NOT NULL,
    payload TEXT NOT NULL,
    site_key TEXT NOT NULL,
    deployment_key TEXT NOT NULL,
    manifest_revision INTEGER NOT NULL,
    manifest_hash TEXT NOT NULL,
    source_revision TEXT NOT NULL REFERENCES sources(revision),
    status TEXT NOT NULL CHECK(status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL,
    next_attempt REAL NOT NULL,
    lease_until REAL,
    lease_token TEXT,
    updated_at REAL NOT NULL,
    error_code TEXT,
    artifact_sha256 TEXT,
    artifact_manifest TEXT,
    artifact BLOB
);
CREATE INDEX IF NOT EXISTS builds_due ON builds(status,next_attempt,lease_until);
CREATE INDEX IF NOT EXISTS builds_revision ON builds(deployment_key,manifest_revision);
"""


@dataclass(frozen=True)
class Claim:
    build_id: UUID
    token: str
    request: BuildRequest


class Store:
    def __init__(self, data_dir: Path) -> None:
        data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "generator.sqlite3"
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(_SCHEMA)

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=3, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    @contextmanager
    def _write(self):
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection

    def ready(self) -> bool:
        with closing(self._connect()) as connection:
            return connection.execute("SELECT 1 FROM builds LIMIT 1").fetchone() is not None or self.path.is_file()

    def register_source(self, revision: str, inventory: str, archive: bytes) -> None:
        with self._write() as connection:
            connection.execute("INSERT OR IGNORE INTO sources VALUES (?, ?, ?)", (revision, inventory, archive))

    def source(self, revision: str) -> tuple[bytes, list[FileDigest]]:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT inventory,archive FROM sources WHERE revision=?", (revision,)).fetchone()
        if row is None:
            raise GeneratorError("unknown_source", "La versión de fuentes no está registrada.")
        return row["archive"], self._source_inventory(revision, row["inventory"])

    def source_policy(self, revision: str) -> tuple[list[str], dict[str, str]]:
        inventory = self._inventory(revision)
        routes = sorted(
            f"/{entry.path.removesuffix('index.qmd')}" for entry in inventory
            if entry.path.count("/") == 2 and entry.path.startswith("posts/") and entry.path.endswith("/index.qmd")
        )
        assets = {entry.path: entry.sha256 for entry in inventory
                  if entry.path == "styles.css" or entry.path.startswith("images/")
                  or (entry.path.startswith("posts/") and not entry.path.endswith((".qmd", ".yml")))}
        return routes, assets

    def _inventory(self, revision: str) -> list[FileDigest]:
        with closing(self._connect()) as connection:
            row = connection.execute("SELECT inventory FROM sources WHERE revision=?", (revision,)).fetchone()
        if row is None:
            raise GeneratorError("unknown_source", "La versión de fuentes no está registrada.", status=404)
        return self._source_inventory(revision, row["inventory"])

    def article_inventory(self, revision: str) -> dict[str, dict]:
        records = self._inventory(revision)
        articles = {}
        for entry in records:
            if entry.path.count("/") == 2 and entry.path.startswith("posts/") and entry.path.endswith("/index.qmd"):
                slug = entry.path.split("/")[1]
                cover = ARTICLES.get(slug)
                prefix = f"posts/{slug}/"
                articles[slug] = {
                    "sha256": entry.sha256,
                    "resources": sorted(record.path for record in records
                                        if record.path.startswith(prefix) and record.path != entry.path),
                    "editorial_cover": f"images/portadas-editoriales/{cover}.webp" if cover else None,
                }
        return articles

    @staticmethod
    def _source_inventory(revision: str, inventory: str) -> list[FileDigest]:
        if digest(inventory.encode("utf-8")) != revision:
            raise GeneratorError("checksum_mismatch", "La huella del inventario de fuentes no coincide.", status=409)
        return [FileDigest.model_validate(item) for item in json.loads(inventory)]

    def submit(self, request: BuildRequest, key: str, max_attempts: int) -> Acceptance:
        normalized = request.model_dump(mode="json")
        if not request.manifest.adopted_slugs:
            del normalized["manifest"]["adopted_slugs"]
        for document in normalized["manifest"]["documents"]:
            if not document["media"]:
                del document["media"]
            if document["cover"] is None:
                del document["cover"]
            for field in ("featured_article_ids", "featured_project_ids", "project_details"):
                if document[field] is None:
                    del document[field]
        payload = canonical(normalized)
        payload_hash = digest(payload.encode("utf-8"))
        manifest_hash = digest(canonical(normalized["manifest"]).encode("utf-8"))
        key_hash = digest(key.encode("ascii"))
        operation = str(request.operation_id)
        with self._write() as connection:
            previous = connection.execute(
                "SELECT build_id,operation_id,key_hash,payload_hash FROM builds WHERE key_hash=? OR operation_id=?",
                (key_hash, operation),
            ).fetchall()
            if previous:
                if len(previous) != 1 or (
                    previous[0]["operation_id"], previous[0]["key_hash"], previous[0]["payload_hash"]
                ) != (operation, key_hash, payload_hash):
                    raise GeneratorError("idempotency_conflict", "La clave o la operación ya identifica otro encargo.",
                                         status=409)
                return Acceptance(build_id=previous[0]["build_id"], operation_id=request.operation_id,
                                  manifest_revision=request.manifest_revision)
            latest = connection.execute("""
                SELECT manifest_revision, manifest_hash FROM builds WHERE deployment_key=?
                ORDER BY manifest_revision DESC LIMIT 1
            """, (request.deployment_key,)).fetchone()
            if latest and (request.manifest_revision < latest["manifest_revision"] or (
                request.manifest_revision == latest["manifest_revision"] and manifest_hash != latest["manifest_hash"]
            )):
                raise GeneratorError("revision_conflict", "La revisión es anterior o tiene otro manifiesto.", status=409)
            revision = request.manifest.source_revision
            source = connection.execute("SELECT inventory FROM sources WHERE revision=?", (revision,)).fetchone()
            if source is None:
                raise GeneratorError("unknown_source", "La versión de fuentes no está registrada.")
            occupied = {entry.path for entry in self._source_inventory(revision, source["inventory"])}
            occupied.difference_update(f"posts/{slug}/index.qmd" for slug in request.manifest.adopted_slugs)
            managed = {doc.canonical_path for doc in request.manifest.documents}
            if request.target is not None:
                managed.add(request.target.canonical_path)
            if any(path != "/" and path.removeprefix("/") + "index.qmd" in occupied for path in managed):
                raise GeneratorError("reserved_path", "Una ruta gestionada coincide con una fuente histórica.")
            build_id = uuid7()
            now = time.time()
            connection.execute("""
                INSERT INTO builds (build_id, operation_id, key_hash, payload_hash, payload, site_key, deployment_key,
                    manifest_revision, manifest_hash, source_revision, status, max_attempts, next_attempt, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?)
            """, (str(build_id), operation, key_hash, payload_hash, payload, request.site_key,
                  request.deployment_key, request.manifest_revision, manifest_hash, revision, max_attempts, now, now))
            return Acceptance(build_id=build_id, operation_id=request.operation_id, manifest_revision=request.manifest_revision)

    def status(self, build_id: UUID) -> BuildStatus:
        with closing(self._connect()) as connection:
            row = connection.execute("""
                SELECT build_id, operation_id, site_key, deployment_key, manifest_revision, source_revision, status,
                       attempts, max_attempts, error_code, artifact_sha256, updated_at FROM builds WHERE build_id=?
            """, (str(build_id),)).fetchone()
        if row is None:
            raise GeneratorError("build_not_found", "Compilación inexistente.", status=404)
        return BuildStatus.model_validate(dict(row))

    def claim(self, lease_seconds: float) -> Claim | None:
        with self._write() as connection:
            now = time.time()
            connection.execute("""
                UPDATE builds SET status='FAILED', error_code='lease_expired', lease_token=NULL,
                                  lease_until=NULL, updated_at=?
                WHERE status='RUNNING' AND lease_until<=? AND attempts>=max_attempts
            """, (now, now))
            row = connection.execute("""
                SELECT build_id,payload FROM builds
                WHERE (status='QUEUED' AND next_attempt<=?) OR (status='RUNNING' AND lease_until<=?)
                ORDER BY next_attempt,build_id LIMIT 1
            """, (now, now)).fetchone()
            if row is None:
                return None
            token = uuid7().hex
            connection.execute("""
                UPDATE builds SET status='RUNNING', attempts=attempts+1, lease_token=?, lease_until=?,
                                  updated_at=?, error_code=NULL WHERE build_id=?
            """, (token, now + lease_seconds, now, row["build_id"]))
            return Claim(UUID(row["build_id"]), token, BuildRequest.model_validate_json(row["payload"]))

    def succeed(self, claim: Claim, manifest: ArtifactManifest, archive: bytes) -> bool:
        with self._write() as connection:
            now = time.time()
            updated = connection.execute("""
                UPDATE builds SET status='SUCCEEDED', lease_token=NULL, lease_until=NULL, updated_at=?,
                                  artifact_sha256=?, artifact_manifest=?, artifact=?
                WHERE build_id=? AND status='RUNNING' AND lease_token=? AND lease_until>?
            """, (now, manifest.archive_sha256, manifest.model_dump_json(), archive,
                  str(claim.build_id), claim.token, now))
            return updated.rowcount == 1

    def fail(self, claim: Claim, error: GeneratorError) -> bool:
        with self._write() as connection:
            now = time.time()
            identity = (str(claim.build_id), claim.token, now)
            row = connection.execute("""
                SELECT attempts,max_attempts FROM builds
                WHERE build_id=? AND status='RUNNING' AND lease_token=? AND lease_until>?
            """, identity).fetchone()
            if row is None:
                return False
            retry = error.retryable and row["attempts"] < row["max_attempts"]
            connection.execute("""
                UPDATE builds SET status=?, error_code=?, lease_token=NULL, lease_until=NULL,
                                  updated_at=?, next_attempt=? WHERE build_id=?
            """, ("QUEUED" if retry else "FAILED", error.code, now,
                  now + min(60, 2 ** row["attempts"]), str(claim.build_id)))
            return True

    def artifact(self, build_id: UUID, *, include_zip: bool = False) -> tuple[ArtifactManifest, bytes | None]:
        fields = "artifact_manifest,artifact" if include_zip else "artifact_manifest"
        with closing(self._connect()) as connection:
            row = connection.execute(f"SELECT status,{fields} FROM builds WHERE build_id=?", (str(build_id),)).fetchone()
        if row is None:
            raise GeneratorError("build_not_found", "Compilación inexistente.", status=404)
        if row["status"] != "SUCCEEDED":
            raise GeneratorError("artifact_unavailable", "La compilación aún no tiene un artefacto.", status=409,
                                 retryable=row["status"] in {"QUEUED", "RUNNING"})
        return ArtifactManifest.model_validate_json(row["artifact_manifest"]), row["artifact"] if include_zip else None

"""Almacenamiento de vistas y agregación por periodo UTC."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json
import sqlite3


PROJECTS = ("personal-landing", "personal-blog", "cms-product")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS views (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, document TEXT, path TEXT NOT NULL,
                    visitor TEXT NOT NULL, session TEXT NOT NULL, occurred INTEGER NOT NULL,
                    dwell INTEGER, goal INTEGER NOT NULL, clicked INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS views_date ON views(occurred);
                CREATE INDEX IF NOT EXISTS views_project_date ON views(project, occurred);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def record(self, context, event, now):
        with self.connection() as db:
            db.execute("DELETE FROM views WHERE occurred < ?", (now - 90 * 86400,))
            db.execute("""
                INSERT INTO views VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    dwell = CASE WHEN excluded.dwell IS NULL THEN views.dwell
                                 ELSE max(coalesce(views.dwell, 0), excluded.dwell) END,
                    clicked = max(views.clicked, excluded.clicked)
                WHERE views.project = excluded.project AND views.document IS excluded.document
                  AND views.path = excluded.path AND views.visitor = excluded.visitor
                  AND views.session = excluded.session AND views.goal = excluded.goal
                  AND views.occurred >= excluded.occurred - 14400
                """, (event.view_id.hex, context.project, context.document, context.path,
                      event.visitor.hex, event.session.hex, now, event.dwell_ms,
                      int(context.goal), int(event.conversion and context.goal)))

    def report(self, start, end, project, document, now, search="", *, historical_path=None):
        since = int(datetime.combine(start, time(), timezone.utc).timestamp())
        until = int(datetime.combine(end, time(), timezone.utc).timestamp())
        lower = max(now - 90 * 86400, since - 4 * 3600)
        with self.connection() as db:
            rows = db.execute("""
                SELECT * FROM views WHERE occurred >= ? AND occurred < ?
                AND (? IS NULL OR project = ?) ORDER BY occurred, rowid
                LIMIT 200001
                """, (lower, min(until + 4 * 3600, now + 1), project, project)).fetchall()
        if len(rows) > 200000:
            raise OverflowError("Reduce el intervalo de consulta.")

        def in_scope(row):
            same_document = not document or row["document"] == document
            if historical_path:
                same_document = row["path"] == historical_path and row["document"] in {None, document}
            return since <= row["occurred"] < until and same_document

        def identity(row):
            return (row["project"], row["visitor"], row["session"])

        selected = [row for row in rows if in_scope(row)]
        sessions = defaultdict(list)
        for row in rows:
            sessions[identity(row)].append(row)
        eligible = [items for items in sessions.values()
                    if in_scope(items[0]) and items[-1]["occurred"] <= now - 1800
                    and items[0]["occurred"] >= lower + 1800
                    and (len(items) > 1 or items[0]["dwell"] is not None)]
        bounces = sum(len(items) == 1 and items[0]["dwell"] < 10000 for items in eligible)
        engaged = [row["dwell"] for row in selected if row["dwell"] is not None]
        goals = {identity(row) for row in selected if row["goal"]}
        conversions = {identity(row) for row in selected if row["clicked"]}
        visits = Counter(datetime.fromtimestamp(row["occurred"], timezone.utc).date() for row in selected)
        ranked = Counter((row["project"], row["path"], document if historical_path else row["document"]) for row in selected
                         if search.casefold() in row["path"].casefold())
        counts = Counter(row["project"] for row in selected)
        dwell = defaultdict(list)
        for row in selected:
            if row["dwell"] is not None:
                dwell[row["project"]].append(row["dwell"])
        has_data = bool(selected)
        summary = {
            "views_total": len(selected) if has_data else None,
            "unique_visitors": len({row["visitor"] for row in selected}) if project and has_data else None,
            "avg_dwell_time_sec": round(sum(engaged) / len(engaged) / 1000) if engaged else None,
            "bounce_rate_bp": round(10000 * bounces / len(eligible)) if eligible else None,
            "conversion_rate_bp": round(10000 * len(conversions) / len(goals)) if goals else None,
        }
        # A date without evidence remains unavailable even inside a longer range.
        daily = [{"date": day.isoformat(), "views": visits.get(day)}
                 for day in (start + timedelta(days=offset) for offset in range((end - start).days))]
        projects = [{"site_key": site, "views_total": counts.get(site),
                     "avg_dwell_time_sec": round(sum(dwell[site]) / len(dwell[site]) / 1000) if dwell[site] else None}
                    for site in ((project,) if project else PROJECTS)]
        report = {"summary": summary, "daily": daily, "projects": projects,
                  "top": [{"site_key": site, "path": path, "document_id": doc, "views": count}
                          for (site, path, doc), count in ranked.most_common(10)]}
        result = json.dumps([2, project, document, str(start), str(end), search, report], sort_keys=True)
        return {"metric_reference_id": sha256(result.encode()).hexdigest(), **report}

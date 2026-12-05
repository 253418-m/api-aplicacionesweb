"""Canal WebSocket efímero con ticket de un solo uso."""

import asyncio
from datetime import datetime, timezone
import json
import os
from time import monotonic, time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
import jwt
from pydantic import ValidationError

from .protocol import Authorize, Change
from .render import render


HEARTBEAT = 30
LIFETIME = 600
MAX_FRAME = 65536
MAX_SESSIONS = 64


def create_app() -> FastAPI:
    secret = os.environ.get("PREVIEW_TICKET_SECRET", "")
    origins = {item.strip() for item in os.environ.get("PREVIEW_ALLOWED_ORIGINS", "").split(",") if item.strip()}
    assets = os.environ.get("PREVIEW_PUBLIC_ASSET_BASE", "")
    if assets:
        url = urlsplit(assets)
        local = url.hostname in {"127.0.0.1", "::1", "localhost"}
        if (not url.hostname or url.scheme not in ({"https", "http"} if local else {"https"})
                or any(char.isspace() or char in "@?#\\;'\"" for char in assets)):
            raise ValueError("Base pública de recursos inválida.")
        assets = assets.rstrip("/") + "/"
    if len(secret.encode()) < 32 or not origins or "*" in origins:
        raise ValueError("Configura el secreto dedicado y los orígenes permitidos.")
    app = FastAPI()
    used: dict[str, float] = {}
    active: dict[tuple[str, str], str] = {}
    connections = 0

    @app.get("/health")
    def health():
        return {"status": "ok"}

    async def read(socket: WebSocket, timeout: float) -> str:
        frame = await asyncio.wait_for(socket.receive(), timeout)
        if frame["type"] == "websocket.disconnect":
            raise WebSocketDisconnect()
        data = frame.get("text")
        if data is None or len(data.encode("utf-8")) > MAX_FRAME:
            await socket.close(code=1009)
            raise WebSocketDisconnect()
        return data

    @app.websocket("/api/v1/documents/{document_id}/live-preview")
    async def preview(socket: WebSocket, document_id: UUID) -> None:
        nonlocal connections
        if socket.headers.get("origin") not in origins or connections >= MAX_SESSIONS:
            await socket.close(code=1008)
            return
        connections += 1
        session = str(uuid4())
        owner = None
        try:
            await socket.accept()
            auth = Authorize.model_validate_json(await read(socket, 5))
            claims = jwt.decode(auth.ticket, secret, algorithms=["HS256"], audience="cms-live-preview",
                                issuer="cms-core", options={"require": ["exp", "iat", "sub", "jti"]})
            if claims.get("document_id") != str(document_id) or claims["exp"] - claims["iat"] > 45:
                await socket.close(code=1008)
                return
            for nonce, expires in list(used.items()):
                if expires <= time():
                    del used[nonce]
            if claims["jti"] in used or len(used) >= 2048:
                await socket.close(code=1008)
                return
            used[claims["jti"]] = claims["exp"]
            owner = (claims["sub"], str(document_id))
            active[owner] = session
            await socket.send_json({"type": "ready", "session_id": session, "heartbeat_seconds": HEARTBEAT})
            seq, title, blocks, metadata = 0, "", [], {}
            cover = None
            layout = claims.get("layout")
            expires = monotonic() + LIFETIME
            ping_at, last_pong, last_change = monotonic() + HEARTBEAT, monotonic(), -999.0
            while active.get(owner) == session and monotonic() < expires:
                now = monotonic()
                if now >= ping_at:
                    if now - last_pong >= 2 * HEARTBEAT:
                        break
                    await socket.send_json({"type": "heartbeat", "session_id": session})
                    ping_at = now + HEARTBEAT
                try:
                    raw = await read(socket, max(.01, min(expires, ping_at) - monotonic()))
                except TimeoutError:
                    continue
                if active.get(owner) != session:
                    break
                try:
                    parsed = json.loads(raw)
                    if parsed == {"type": "pong", "session_id": session}:
                        last_pong = monotonic()
                        continue
                    change = Change.model_validate(parsed)
                except (ValidationError, ValueError, RecursionError):
                    await socket.close(code=1007)
                    return
                if change.session_id != session:
                    await socket.close(code=1008)
                    return
                if change.seq <= seq or (change.type == "delta" and (seq == 0 or change.seq != seq + 1)):
                    await socket.send_json({"type": "resync", "session_id": session, "last_seq": seq})
                    continue
                if monotonic() - last_change < .08:
                    await socket.close(code=1008)
                    return
                last_change = monotonic()
                seq = change.seq
                if change.title is not None:
                    title = change.title
                if change.delta_canvas_blocks is not None:
                    blocks = change.delta_canvas_blocks
                if change.delta_metadata_values is not None:
                    metadata = change.delta_metadata_values
                if "cover" in change.model_fields_set and claims.get("content_type") == "POST":
                    cover = change.cover
                expected = {"personal-landing": "professional-v1", "cms-product": "product-v1"}.get(claims.get("site_key"))
                if not claims.get("frozen"):
                    layout = change.layout if change.layout == expected else None
                await socket.send_json({"type": "render", "seq": seq, "session_id": session,
                                        "rendered_preview_payload": render(title, blocks, metadata, layout, assets, cover),
                                        "sync_timestamp": datetime.now(timezone.utc).isoformat()})
            await socket.close(code=1000)
        except (jwt.InvalidTokenError, ValidationError, TimeoutError):
            await socket.close(code=1008)
        except WebSocketDisconnect:
            pass
        finally:
            if owner is not None and active.get(owner) == session:
                del active[owner]
            connections -= 1

    return app

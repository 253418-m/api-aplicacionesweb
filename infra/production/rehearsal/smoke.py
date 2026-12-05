"""Flujo editorial sintético a través de Caddy y el publicador simulado."""

import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import ssl
import struct
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
import zlib

from websockets.asyncio.client import connect


ROOT = Path(os.environ["REHEARSAL_DIR"])
TLS = ssl.create_default_context(cafile=str(ROOT / "ca.crt"))
API = "https://api.test/api/v1"
PUBLIC = "https://public.test"
COMPOSE = sys.argv[2:]  # El script recibe -- seguido del comando Compose.


def request(url, *, method="GET", data=None, headers=None, expected=200):
    headers = dict(headers or {})
    if isinstance(data, dict):
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), context=TLS, timeout=15) as response:
            if response.status == expected:
                return response.read()
            code = response.status
    except HTTPError as error:
        if error.code == expected:
            return error.read()
        code = error.code
    raise RuntimeError(f"{method} {url.split('?')[0]}: esperado {expected}, recibido {code}")


def png(color):
    def chunk(name, value):
        return struct.pack(">I", len(value)) + name + value + struct.pack(">I", zlib.crc32(name + value))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 120, 80, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + color * 120) * 80)) + chunk(b"IEND", b""))


async def preview(ticket):
    async with connect(ticket["websocket_url"], origin="https://admin.test", ssl=TLS, proxy=None) as socket:
        await socket.send(json.dumps({"type": "authorize", "ticket": ticket["ticket"]}))
        ready = json.loads(await asyncio.wait_for(socket.recv(), 8))
        assert ready["type"] == "ready", ready["type"]
        await socket.send(json.dumps({
            "type": "sync", "session_id": ready["session_id"], "seq": 1, "title": "Vista de ensayo",
            "delta_metadata_values": {}, "delta_canvas_blocks": [{
                "order_index": 1, "block_type": "PARAGRAPH", "content_payload": {"text": "Vista de ensayo"},
            }],
        }))
        render = json.loads(await asyncio.wait_for(socket.recv(), 8))
        assert render["type"] == "render" and "Vista de ensayo" in json.dumps(render)


def publish_command():
    return [sys.executable, str(Path(__file__).resolve().parents[1] / "publish_vercel.py"),
            "--exports", str(ROOT / "exports"), "--origin", PUBLIC, "--ca-file", str(ROOT / "ca.crt"),
            "--trace-verification", "--vercel", str(ROOT / "fake-vercel"), "--candidate-suffix", ".test", "--", *COMPOSE]


def main():
    token = json.loads(request(API + "/auth/login", method="POST", data={
        "username": "rehearsal-admin", "password": os.environ["REHEARSAL_PASSWORD"],
    }))["access_token"]
    headers = {"Authorization": "Bearer " + token}

    def api(path, method="GET", data=None, expected=200, key=None, binary=False):
        extra = dict(headers)
        if method in {"POST", "PUT"}:
            extra["Idempotency-Key"] = key or uuid4().hex
        if binary:
            extra["Content-Type"] = "application/octet-stream"
        result = request(API + path, method=method, data=data, headers=extra, expected=expected)
        return result if binary or str(expected).startswith(("4", "5")) else json.loads(result)

    def wait_delivery(operation, *, intended="LIVE", lose_ack=False):
        started = time.monotonic()
        if lose_ack:
            (ROOT / "site/lose-ack").touch()
        recovered = False
        compiled_in = None
        while time.monotonic() - started < 240:
            step = subprocess.run(publish_command(), capture_output=True, text=True, timeout=90)
            state = api("/operations/" + operation["operation_id"])
            if compiled_in is None and state["build_state"] == "SUCCEEDED":
                compiled_in = time.monotonic() - started
                print(f"- Compilación observada para revisión {state['manifest_revision']}: {compiled_in:.1f} s", flush=True)
            messages = step.stderr.strip().splitlines()
            if step.returncode:
                if not lose_ack or recovered or not messages or messages[-1] != "promotion_uncertain":
                    raise RuntimeError("Publicador: " + step.stderr.strip())
                recovered = True
                print("- Promoción aplicada con respuesta perdida. Reiniciando el worker.", flush=True)
                subprocess.run([*COMPOSE, "restart", "delivery-worker"], check=True, timeout=80)
            if messages:
                print(step.stderr.strip(), flush=True)
            assert state["delivery_state"] not in {"FAILED", "SUPERSEDED"}, state["error_code"]
            if state["delivery_state"] == intended and not (ROOT / "exports/publisher-state.json").exists():
                assert not lose_ack or recovered
                assert compiled_in is not None
                print(f"- {intended}, revisión {state['manifest_revision']}, {time.monotonic()-started:.1f} s"
                      f" (compilación, verificación y entrega)")
                return
            time.sleep(2)
        raise TimeoutError("La entrega no se confirmó.")

    def template(name, kind, layout=None, default=False):
        return api("/templates", "POST", expected=201, data={
            "name": name, "target_type": kind, "is_default": default, "allow_published_edit": True,
            "metadata_contract": [{"field_key": "description", "expected_type": "STRING", "is_required": True}],
            "layout_structure": {"public_layout": layout} if layout else {},
        })["template_id"]

    def publish(path, review=None):
        payload = {"override_review_warnings": True, "review_report_id": review["report_id"]} if (
            review and review["findings"]) else {}
        key = uuid4().hex
        first = api(path + "/publish", "POST", payload, expected=202, key=key)
        replay = api(path + "/publish", "POST", payload, expected=202, key=key)
        assert first["operation_id"] == replay["operation_id"]
        return first

    for site, slug, layout in (("personal-landing", "inicio", "professional-v1"), ("cms-product", "producto", "product-v1")):
        doc = api("/documents", "POST", expected=201, data={
            "title": "Sitio sintético " + slug, "slug": slug, "site_key": site, "content_type": "LANDING",
            "template_id": template("Plantilla " + slug, "LANDING", layout, default=slug == "inicio"),
            "metadata_values": {"description": "Contenido creado por el ensayo"},
            "canvas_blocks": [
                {"order_index": 1, "block_type": "HEADING", "content_payload": {"text": "Sitio sint?tico", "level": 1}},
                *[{"order_index": index + 2, "block_type": "HEADING", "content_payload": {"text": f"Secci?n {index + 1}", "level": 2}} for index in range(4)],
                {"order_index": 6, "block_type": "PARAGRAPH", "content_payload": {"text": "Ensayo"}},
            ],
        })
        wait_delivery(publish("/documents/" + doc["document_id"]))
    assert b"Sitio sint" in request(PUBLIC + "/cms/")
    day = datetime.now(UTC).date()
    api("/metrics?" + urlencode({"date_from": (day - timedelta(days=1)).isoformat(), "date_to": day.isoformat()}))

    def upload(name, color):
        path = "/media?" + urlencode({"name": name, "site_key": "personal-blog"})
        return json.loads(api(path, "POST", png(color), expected=201, binary=True))

    a = upload("portada-a.png", b"\x29\x60\xad")
    b = upload("portada-b.png", b"\x7e\x83\x20")
    body = {
        "title": "Artículo de ensayo", "slug": "ensayo-linux", "site_key": "personal-blog",
        "template_id": template("Plantilla de artículo de ensayo", "POST"),
        "metadata_values": {"description": "Prueba sintética de entrega"},
        "content": "Este contenido sintético comprueba el recorrido editorial del CMS.",
        "cover": {"media_id": a["media_id"], "alt": "Primera imagen sintética"},
    }
    doc = api("/documents", "POST", {"content_type": "POST", **body}, expected=201)
    path = "/documents/" + doc["document_id"]
    asyncio.run(preview(api(path + "/live-preview-ticket", "POST")))
    api(path + "/submit-review", "POST", expected=202)
    for _ in range(45):
        doc = api(path)
        if doc["latest_review"] is not None:
            break
        time.sleep(1)
    else:
        raise TimeoutError("El Review Agent no entregó su dictamen.")
    # El callback del agente pasa por loopback. Caddy no publica esa ruta.
    api(path + "/review-report", "POST", {}, expected=404)
    wait_delivery(publish(path, doc["latest_review"]))
    route = "/posts/ensayo-linux/"
    assert a["media_id"].encode() in request(PUBLIC + route)
    body["cover"] = {"media_id": b["media_id"], "alt": "Segunda imagen sintética"}
    update = api(path, "PUT", body, expected=202)
    wait_delivery(update, lose_ack=True)
    assert b["media_id"].encode() in request(PUBLIC + route)
    public_asset = "/" + b["path"].lstrip("/")
    cover = request(PUBLIC + public_asset)
    assert cover.startswith(b"RIFF") and cover[8:12] == b"WEBP" and len(cover) == b["size"]
    before = sha256(cover).digest()

    # Reiniciar servicios sobre los volúmenes existentes, sin recrear la base.
    subprocess.run([*COMPOSE, "restart", "postgres", "core", "review-agent", "review-worker",
                    "generator-api", "generator-worker", "preview", "metrics", "delivery-worker", "proxy"],
                   check=True, timeout=150)
    subprocess.run([*COMPOSE, "up", "-d", "--wait", "--wait-timeout", "90"], check=True, timeout=120)
    assert api(path)["cover"]["media_id"] == b["media_id"]
    assert sha256(request(PUBLIC + public_asset)).digest() == before
    assert b["media_id"].encode() in request(PUBLIC + route)

    archive_key = uuid4().hex
    withdrawn = api(path + "/archive", "POST", key=archive_key)
    replay = api(path + "/archive", "POST", key=archive_key)
    assert replay["operation_id"] == withdrawn["operation_id"]
    wait_delivery(withdrawn, intended="WITHDRAWN")
    request(PUBLIC + route, expected=404)
    assert b"ensayo-linux" not in request(PUBLIC + "/posts/")
    assert api(path)["status"] == "ARCHIVADO"
    print("- Revisión, preview WebSocket, portada, reinicio, conciliación y retirada comprobados.")


if __name__ == "__main__":
    main()

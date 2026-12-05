"""Regresión TLS desde el propio worker y con el transporte de entrega."""

import asyncio
import json
from importlib.util import find_spec
from pathlib import Path
import socket
import ssl
import sys

import httpx2

from app.infrastructure.vercel_release import exception_types


async def probe():
    mode = sys.argv[1]
    host = "candidate.test"
    address = sorted({info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)})
    ca = Path("/usr/local/lib/python3.13/site-packages/certifi/cacert.pem")
    certifi = find_spec("certifi")
    system = Path(ssl.get_default_verify_paths().openssl_cafile)
    settings = dict(trust_env=False, follow_redirects=False, timeout=5)
    print(json.dumps({"probe": mode, "host": host, "addresses": address, "trust_env": False,
                      "openssl_cafile": str(system.resolve()), "certifi_mount": str(ca),
                      "certifi_implementation": certifi.origin if certifi else None,
                      "system_bytes": system.stat().st_size, "certifi_bytes": ca.stat().st_size}), flush=True)
    try:
        async with httpx2.AsyncClient(**settings) as client:
            response = await client.get(f"https://{host}/__cms-release.json")
            print(json.dumps({"probe": mode, "default_http": response.status_code}), flush=True)
            assert mode == "trusted" and response.status_code == 404
    except httpx2.ConnectError as error:
        types = exception_types(error)
        print(json.dumps({"probe": mode, "default_exceptions": types}), flush=True)
        assert mode == "untrusted" and "SSLCertVerificationError" in types
    async with httpx2.AsyncClient(verify=ssl.create_default_context(cafile=ca), **settings) as client:
        response = await client.get(f"https://{host}/__cms-release.json")
        print(json.dumps({"probe": mode, "explicit_ca_http": response.status_code}), flush=True)
        assert response.status_code == 404


asyncio.run(probe())

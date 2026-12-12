#!/usr/bin/env python3
"""
RS256 Crypto-Only Verification Micro-benchmark
Isolates decode_token() (JWKS cache lookup + jwt.decode) from
the full HTTP request path (TLS, Nginx, FastAPI routing, DB).
"""
import asyncio
import time
import statistics
import json
import requests
import urllib3
from datetime import datetime

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Adjust this import to match your project layout
from app.core.auth import decode_token, get_keycloak_public_keys

KEYCLOAK_URL = "https://localhost:8443"
REALM        = "HPC-Project"
CLIENT_ID    = "hpc-backend"
USERNAME     = __import__("os").environ["HPC_USER"]
PASSWORD     = __import__("os").environ["HPC_PASS"]
ITERATIONS   = 100


def get_token() -> str:
    r = requests.post(
        f"{KEYCLOAK_URL}/realms/{REALM}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id":  CLIENT_ID,
            "username":   USERNAME,
            "password":   PASSWORD,
        },
        verify=False, timeout=10
    )
    r.raise_for_status()
    return r.json()["access_token"]


async def main():
    token = get_token()

    # Warm up: first call populates _jwks_cache
    await decode_token(token)

    times = []
    for i in range(ITERATIONS):
        t0 = time.perf_counter()
        await decode_token(token)
        t1 = time.perf_counter()
        times.append(round((t1 - t0) * 1000, 4))
        print(f"  [{i+1:03d}/{ITERATIONS}] {times[-1]:.4f}ms", end="\r")

    print(f"\n\ndecode_token() — JWKS-cached RS256 verify (in-process, no HTTP):")
    print(f"  Min    : {min(times):.4f} ms")
    print(f"  Max    : {max(times):.4f} ms")
    print(f"  Mean   : {statistics.mean(times):.4f} ms")
    print(f"  Median : {statistics.median(times):.4f} ms")
    print(f"  StdDev : {statistics.stdev(times):.4f} ms")

    output = f"benchmark_rs256_only_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output, "w") as f:
        json.dump({"decode_token_only": times}, f, indent=2)
    print(f"\nSaved to: {output}")


if __name__ == "__main__":
    asyncio.run(main())

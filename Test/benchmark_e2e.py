#!/usr/bin/env python3
"""
End-to-End Latency Benchmark — Secure HPC Job Portal
Measures: Auth → MFA → Job Submit → LSF Completion

OTP retrieval: reads email_otp_code via docker exec into hpc-postgres
(no psycopg2, no password needed — uses peer auth inside the container)
"""

import time
import json
import subprocess
import statistics
import requests
import urllib3
from datetime import datetime

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ── Config ───────────────────────────────────────────────────────────────────
KEYCLOAK_URL      = "https://localhost:8443"
API_URL           = "https://localhost:8000"
REALM             = "HPC-Project"
CLIENT_ID         = "hpc-backend"
USERNAME          = __import__("os").environ["HPC_USER"]
PASSWORD          = __import__("os").environ["HPC_PASS"]
ITERATIONS        = 50
JOB_POLL_INTERVAL = 2    # seconds between job status polls
JOB_TIMEOUT       = 300  # max seconds to wait for DONE/EXIT

# ── DB config (used only inside docker exec — no password needed) ─────────────
DB_CONTAINER     = "hpc-postgres"
DB_NAME          = "hpc_gateway"
DB_USER          = "hpcuser"
DB_TABLE         = "users"
DB_USERNAME_COL  = "username"
DB_OTP_COL       = "email_otp_code"

# ── Test script ──────────────────────────────────────────────────────────────
TEST_SCRIPT = b"""import math
result = sum(math.sqrt(i) for i in range(1000))
print(f"Result: {result:.4f}")
print("Benchmark job complete.")
"""

# ── Helpers ──────────────────────────────────────────────────────────────────

def get_token() -> tuple[str, float]:
    t0 = time.perf_counter()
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
    t1 = time.perf_counter()
    r.raise_for_status()
    return r.json()["access_token"], round((t1 - t0) * 1000, 2)


def send_otp(token: str) -> float:
    t0 = time.perf_counter()
    r = requests.post(
        f"{API_URL}/api/v1/auth/mfa/send-code",
        headers={"Authorization": f"Bearer {token}"},
        verify=False, timeout=10
    )
    t1 = time.perf_counter()
    r.raise_for_status()
    return round((t1 - t0) * 1000, 2)


def get_otp_from_db(retries: int = 6, delay: float = 0.5) -> str:
    """
    Fetch the OTP via docker exec — no TCP connection or password needed.
    psql inside the container uses peer/trust auth as hpcuser.
    Retries handle the small window before the async DB commit lands.
    """
    sql = (
        f"SELECT {DB_OTP_COL} FROM {DB_TABLE} "
        f"WHERE {DB_USERNAME_COL} = '{USERNAME}' "
        f"AND email_otp_expires_at > NOW() AT TIME ZONE 'UTC' "
        f"LIMIT 1;"
    )
    cmd = [
        "docker", "exec", DB_CONTAINER,
        "psql", "-U", DB_USER, "-d", DB_NAME,
        "-t", "-c", sql
    ]
    last_err = ""
    for attempt in range(retries):
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=5
            )
            code = result.stdout.strip()
            if code and len(code) == 6 and code.isdigit():
                return code
            last_err = result.stderr.strip() or f"empty result (attempt {attempt+1})"
        except Exception as e:
            last_err = str(e)
        time.sleep(delay)
    raise RuntimeError(f"OTP not found after {retries} attempts: {last_err}")


def verify_otp(token: str, code: str) -> float:
    t0 = time.perf_counter()
    r = requests.post(
        f"{API_URL}/api/v1/auth/mfa/verify-code",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type":  "application/json",
        },
        json={"code": code},
        verify=False, timeout=10
    )
    t1 = time.perf_counter()
    r.raise_for_status()
    return round((t1 - t0) * 1000, 2)


def submit_job(token: str) -> tuple[str, float]:
    t0 = time.perf_counter()
    r = requests.post(
        f"{API_URL}/api/v1/jobs/submit",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("bench_job.py", TEST_SCRIPT, "text/plain")},
        data={
            "queue":             "low_priority",
            "cores":             "1",
            "memory":            "256",
            "wall_time_hours":   "0",
            "wall_time_minutes": "10",
        },
        verify=False, timeout=30
    )
    t1 = time.perf_counter()
    r.raise_for_status()
    return r.json()["job_id"], round((t1 - t0) * 1000, 2)


def wait_for_completion(token: str, job_id: str) -> tuple[str, float]:
    t0 = time.perf_counter()
    deadline = time.time() + JOB_TIMEOUT
    while time.time() < deadline:
        r = requests.get(
            f"{API_URL}/api/v1/jobs/{job_id}/status",
            headers={"Authorization": f"Bearer {token}"},
            verify=False, timeout=10
        )
        status = r.json().get("status", "UNKNOWN")
        if status in ("DONE", "EXIT"):
            return status, round((time.perf_counter() - t0) * 1000, 2)
        time.sleep(JOB_POLL_INTERVAL)
    return "TIMEOUT", round((time.perf_counter() - t0) * 1000, 2)


def percentile(values: list[float], p: float) -> float:
    sv = sorted(values)
    idx = (p / 100) * (len(sv) - 1)
    lo, hi = int(idx), min(int(idx) + 1, len(sv) - 1)
    return round(sv[lo] + (sv[hi] - sv[lo]) * (idx - lo), 1)


def print_stats(label: str, values: list[float]):
    print(f"\n  {label}  (n={len(values)})")
    print(f"    Min:    {min(values):.1f} ms")
    print(f"    Mean:   {statistics.mean(values):.1f} ms")
    print(f"    Median: {statistics.median(values):.1f} ms")
    print(f"    P95:    {percentile(values, 95):.1f} ms")
    print(f"    P99:    {percentile(values, 99):.1f} ms")
    print(f"    Max:    {max(values):.1f} ms")
    print(f"    StdDev: {statistics.stdev(values):.1f} ms")


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    # Quick sanity check before starting 50 iterations
    print("Checking docker exec OTP access...", end=" ", flush=True)
    try:
        test = subprocess.run(
            ["docker", "exec", DB_CONTAINER,
             "psql", "-U", DB_USER, "-d", DB_NAME, "-c", "SELECT 1;"],
            capture_output=True, text=True, timeout=5
        )
        if "1 row" in test.stdout:
            print("OK ✓")
        else:
            print(f"FAILED\n{test.stderr}\nCheck DB_CONTAINER/DB_USER/DB_NAME above.")
            return
    except Exception as e:
        print(f"FAILED — {e}")
        return

    print(f"\n{'='*60}")
    print(f"  End-to-End Latency Benchmark — HPC-ZT")
    print(f"  Iterations : {ITERATIONS}")
    print(f"  Started    : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}\n")

    results = []

    for i in range(1, ITERATIONS + 1):
        print(f"[{i:02d}/{ITERATIONS}] Running...", end=" ", flush=True)
        row: dict = {"iteration": i, "error": None}

        try:
            token, t_auth           = get_token()
            row["t_auth_ms"]         = t_auth

            t_send                   = send_otp(token)
            row["t_mfa_send_ms"]     = t_send

            code                     = get_otp_from_db()

            t_verify                 = verify_otp(token, code)
            row["t_mfa_verify_ms"]   = t_verify

            job_id, t_submit         = submit_job(token)
            row["job_id"]            = job_id
            row["t_submit_ms"]       = t_submit

            status, t_complete       = wait_for_completion(token, job_id)
            row["status"]            = status
            row["t_complete_ms"]     = t_complete

            row["t_total_ms"] = round(
                t_auth + t_send + t_verify + t_submit + t_complete, 2
            )

            print(f"job={job_id}  status={status}  "
                  f"total={row['t_total_ms']:.0f} ms ✓")

        except Exception as e:
            row["error"] = str(e)
            print(f"FAILED — {e}")

        results.append(row)
        if i < ITERATIONS:
            time.sleep(3)

    # ── Summary ──────────────────────────────────────────────────────────────
    ok   = [r for r in results if r["error"] is None]
    fail = [r for r in results if r["error"] is not None]

    print(f"\n{'='*60}")
    print(f"  RESULTS SUMMARY")
    print(f"{'='*60}")
    print(f"  Total      : {ITERATIONS}")
    print(f"  Successful : {len(ok)}")
    print(f"  Failed     : {len(fail)}")

    if fail:
        print("\n  Failed iterations:")
        for r in fail:
            print(f"    [{r['iteration']:02d}] {r['error']}")

    if ok:
        print_stats("Auth (JWT+Keycloak)",  [r["t_auth_ms"]       for r in ok])
        print_stats("MFA send (SMTP)",      [r["t_mfa_send_ms"]   for r in ok])
        print_stats("MFA verify",           [r["t_mfa_verify_ms"] for r in ok])
        print_stats("Job submit (SFTP+bsub)",[r["t_submit_ms"]    for r in ok])
        print_stats("LSF completion (poll)",[r["t_complete_ms"]   for r in ok])
        print_stats("TOTAL end-to-end",     [r["t_total_ms"]      for r in ok])

        totals = [r["t_total_ms"] for r in ok]
        mfa    = [r["t_auth_ms"] + r["t_mfa_send_ms"] + r["t_mfa_verify_ms"]
                  for r in ok]

        print(f"\n{'='*60}")
        print(f"  PAPER-READY NUMBERS  (N={len(ok)} successful / {ITERATIONS} total)")
        print(f"{'='*60}")
        print(f"  Session-initiation median  : {statistics.median(totals):.0f} ms")
        print(f"  Session-initiation mean    : {statistics.mean(totals):.0f} ms")
        print(f"  P95                        : {percentile(totals, 95):.0f} ms")
        print(f"  P99 / worst-case           : {percentile(totals, 99):.0f} ms")
        print(f"  Auth+MFA mean              : {statistics.mean(mfa):.0f} ms"
              f"  ({statistics.mean(mfa)/statistics.mean(totals)*100:.1f}% of total)")

    output_file = f"benchmark_e2e_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    with open(output_file, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\n  Raw results → {output_file}")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()

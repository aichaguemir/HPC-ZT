#!/usr/bin/env python3
"""Item 6a: N sequential full-pipeline submissions through the portal.
Client-side submit latency is recorded here; per-stage times come from
the server log (timing.jsonl). Each job is awaited until DONE/EXIT before
the next submission, so the concurrent-job quota stays at 1. The wait is
NOT part of the latency.

HPCZT_PASSWORD=... python3 Test/bench_pipeline_r2.py --user NAME --n 200 \
    --out results/pipeline_native.jsonl [--no-2fa] [--math]
"""
import argparse, json, os, subprocess, sys, time
import requests, urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

KEYCLOAK_URL = "https://localhost:8443"
API_URL = "https://localhost:8000"
REALM = "HPC-Project"
CLIENT_ID = "hpc-backend"
DB_CONTAINER, DB_NAME, DB_USER = "hpc-postgres", "hpc_gateway", "hpcuser"
SLEEP_JOB = b'import time\ntime.sleep(1)\nprint("ok")\n'
MATH_JOB = b'import math\nprint(sum(math.sqrt(i) for i in range(1000)))\n'


def otp_from_db(user, retries=12, delay=0.5):
    sql = ("SELECT email_otp_code FROM users WHERE username = '%s' "
           "AND email_otp_expires_at > NOW() AT TIME ZONE 'UTC' LIMIT 1;" % user)
    cmd = ["docker", "exec", DB_CONTAINER, "psql", "-U", DB_USER,
           "-d", DB_NAME, "-t", "-c", sql]
    for _ in range(retries):
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
        if len(out) == 6 and out.isdigit():
            return out
        time.sleep(delay)
    raise RuntimeError("OTP not found")


def login(user, pw, twofa):
    r = requests.post(f"{KEYCLOAK_URL}/realms/{REALM}/protocol/openid-connect/token",
                      data={"grant_type": "password", "client_id": CLIENT_ID,
                            "username": user, "password": pw},
                      verify=False, timeout=15)
    r.raise_for_status()
    j = r.json()
    tok, exp = j["access_token"], j.get("expires_in", 300)
    h = {"Authorization": f"Bearer {tok}"}
    if twofa:
        requests.post(f"{API_URL}/api/v1/auth/mfa/send-code", headers=h,
                      verify=False, timeout=30).raise_for_status()
        time.sleep(0.3)
        code = otp_from_db(user)
        requests.post(f"{API_URL}/api/v1/auth/mfa/verify-code",
                      headers={**h, "Content-Type": "application/json"},
                      json={"code": code}, verify=False, timeout=30).raise_for_status()
    return tok, exp, time.time()


def submit(tok, job):
    t0 = time.perf_counter()
    try:
        r = requests.post(f"{API_URL}/api/v1/jobs/submit",
                          headers={"Authorization": f"Bearer {tok}"},
                          files={"file": ("bench_job.py", job, "text/plain")},
                          data={"queue": "low_priority", "cores": "1", "memory": "256",
                                "wall_time_hours": "0", "wall_time_minutes": "10"},
                          verify=False, timeout=120)
        lat = (time.perf_counter() - t0) * 1000
        try:
            js = r.json()
        except Exception:
            js = {}
        return r.status_code, js, lat, r.text[:200]
    except Exception as e:
        return 0, {}, (time.perf_counter() - t0) * 1000, repr(e)[:200]


def wait_done(tok, job_id, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = requests.get(f"{API_URL}/api/v1/jobs/{job_id}/status",
                             headers={"Authorization": f"Bearer {tok}"},
                             verify=False, timeout=30)
            st = r.json().get("status")
            if st in ("DONE", "EXIT"):
                return st
        except Exception:
            pass
        time.sleep(2)
    return "TIMEOUT"


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-2fa", action="store_true")
    ap.add_argument("--math", action="store_true")
    a = ap.parse_args()
    pw = os.environ["HPCZT_PASSWORD"]
    job = MATH_JOB if a.math else SLEEP_JOB
    twofa = not a.no_2fa
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)

    tok, exp, t_login = login(a.user, pw, twofa)
    print("token lifetime (expires_in) =", exp, "s")
    meta = {"user": a.user, "n": a.n, "twofa": twofa, "expires_in": exp,
            "start_utc": time.strftime("%FT%TZ", time.gmtime()),
            "git_head": sh(["git", "rev-parse", "HEAD"]),
            "git_dirty": bool(sh(["git", "status", "--porcelain", "backend"])),
            "relogins": 0}
    ok_n = 0
    with open(a.out, "w") as f:
        for i in range(a.n):
            if time.time() - t_login > exp - 45:      # refresh BEFORE expiry
                tok, exp, t_login = login(a.user, pw, twofa)
                meta["relogins"] += 1
            status, js, lat, txt = submit(tok, job)
            if status == 401:
                tok, exp, t_login = login(a.user, pw, twofa)
                meta["relogins"] += 1
                status, js, lat, txt = submit(tok, job)
            ok = status in (200, 201)
            rec = {"idx": i, "t_wall": time.time(), "status": status,
                   "ok": ok, "latency_ms": lat}
            if ok:
                rec["job_id"] = js.get("job_id")
                rec["final"] = wait_done(tok, rec["job_id"])
                ok_n += 1
            else:
                rec["error"] = txt
            f.write(json.dumps(rec) + "\n")
            f.flush()
            if (i + 1) % 10 == 0 or not ok:
                print(f"{i+1}/{a.n} ok={ok_n} last={status} {lat:.0f} ms", flush=True)
    meta["end_utc"] = time.strftime("%FT%TZ", time.gmtime())
    meta["ok"] = ok_n
    json.dump(meta, open(a.out + ".meta.json", "w"), indent=2)
    print("DONE", ok_n, "/", a.n, "->", a.out)


if __name__ == "__main__":
    main()

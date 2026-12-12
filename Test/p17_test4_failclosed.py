#!/usr/bin/env python3
"""Item 3(d): fail-closed test. Stop the gateway, try to submit, check that
NO new job reached LSF, restart the gateway.

Run from the project root (the folder with docker-compose.yml):
    python3 Test/p17_test4_failclosed.py --user <portal_user>

It asks for the portal password (hidden). The cluster is read through the
gateway container (docker exec), so no SSH password is typed.
The log is written to results/p17_test4_failclosed_<UTC time>.log
and records for every step: command, UTC date, exit code, full output.
"""
import argparse, getpass, os, re, subprocess, sys, time
import requests, urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

KC = "https://localhost:8443/realms/HPC-Project/protocol/openid-connect/token"
CLIENT_ID = "hpc-backend"
LOG = None


def now():
    return time.strftime("%FT%TZ", time.gmtime())


def log(msg=""):
    print(msg, flush=True)
    LOG.write(msg + "\n"); LOG.flush()


def run(cmd, shell=False, timeout=180):
    log(f"\n## command: {cmd if isinstance(cmd, str) else ' '.join(cmd)}")
    log(f"## date_utc: {now()}")
    p = subprocess.run(cmd, shell=shell, capture_output=True, text=True, timeout=timeout)
    out = (p.stdout + p.stderr).rstrip()
    log(out if out else "(no output)")
    log(f"## exit_code: {p.returncode}")
    return p.returncode, p.stdout


def job_ids():
    """Snapshot of LSF job ids (all users, incl. recently finished), read through
    the gateway container."""
    code = ("from app.services.ssh import run_ssh_command; "
            "from app.core.config import LSF_PATH; "
            "print(run_ssh_command(f'{LSF_PATH}/bjobs -u all -w -a 2>&1; true'))")
    rc, out = run(["docker", "exec", "hpc-fastapi", "python", "-c", code])
    ids = set(re.findall(r"(?m)^\s*(\d+)\s", out))
    log(f"## job ids seen: {len(ids)}; highest: {max(map(int, ids)) if ids else None}")
    return rc, ids


def get_token(user, pw):
    r = requests.post(KC, data={"grant_type": "password", "client_id": CLIENT_ID,
                                "username": user, "password": pw},
                      verify=False, timeout=15)
    r.raise_for_status()
    return r.json()["access_token"]


def attempt(label, url, token):
    log(f"\n## command: POST {url}  ({label})")
    log(f"## date_utc: {now()}")
    try:
        r = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                          files={"file": ("fc_test.py", b"print(1)\n", "text/plain")},
                          data={"queue": "low_priority", "cores": "1", "memory": "256",
                                "wall_time_hours": "0", "wall_time_minutes": "10"},
                          verify=False, timeout=20)
        log(f"http_status={r.status_code}\nbody={r.text[:200]}")
        return r.status_code
    except Exception as e:
        log(f"no HTTP response: {type(e).__name__}: {str(e)[:200]}")
        return 0


def wait_gateway(max_s=90):
    t0 = time.time()
    while time.time() - t0 < max_s:
        try:
            r = requests.get("https://localhost:8000/api/v1/auth/me", verify=False, timeout=5)
            log(f"gateway answered http_status={r.status_code} (401 = alive)")
            return True
        except Exception:
            time.sleep(3)
    log("gateway did NOT answer within %d s: run: docker compose start fastapi" % max_s)
    return False


def main():
    global LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", required=True)
    a = ap.parse_args()
    pw = getpass.getpass("Portal password for %s (hidden): " % a.user)
    os.makedirs("results", exist_ok=True)
    path = f"results/p17_test4_failclosed_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.log"
    LOG = open(path, "w")
    log(f"# p17_test4_failclosed  user={a.user}  start={now()}")

    log("\n=== 1. BEFORE: snapshot of LSF jobs (gateway still running)")
    rc, before = job_ids()
    if rc != 0:
        log("!! could not read LSF jobs; test aborted (gateway still running)")
        sys.exit(1)
    token = get_token(a.user, pw)
    log("token obtained (not printed)")

    statuses = {}
    try:
        log("\n=== 2. STOP the gateway")
        run(["docker", "compose", "stop", "fastapi"])
        run(["docker", "compose", "ps", "fastapi"])
        log("\n=== 3. Submission attempts while the gateway is DOWN")
        statuses["via_nginx_443"] = attempt("through nginx, as a user would", "https://localhost/api/v1/jobs/submit", token)
        statuses["direct_8000"] = attempt("straight to the gateway port", "https://localhost:8000/api/v1/jobs/submit", token)
        time.sleep(10)
    finally:
        log("\n=== 4. RESTART the gateway")
        run(["docker", "compose", "start", "fastapi"])
        wait_gateway()

    log("\n=== 5. AFTER: snapshot of LSF jobs")
    time.sleep(5)
    rc, after = job_ids()
    new = sorted(after - before, key=int)
    log("\n=== RESULT")
    log(f"submission attempts while down: {statuses}")
    log(f"new LSF job ids that appeared during the test: {new if new else 'NONE'}")
    ok_http = all(s in (0, 502, 503, 504) for s in statuses.values())
    if ok_http and not new:
        log("PASS: no submission was accepted and no job reached LSF.")
    else:
        log("CHECK: see details above (an accepted submission or a new job id means the test did NOT pass).")
    log(f"# end={now()}")
    log(f"\nlog file: {path}")


if __name__ == "__main__":
    main()

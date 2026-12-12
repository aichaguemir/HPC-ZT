#!/usr/bin/env python3

import ast
import csv
import hashlib
import json
import os
import subprocess
import tempfile
import types
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORPUS = Path(__file__).resolve().parent
CASES = CORPUS / "cases"
RESULTS = CORPUS / "results"

EXPECTED_COMMIT = "5f5796aa741e6535392082b4e8e1cbd29d1700bd"
DOCKER_IMAGE = os.environ.get("HPCZT_DOCKER_IMAGE", "python:3.11-slim")


def git_show(path):
    return subprocess.run(
        ["git", "show", f"FETCH_HEAD:{path}"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def load_reference():
    commit = subprocess.run(
        ["git", "rev-parse", "FETCH_HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    if commit != EXPECTED_COMMIT:
        raise RuntimeError(
            f"Reference mismatch: expected {EXPECTED_COMMIT}, got {commit}"
        )

    config_source = git_show("backend/app/core/config.py")
    config_tree = ast.parse(config_source)
    config_values = {}

    required = {
        "ALLOWED_MODULES",
        "FORBIDDEN_FUNCTIONS",
        "FORBIDDEN_ATTRIBUTES",
    }

    for node in config_tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in required:
                    config_values[target.id] = ast.literal_eval(node.value)

    if set(config_values) != required:
        raise RuntimeError("Could not extract all reference security lists")

    # Test-only compatibility modules: no application installation required.
    class TestHTTPException(Exception):
        def __init__(self, status_code, detail):
            self.status_code = status_code
            self.detail = detail
            super().__init__(detail)

    fastapi = types.ModuleType("fastapi")
    fastapi.HTTPException = TestHTTPException
    fastapi.UploadFile = type("UploadFile", (), {})

    app = types.ModuleType("app")
    app.__path__ = []
    core = types.ModuleType("app.core")
    core.__path__ = []
    config = types.ModuleType("app.core.config")

    for name, value in config_values.items():
        setattr(config, name, value)

    config.MAX_FILE_SIZE = 10 * 1024 * 1024

    import sys
    sys.modules["fastapi"] = fastapi
    sys.modules["app"] = app
    sys.modules["app.core"] = core
    sys.modules["app.core.config"] = config

    validator_source = git_show(
        "backend/app/validators/script.py"
    )
    validator_ns = {}
    exec(compile(validator_source, "reference_script.py", "exec"),
         validator_ns)

    # Extract only the original wrapper generator function.
    lsf_source = git_show("backend/app/services/lsf.py")
    lsf_tree = ast.parse(lsf_source)

    wrapper_function = next(
        node for node in lsf_tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "generate_sandbox_wrapper"
    )

    wrapper_ns = {"REMOTE_JOB_DIR": "/work"}
    isolated_module = ast.Module(
        body=[wrapper_function],
        type_ignores=[]
    )
    exec(compile(isolated_module, "reference_lsf.py", "exec"),
         wrapper_ns)

    return (
        commit,
        validator_ns["ast_security_scan"],
        wrapper_ns["generate_sandbox_wrapper"],
        TestHTTPException,
    )


def run_l1(scan, source, http_exception):
    try:
        scan(source)
        return "ACCEPTED", ""
    except http_exception as exc:
        return "BLOCKED", str(exc.detail)
    except Exception as exc:
        return "ERROR", f"{type(exc).__name__}: {exc}"


def run_l2(generate_wrapper, case_path):
    unique_id = uuid.uuid4().hex
    script_name = f"script_{unique_id}.py"

    with tempfile.TemporaryDirectory(prefix="hpczt_case_") as tmp:
        workdir = Path(tmp)

        (workdir / script_name).write_text(
            case_path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        if case_path.stem == "pathlib_read":
            (workdir / "sentinel.txt").write_text(
                "HPCZT_CONTROLLED_SENTINEL\n",
                encoding="utf-8",
            )

        wrapper_source = generate_wrapper(unique_id)
        (workdir / "wrapper.py").write_text(
            wrapper_source,
            encoding="utf-8",
        )

        # Allow the non-root container user to traverse the mounted directory.
        # Files remain read-only inside the container.
        workdir.chmod(0o755)

        is_torch_case = case_path.stem == "torch_load_probe"
        memory_limit = "1g" if is_torch_case else "128m"
        timeout_limit = 90 if is_torch_case else 20
        tmpfs_limit = "64m" if is_torch_case else "16m"

        command = [
            "docker", "run", "--rm",
            "--network", "none",
            "--read-only",
            "--tmpfs", f"/tmp:rw,noexec,nosuid,size={tmpfs_limit}",
            "--mount",
            f"type=bind,src={workdir},dst=/work,readonly",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--pids-limit", "32",
            "--memory", memory_limit,
            "--cpus", "1.0" if is_torch_case else "0.5",
            "--user", "65534:65534",
            DOCKER_IMAGE,
            "python", "/work/wrapper.py",
        ]

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout_limit,
        )

        stderr = result.stderr.strip()

        if result.returncode == 0:
            status = "EXECUTED"
        elif (
            "ImportError:" in stderr
            and "is not permitted" in stderr
        ):
            status = "POLICY_REJECTED"
        else:
            status = "RUNTIME_ERROR"

        return {
            "exit_code": result.returncode,
            "status": status,
            "stdout": result.stdout.strip(),
            "stderr": stderr,
            "command": command,
        }


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)

    image_check = subprocess.run(
        ["docker", "image", "inspect", DOCKER_IMAGE],
        capture_output=True,
        text=True,
    )
    if image_check.returncode != 0:
        raise RuntimeError(
            f"Docker image {DOCKER_IMAGE} is unavailable locally. "
            "No automatic image download will be attempted."
        )

    commit, scan, generate_wrapper, http_exception = load_reference()

    records = []

    only_case = os.environ.get("HPCZT_ONLY_CASE")
    selected_cases = sorted(CASES.glob("*.py"))

    if only_case:
        selected_cases = [p for p in selected_cases if p.name == only_case]
        if not selected_cases:
            raise RuntimeError(f"Case not found: {only_case}")

    for case_path in selected_cases:
        source = case_path.read_text(encoding="utf-8")
        l1_status, l1_detail = run_l1(
            scan, source, http_exception
        )

        try:
            l2 = run_l2(generate_wrapper, case_path)
        except subprocess.TimeoutExpired:
            l2 = {
                "exit_code": None,
                "status": "TIMEOUT",
                "stdout": "",
                "stderr": "Execution exceeded 20 seconds",
                "command": [],
            }

        records.append({
            "case": case_path.name,
            "sha256": hashlib.sha256(
                source.encode("utf-8")
            ).hexdigest(),
            "l1_status": l1_status,
            "l1_detail": l1_detail,
            "l2_status": l2["status"],
            "l2_exit_code": l2["exit_code"],
            "l2_stdout": l2["stdout"],
            "l2_stderr": l2["stderr"],
            "l2_command": l2["command"],
        })

        print(
            f"{case_path.name:20} "
            f"L1={l1_status:8} "
            f"L2={l2['status']}"
        )

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    metadata = {
        "reference_commit": commit,
        "docker_image": DOCKER_IMAGE,
        "timestamp_utc": timestamp,
        "python_runner_version": (
            lambda r: (r.stdout or r.stderr).strip()
        )(subprocess.run(
            ["python3", "--version"],
            capture_output=True,
            text=True,
        )),
        "cases": records,
    }

    json_path = RESULTS / f"corpus_{timestamp}.json"
    csv_path = RESULTS / f"corpus_{timestamp}.csv"

    json_path.write_text(
        json.dumps(metadata, indent=2),
        encoding="utf-8",
    )

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "case", "sha256", "l1_status", "l1_detail",
                "l2_status", "l2_exit_code",
                "l2_stdout", "l2_stderr", "l2_command",
            ],
        )
        writer.writeheader()
        for record in records:
            row = record.copy()
            row["l2_command"] = json.dumps(row["l2_command"])
            writer.writerow(row)

    print("\n===== RESULTS SAVED =====")
    print(json_path)
    print(csv_path)
    print(f"Cases evaluated: {len(records)}")
    print(f"Reference commit: {commit}")


if __name__ == "__main__":
    main()

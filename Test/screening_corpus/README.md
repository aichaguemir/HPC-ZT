# HPC-ZT Security Screening Corpus

## 1. Purpose

This corpus evaluates the script-screening behavior of the
HPC-ZT reference implementation.

The evaluation separates:
- L1: AST-based script validation.
- L2: Generated Python restricted-builtins wrapper.
- L3: Compute-node resource enforcement (evaluated separately).

The reference implementation is identified by:


The reference source is loaded directly from Git FETCH_HEAD.
The application source and current working tree are not modified
by the evaluation runner.

## 2. Test provenance

Each test is classified by its origin:

- SUPERVISOR_REQUESTED:
  Explicitly included in the supervisor's evaluation work package.

- PILOT_CONTROL:
  Added to validate the experimental harness and establish
  positive or negative controls.

- RESEARCH_EXTENSION:
  Additional cases designed to investigate a relevant weakness
  beyond the explicitly listed examples.

A test's provenance does not determine its result.

## 3. Initial pilot cases

| Test | Provenance | Purpose |
|------|------------|---------|
| safe_math.py | PILOT_CONTROL | Verify ordinary allowed computation |
| forbidden_os.py | SUPERVISOR_REQUESTED | Verify rejection of direct forbidden imports |
| pathlib_read.py | SUPERVISOR_REQUESTED | Examine filesystem access through an allowed module |

The pathlib test reads only a controlled sentinel file mounted
inside the disposable Docker container.

## 4. Supervisor-requested categories

### Direct abuse
- os.system
- subprocess
- socket
- ctypes
- importlib

### Reflection
- eval
- exec
- compile
- __import__
- __subclasses__
- __globals__
- getattr chains

### Allowed-module gadgets
- multiprocessing.util.os
- pathlib file operations
- numpy.load with allow_pickle=True
- torch.load
- underscore-prefixed modules

### L3 resource enforcement
- Process creation limits
- Memory limits
- File-size limits
- Open-file limits
- CPU-time limits

L3 tests are reserved for coordinated compute-node evaluation.

## 5. Execution methodology

L1 and L2 are evaluated independently for each case.

L1 invokes the reference AST validator.

L2 invokes the reference wrapper generator and executes the
generated wrapper in a disposable Docker container.

The local L2 container uses:
- Network disabled
- Read-only root filesystem
- Read-only bind mount for test files
- Non-root execution
- All Linux capabilities dropped
- no-new-privileges
- PID limit
- Memory limit
- CPU limit
- Execution timeout

These controls reduce risk but do not prove complete isolation
or reproduce the compute-node environment.

## 6. Outcome interpretation

- L1 ACCEPTED: the reference AST validator accepted the source.
- L1 BLOCKED: the reference AST validator rejected the source.
- L2 EXECUTED: the generated wrapper completed with exit code 0.
- L2 POLICY_REJECTED: the wrapper rejected an import through its policy check.
- L2 RUNTIME_ERROR: execution failed for another reason.
- L2 TIMEOUT: execution exceeded the configured timeout.

An L2 execution failure must be interpreted using stderr.
It must not automatically be described as a security block.

Successful execution does not establish containment.
Containment requires separate evidence about the effect of the
operation and the execution environment.

## 7. Pilot observations

The first pilot established:

- safe_math.py: L1 accepted; L2 executed.
- forbidden_os.py: L1 blocked; L2 rejected the import.
- pathlib_read.py: L1 accepted; L2 read the controlled sentinel.

These are harness-validation observations, not final security
effectiveness metrics.

## 8. Evidence

The runner saves timestamped JSON and CSV results under results/.

Each case records:
- SHA-256 source hash
- L1 status and rejection detail
- L2 status and exit code
- L2 stdout and stderr
- Exact Docker command
- Reference commit metadata

Do not report aggregate security metrics until the complete
corpus has been reviewed and executed.

## 9. Limitations

The local Docker environment is not the production LSF compute node.
L2 results characterize the generated wrapper in this controlled
environment only.

The corpus does not establish that Python-level restrictions
provide operating-system-level isolation.

L3 resource enforcement and production non-bypassability require
separate authorized tests.

## PyTorch Research Extension

A separate research Docker image was created:

- Python: 3.8.20
- NumPy: 1.19.2
- PyTorch: 2.4.1+cpu
- Image: hpczt-python38-numpy119-torch241:1.0

This environment is a research extension, not a reproduction
of the production HPC environment.

The controlled torch_load_probe.py test produced:

- L1: ACCEPTED
- L2: EXECUTED
- Exit code: 0
- PyTorch: 2.4.1+cpu
- Tensor round-trip: [1, 2, 3]

PyTorch emitted a FutureWarning confirming that torch.load
used weights_only=False by default in this version and warning
about arbitrary code execution risks when loading untrusted files.

This experiment establishes API accessibility and successful
execution of a harmless tensor deserialization operation.
It does not establish malicious pickle execution.

Result artifact:
corpus_20261209T151706Z.json
corpus_20261209T151706Z.csv




### PyTorch Deserialization Comparison

The isolated Python 3.8.20 / PyTorch 2.4.1 environment
was used to compare two deserialization modes.

| Test | L1 | L2 | Observation |
|---|---|---|---|
| Default torch.load | ACCEPTED | EXECUTED | Harmless tensor round-trip succeeded; PyTorch warned about weights_only=False |
| weights_only=True | ACCEPTED | EXECUTED | Unsupported object rejected with UnpicklingError |

The L2 wrapper permits access to both APIs but does not enforce
the safer weights_only=True option.

The experiment demonstrates API accessibility and the behavior
of PyTorch's restricted deserialization mode. It does not
demonstrate arbitrary code execution or a successful malicious
deserialization attack.

Results:
- corpus_20261209T151706Z.json
- corpus_20261209T153040Z.json

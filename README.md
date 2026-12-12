# secure-hpc-job-portal
Secure HPC Job Submission System with FastAPI, Keycloak, React and LSF

## Release notes
- Identifiers (usernames, hostnames, IP addresses, e-mail addresses, home directories) were replaced by placeholders in logs and scripts; measured values are unchanged.
- Credentials are read from environment variables (HPC_USER, HPC_PASS, HPC_PYTHON_BIN, HPC_REMOTE_JOB_DIR). The measured code differed from this release only in these lines.
- results/pipeline_native_docker.log and other runtime logs are omitted.

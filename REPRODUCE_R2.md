# Reproducing the second-revision results

All commands run from the repository root. The reference commit of the paper is `\repocommit` in the manuscript.

## 0. Gateway configuration (two environment variables)

The published `backend/app/services/lsf.py` has site-specific values removed.

- `HPC_EXCLUDED_NODES`: comma-separated list of nodes excluded from allocation. Required: `lsf.py` raises `RuntimeError` at import if it is unset.
- `HPC_PYTHON_BIN`: Python interpreter on the compute nodes (default `python3`).

The latency run of 11 Dec 2026 used the Docker image `secure-hpc-job-portal-fastapi`, built on 11 Dec 2026 at 15:40 CET. Its code equals this commit, except for the removed site-specific values (SMTP defaults, `HPC_EXCLUDED_NODES`, `HPC_PYTHON_BIN`) and one comment. `pipeline_native_200_ok.jsonl.meta.json` records `git_head 22a8c5e`: that hash belongs to the history before the repository was rewritten and does not resolve in this repository.

## 1. CMU CERT r4.2 (Section 9.6)

The dataset is a separate download, not included here: CMU CERT r4.2 (Insider Threat Test Dataset, KiltHub: https://kilthub.cmu.edu/articles/dataset/Insider_Threat_Test_Dataset/12841247). Use `logon.csv` from release r4.2 and `answers/insiders.csv`.

    python3 datasets/cert_r4.2/cert_eval_r2.py \
        --logon <path>/logon.csv --labels <path>/insiders.csv \
        --history-mode fixed --bootstrap 1000 --seed 42 --out-dir out_fixed

`--history-mode fixed` (history = first four weeks only) is the setting reported in the paper. The committed `cert_eval_r2_results.json` is the output of this command.

## 2. Tables (Sections 9.2, 9.6, 9.8)

`make_tables.py` reads three result files from one folder (needs numpy and scipy):

    mkdir -p /tmp/src /tmp/out
    cp results/pipeline_native_200_ok_server.jsonl \
       datasets/cert_r4.2/cert_eval_r2_results.json \
       Test/screening_corpus/results/corpus_20261211T105628Z.json /tmp/src/
    python3 make_tables.py /tmp/src /tmp/out

## 3. Screening corpus (Section 9.8)

`Test/screening_corpus/run_corpus.py` reads the reference code through `git show FETCH_HEAD:...` and requires commit `5f5796aa741e6535392082b4e8e1cbd29d1700bd` (branch `backup/github-main-local`):

    git fetch origin 5f5796aa741e6535392082b4e8e1cbd29d1700bd
    python3 Test/screening_corpus/run_corpus.py

## Note on recorded commit hashes

`cert_eval_r2_results.json` and `pipeline_native_200_ok.jsonl.meta.json` record `git_commit` / `git_head` `22a8c5e`, the hash of the working tree at the time of the runs, before the repository history was rewritten. Re-running the CERT command above gives identical results (the per-user CSVs are byte-identical; only the `git_commit` and `run_utc` fields of the json differ).

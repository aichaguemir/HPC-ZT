#!/bin/bash
# Item 6b, v2: writes into REMOTE_JOB_DIR (confirmed writable), and opens ONE
# SSH connection you authenticate to ONCE, reused for all 100 iterations via
# ControlMaster (no sshpass, no repeated password prompts, nothing stored).
#
# Usage: ./baseline_direct_100_v2.sh <SSH_HOST> <SSH_USER> <QUEUE> <REMOTE_JOB_DIR> [N]
set -u
HOST="${1:?usage: $0 <SSH_HOST> <SSH_USER> <QUEUE> <REMOTE_JOB_DIR> [N]}"
USER="${2:?usage: $0 <SSH_HOST> <SSH_USER> <QUEUE> <REMOTE_JOB_DIR> [N]}"
QUEUE="${3:?usage: $0 <SSH_HOST> <SSH_USER> <QUEUE> <REMOTE_JOB_DIR> [N]}"
RJD="${4:?usage: $0 <SSH_HOST> <SSH_USER> <QUEUE> <REMOTE_JOB_DIR> [N]}"
N="${5:-100}"
OUT="results"; mkdir -p "$OUT"
JL="$OUT/pipeline_direct_baseline.jsonl"; : > "$JL"
CTL_DIR=$(mktemp -d)
CTL="$CTL_DIR/ctl-%r@%h:%p"

SSH_OPTS=(
  -o HostKeyAlgorithms=+ssh-rsa
  -o PubkeyAcceptedKeyTypes=+ssh-rsa
  -o ConnectTimeout=15
  -o StrictHostKeyChecking=accept-new
  -o "ProxyCommand=ssh -oHostKeyAlgorithms=ssh-rsa -W %h:%p ${USER}@${JUMP_HOST}"
  -o ControlMaster=auto
  -o ControlPath="$CTL"
  -o ControlPersist=10m
)

echo "Opening one SSH connection (you'll be asked for the password ONCE)..."
ssh "${SSH_OPTS[@]}" -fN "${USER}@${HOST}" || { echo "Could not establish the master connection. Aborting."; exit 1; }
trap 'ssh -o ControlPath="'"$CTL"'" -O exit "'"${USER}@${HOST}"'" 2>/dev/null; rm -rf "'"$CTL_DIR"'"' EXIT

echo "Connected. Running $N direct submissions against $HOST as $USER, queue=$QUEUE, dir=$RJD"

for i in $(seq 1 "$N"); do
  t0=$(date +%s%3N)
  upload_ms=0; submit_ms=0; completion_ms=0
  local_job="/tmp/direct_job_${i}.sh"
  printf '#!/bin/bash\nsleep 1\n' > "$local_job"

  t_upload0=$(date +%s%3N)
  scp -O "${SSH_OPTS[@]}" "$local_job" "${USER}@${HOST}:${RJD}/direct_job_${i}.sh" >/dev/null 2>"$OUT/scp_err_${i}.log"
  scp_rc=$?
  t_upload1=$(date +%s%3N)
  upload_ms=$((t_upload1 - t_upload0))

  jobid=""; status="UNKNOWN"
  if [ "$scp_rc" = 0 ]; then
    t_submit0=$(date +%s%3N)
    submit_out=$(ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" \
      "chmod +x ${RJD}/direct_job_${i}.sh; bsub -q '$QUEUE' -J direct_${i} -o ${RJD}/out_${i}.log -e ${RJD}/err_${i}.log bash ${RJD}/direct_job_${i}.sh" 2>"$OUT/bsub_err_${i}.log")
    t_submit1=$(date +%s%3N)
    submit_ms=$((t_submit1 - t_submit0))
    jobid=$(echo "$submit_out" | grep -oE 'Job <[0-9]+>' | grep -oE '[0-9]+')

    if [ -n "$jobid" ]; then
      t_complete0=$(date +%s%3N)
      for _ in $(seq 1 60); do
        st=$(ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" "bjobs -a $jobid | tail -n 1 | sed -E 's/^[[:space:]]*//' | tr -s ' ' | cut -d ' ' -f3" 2>/dev/null | tr -d '[:space:]')
        if [ "$st" = "DONE" ] || [ "$st" = "EXIT" ]; then status="$st"; break; fi
        sleep 1
      done
      t_complete1=$(date +%s%3N)
      completion_ms=$((t_complete1 - t_complete0))
    fi
    ssh "${SSH_OPTS[@]}" "${USER}@${HOST}" "rm -f ${RJD}/direct_job_${i}.sh ${RJD}/out_${i}.log ${RJD}/err_${i}.log" >/dev/null 2>&1
  else
    status="SCP_FAILED"
  fi

  t1=$(date +%s%3N); elapsed=$((t1 - t0))
  printf '{"i": %d, "upload_ms": %d, "submit_ms": %d, "completion_ms": %d, "elapsed_ms": %d, "jobid": "%s", "status": "%s"}\n' "$i" "$upload_ms" "$submit_ms" "$completion_ms" "$elapsed" "$jobid" "$status" >> "$JL"
  echo "$i/$N  jobid=${jobid:-none}  status=$status  upload=${upload_ms}ms submit=${submit_ms}ms completion=${completion_ms}ms total=${elapsed}ms"
  rm -f "$local_job"
done

python3 - "$JL" <<'PY'
import json, statistics, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
ok = [r["elapsed_ms"] for r in rows if r["status"] == "DONE"]
print(f"\nok={len(ok)}/{len(rows)}")
if ok:
    ok.sort()
    p95 = ok[int(0.95*len(ok))-1]
    print(f"mean={statistics.mean(ok):.1f}ms median={statistics.median(ok):.1f}ms p95={p95}ms")
PY

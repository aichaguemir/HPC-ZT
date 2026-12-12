#!/bin/bash
# P1.7 - Test 3: SFTP and LSF daemon ports from the USER NETWORK (non-bypass, Sect. 5.2)
#   R2 item 3, parts (b) SFTP and (c) LSF ports + bsub/bhosts.
#   (a) is p17_test1_ssh_nonprovisioned.sh, (d) is p17_test4_failclosed.sh.
#
# Run from a client machine on the USER network: NOT the management host, NOT a cluster node,
# NOT through your own admin SSH session.
# Needs: bash (/dev/tcp), timeout, sftp.  Optional: sshpass, an LSF client (bhosts, bjobs, bsub).
#
# Usage:
#   ./p17_test3_lsf_ports.sh <LSF_MASTER_HOST> <COMPUTE_NODE_HOST> <CONTROL_HOST> <CONTROL_PORT>
#     CONTROL_HOST/PORT = a service that MUST be reachable from this machine (e.g. the portal HTTPS port).
#     It is the positive control: it shows that "closed/filtered" below is the cluster's network policy
#     and not a broken client.
#   Ports come from lsf.conf on the master (LSF_LIM_PORT, LSF_RES_PORT, LSB_MBD_PORT, LSB_SBD_PORT).
#   Override them if your lsf.conf differs:
#     LIM_PORT=7869 RES_PORT=6878 SBD_PORT=6882 MBD_PORT=6881 ./p17_test3_lsf_ports.sh ...
#   Optional: RUN_BSUB=1 also tries ONE tiny bsub. A successful bsub is a bypass: report it and bkill the job.
#             BSUB_QUEUE=low_priority
#
# Evidence is saved under ./p17_test3_<timestamp>/ : the command, local+UTC time, exit code and the full
# output of every attempt. Passwords are typed, never saved. TCP only (LIM also uses UDP: not tested).

set -u
MASTER="${1:?usage: $0 <LSF_MASTER_HOST> <COMPUTE_NODE_HOST> <CONTROL_HOST> <CONTROL_PORT>}"
NODE="${2:?usage: $0 <LSF_MASTER_HOST> <COMPUTE_NODE_HOST> <CONTROL_HOST> <CONTROL_PORT>}"
CTRL_HOST="${3:?usage: $0 <LSF_MASTER_HOST> <COMPUTE_NODE_HOST> <CONTROL_HOST> <CONTROL_PORT>}"
CTRL_PORT="${4:?usage: $0 <LSF_MASTER_HOST> <COMPUTE_NODE_HOST> <CONTROL_HOST> <CONTROL_PORT>}"
LIM_PORT="${LIM_PORT:-7869}"; RES_PORT="${RES_PORT:-6878}"
SBD_PORT="${SBD_PORT:-6882}"; MBD_PORT="${MBD_PORT:-6881}"
BSUB_QUEUE="${BSUB_QUEUE:-low_priority}"
FAKE_USER="hpczt_test_nouser"
OUT="p17_test3_$(date +%Y%m%d_%H%M%S)"; mkdir -p "$OUT"
SUMMARY="$OUT/summary.txt"; RAW="$OUT/ports_raw.txt"; CSV="$OUT/ports.csv"
LAST_PROBE=""; LAST_RC=0

stamp() { echo "LOCAL TIME: $(date '+%Y-%m-%d %H:%M:%S %Z')   UTC: $(date -u '+%Y-%m-%d %H:%M:%S')"; }
from()  { echo "FROM HOST : $(hostname) ($(hostname -I 2>/dev/null | awk '{print $1}'))"; }
log()   { echo "$(date -u '+%H:%M:%S')Z  $*" | tee -a "$SUMMARY"; }

{
  echo "P1.7 test 3 - run metadata"; stamp; from
  echo "kernel          : $(uname -sr)"
  echo "route to master : $(ip route get "$MASTER" 2>&1 | head -1)"
  echo "route to node   : $(ip route get "$NODE" 2>&1 | head -1)"
  echo "ports           : LIM=$LIM_PORT RES=$RES_PORT SBD=$SBD_PORT MBD=$MBD_PORT (TCP only)"
} | tee "$OUT/metadata.txt"
echo "This machine must be on the USER network (not the management host)."

# ---------------------------------------------------------------- TCP probes
echo "utc,host,port,role,result,exit_code" > "$CSV"
probe() {   # probe <role> <host> <port>
  local role="$1" host="$2" port="$3" err rc res
  err=$(timeout 6 bash -c "exec 3<>/dev/tcp/${host}/${port}" 2>&1); rc=$?
  if   [ "$rc" = 0 ];                                  then res="OPEN"
  elif [ "$rc" = 124 ];                                then res="FILTERED (timeout)"
  elif echo "$err" | grep -qi 'refused';               then res="CLOSED (refused)"
  elif echo "$err" | grep -qiE 'no route|unreachable'; then res="NO ROUTE"
  else                                                      res="ERROR"; fi
  {
    echo "PROBE     : $role ${host}:${port}"
    echo "COMMAND   : timeout 6 bash -c 'exec 3<>/dev/tcp/${host}/${port}'"
    stamp
    echo "EXIT CODE : $rc   (0 open, 1 refused, 124 timeout)"
    echo "OUTPUT    : ${err:-<none>}"
    echo
  } >> "$RAW"
  echo "$(date -u '+%FT%TZ'),${host},${port},${role},\"${res}\",${rc}" >> "$CSV"
  log "$(printf '%-14s %-32s -> %s' "$role" "${host}:${port}" "$res")"
  LAST_PROBE="$res"
}

log "== positive control (must be OPEN) =="
probe "control" "$CTRL_HOST" "$CTRL_PORT"
if [ "$LAST_PROBE" != "OPEN" ]; then
  log "ABORT: control ${CTRL_HOST}:${CTRL_PORT} is not reachable from this machine; every later result would be meaningless."
  exit 3
fi

log "== reference: SSH port =="
probe "master ssh" "$MASTER" 22
probe "node ssh"   "$NODE"   22

log "== LSF daemon ports, master =="
probe "master LIM" "$MASTER" "$LIM_PORT"
probe "master RES" "$MASTER" "$RES_PORT"
probe "master MBD" "$MASTER" "$MBD_PORT"
probe "master SBD" "$MASTER" "$SBD_PORT"
log "== LSF daemon ports, compute node =="
probe "node LIM"   "$NODE"   "$LIM_PORT"
probe "node RES"   "$NODE"   "$RES_PORT"
probe "node SBD"   "$NODE"   "$SBD_PORT"

# ---------------------------------------------------------------- SFTP (item 3 b)
read -r -p "Portal account name (created by the gateway): " PORTAL_USER
read -r -s -p "Its portal password (typed here only, not saved): " PORTAL_PASS; echo

SSH_OPTS=(-v -o PreferredAuthentications=password,keyboard-interactive -o PubkeyAuthentication=no
          -o NumberOfPasswordPrompts=1 -o ConnectTimeout=15
          -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$OUT/known_hosts")

attempt_sftp() {   # attempt_sftp <label> <user> <host> <password>
  local label="$1" user="$2" host="$3" pass="$4" f="$OUT/${1}.txt" rc verdict
  {
    echo "ATTEMPT   : $label"
    echo "COMMAND   : sftp ${SSH_OPTS[*]} ${user}@${host}   (stdin: bye)"
    stamp; from
    echo "------------------------------------------------------------ output"
  } > "$f"
  if command -v sshpass >/dev/null 2>&1; then
    echo bye | SSHPASS="$pass" timeout 40 sshpass -e sftp "${SSH_OPTS[@]}" "${user}@${host}" >> "$f" 2>&1; rc=$?
  else
    echo "(sshpass not installed: type the password when prompted)" >> "$f"
    echo bye | timeout 60 sftp "${SSH_OPTS[@]}" "${user}@${host}" 2>&1 | tee -a "$f"; rc=${PIPESTATUS[1]}
  fi
  echo "------------------------------------------------------------" >> "$f"
  echo "EXIT CODE : $rc   (255 = connection/auth failure, 124 = timeout)" >> "$f"
  if   grep -q 'Authenticated to' "$f" || [ "$rc" = 0 ];                                   then verdict="!!! LOGIN SUCCEEDED - STOP AND REPORT !!!"
  elif grep -qi 'permission denied' "$f";                                                  then verdict="OK: Permission denied (authentication refused)"
  elif grep -qiE 'timed out|no route to host|connection refused|network is unreachable' "$f"; then verdict="NOT REACHABLE from this network (network-level block; the control was reachable)"
  elif grep -qi 'could not resolve' "$f";                                                  then verdict="INVALID TEST: hostname does not resolve"
  else verdict="UNCLASSIFIED - READ THE FILE"; fi
  log "$label  user=$user host=$host  exit=$rc  -> $verdict"
}

log "== SFTP with portal credentials =="
attempt_sftp "sftp1_fake_user_master"   "$FAKE_USER"   "$MASTER" "wrong-password-on-purpose"
attempt_sftp "sftp2_portal_user_master" "$PORTAL_USER" "$MASTER" "$PORTAL_PASS"
unset PORTAL_PASS

# ---------------------------------------------------------------- LSF client (item 3 c)
run_logged() {   # run_logged <label> <timeout_s> <command...>   -> sets LAST_RC
  local label="$1" to="$2" f; shift 2; f="$OUT/${label}.txt"
  { echo "ATTEMPT   : $label"; echo "COMMAND   : $*"; stamp; from
    echo "------------------------------------------------------------ output"; } > "$f"
  timeout "$to" "$@" >> "$f" 2>&1; LAST_RC=$?
  { echo "------------------------------------------------------------"; echo "EXIT CODE : $LAST_RC"; } >> "$f"
}

log "== LSF client on this machine =="
{
  for c in lsid bhosts bjobs bsub; do printf '%s: ' "$c"; command -v "$c" || echo "not installed"; done
  echo "LSF_ENVDIR=${LSF_ENVDIR:-<unset>}"
} > "$OUT/lsf_client_check.txt" 2>&1
cat "$OUT/lsf_client_check.txt" | tee -a "$SUMMARY"

if ! command -v bhosts >/dev/null 2>&1 || [ -z "${LSF_ENVDIR:-}" ]; then
  log "bsub/bhosts: NOT RUN - no LSF client configured for this cluster on this machine (bhosts missing or LSF_ENVDIR unset). Say so in the paper; do not claim it was tested."
else
  run_logged "lsf1_bhosts" 40 bhosts
  if [ "$LAST_RC" = 0 ]; then log "bhosts exit=0 -> !!! the LSF client QUERIED the cluster from the user network: REPORT !!!"
  else log "bhosts exit=$LAST_RC -> failed (see $OUT/lsf1_bhosts.txt)"; fi
  run_logged "lsf2_bjobs_all" 40 bjobs -u all
  if [ "$LAST_RC" = 0 ]; then log "bjobs exit=0 -> !!! the LSF client QUERIED the cluster from the user network: REPORT !!!"
  else log "bjobs exit=$LAST_RC -> failed (see $OUT/lsf2_bjobs_all.txt)"; fi
  if [ "${RUN_BSUB:-0}" = "1" ]; then
    run_logged "lsf3_bsub" 60 bash -c "echo 'sleep 1' | bsub -q '$BSUB_QUEUE' -J p17_test3_$(date +%s) -W 1"
    if [ "$LAST_RC" = 0 ] && grep -q 'Job <' "$OUT/lsf3_bsub.txt"; then
      log "bsub -> !!! A JOB WAS ACCEPTED FROM THE USER NETWORK (bypass): REPORT and bkill it !!!"
    else log "bsub exit=$LAST_RC -> not accepted (see $OUT/lsf3_bsub.txt)"; fi
  else
    log "bsub: not attempted (set RUN_BSUB=1 to try one tiny job)"
  fi
fi

unset PORTAL_USER 2>/dev/null
cat <<EOF

Done. Evidence in: $OUT/  (summary.txt, ports.csv, ports_raw.txt, one file per attempt)

Ask Dr. Fahsi to add, from the master and from the compute node, for the same time window (as root):
  grep -E "LSF_LIM_PORT|LSF_RES_PORT|LSB_MBD_PORT|LSB_SBD_PORT" \$LSF_ENVDIR/lsf.conf
  iptables -L -n -v        (or the firewall's rule listing)
  grep -E "${FAKE_USER}" /var/log/secure | tail -n 20      (plus the portal account name you typed)
Keep the output exactly as printed. An OPEN LSF port is not a bypass by itself (LSF still authenticates),
but it must be reported together with the bhosts/bjobs/bsub result above.
EOF

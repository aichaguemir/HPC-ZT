#!/bin/bash

set -u
MASTER="${1:?usage: $0 <LSF_MASTER_HOST>}"
FAKE_USER="NONEXISTENT_TEST_USER"
OUT="p17_test1_$(date +%Y%m%d_%H%M%S)"; mkdir -p "$OUT"
SUMMARY="$OUT/summary.txt"

echo "Running Item 3A master-node authentication test."
read -r -p "Portal account name (created by the gateway): " PORTAL_USER
read -r -s -p "Its portal password (typed here only, not saved): " PORTAL_PASS; echo

SSH_OPTS=(-v -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedKeyTypes=+ssh-rsa
          -o PreferredAuthentications=password,keyboard-interactive -o PubkeyAuthentication=no
          -o NumberOfPasswordPrompts=1 -o ConnectTimeout=15 -o StrictHostKeyChecking=ask)

attempt() {
  local label="$1" user="$2" host="$3" pass="$4" f="$OUT/${1}.txt" rc verdict
  {
    echo "ATTEMPT   : $label"
    echo "COMMAND   : ssh ${SSH_OPTS[*]} TEST_USER@HPC_GATEWAY_IP true"
    echo "LOCAL TIME: $(date '+%Y-%m-%d %H:%M:%S %Z')   UTC: $(date -u '+%Y-%m-%d %H:%M:%S')"
    echo "------------------------------------------------------------ output"
  } > "$f"
  local ssh_output
  if command -v sshpass >/dev/null 2>&1; then
    ssh_output=$(SSHPASS="$pass" sshpass -e ssh "${SSH_OPTS[@]}" "${user}@${host}" true 2>&1)
    rc=$?
  else
    echo "(sshpass not installed: type the password when prompted)" >> "$f"
    ssh_output=$(ssh "${SSH_OPTS[@]}" "${user}@${host}" true 2>&1)
    rc=$?
  fi

  ssh_output=${ssh_output//"$host"/HPC_GATEWAY_IP}
  ssh_output=${ssh_output//"$user"/TEST_USER}
  ssh_output=${ssh_output//"$HOME"/\/home\/LOCAL_USER}

  printf '%s\n' "$ssh_output" | sed -E \
    -e '/^debug1: identity file /d' \
    -e '/^debug1: Server host key:/d' \
    -e '/remote software version /d' \
    -e '/known_hosts/d' >> "$f"
  echo "------------------------------------------------------------" >> "$f"
  echo "EXIT CODE : $rc   (255 = connection/auth failure)" >> "$f"
  if   grep -qi 'permission denied' "$f"; then verdict="OK: Permission denied (authentication refused)"
  elif grep -qiE 'timed out|no route to host' "$f"; then verdict="INVALID TEST: unreachable, not an auth result"
  elif grep -qi 'could not resolve hostname' "$f"; then verdict="INVALID TEST: hostname does not resolve"
  elif [ "$rc" = "0" ]; then verdict="!!! LOGIN SUCCEEDED - STOP AND REPORT !!!"
  else verdict="UNCLASSIFIED - READ THE FILE"; fi
  echo "$(date -u '+%H:%M:%S')Z  $label  user=TEST_USER host=HPC_GATEWAY_IP  exit=$rc  -> $verdict" | tee -a "$SUMMARY"
}

attempt "1_fake_user_master"   "$FAKE_USER"   "$MASTER" "wrong-password-on-purpose"
attempt "2_portal_user_master" "$PORTAL_USER" "$MASTER" "$PORTAL_PASS"
unset PORTAL_PASS



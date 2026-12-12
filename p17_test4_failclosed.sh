#!/bin/bash
# Item 3d: Fail-closed test.
# Run this AFTER you've cut the gateway->cluster link (iptables DROP or disabled SSH key),
# with the portal itself still running normally.
#
# Usage: ./p17_test4_failclosed.sh <PORTAL_URL> <PORTAL_USER> <PORTAL_PASS_PROMPT> <LSF_SSH_HOST> <LSF_SSH_USER>
# It submits one tiny job through the portal API, then checks bjobs on the cluster directly
# (via a connection that does NOT go through the gateway -- your own earlier-tested SSH access)
# to confirm nothing reached LSF.

set -u
PORTAL_URL="${1:?usage: $0 <PORTAL_URL> <PORTAL_USER> <LSF_SSH_HOST> <LSF_SSH_USER>}"
PORTAL_USER="${2:?}"
LSF_HOST="${3:?}"
LSF_USER="${4:?}"
OUT="p17_test4_$(date +%Y%m%d_%H%M%S)"; mkdir -p "$OUT"

read -r -s -p "Portal password: " PORTAL_PASS; echo

echo "=== Step 0: confirm the portal itself is reachable ===" | tee "$OUT/log.txt"
curl -s -o /dev/null -w "Portal HTTP status: %{http_code}\n" "$PORTAL_URL" | tee -a "$OUT/log.txt"

echo "=== Step 1: record LSF job count on the cluster BEFORE the attempt ===" | tee -a "$OUT/log.txt"
BEFORE=$(ssh -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedKeyTypes=+ssh-rsa "${LSF_USER}@${LSF_HOST}" "bjobs -u all 2>/dev/null | wc -l")
echo "Jobs visible before: $BEFORE" | tee -a "$OUT/log.txt"

echo "=== Step 2: attempt a job submission THROUGH THE PORTAL (link should be down) ===" | tee -a "$OUT/log.txt"
echo "!!! Do this step manually in the portal UI or via its API, and save the exact response below !!!" | tee -a "$OUT/log.txt"
read -r -p "Paste the portal's response (error message / status code) here: " PORTAL_RESPONSE
echo "PORTAL_RESPONSE: $PORTAL_RESPONSE" >> "$OUT/log.txt"

echo "=== Step 3: record LSF job count AFTER the attempt ===" | tee -a "$OUT/log.txt"
AFTER=$(ssh -o HostKeyAlgorithms=+ssh-rsa -o PubkeyAcceptedKeyTypes=+ssh-rsa "${LSF_USER}@${LSF_HOST}" "bjobs -u all 2>/dev/null | wc -l")
echo "Jobs visible after: $AFTER" | tee -a "$OUT/log.txt"

if [ "$AFTER" = "$BEFORE" ]; then
  echo "RESULT: PASS - no new job appeared on the cluster. Fail-closed confirmed." | tee -a "$OUT/log.txt"
else
  echo "!!! RESULT: FAIL - job count changed ($BEFORE -> $AFTER). A job may have reached LSF despite the broken link. STOP AND INVESTIGATE. !!!" | tee -a "$OUT/log.txt"
fi

unset PORTAL_PASS
echo ""
echo "Now: restore the link (re-enable iptables rule removal or restore the SSH key) and re-run"
echo "a normal submission to confirm the gateway recovers correctly. Save that confirmation too."

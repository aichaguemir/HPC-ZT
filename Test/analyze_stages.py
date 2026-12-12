#!/usr/bin/env python3
"""Item 6a: latency tables from the client log and the server stage log.

python3 Test/analyze_stages.py results/pipeline_native.jsonl \
    results/pipeline_native_stages.jsonl results/pipeline_native_table.csv
"""
import csv, json, random, statistics as st, sys

client_path, server_path, out_path = sys.argv[1:4]
client = [json.loads(l) for l in open(client_path) if l.strip()]
server = [json.loads(l) for l in open(server_path) if l.strip()]
ok = [c for c in client if c["ok"]]

# Match each successful client request to its server record by start time
matched, used = [], set()
for c in ok:
    start = c["t_wall"] - c["latency_ms"] / 1000
    for i, s in enumerate(server):
        if i not in used and start - 1 <= s["ts"] <= c["t_wall"]:
            matched.append(s)
            used.add(i)
            break


def row(name, values):
    n = len(values)
    if n < 2:
        return [name, n] + [round(v, 3) for v in values] + [""] * (6 - n)
    rng = random.Random(42)
    boot = sorted(sum(rng.choices(values, k=n)) / n for _ in range(5000))
    p95 = st.quantiles(values, n=100, method="inclusive")[94]
    nums = [st.mean(values), st.median(values), st.stdev(values),
            boot[124], boot[4874], p95]
    return [name, n] + [round(v, 3) for v in nums]


rows = [row("client_latency", [c["latency_ms"] for c in ok]),
        row("server_total", [s["server_total_ms"] for s in matched])]

for stage in dict.fromkeys(k for s in matched for k in s["stages_ms"]):
    rows.append(row(stage, [s["stages_ms"][stage] for s in matched
                            if stage in s["stages_ms"]]))

for stage, flag in (("s6_risk", "bhosts_cache_hit"), ("s8_audit", "rekor_anchor")):
    for val in (True, False):
        rows.append(row(f"{stage} [{flag}={val}]",
                        [s["stages_ms"][stage] for s in matched
                         if s.get(flag) is val and stage in s["stages_ms"]]))

rows.append(row("server_total_minus_s7",
                [s["server_total_ms"] - s["stages_ms"].get("s7_wrapper_sftp_bsub", 0)
                 for s in matched]))

head = ["metric", "n", "mean_ms", "median_ms", "sd_ms",
        "ci95_low", "ci95_high", "p95_ms"]
with open(out_path, "w", newline="") as f:
    csv.writer(f).writerows([head] + rows)

print(f"requests={len(client)} ok={len(ok)} failed={len(client) - len(ok)} "
      f"server_records={len(server)} matched={len(matched)}")
for r in [head] + rows:
    print("  ".join(str(x).ljust(34 if i == 0 else 10) for i, x in enumerate(r)))

#!/usr/bin/env python3
"""
cert_eval_r2.py -- CMU CERT r4.2: all-user, weekly-window evaluation of the
HPC-ZT scoring function (revision R2, Item 1). cert_eval.py is left unchanged
for R1 traceability.

WHAT IT DOES
  * Population: every user in logon.csv (expected 1,000 = 70 malicious + 930
    benign). The real counts are computed from insiders.csv and logon.csv and
    written to the results file; they are NOT assumed.
  * Windows: fixed calendar weeks (Monday 00:00 to next Monday 00:00), the same
    grid for every user. A user-week is POSITIVE if it overlaps the user's
    malicious window in the answer key, NEGATIVE otherwise (benign users: always
    negative).
  * History: each user's first 4 weeks (from the week of their first logon) are
    history and are not scored.
  * Each scored user-week is one request, scored with the gateway's own
    functions (copied from backend/app/core/carta.py: weights, combo multipliers,
    1-(1-rho)^M, thresholds), clean session (rho_prev = 0), low load. With a
    clean session the policy score equals the request score, so
    flag  <=>  rho_pol >= tau1 = 0.12.
  * Metrics: TPR, FPR, precision, recall, F1, ROC-AUC, per user-week and per
    user (a user is flagged if any scored week is flagged). 95% CIs:
    Clopper-Pearson for rates; user-cluster bootstrap for F1 and AUC.
  * Same metrics for Baseline A (unweighted mean over the 7 slots, same combos,
    R6 floor and thresholds) and Baseline B (count rule: any non-zero signal)
    on the same windows.

SIGNAL MAPPING (honest names; only what logon.csv can support)
  R2  unknown device   1.0 if the week contains a logon from a PC absent from
                       the user's history, else 0.0.  w = 0.10.
                       (The gateway's R2 is a browser fingerprint with graded
                       values 0.3-1.0; this is a device-novelty PROXY.)
  R4  off-hours        share of the week's logons between 22:00 and 06:00,
                       scaled so that 30% gives 1.0 (as in the paper's CERT
                       section). w = 0.04. Continuous here; the gateway's R4
                       takes {0, 0.5, 1}.
  R5  rate             weekly logon count n against the user's mean weekly
                       count m over the 4 history weeks, with the gateway's
                       1x / 2x scaling: n >= 2m -> 1.0, n >= m -> 0.7, else 0.
                       The gateway compares a 60-second count with a fixed
                       role threshold; here the user's own weekly mean plays
                       the role of the threshold.  w = 0.13.
  S2  timing           coefficient of variation (population sigma / mean) of
                       the inter-logon intervals inside the week, at least 4
                       logons: CV < 0.1 -> 1.0, CV < 0.2 -> 0.5, else 0;
                       zero mean interval -> 1.0. Same thresholds as the code.
                       w = 0.07.
  R6  credential       NOT computable: logon.csv has no failed logins.
                       Set to 0 in the main variant.
  R1, R3               not computable from logon.csv. Set to 0.

  Variant "r6proxy": the old device-novelty proxy of cert_eval.py, run as R6
  (w = 0.35, 1.0 / 0.7 rule, R6 floor at tau2), with R2 set to 0. R4, R5, S2 as
  above. Clearly labelled; run on all users.

CHOICES TO STATE IN THE PAPER (each one is a flag or a constant below)
  * History for R2 / R6-proxy grows with time (all PCs seen in earlier weeks)
    by default; --history-mode fixed uses only the first 4 weeks.
  * Only weeks with at least one logon are scored (a week with no logons has
    no request to score). Positive weeks that are dropped (in the history
    period or with no logons) are counted and reported, not hidden.
  * No session memory across weeks (each user-week is an independent request).
  * R4 or any other signal > 0 counts as "active" for combo multipliers, as in
    the gateway.

  Variant "ablation_r2_r4": POST-HOC ablation, added after a diagnostic showed
  that R5 and S2 fire about equally in malicious and benign weeks. Same as
  "main" with R5 and S2 set to 0 (only R2 and R4 remain). It was chosen after
  seeing the labels, so report it as an additional analysis, never as a
  replacement for "main". The variants run in the order main, r6proxy,
  ablation_r2_r4, so the first two give the same bootstrap intervals as before.

Output (in --out-dir):
  cert_eval_r2_results.json              summary, population, metrics, provenance
  cert_eval_r2_<variant>_userweeks.csv   one row per scored user-week
  cert_eval_r2_<variant>_users.csv       one row per user
Dataset: obtain logon.csv and insiders.csv from KiltHub (see README); logon.csv
is not redistributed (size and licence).
"""

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import numpy as np
from scipy.stats import beta, rankdata

# ---------------------------------------------------------------------------
# Gateway parameters -- copied from backend/app/core/carta.py. Keep in sync.
# ---------------------------------------------------------------------------
SIGNAL_WEIGHTS = {
    "R1_baseline": 0.13,
    "R2_device":   0.10,
    "R3_geo":      0.18,
    "R4_temporal": 0.04,
    "R5_rate":     0.13,
    "R6_cred":     0.35,
    "S2_velocity": 0.07,
}
TOTAL_WEIGHT = sum(SIGNAL_WEIGHTS.values())

COMBO_MULTIPLIERS = {
    ("R3_geo",     "R6_cred"):     1.50,
    ("R2_device",  "R6_cred"):     1.45,
    ("R3_geo",     "R2_device"):   1.35,
    ("R5_rate",    "S2_velocity"): 1.30,
    ("R4_temporal", "R5_rate"):    1.25,
    ("R2_device",  "R5_rate"):     1.20,
    ("R1_baseline", "R2_device"):  1.15,
    ("R3_geo",     "R5_rate"):     1.30,
    ("R1_baseline", "R6_cred"):    1.45,
}

THRESHOLD_FLAG = 0.12   # tau1
THRESHOLD_MFA = 0.40    # tau2
VELOCITY_MIN_SAMPLES = 4
VELOCITY_CV_THRESHOLD = 0.1

# Evaluation constants
HISTORY_WEEKS = 4
R4_SCALE = 0.30
EXPECTED_TOTAL, EXPECTED_MALICIOUS = 1000, 70

VARIANTS = ("main", "r6proxy", "ablation_r2_r4")
POLICIES = ("engine", "baseline_A", "baseline_B")


# ---------------------------------------------------------------------------
# Scoring (same arithmetic as the gateway)
# ---------------------------------------------------------------------------
def request_score(signals):
    weighted = sum(SIGNAL_WEIGHTS.get(k, 0.0) * v for k, v in signals.items())
    return round(weighted / TOTAL_WEIGHT, 4), [k for k, v in signals.items() if v > 0]


def apply_combo_multipliers(base, active):
    m = 1.0
    for (a, b), factor in COMBO_MULTIPLIERS.items():
        if a in active and b in active:
            m *= factor
    if m == 1.0:
        return base
    return round(min(1.0 - (1.0 - base) ** m, 1.0), 4)


def engine_policy_score(signals):
    base, active = request_score(signals)
    final = apply_combo_multipliers(base, active)
    pol = final  # clean session: max(request, EMA(request, 0)) == request
    if signals.get("R6_cred", 0.0) == 1.0:
        pol = max(pol, THRESHOLD_MFA)
    return pol


def baseline_a_score(signals):
    vals = [signals.get(k, 0.0) for k in SIGNAL_WEIGHTS]       # all 7 slots
    base = round(sum(vals) / len(SIGNAL_WEIGHTS), 4)
    active = [k for k in SIGNAL_WEIGHTS if signals.get(k, 0.0) > 0]
    pol = apply_combo_multipliers(base, active)
    if signals.get("R6_cred", 0.0) == 1.0:
        pol = max(pol, THRESHOLD_MFA)
    return pol


def baseline_b_count(signals):
    return sum(1 for v in signals.values() if v > 0)


# ---------------------------------------------------------------------------
# Signals from logon events
# ---------------------------------------------------------------------------
def sig_r4(dts):
    off = sum(1 for d in dts if d.hour >= 22 or d.hour < 6)
    return round(min(off / len(dts) / R4_SCALE, 1.0), 4)


def sig_r5(n, mean_hist):
    if mean_hist <= 0:
        return 0.0
    if n >= 2 * mean_hist:
        return 1.0
    if n >= mean_hist:
        return 0.7
    return 0.0


def sig_s2(dts_sorted):
    if len(dts_sorted) < VELOCITY_MIN_SAMPLES:
        return 0.0
    intervals = [(dts_sorted[i + 1] - dts_sorted[i]).total_seconds()
                 for i in range(len(dts_sorted) - 1)]
    avg = sum(intervals) / len(intervals)
    if avg <= 0:
        return 1.0
    var = sum((x - avg) ** 2 for x in intervals) / len(intervals)
    cv = var ** 0.5 / avg
    if cv < VELOCITY_CV_THRESHOLD:
        return 1.0
    if cv < 0.2:
        return 0.5
    return 0.0


def sig_r2_novel_pc(week_pcs, hist_pcs):
    return 1.0 if (week_pcs - hist_pcs) else 0.0


def sig_r6_proxy(week_pcs, hist_pcs):
    """Old cert_eval.py proxy: 1.0 novel PC; 0.7 if distinct PCs >= 2x history."""
    if not week_pcs:
        return 0.0
    if week_pcs - hist_pcs:
        return 1.0
    if hist_pcs and len(week_pcs) >= 2 * len(hist_pcs):
        return 0.7
    return 0.0


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------
def parse_time(s):
    for fmt in ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M"):
        try:
            return datetime.strptime(s.strip(), fmt)
        except ValueError:
            continue
    return None


def norm_user(u):
    return u.strip().split("/")[-1]


def load_labels(path):
    labels, dup, bad = {}, 0, 0
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            if row["dataset"].strip() != "4.2":
                continue
            start, end = parse_time(row["start"]), parse_time(row["end"])
            if start is None or end is None:
                bad += 1
                continue
            u = norm_user(row["user"])
            if u in labels:
                dup += 1
                continue
            labels[u] = {"scenario": int(row["scenario"]), "start": start, "end": end}
    return labels, {"duplicate_rows": dup, "unparseable_rows": bad}


def load_logons(path):
    events = defaultdict(list)          # user -> [(dt, pc)] for activity == logon
    users_seen = set()
    n_rows = n_logon = n_bad = 0
    first = last = None
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        for row in csv.DictReader(f):
            n_rows += 1
            u = norm_user(row["user"])
            users_seen.add(u)
            dt = parse_time(row["date"])
            if dt is None:
                n_bad += 1
                continue
            first = dt if first is None or dt < first else first
            last = dt if last is None or dt > last else last
            if row["activity"].strip().lower() == "logon":
                n_logon += 1
                events[u].append((dt, row["pc"].strip()))
    for u in events:
        events[u].sort(key=lambda e: e[0])          # chronological, not lexical
    stats = {"rows": n_rows, "logon_events": n_logon, "unparseable_dates": n_bad,
             "first_event": str(first), "last_event": str(last)}
    return events, users_seen, first, last, stats


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# User-week construction
# ---------------------------------------------------------------------------
def week_idx(dt, origin):
    return (dt.date() - origin).days // 7


def week_bounds(idx, origin):
    s = datetime.combine(origin + timedelta(days=7 * idx), datetime.min.time())
    return s, s + timedelta(days=7)


def build_rows(users, events, labels, origin, variant, history_mode):
    rows = []
    for user in sorted(users):
        evs = events.get(user, [])
        if not evs:
            continue
        by_week = defaultdict(list)
        for dt, pc in evs:
            by_week[week_idx(dt, origin)].append((dt, pc))
        w0 = min(by_week)
        hist_weeks = range(w0, w0 + HISTORY_WEEKS)
        mean_hist = sum(len(by_week.get(w, ())) for w in hist_weeks) / HISTORY_WEEKS
        fixed_pcs = {pc for w in hist_weeks for _, pc in by_week.get(w, ())}
        cum_pcs = set(fixed_pcs)
        lab = labels.get(user)
        for w in sorted(w for w in by_week if w >= w0 + HISTORY_WEEKS):
            dts = [d for d, _ in by_week[w]]
            pcs = {pc for _, pc in by_week[w]}
            hist_pcs = cum_pcs if history_mode == "cumulative" else fixed_pcs
            s = {k: 0.0 for k in SIGNAL_WEIGHTS}
            s["R4_temporal"] = sig_r4(dts)
            s["R5_rate"] = sig_r5(len(dts), mean_hist)
            s["S2_velocity"] = sig_s2(dts)
            if variant in ("main", "ablation_r2_r4"):
                s["R2_device"] = sig_r2_novel_pc(pcs, hist_pcs)
            else:
                s["R6_cred"] = sig_r6_proxy(pcs, hist_pcs)
            if variant == "ablation_r2_r4":      # post-hoc ablation: drop R5 and S2
                s["R5_rate"] = 0.0
                s["S2_velocity"] = 0.0
            ws, we = week_bounds(w, origin)
            label = int(bool(lab) and lab["start"] < we and lab["end"] >= ws)
            rho_e = engine_policy_score(s)
            rho_a = baseline_a_score(s)
            nnz = baseline_b_count(s)
            rows.append({
                "user": user, "week_idx": w, "week_start": ws.date().isoformat(),
                "n_logons": len(dts), "label": label,
                "scenario": lab["scenario"] if lab else 0,
                "R2": s["R2_device"], "R4": s["R4_temporal"], "R5": s["R5_rate"],
                "R6": s["R6_cred"], "S2": s["S2_velocity"],
                "rho_engine": rho_e, "flag_engine": int(rho_e >= THRESHOLD_FLAG),
                "rho_A": rho_a, "flag_A": int(rho_a >= THRESHOLD_FLAG),
                "nonzero_signals": nnz, "flag_B": int(nnz > 0),
            })
            cum_pcs |= pcs
    return rows


def positive_week_accounting(labels, events, origin):
    """Weeks of each malicious window that cannot be scored, with the reason."""
    acc = {"positive_weeks_in_answer_key": 0, "scored_candidates": 0,
           "dropped_in_history_period": 0, "dropped_no_logons": 0,
           "malicious_users_without_logons": 0}
    for user, lab in labels.items():
        evs = events.get(user, [])
        if not evs:
            acc["malicious_users_without_logons"] += 1
            continue
        by_week = defaultdict(int)
        for dt, _ in evs:
            by_week[week_idx(dt, origin)] += 1
        w0 = min(by_week)
        for w in range(week_idx(lab["start"], origin), week_idx(lab["end"], origin) + 1):
            acc["positive_weeks_in_answer_key"] += 1
            if w < w0 + HISTORY_WEEKS:
                acc["dropped_in_history_period"] += 1
            elif by_week.get(w, 0) == 0:
                acc["dropped_no_logons"] += 1
            else:
                acc["scored_candidates"] += 1
    return acc


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def clopper_pearson(k, n, alpha=0.05):
    if n == 0:
        return [None, None]
    lo = 0.0 if k == 0 else float(beta.ppf(alpha / 2, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(1 - alpha / 2, k + 1, n - k))
    return [lo, hi]


def rate(k, n):
    return {"k": int(k), "n": int(n),
            "value": (k / n) if n else None, "ci95_clopper_pearson": clopper_pearson(k, n)}


def auc_score(y, s):
    n_pos = int(y.sum())
    n_neg = len(y) - n_pos
    if n_pos == 0 or n_neg == 0:
        return None
    ranks = rankdata(s)                      # average ranks: ties count 1/2
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def f1_from(tp, fp, fn):
    d = 2 * tp + fp + fn
    return (2 * tp / d) if d else None


def confusion(y, f):
    tp = int(((y == 1) & (f == 1)).sum()); fp = int(((y == 0) & (f == 1)).sum())
    tn = int(((y == 0) & (f == 0)).sum()); fn = int(((y == 1) & (f == 0)).sum())
    return tp, fp, tn, fn


def pct_ci(vals):
    vals = [v for v in vals if v is not None]
    if len(vals) < 20:
        return [None, None]
    return [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))]


def bootstrap(y, flags, scores, groups, rng, B):
    """Cluster bootstrap: resample groups (users) with replacement."""
    out = {p: {"f1": [], "auc": []} for p in flags}
    G = len(groups)
    for _ in range(B):
        idx = np.concatenate([groups[g] for g in rng.integers(0, G, G)])
        yy = y[idx]
        if yy.sum() == 0 or yy.sum() == len(yy):
            continue
        for p in flags:
            tp, fp, _, fn = confusion(yy, flags[p][idx])
            out[p]["f1"].append(f1_from(tp, fp, fn))
            out[p]["auc"].append(auc_score(yy, scores[p][idx]))
    return {p: {"f1_ci95_bootstrap": pct_ci(v["f1"]), "auc_ci95_bootstrap": pct_ci(v["auc"]),
                "bootstrap_resamples_used": len(v["auc"])} for p, v in out.items()}


def policy_block(y, f, s, boot):
    tp, fp, tn, fn = confusion(y, f)
    tpr = rate(tp, tp + fn)
    return {
        "confusion": {"TP": tp, "FP": fp, "TN": tn, "FN": fn},
        "TPR": tpr, "recall": tpr,                      # identical by definition
        "FPR": rate(fp, fp + tn),
        "precision": rate(tp, tp + fp),
        "F1": {"value": f1_from(tp, fp, fn), "ci95": boot["f1_ci95_bootstrap"]},
        "ROC_AUC": {"value": auc_score(y, s), "ci95": boot["auc_ci95_bootstrap"]},
        "bootstrap_resamples_used": boot["bootstrap_resamples_used"],
    }


def evaluate(rows, labels, B, rng):
    users = sorted({r["user"] for r in rows})
    uix = {u: i for i, u in enumerate(users)}
    uid = np.array([uix[r["user"]] for r in rows])
    y = np.array([r["label"] for r in rows], dtype=int)
    flags = {"engine": np.array([r["flag_engine"] for r in rows]),
             "baseline_A": np.array([r["flag_A"] for r in rows]),
             "baseline_B": np.array([r["flag_B"] for r in rows])}
    scores = {"engine": np.array([r["rho_engine"] for r in rows], dtype=float),
              "baseline_A": np.array([r["rho_A"] for r in rows], dtype=float),
              "baseline_B": np.array([r["nonzero_signals"] for r in rows], dtype=float)}

    order = np.argsort(uid, kind="stable")
    counts = np.bincount(uid, minlength=len(users))
    groups = np.split(order, np.cumsum(counts)[:-1])

    week_boot = bootstrap(y, flags, scores, groups, rng, B)
    week_level = {p: policy_block(y, flags[p], scores[p], week_boot[p]) for p in POLICIES}

    # per user: flagged if any scored week flagged; ranking score = max over weeks
    yu = np.array([int(u in labels) for u in users])
    fu = {p: np.array([int(flags[p][g].any()) for g in groups]) for p in POLICIES}
    su = {p: np.array([scores[p][g].max() for g in groups]) for p in POLICIES}
    ugroups = [np.array([i]) for i in range(len(users))]
    user_boot = bootstrap(yu, fu, su, ugroups, rng, B)
    user_level = {p: policy_block(yu, fu[p], su[p], user_boot[p]) for p in POLICIES}

    # malicious users: detected in any week vs. in a malicious week, by scenario
    by_scn = defaultdict(lambda: {"users": 0, "flagged_any_week": 0,
                                  "flagged_in_malicious_week": 0})
    user_rows = []
    for i, u in enumerate(users):
        g = groups[i]
        in_mal = {p: int((flags[p][g] & (y[g] == 1)).any()) for p in POLICIES}
        if u in labels:
            sc = str(labels[u]["scenario"])
            by_scn[sc]["users"] += 1
            by_scn[sc]["flagged_any_week"] += int(fu["engine"][i])
            by_scn[sc]["flagged_in_malicious_week"] += in_mal["engine"]
        user_rows.append({
            "user": u, "malicious": int(u in labels),
            "scenario": labels[u]["scenario"] if u in labels else 0,
            "scored_weeks": int(len(g)), "positive_weeks_scored": int(y[g].sum()),
            "flagged_engine": int(fu["engine"][i]),
            "flagged_engine_in_malicious_week": in_mal["engine"],
            "max_rho_engine": float(su["engine"][i]),
            "flagged_A": int(fu["baseline_A"][i]), "flagged_B": int(fu["baseline_B"][i]),
        })
    return {
        "n_user_weeks": len(rows), "n_positive_user_weeks": int(y.sum()),
        "n_users_with_scored_weeks": len(users),
        "n_malicious_users_with_scored_weeks": int(yu.sum()),
        "per_user_week": week_level, "per_user": user_level,
        "malicious_users_by_scenario_engine": dict(sorted(by_scn.items())),
        "note": ("Per user-week Clopper-Pearson intervals treat weeks as independent "
                 "and are optimistic; F1 and AUC intervals are user-cluster bootstrap. "
                 "Per-user results are the cleaner unit."),
    }, user_rows


# ---------------------------------------------------------------------------
def write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def git_commit(cwd):
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True,
                              text=True, timeout=5).stdout.strip() or None
    except Exception:
        return None


def fmt(x):
    return "n/a" if x is None else f"{x:.3f}"


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--logon", default=os.path.join(here, "r4.2", "logon.csv"))
    ap.add_argument("--labels", default=os.path.join(here, "answers", "insiders.csv"))
    ap.add_argument("--out-dir", default=here)
    ap.add_argument("--history-mode", choices=("cumulative", "fixed"), default="cumulative")
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    labels, label_stats = load_labels(args.labels)
    events, users_seen, first, last, logon_stats = load_logons(args.logon)
    origin = (first - timedelta(days=first.weekday())).date()

    mal_in_logon = [u for u in labels if u in users_seen]
    population = {
        "users_in_logon_csv": len(users_seen),
        "malicious_in_insiders_csv_r4.2": len(labels),
        "malicious_found_in_logon_csv": len(mal_in_logon),
        "benign_users": len(users_seen - set(labels)),
        "malicious_by_scenario": {str(k): sum(1 for l in labels.values() if l["scenario"] == k)
                                  for k in sorted({l["scenario"] for l in labels.values()})},
        "checklist_expected": {"total": EXPECTED_TOTAL, "malicious": EXPECTED_MALICIOUS,
                               "benign": EXPECTED_TOTAL - EXPECTED_MALICIOUS},
        "matches_checklist": (len(users_seen) == EXPECTED_TOTAL
                              and len(labels) == EXPECTED_MALICIOUS
                              and len(mal_in_logon) == EXPECTED_MALICIOUS),
        "labels_file": label_stats, "logon_file": logon_stats,
        "week_grid_origin_monday": origin.isoformat(),
    }
    print(f"Users in logon.csv: {population['users_in_logon_csv']} | malicious (insiders.csv "
          f"r4.2): {population['malicious_in_insiders_csv_r4.2']} | found in logon.csv: "
          f"{population['malicious_found_in_logon_csv']} | benign: {population['benign_users']}")
    if not population["matches_checklist"]:
        print("WARNING: counts differ from the checklist (1000 / 70 / 930). "
              "Report the real numbers.")

    accounting = positive_week_accounting(labels, events, origin)
    rng = np.random.default_rng(args.seed)
    results = {}
    for variant in VARIANTS:
        rows = build_rows(users_seen, events, labels, origin, variant, args.history_mode)
        res, user_rows = evaluate(rows, labels, args.bootstrap, rng)
        res["users_without_scored_weeks"] = len(users_seen) - res["n_users_with_scored_weeks"]
        results[variant] = res
        write_csv(os.path.join(args.out_dir, f"cert_eval_r2_{variant}_userweeks.csv"), rows)
        write_csv(os.path.join(args.out_dir, f"cert_eval_r2_{variant}_users.csv"), user_rows)

        print(f"\n=== variant: {variant} ({args.history_mode} history) ===")
        print(f"user-weeks scored: {res['n_user_weeks']} (positive: {res['n_positive_user_weeks']}); "
              f"users scored: {res['n_users_with_scored_weeks']} "
              f"(malicious: {res['n_malicious_users_with_scored_weeks']})")
        for level in ("per_user_week", "per_user"):
            for p in POLICIES:
                b = res[level][p]
                print(f"  {level:13s} {p:10s} TPR {fmt(b['TPR']['value'])}  FPR {fmt(b['FPR']['value'])}  "
                      f"prec {fmt(b['precision']['value'])}  F1 {fmt(b['F1']['value'])}  "
                      f"AUC {fmt(b['ROC_AUC']['value'])}")
        print("  malicious users by scenario (engine):", res["malicious_users_by_scenario_engine"])
    print("\nPositive-week accounting:", accounting)

    out = {
        "script": "cert_eval_r2.py",
        "command_line": " ".join([sys.executable] + sys.argv),
        "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_commit(here),
        "parameters": {"history_mode": args.history_mode, "history_weeks": HISTORY_WEEKS,
                       "r4_scale": R4_SCALE, "bootstrap_resamples": args.bootstrap,
                       "seed": args.seed, "tau1": THRESHOLD_FLAG, "tau2": THRESHOLD_MFA,
                       "weights": SIGNAL_WEIGHTS, "total_weight": TOTAL_WEIGHT},
        "inputs": {"logon_csv": {"path": args.logon, "bytes": os.path.getsize(args.logon),
                                 "sha256": sha256_file(args.logon)},
                   "insiders_csv": {"path": args.labels, "bytes": os.path.getsize(args.labels),
                                    "sha256": sha256_file(args.labels)}},
        "population": population,
        "positive_week_accounting": accounting,
        "results": results,
    }
    path = os.path.join(args.out_dir, "cert_eval_r2_results.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nWrote {path} and the per-variant CSVs in {args.out_dir}")


if __name__ == "__main__":
    main()

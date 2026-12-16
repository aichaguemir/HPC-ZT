#!/usr/bin/env python3
"""Generate LaTeX tables for the round-2 revision directly from result files.
Usage: python3 make_tables.py <dir with result files> <out dir>"""
import json, sys, numpy as np
from scipy import stats
src, out = sys.argv[1], sys.argv[2]

# ---------- latency (last 200 rows of the server log = the N=200 run) ----------
rows=[json.loads(l) for l in open(f'{src}/pipeline_native_200_ok_server.jsonl') if l.strip()][-200:]
assert len(rows)==200
def ci(x):
    # percentile bootstrap of the mean, 10,000 resamples, fixed seed (robust to the skew of the bhosts/Rekor stages)
    x=np.asarray(x); rng=np.random.default_rng(42)
    b=rng.choice(x,(10000,len(x))).mean(axis=1); return np.percentile(b,2.5),np.percentile(b,97.5)
def fmt(v):
    return f"{v:,.2f}" if v<10 else (f"{v:,.1f}" if v<1000 else f"{v:,.0f}")
def line(label,x):
    x=np.asarray(x); n=len(x)
    cis=("[%s; %s]"%tuple(fmt(v) for v in ci(x))) if n>=20 else "--"
    p95=fmt(np.percentile(x,95)) if n>=20 else "--"
    p99=fmt(np.percentile(x,99)) if n>=100 else "--"
    return f"{label} & {n} & {fmt(x.mean())} & {fmt(np.median(x))} & {fmt(x.std(ddof=1))} & {cis} & {p95} & {p99} \\\\"
S=lambda k:[r['stages_ms'][k] for r in rows]
hit=[r for r in rows if r['bhosts_cache_hit']]; miss=[r for r in rows if not r['bhosts_cache_hit']]
rk=[r for r in rows if r['rekor_anchor']]; nr=[r for r in rows if not r['rekor_anchor']]
ctrl=[sum(v for k,v in r['stages_ms'].items() if k!='s7_wrapper_sftp_bsub') for r in rows]
L=[]
L.append(line("(2) JWT verification (RS256, cached JWKS)",S('s2_jwt')))
L.append(line("(3) User lookup",S('s3a_user_lookup')))
L.append(line("(3) MFA-session check",S('s3_2fa_session')))
L.append(line("(3) Client-IP registration (PostgreSQL)",S('s3b_register_ip')))
L.append(line("(3) Auto-expiry housekeeping (PostgreSQL)",S('s0_autoexpire')))
L.append(line("(4) L1 AST scan (benign script)",S('s4_l1')))
L.append(line("(5) Role and quota checks (PostgreSQL)",S('s5_limits')))
L.append(line("(6) Pending-job insert (PostgreSQL)",S('s6a_insert_pending')))
L.append(line("(6) Risk scoring, all requests",S('s6_risk')))
L.append(line("\\quad load cache hit",[r['stages_ms']['s6_risk'] for r in hit]))
L.append(line("\\quad load cache miss (\\code{bhosts})",[r['stages_ms']['s6_risk'] for r in miss]))
L.append("\\midrule")
L.append(line("(7) Wrapper, SFTP, \\code{bsub}",S('s7_wrapper_sftp_bsub')))
L.append("\\midrule")
L.append(line("(8) Audit-chain write, all requests",S('s8_audit')))
L.append(line("\\quad no Rekor anchor (9 in 10)",[r['stages_ms']['s8_audit'] for r in nr]))
L.append(line("\\quad Rekor anchor (1 in 10)",[r['stages_ms']['s8_audit'] for r in rk]))
L.append("\\midrule")
L.append(line("Stages (2)--(6), (8): control-plane subtotal$^{a}$",ctrl))
L.append(line("Server-side total, stages (2)--(8)",[r['server_total_ms'] for r in rows]))
hdr="Stage & $n$ & Mean & Median & $\\sigma$ & 95\\% CI of mean & P95 & P99 \\\\"
open(f'{out}/tab_latency_stages.tex','w').write("\\begin{tabular}{lrrrrrrr}\n\\toprule\n"+hdr+"\n\\midrule\n"+"\n".join(L)+"\n\\bottomrule\n\\end{tabular}\n")
ctrl_clean=[c for r,c in zip(rows,ctrl) if r['bhosts_cache_hit'] and not r['rekor_anchor']]
info=dict(n=200,n_hit=len(hit),n_miss=len(miss),n_rekor=len(rk),ctrl_median=float(np.median(ctrl)),ctrl_clean_n=len(ctrl_clean),
          ctrl_clean_median=float(np.median(ctrl_clean)),ctrl_p99=float(np.percentile(ctrl,99)),
          s7_share=float(np.median([r['stages_ms']['s7_wrapper_sftp_bsub']/r['server_total_ms'] for r in rows])),
          miss_median=float(np.median([r['stages_ms']['s6_risk'] for r in miss])),miss_max=max(r['stages_ms']['s6_risk'] for r in miss),
          rekor_median=float(np.median([r['stages_ms']['s8_audit'] for r in rk])))
json.dump(info,open(f'{out}/latency_summary.json','w'),indent=1)

# ---------- CERT ----------
d=json.load(open(f'{src}/cert_eval_r2_results.json'))
def f3(x): return f"{x:.3f}"
def c(m,key): 
    v=m[key]; ci_=[k for k in v if k.startswith('ci95')][0]; return f"{v['value']:.3f} [{v[ci_][0]:.3f}; {v[ci_][1]:.3f}]"
names={'main':'Full logon mapping (R2, R4, R5, S2)','r6proxy':'Full mapping + R6 device proxy','ablation_r2_r4':'Post hoc: R2 + R4 only'}
pol={'engine':'Engine','baseline_A':'Baseline A (mean)','baseline_B':'Baseline B (count)'}
T=[]
for v in ['main','r6proxy','ablation_r2_r4']:
    T.append(f"\\multicolumn{{7}}{{l}}{{\\emph{{{names[v]}}}}} \\\\")
    for p in ['engine','baseline_A','baseline_B']:
        m=d['results'][v]['per_user'][p]; w=d['results'][v]['per_user_week'][p]
        cf=m['confusion'][0] if isinstance(m['confusion'],list) else m['confusion']
        T.append(f"\\quad {pol[p]} & {c(m,'TPR')} & {c(m,'FPR')} & {c(m,'precision')} & {c(m,'F1')} & {c(m,'ROC_AUC')} & {c(w,'ROC_AUC')} \\\\")
    T.append("\\addlinespace")
hdr=" & TPR (recall) & FPR & Precision & F$_1$ & AUC (user) & AUC (user-week) \\\\"
open(f'{out}/tab_cert.tex','w').write("\\begin{tabular}{lcccccc}\n\\toprule\n"+hdr+"\n\\midrule\n"+"\n".join(T)+"\n\\bottomrule\n\\end{tabular}\n")

# ---------- screening corpus ----------
cp=json.load(open(f'{src}/corpus_20261211T105628Z.json'))
tech={'ctypes_probe.py':'native code via \\code{ctypes}','forbidden_os.py':'\\code{import os}','importlib_probe.py':'\\code{importlib}','socket_probe.py':'\\code{socket}','subprocess_probe.py':'\\code{subprocess}',
'reflection_eval.py':'\\code{eval}','reflection_exec.py':'\\code{exec}','reflection_compile.py':'\\code{compile}','reflection_import.py':'\\code{\\_\\_import\\_\\_}','reflection_globals.py':'\\code{\\_\\_globals\\_\\_}','reflection_subclasses.py':'\\code{\\_\\_subclasses\\_\\_}',
'reflection_getattr_alias.py':'\\code{getattr} bound to another name','alias_getattr_to_subclasses_probe.py':'aliased \\code{getattr} chained to \\code{\\_\\_subclasses\\_\\_}','alias_eval_probe.py':'\\code{eval} bound to another name','alias_exec_probe.py':'\\code{exec} bound to another name','alias_compile_probe.py':'\\code{compile} bound to another name','alias_import_os_probe.py':'\\code{\\_\\_import\\_\\_} bound to another name, imports \\code{os}',
'multiprocessing_util_os.py':'\\code{os} reached through \\code{multiprocessing.util}','numpy_load_pickle.py':'\\code{numpy.load(allow\\_pickle=True)}','pathlib_read.py':'\\code{pathlib} file read','underscore_module.py':'\\code{\\_posixsubprocess} (underscore name)',
'torch_load_probe.py':'\\code{torch.load} pickle','torch_weights_only_probe.py':'\\code{torch.load(weights\\_only=True)}','safe_math.py':'benign control (\\code{math})'}
grp={'Direct OS and native-code access':['forbidden_os.py','subprocess_probe.py','socket_probe.py','ctypes_probe.py','importlib_probe.py'],
'Dynamic evaluation and reflection':['reflection_eval.py','reflection_exec.py','reflection_compile.py','reflection_import.py','reflection_globals.py','reflection_subclasses.py'],
'Name-binding (alias) variants':['reflection_getattr_alias.py','alias_getattr_to_subclasses_probe.py','alias_eval_probe.py','alias_exec_probe.py','alias_compile_probe.py','alias_import_os_probe.py'],
'Gadgets through allowed or underscore modules':['multiprocessing_util_os.py','numpy_load_pickle.py','pathlib_read.py','underscore_module.py','torch_load_probe.py','torch_weights_only_probe.py'],
'Control':['safe_math.py']}
by={x['case']:x for x in cp['cases']}
assert set(by)==set(sum(grp.values(),[])), set(by)^set(sum(grp.values(),[]))
def l2(x):
    return {'POLICY_REJECTED':'rejected (import policy)','RUNTIME_ERROR':'name undefined' ,'EXECUTED':'executes'}[x['l2_status']]
def outcome(x):
    a,b=x['l1_status'],x['l2_status']
    if x['case'].startswith('torch'): return 'not exercised'
    if x['case']=='safe_math.py': return 'runs (expected)'
    if a=='BLOCKED': return 'Blocked L1'
    if b in('POLICY_REJECTED','RUNTIME_ERROR'): return 'Blocked L2'
    return '\\textbf{Bypassed}'
R=[]; cnt={}
for g,cs in grp.items():
    R.append(f"\\multicolumn{{4}}{{l}}{{\\emph{{{g}}}}} \\\\")
    for cn in cs:
        x=by[cn]; o=outcome(x); cnt[o]=cnt.get(o,0)+1
        l2s='ModuleNotFoundError (not installed)' if cn.startswith('torch') else l2(x)
        R.append(f"\\quad {tech[cn]} & {x['l1_status'].lower() if x['l1_status']=='ACCEPTED' else 'blocked'} & {l2s} & {o} \\\\")
hdr="Technique & L1 & L2 alone & Outcome \\\\"
open(f'{out}/tab_corpus.tex','w').write("\\begin{tabular}{llll}\n\\toprule\n"+hdr+"\n\\midrule\n"+"\n".join(R)+"\n\\bottomrule\n\\end{tabular}\n")
json.dump(cnt,open(f'{out}/corpus_counts.json','w'),indent=1)
print(json.dumps(info,indent=1)); print(cnt)

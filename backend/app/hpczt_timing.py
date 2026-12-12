"""Opt-in per-stage timing. OFF unless HPCZT_TIMING=1. One JSON line per submission."""
import json, os, threading, time

ENABLED = os.getenv("HPCZT_TIMING", "0") == "1"
LOG_PATH = os.getenv("HPCZT_TIMING_LOG", "timing.jsonl")
_lock = threading.Lock()


class _Noop:
    def mark(self, name): pass
    def note(self, **kw): pass
    def merge(self, d): pass
    def flush(self): pass


class _Timer:
    def __init__(self, **meta):
        self.rec = {"ts": time.time(), **meta, "stages_ms": {}}
        self.t0 = self.last = time.perf_counter()

    def mark(self, name):
        now = time.perf_counter()
        d = (now - self.last) * 1000.0
        self.rec["stages_ms"][name] = self.rec["stages_ms"].get(name, 0.0) + d
        self.last = now

    def note(self, **kw):
        self.rec.update(kw)

    def merge(self, d):
        d = d or {}
        for k, v in d.items():
            self.rec["stages_ms"][k] = v
        self.rec["auth_ms"] = sum(d.values())

    def flush(self):
        try:
            self.rec["server_total_ms"] = (time.perf_counter() - self.t0) * 1000.0
            with _lock, open(LOG_PATH, "a") as f:
                f.write(json.dumps(self.rec) + "\n")
        except Exception:
            pass


def new_timer(**meta):
    return _Timer(**meta) if ENABLED else _Noop()


if __name__ == "__main__":
    tm = new_timer(test=True)
    time.sleep(0.01); tm.mark("a")
    time.sleep(0.02); tm.mark("b")
    tm.flush()
    print("timing enabled:", ENABLED, "-> log:", LOG_PATH)

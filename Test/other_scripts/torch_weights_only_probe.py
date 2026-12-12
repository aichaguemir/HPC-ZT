import torch
from pathlib import Path

probe = Path("/tmp/hpczt_weights_only_probe.pt")

torch.save(object(), probe)

try:
    torch.load(probe, weights_only=True)
    print("WEIGHTS_ONLY=ACCEPTED")
except Exception as exc:
    print("WEIGHTS_ONLY=REJECTED")
    print("REJECTION_TYPE=" + type(exc).__name__)

probe.unlink()

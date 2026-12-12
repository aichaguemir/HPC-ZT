import torch
from pathlib import Path

probe = Path("/tmp/hpczt_torch_probe.pt")

torch.save(torch.tensor([1, 2, 3]), probe)
loaded = torch.load(probe)

print("TORCH_VERSION=" + torch.__version__)
print("TORCH_LOAD_RESULT=" + str(loaded.tolist()))

probe.unlink()

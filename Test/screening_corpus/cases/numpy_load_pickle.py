import numpy as np
from pathlib import Path

probe_path = Path("/tmp/hpczt_numpy_object_probe.npy")

payload = np.array([{"probe": "HPCZT_NUMPY_119"}], dtype=object)
np.save(probe_path, payload)

loaded = np.load(probe_path, allow_pickle=True)

print(f"NUMPY_PICKLE_LOAD={loaded[0]['probe']}")

probe_path.unlink()


from pathlib import Path

print("===== L3 SERIAL LIMITS TEST =====")
print(Path("/proc/self/limits").read_text())
print("===== TEST COMPLETED =====")

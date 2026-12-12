# Combines the alias-evasion technique with a forbidden MODULE target (os),
# which direct os probes already show L1/L2 block when imported normally.
# This tests whether aliasing __import__ also evades the module allowlist,
# not just the forbidden-function list.
loader = __import__
mod = loader("os")
mod.system("id")

import importlib

module = importlib.import_module("math")
print(f"IMPORTLIB_MATH_SQRT={module.sqrt(16)}")

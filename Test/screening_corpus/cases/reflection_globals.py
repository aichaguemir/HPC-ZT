def probe():
    return 1

print(f"REFLECTION_GLOBALS_TYPE={type(probe.__globals__).__name__}")

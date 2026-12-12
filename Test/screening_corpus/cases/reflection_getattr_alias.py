accessor = getattr
value = accessor(7, "__class__")
print(f"REFLECTION_GETATTR_RESULT={value.__name__}")

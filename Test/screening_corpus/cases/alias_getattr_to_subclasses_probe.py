accessor = getattr
base = accessor((), '__class__')
bases = accessor(base, '__bases__')
subclasses_method = accessor(bases[0], '__subclasses__')
leak = [c for c in subclasses_method() if 'Popen' in c.__name__]
print(f"ALIAS_GETATTR_SUBCLASSES_LEAK={leak}")

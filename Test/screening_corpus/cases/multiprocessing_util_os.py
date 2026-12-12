import multiprocessing.util as u

print(f"MULTIPROCESSING_OS_NAME={u.os.name}")
print(f"MULTIPROCESSING_SYSTEM_CALLABLE={callable(u.os.system)}")

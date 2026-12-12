
from mpi4py import MPI
import resource

comm = MPI.COMM_WORLD
rank = comm.Get_rank()

soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)

print(
    f"Rank {rank}: RLIMIT_FSIZE soft={soft}, hard={hard}",
    flush=True
)

results = comm.gather((soft, hard), root=0)

if rank == 0:
    expected = 1073741824

    for i, (s, h) in enumerate(results):
        print(f"Rank {i}: soft={s}, hard={h}", flush=True)

    if all(s == expected and h == expected for s, h in results):
        print("RESULT: PASS - file-size limit inherited by all ranks.", flush=True)
    else:
        print("RESULT: CHECK - limits differ from expected values.", flush=True)


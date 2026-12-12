"""cProfile the timed part of one dev workload against the code in ROOT."""
import cProfile, importlib.util, os, pstats, sys, tempfile
root, wl_path, name, n = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
sys.path.insert(0, root)
import tinydb
spec = importlib.util.spec_from_file_location('wl', wl_path)
wl = importlib.util.module_from_spec(spec); spec.loader.exec_module(wl)
if name not in wl.WORKLOADS:
    sys.exit(f'unknown workload; choose from {list(wl.WORKLOADS)}')
setup, run = wl.WORKLOADS[name]
with tempfile.TemporaryDirectory() as wd:
    state = setup(tinydb, wd)
    prof = cProfile.Profile()
    prof.enable(); run(state); prof.disable()
pstats.Stats(prof).sort_stats('cumulative').print_stats(n)

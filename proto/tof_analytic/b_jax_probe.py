"""P3 (review tofan): the jax Jacobian rietx already builds for a bank, against the Richardson reference, and timed.
Reuses P1's synthetic bank by importing kind_chain's module body (which builds the model, the table and P1's chain).
usage: PYTHONPATH=<tree>/src venv/bin/python jax_probe.py <case> <out.json>
"""
import json
import runpy
import sys
import time

import numpy as np

case, out_path = sys.argv[1], sys.argv[2]
# build P1's model and table without re-running its checks: run the module up to its definitions
src = open(__file__.replace("jax_probe.py", "kind_chain.py")).read()
head = src.split("identities = _column_identities")[0]
g = {"__name__": "p1", "__file__": __file__}
sys.argv = ["kind_chain.py", case, "/dev/null"]
exec(compile(head, "kind_chain_head", "exec"), g)
model, table, theta0, free = g["model"], g["table"], g["theta0"], g["free"]
central = g["central"]
from rietx.backend.jax_backend import make_jax_jacobian  # noqa: E402
from rietx.optimize.least_squares import _make_jacobian, _column_extras, _column_identities, _fd_typicals  # noqa: E402

typ = _fd_typicals(table, _column_identities(table, _column_extras(table)))
sqrt_w = 1.0 / np.asarray(model.sigma)
n = model.n_points
t0 = time.perf_counter()
jj = make_jax_jacobian(model, table)
J1 = jj(theta0)
t_first = time.perf_counter() - t0
t_warm = []
for _ in range(3):
    t0 = time.perf_counter()
    Jw = jj(theta0)
    t_warm.append(time.perf_counter() - t0)
jf = _make_jacobian(model, table)
t_fd = []
for _ in range(2):
    t0 = time.perf_counter()
    Jf = jf(theta0)
    t_fd.append(time.perf_counter() - t0)
rows = {}
for c, path in enumerate(free):
    hr = max(abs(theta0[c]), typ[c]) * 1e-4
    if theta0[c] == 0.0:
        rows[path] = None
        continue
    ref = (4 * central(c, hr / 2) - central(c, hr)) / 3
    s = float(np.max(np.abs(ref))) or 1.0
    col_j = -Jw[:n, c] / sqrt_w
    col_f = -Jf[:n, c] / sqrt_w
    rows[path] = dict(jax=float(np.max(np.abs(col_j - ref)) / s), fd=float(np.max(np.abs(col_f - ref)) / s))
    print(f"  {path:42s} jax {rows[path]['jax']:.2e}  FD {rows[path]['fd']:.2e}", flush=True)
same = float(np.max(np.abs(J1 - Jw)))
print(f"jax first call {t_first:.2f} s | warm {min(t_warm):.3f}-{max(t_warm):.3f} s | main FD {min(t_fd):.3f}-{max(t_fd):.3f} s"
      f" | first vs warm max|dJ| {same:.1e}", flush=True)
json.dump(dict(case=case, t_first=t_first, t_warm=t_warm, t_fd=t_fd, columns=rows), open(out_path, "w"), indent=1)

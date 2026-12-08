#!/usr/bin/env python3
"""check_mcif.py: a prototype consistency check for a commensurate magCIF file.

    pip install rietx            # tested with rietx 1.13.0
    python check_mcif.py my_entry.mcif [more.mcif ...] [--json]

This is a PROTOTYPE, not part of rietx.  It is a cleaned-up, single-file form
of the checks we ran over the MAGNDATA collection in October 2026.  The
validator planned for rietx itself (``validate_magnetic_phase``, issue
yue-here/rietx#758) will replace it.  It uses some private rietx functions,
so a later rietx release may break it.

What it does with each file:

1. Reads it with rietx and prints every diagnostic the reader raised.  A file
   rietx refuses (an incommensurate structure, some k != 0 supercells, a
   setting rietx cannot place) gets the refusal message and nothing else.
2. Checks the magnetic structure against its own operators.  These are
   independent of rietx's forward model:
   - every moment is invariant under its site's stabiliser;
   - the stated ``symmform`` spans the same moment subspace as the stabiliser;
   - the operators send each moment to one moment per image (no conflicts);
   - a net moment is present only where the magnetic point group allows one;
   - anti-centring translations agree with the stated k;
   - the stated BNS number is the one the operators generate.
3. Restates the structure in P1 and compares it with the symmetric one:
   - no two atoms closer than 0.3 A with summed occupancy above 1 (an orbit
     listed twice, or a special position duplicated);
   - |F_nuc|^2 and |F_mag_perp|^2 of the P1 list equal an independent
     expansion under the nuclear and magnetic groups, to d = 1 A;
   - rietx's predicted neutron pattern is the same from both.
   A coordinate printed a few 1e-5 off its special position makes the last
   two differ slightly; the script then snaps the sites and compares again,
   and reports "rounding" rather than a failure when that removes it.
4. Writes the structure back out as magCIF, reads it again, and compares.

A FAIL in step 2 is a property of the file.  A FAIL in step 3 or 4 means the
file and rietx disagree, which can be rietx's fault: please report it
(https://github.com/yue-here/rietx/issues).

The exit status is 1 when any check fails or the file is refused, else 0.

MIT licence, like rietx.  Written with Claude Code.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import tempfile
import warnings
from fractions import Fraction
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")

import gemmi  # noqa: E402
import rietx as rx  # noqa: E402
from rietx.crystallography import cif as rcif  # noqa: E402
from rietx.crystallography import magcif  # noqa: E402

PASS, WARN, FAIL, INFO, SKIP = "PASS", "WARN", "FAIL", "INFO", "SKIP"

# Tolerances.  The moment ones are absolute + relative, in Bohr magnetons;
# a magCIF prints moments to 2-3 decimals.
MOMENT_TOL_ABS = 5e-3
MOMENT_TOL_REL = 2e-3
OVERLAP_A = 0.3          # atoms closer than this, in angstrom
F_REL_TOL = 1e-8         # |F|^2, relative to the largest
PREDICT_REL_TOL = 1e-10  # predicted pattern, relative to its maximum


class Report:
    def __init__(self, path: str):
        self.path = path
        self.rows: list[dict] = []

    def add(self, status: str, check: str, detail: str = "", **numbers):
        self.rows.append({"status": status, "check": check, "detail": detail, **numbers})

    @property
    def failed(self) -> bool:
        return any(r["status"] == FAIL for r in self.rows)

    def print(self):
        print(f"\n== {self.path}")
        width = max((len(r["check"]) for r in self.rows), default=10)
        for r in self.rows:
            line = f"  {r['status']:<4}  {r['check']:<{width}}  {r['detail']}"
            print(line.rstrip())
        n = {s: sum(r["status"] == s for r in self.rows) for s in (PASS, WARN, FAIL)}
        print(f"  -- {n[PASS]} pass, {n[WARN]} warn, {n[FAIL]} fail")


# ----------------------------------------------------------------- helpers


def _cart(cell6):
    """Crystal-axis moment components -> Cartesian, in Bohr magnetons."""
    from rietx.crystallography.magnetic.operators import _crystalaxis_to_cartesian_matrix
    return np.asarray(_crystalaxis_to_cartesian_matrix(cell6), dtype=float)


def _lattice(cell6):
    return np.asarray(gemmi.UnitCell(*cell6).orth.mat, dtype=float)


def _wrapd(d):
    return d - np.round(d)


def _moment_tol(mag):
    return MOMENT_TOL_ABS + MOMENT_TOL_REL * mag


def _parse_symmform(text: str):
    """'mx,-mx,mz' -> 3x3 S with m = S @ (mx, my, mz); None if unreadable."""
    parts = [p.strip() for p in text.replace(" ", "").lower().split(",")]
    if len(parts) != 3:
        return None
    term = r"([+-]?)(\d*\.?\d*(?:/\d+)?)\*?m([xyz])"
    S = np.zeros((3, 3))
    for i, p in enumerate(parts):
        if p in ("0", "0.", "0.0"):
            continue
        for m in re.finditer(term, p):
            coef = m.group(2)
            v = float(Fraction(coef)) if coef not in ("", ".") else 1.0
            S[i, "xyz".index(m.group(3))] += (-1.0 if m.group(1) == "-" else 1.0) * v
        if re.sub(term, "", p).strip("+-"):
            return None
    return S


def _span_equal(A, B, tol=1e-8):
    ra = np.linalg.matrix_rank(A, tol) if A.size else 0
    rb = np.linalg.matrix_rank(B, tol) if B.size else 0
    if ra != rb:
        return False
    return ra == 0 or np.linalg.matrix_rank(np.hstack([A, B]), tol) == ra


def _ops_fixing(allops, xyz, tol=2e-3):
    return [op for op in allops
            if np.max(np.abs(_wrapd(np.asarray(op.act_on_site(xyz), float) - xyz))) < tol]


def _nuclear_ops(phase):
    from rietx.crystallography.symmetry import resolve_group
    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    ops = sg.operations() if hasattr(sg, "operations") else None
    xyzs = [op for op in ops] if ops is not None and hasattr(ops, "sym_ops") else [gemmi.Op(t) for t in sg.xyz]
    rots = np.array([np.array(op.rot, float) / gemmi.Op.DEN for op in xyzs])
    trans = np.array([np.array(op.tran, float) / gemmi.Op.DEN for op in xyzs])
    return rots, trans


def _dedupe(points, tol=1e-4):
    keep = []
    for p in points:
        if not any(np.max(np.abs(_wrapd(p - q))) < tol for q in keep):
            keep.append(p)
    return keep


def _hkl_list(cell6, dmin=1.0):
    uc = gemmi.UnitCell(*cell6)
    hmax = [int(np.ceil(x / dmin)) + 1 for x in cell6[:3]]
    out = []
    for h in range(-hmax[0], hmax[0] + 1):
        for k in range(-hmax[1], hmax[1] + 1):
            for l in range(0, hmax[2] + 1):
                if (h, k, l) == (0, 0, 0) or (l == 0 and (k < 0 or (k == 0 and h < 0))):
                    continue
                if uc.calculate_d([h, k, l]) >= dmin:
                    out.append((h, k, l))
    return np.array(out, dtype=float)


def _F(hkl, atoms, cell6):
    """(F_nuc, |F_mag_perp|^2) per hkl from (xyz, b, occ, m_cart|None) tuples.
    No form factor and no displacement factor: a consistency check only."""
    pos = np.array([a[0] for a in atoms])
    b = np.array([a[1] * a[2] for a in atoms])
    ph = np.exp(2j * np.pi * hkl @ pos.T)
    fn = ph @ b
    mags = [(i, a[3] * a[2]) for i, a in enumerate(atoms) if a[3] is not None]
    if not mags:
        return fn, np.zeros(len(hkl))
    Fm = ph[:, [i for i, _ in mags]] @ np.array([m for _, m in mags])
    q = hkl @ np.linalg.inv(_lattice(cell6))
    qh = q / np.linalg.norm(q, axis=1)[:, None]
    par = (qh * Fm).sum(axis=1)
    return fn, np.real((Fm * Fm.conj()).sum(axis=1) - par * par.conj())


def _b(species):
    from rietx.crystallography.neutron import b_coh, normalize_species
    try:
        return float(b_coh(normalize_species(species)))
    except Exception:  # noqa: BLE001
        return 1.0


def _predict(phase, grid):
    ref = rx.Refinement(rx.Structure(phases=[phase]),
                        rx.Instrument.constant_wavelength_neutron(1.5), history=False)
    return np.asarray(ref.predict(grid), dtype=float)


def _rel_dev(a, b):
    s = float(np.max(np.abs(a))) if len(a) else 0.0
    if s == 0.0:
        return 0.0 if float(np.max(np.abs(b), initial=0.0)) == 0.0 else float("inf")
    return float(np.max(np.abs(a - b)) / s)


def _k_vectors(text):
    out = []
    for k in magcif.propagation_vectors(text):
        try:
            out.append(np.array([float(Fraction(c)) for c in k]))
        except Exception:  # noqa: BLE001
            try:
                out.append(np.array([float(c) for c in k]))
            except Exception:  # noqa: BLE001
                out.append(None)
    return out


# ------------------------------------------------------------------ step 1


def step_read(path, rep: Report):
    diags: list = []
    try:
        structure = rcif.structure_from_cif(path, diagnostics=diags)
    except Exception as exc:  # noqa: BLE001 - every refusal is reported
        kind = "refused" if isinstance(exc, (magcif.MagCifError, ValueError)) else f"crashed ({type(exc).__name__})"
        msg = str(exc).replace(path, os.path.basename(path))
        msg = re.sub(r"\s*\[type=.*", "", msg, flags=re.S)          # pydantic's trailer
        msg = re.sub(r"^\d+ validation errors? for \w+\s*", "", msg)
        msg = re.sub(r"^Value error, ", "", msg)
        rep.add(FAIL, "read", f"rietx {kind}: {' '.join(msg.split())}")
        return None
    ph = structure.phases[0]
    rep.add(PASS, "read", f"{len(ph.atoms)} sites, {sum(a.moment is not None for a in ph.atoms)} "
                          f"with a moment; nuclear group {ph.space_group or 'from the operator list'}")
    for d in diags:
        status = WARN if d.level == "warning" else INFO
        msg = " ".join(str(getattr(d, "message", "")).replace(path, os.path.basename(path)).split())
        rep.add(status, f"reader: {d.code}", msg[:300])
    return structure


# ------------------------------------------------------------------ step 2


def step_operators(path, structure, rep: Report):
    ph = structure.phases[0]
    cell6 = ph.cell.lengths_angles()
    C = _cart(cell6)
    ms = ph.magnetic_symmetry
    if ms is None:
        rep.add(SKIP, "magnetic checks", "the file states no magnetic symmetry")
        return
    group = ms.group()
    allops = group.all_operations()
    block = gemmi.cif.read(path).sole_block()
    from rietx.crystallography.magnetic.operators import allowed_moment_basis

    symmforms = {}
    for row in block.find("_atom_site_moment.", ["label", "?symmform"]):
        try:
            symmforms[row.str(0)] = row.str(1) if row.has(1) and not gemmi.cif.is_null(row[1]) else None
        except Exception:  # noqa: BLE001
            continue

    inv_fail, sym_fail, sym_off, sym_unread = [], [], [], 0
    for a in ph.atoms:
        if a.moment is None:
            continue
        xyz = np.array([a.x.value, a.y.value, a.z.value])
        m = np.asarray(a.moment.values(), float)
        mag = float(np.linalg.norm(C @ m))
        stab = _ops_fixing(allops, xyz)
        dev = max((float(np.linalg.norm(C @ (op.moment_matrix() @ m - m))) for op in stab), default=0.0)
        if dev > _moment_tol(mag):
            inv_fail.append(f"{a.label} (|m| {mag:.3f}, changed by {dev:.3f} muB)")
        sf = symmforms.get(a.label)
        if sf:
            S = _parse_symmform(sf)
            if S is None:
                sym_unread += 1
                continue
            basis = allowed_moment_basis(stab).T if stab else np.eye(3)
            basis = np.asarray(basis, float).reshape(3, -1) if np.size(basis) else np.zeros((3, 0))
            if not _span_equal(S, basis):
                sym_fail.append(f"{a.label} ('{sf}': rank {np.linalg.matrix_rank(S)}, operators allow {basis.shape[1]})")
            if np.linalg.matrix_rank(S) < 3:
                off = float(np.linalg.norm(C @ (m - S @ np.linalg.pinv(S) @ m)))
                if off > _moment_tol(mag):
                    sym_off.append(f"{a.label} ({off:.3f} muB outside '{sf}')")
    rep.add(FAIL if inv_fail else PASS, "moment invariant under its site symmetry",
            "; ".join(inv_fail))
    if sym_fail:
        rep.add(WARN, "symmform matches the operators", "; ".join(sym_fail))
    else:
        rep.add(PASS, "symmform matches the operators",
                f"{sym_unread} symmform(s) not parsed" if sym_unread else "")
    rep.add(FAIL if sym_off else PASS, "moment lies in its symmform", "; ".join(sym_off))

    # images: one moment per image, and magnetic vs nuclear orbit sizes
    rots, trans = _nuclear_ops(ph)
    conflicts, split, mag_atoms = [], [], []
    for a in ph.atoms:
        if a.moment is None:
            continue
        xyz = np.array([a.x.value, a.y.value, a.z.value])
        m = np.asarray(a.moment.values(), float)
        n_nuc = len(_dedupe([(r @ xyz + t) % 1.0 for r, t in zip(rots, trans)]))
        imgs: list = []
        for op in allops:
            p = np.asarray(op.act_on_site(xyz), float) % 1.0
            mm = op.moment_matrix() @ m
            hit = next((q for q in imgs if np.max(np.abs(_wrapd(p - q[0]))) < 1e-4), None)
            if hit is None:
                imgs.append([p, mm])
            elif np.linalg.norm(C @ (hit[1] - mm)) > _moment_tol(np.linalg.norm(C @ m)):
                conflicts.append(a.label)
        if len(imgs) != n_nuc:
            split.append(f"{a.label} ({n_nuc} nuclear images, {len(imgs)} magnetic)")
        mag_atoms += [(p, a.occ.value, C @ mm) for p, mm in imgs]
    rep.add(FAIL if conflicts else PASS, "one moment per image",
            ("two different moments on one image of " + ", ".join(sorted(set(conflicts)))) if conflicts else "")
    rep.add(INFO if split else PASS, "magnetic orbit = nuclear orbit",
            "; ".join(split) + " (fine for a supercell; check if not)" if split else "")

    # net moment against the ferromagnetic point group
    if mag_atoms:
        net = np.sum([o * m for _, o, m in mag_atoms], axis=0)
        tot = float(np.sum([o * np.linalg.norm(m) for _, o, m in mag_atoms]))
        A = np.vstack([C @ op.moment_matrix() @ np.linalg.inv(C) - np.eye(3) for op in allops])
        sv = np.linalg.svd(A, compute_uv=False)
        fm_dim = int(np.sum(sv < 1e-8)) + max(0, 3 - len(sv))
        forbidden = tot > 0 and float(np.linalg.norm(A @ net)) / tot > 1e-3
        detail = (f"net moment {np.linalg.norm(net):.3f} muB per cell; the group allows a net moment "
                  f"in {fm_dim} dimension(s)")
        rep.add(FAIL if forbidden else PASS, "net moment allowed by the group", detail)

    # anti-centrings against k
    ks = _k_vectors(Path(path).read_text(encoding="utf-8", errors="replace"))
    P = None
    child = magcif._value(block, "_parent_space_group.child_transform_Pp_abc")
    if child:
        try:
            from rietx.crystallography.magnetic.operators import parse_transform
            P = np.asarray(parse_transform(child)[0], float)
        except Exception:  # noqa: BLE001
            P = None
    bad = 0
    for k in ks:
        if k is None:
            continue
        kc = P.T @ k if P is not None else k
        for op in group.centerings:
            t = np.array([float(x) for x in op.translation])
            if not np.allclose(t, 0) and abs(np.cos(2 * np.pi * kc @ t) - op.time_reversal) > 1e-6:
                bad += 1
    anti = sum(op.time_reversal == -1 for op in group.centerings)
    if not ks:
        rep.add(SKIP, "anti-centrings agree with k", "no k stated")
    else:
        rep.add(FAIL if bad else PASS, "anti-centrings agree with k",
                f"{bad} centring(s) whose time-reversal sign k does not give" if bad
                else f"{len(ks)} k, {anti} anti-centring(s)")

    # stated BNS number against the operators
    stated = magcif._value(block, "_space_group_magn.number_BNS")
    try:
        from rietx.crystallography.magnetic.operators import identify
        found = identify(group).bns_number
    except Exception:  # noqa: BLE001
        found = None
    if stated is None:
        rep.add(SKIP, "stated BNS number = the operators'", f"none stated; the operators give {found}")
    elif found is None:
        rep.add(WARN, "stated BNS number = the operators'", f"stated {stated}; rietx could not identify the group")
    else:
        rep.add(PASS if str(stated).strip("'\"") == str(found) else FAIL,
                "stated BNS number = the operators'", f"stated {stated}, operators {found}")


# ------------------------------------------------------------------ step 3


def _f_compare(ph, p1, hkl, C, cell6):
    p1_atoms = [(np.array([a.x.value, a.y.value, a.z.value]), _b(a.species), a.occ.value,
                 None if a.moment is None else C @ np.asarray(a.moment.values(), float))
                for a in p1.atoms]
    fn1, fm1 = _F(hkl, p1_atoms, cell6)
    rots, trans = _nuclear_ops(ph)
    group = ph.magnetic_symmetry.group() if ph.magnetic_symmetry else None
    allops = group.all_operations() if group else []
    nuc, mag = [], []
    for a in ph.atoms:
        xyz = np.array([a.x.value, a.y.value, a.z.value])
        for p in _dedupe([(r @ xyz + t) % 1.0 for r, t in zip(rots, trans)]):
            nuc.append((p, _b(a.species), a.occ.value, None))
        if a.moment is not None and group is not None:
            m = np.asarray(a.moment.values(), float)
            seen: list = []
            for op in allops:
                p = np.asarray(op.act_on_site(xyz), float) % 1.0
                if any(np.max(np.abs(_wrapd(p - q))) < 1e-4 for q in seen):
                    continue
                seen.append(p)
                mag.append((p, 0.0, a.occ.value, C @ (op.moment_matrix() @ m)))
    fn2, _ = _F(hkl, nuc, cell6)
    fm2 = _F(hkl, mag, cell6)[1] if mag else np.zeros(len(hkl))
    return _rel_dev(np.abs(fn2) ** 2, np.abs(fn1) ** 2), _rel_dev(fm2, fm1)


def _snapped(ph):
    from rietx.crystallography.symmetry import resolve_group, site_orbit
    sg = resolve_group(ph.space_group, ph.symmetry_operations)
    atoms, shift = [], 0.0
    for a in ph.atoms:
        o = site_orbit(sg, np.array([a.x.value, a.y.value, a.z.value]))
        shift = max(shift, float(o.shift))
        atoms.append(a.model_copy(update={
            "x": a.x.model_copy(update={"value": float(o.position[0])}),
            "y": a.y.model_copy(update={"value": float(o.position[1])}),
            "z": a.z.model_copy(update={"value": float(o.position[2])})}))
    return ph.model_copy(update={"atoms": atoms}), shift


def step_p1(structure, rep: Report):
    from rietx.crystallography.magnetic.p1 import restate_phase_in_p1
    ph = structure.phases[0]
    cell6 = ph.cell.lengths_angles()
    C = _cart(cell6)
    try:
        p1 = restate_phase_in_p1(ph)
    except Exception as exc:  # noqa: BLE001
        rep.add(FAIL, "restate in P1", f"rietx refused: {exc}"[:300])
        return
    rep.add(PASS, "restate in P1", f"{len(p1.atoms)} atoms in the cell")

    # overlaps
    pos = np.array([[a.x.value, a.y.value, a.z.value] for a in p1.atoms])
    occ = np.array([a.occ.value for a in p1.atoms])
    labels = [a.label for a in p1.atoms]
    if len(pos) > 4000:
        rep.add(SKIP, "no overlapping atoms", f"{len(pos)} atoms: too many for this prototype")
    else:
        L = _lattice(cell6)
        shifts = np.array(list(itertools.product((-1, 0, 1), repeat=3)), float)
        over, shared = [], 0
        for i in range(len(pos) - 1):
            d = _wrapd(pos[i + 1:] - pos[i])
            dd = np.min(np.linalg.norm((d[:, None, :] + shifts[None]) @ L.T, axis=2), axis=1)
            for j in np.nonzero(dd < OVERLAP_A)[0] + i + 1:
                if occ[i] + occ[j] <= 1.0 + 1e-3:
                    shared += 1
                else:
                    over.append((float(dd[j - i - 1]), labels[i], labels[j], float(occ[i] + occ[j])))
        if over:
            over.sort()
            dist, li, lj, o = over[0]
            rep.add(FAIL, "no overlapping atoms",
                    f"{len(over)} pair(s) closer than {OVERLAP_A} A with occupancy above 1; "
                    f"closest {li}/{lj} at {dist:.4f} A, occupancy {o:.2f} (an orbit listed twice?)")
        else:
            rep.add(PASS, "no overlapping atoms",
                    f"{shared} close pair(s) with summed occupancy <= 1 (split or shared sites)" if shared else "")

    # |F|^2 and predict(), with a snapped retry
    hkl = _hkl_list(cell6, 1.0)[:60000]
    f_nuc, f_mag = _f_compare(ph, p1, hkl, C, cell6)
    grid = np.arange(5.0, 120.0, 0.05)
    try:
        pred = _rel_dev(_predict(ph, grid),
                        _predict(p1.model_copy(update={"scale": ph.scale.model_copy()}), grid))
    except Exception as exc:  # noqa: BLE001
        pred = None
        rep.add(WARN, "predicted pattern: symmetric = P1", f"could not predict: {type(exc).__name__}: {exc}"[:300])
    snap = None
    if max(f_nuc, f_mag) > F_REL_TOL or (pred is not None and pred > PREDICT_REL_TOL):
        try:
            phs, shift = _snapped(ph)
            p1s = restate_phase_in_p1(phs)
            sn, sm = _f_compare(phs, p1s, hkl, C, cell6)
            sp = _rel_dev(_predict(phs, grid),
                          _predict(p1s.model_copy(update={"scale": ph.scale.model_copy()}), grid))
            snap = (shift, sn, sm, sp)
        except Exception:  # noqa: BLE001
            snap = None

    def verdict(name, before, tol, after):
        if before <= tol:
            rep.add(PASS, name, f"max relative difference {before:.1e}")
        elif after is not None and after <= tol:
            rep.add(WARN, name, f"{before:.1e} as printed, {after:.1e} with sites snapped "
                                f"(by up to {snap[0]:.1e}): rounded coordinates")
        else:
            rep.add(FAIL, name, f"max relative difference {before:.1e}"
                                + (f", {after:.1e} after snapping" if after is not None else ""))

    verdict("|F_nuc|^2: P1 = nuclear-group expansion", f_nuc, F_REL_TOL, snap[1] if snap else None)
    verdict("|F_mag|^2: P1 = magnetic-group expansion", f_mag, F_REL_TOL, snap[2] if snap else None)
    if pred is not None:
        verdict("predicted pattern: symmetric = P1", pred, PREDICT_REL_TOL, snap[3] if snap else None)


# ------------------------------------------------------------------ step 4


def step_roundtrip(structure, rep: Report):
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "roundtrip.mcif")
        try:
            structure.to_cif(p)
            back = rcif.structure_from_cif(p)
        except Exception as exc:  # noqa: BLE001
            rep.add(FAIL, "write magCIF and read it back", f"{type(exc).__name__}: {exc}"[:300])
            return
    a = structure.phases[0].model_dump()
    b = back.phases[0].model_dump()
    a.pop("name", None)
    b.pop("name", None)
    if a == b:
        rep.add(PASS, "write magCIF and read it back", "the model is unchanged")
        return
    diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    grid = np.arange(5.0, 120.0, 0.1)
    try:
        rel = _rel_dev(_predict(structure.phases[0], grid), _predict(back.phases[0], grid))
        tail = f"; predicted pattern differs by {rel:.1e}"
    except Exception:  # noqa: BLE001
        rel, tail = None, ""
    rep.add(WARN if rel is not None and rel < 1e-4 else FAIL, "write magCIF and read it back",
            f"fields changed: {', '.join(diff)}{tail}")


# ------------------------------------------------------------------ driver


def check(path: str) -> Report:
    rep = Report(path)
    structure = step_read(path, rep)
    if structure is None:
        return rep
    for step in (lambda: step_operators(path, structure, rep),
                 lambda: step_p1(structure, rep),
                 lambda: step_roundtrip(structure, rep)):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - a crash here is the prototype's
            rep.add(WARN, "prototype error", f"{type(exc).__name__}: {exc}"[:300])
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+", help="magCIF file(s)")
    ap.add_argument("--json", action="store_true", help="print one JSON record per file instead")
    args = ap.parse_args(argv)
    print(f"check_mcif.py prototype, rietx {rx.__version__}", file=sys.stderr)
    failed = False
    for f in args.files:
        rep = check(f)
        failed |= rep.failed
        if args.json:
            print(json.dumps({"file": f, "checks": rep.rows}))
        else:
            rep.print()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
